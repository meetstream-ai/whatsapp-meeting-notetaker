import json
from datetime import timedelta

import httpx

from app.db import iso, now
from app.retry import next_attempt


def test_gaps_grow_then_stay_hourly():
    first = now()
    gaps = [round((next_attempt(first, n) - now()).total_seconds() / 60) for n in (1, 2, 3, 4, 5, 9)]
    assert gaps == [1, 5, 15, 30, 60, 60]


def test_gives_up_after_24_hours():
    assert next_attempt(now() - timedelta(hours=23, minutes=59, seconds=30), 1) is None
    assert next_attempt(now() - timedelta(hours=22), 5) is not None


def test_temporary_failure_retried_later(env):
    env.text("https://meet.google.com/abc-defg-hij")
    env.transcript.mock(return_value=httpx.Response(202, json={"message": "processing"}))
    env.event("transcription.processed", event_id="t1")
    meeting = env.meeting()
    assert meeting["state"] == "writing_notes" and meeting["attempts"] == 1 and meeting["next_attempt_at"]

    env.transcript.mock(return_value=httpx.Response(200, json=[{"speaker": "A", "transcript": "Ship it."}]))
    env.state.db._run("UPDATE meetings SET next_attempt_at = ?", (iso(now() - timedelta(seconds=1)),))
    env.run_due()
    assert env.meeting()["state"] == "done"


def test_error_sent_once_24_hours_pass(env):
    env.text("https://meet.google.com/abc-defg-hij")
    env.ai.mock(return_value=httpx.Response(503))
    env.event("transcription.processed", event_id="t1")
    env.state.db._run(
        "UPDATE meetings SET first_failure_at = ?, next_attempt_at = ?",
        (iso(now() - timedelta(hours=25)), iso(now() - timedelta(seconds=1))),
    )
    env.run_due()
    assert env.meeting()["state"] == "failed"
    assert "kept failing for 24 hours" in env.sent()[-1]["text"]["body"]


def test_permanent_failure_reported_at_once(env):
    env.text("https://meet.google.com/abc-defg-hij")
    env.transcript.mock(return_value=httpx.Response(422, json={"message": "Transcript processing failed: bad key"}))
    env.event("transcription.processed", event_id="t1")
    assert env.meeting()["state"] == "failed"
    assert "bad key" in env.sent()[-1]["text"]["body"]
    assert env.transcript.call_count == 1


def test_empty_transcript_is_an_error(env):
    env.text("https://meet.google.com/abc-defg-hij")
    env.transcript.mock(return_value=httpx.Response(200, json=[]))
    env.event("transcription.processed", event_id="t1")
    assert "no speech was captured" in env.sent()[-1]["text"]["body"]
    assert env.ai.call_count == 0


def test_expired_notes_deleted_and_tap_explains(env):
    env.text("https://meet.google.com/abc-defg-hij")
    env.close_window()
    env.event("transcription.processed", event_id="t1")
    env.state.db._run("UPDATE notes SET expires_at = '2000-01-01T00:00:00+00:00'")
    env.run_due()
    assert env.state.db._one("SELECT COUNT(*) AS n FROM notes")["n"] == 0
    assert env.state.db._one("SELECT state FROM deliveries")["state"] == "expired"
    env.tap(f"notes:{env.meeting()['id']}")
    assert "deleted after 7 days" in env.sent()[-1]["text"]["body"]


def test_malformed_ai_reply_is_retried(env):
    env.ai.mock(return_value=httpx.Response(200, json={}))  # 200 without "choices"
    env.text("https://meet.google.com/abc-defg-hij")
    env.event("transcription.processed", event_id="t1")
    meeting = env.meeting()
    assert meeting["state"] == "writing_notes" and meeting["attempts"] == 1 and "unreadable" in meeting["last_error"]


def test_unexpected_error_does_not_stall_the_meeting(env, monkeypatch):
    async def broken(*_):
        raise RuntimeError("bug")

    monkeypatch.setattr(env.state.notetaker, "_write_notes", broken)
    env.text("https://meet.google.com/abc-defg-hij")
    env.event("transcription.processed", event_id="t1")
    meeting = env.meeting()
    assert meeting["attempts"] == 1 and meeting["next_attempt_at"] and "RuntimeError" in meeting["last_error"]


def test_failure_event_after_notes_written_is_ignored(env):
    env.text("https://meet.google.com/abc-defg-hij")
    env.event("transcription.processed", event_id="t1")
    assert env.meeting()["state"] == "done"
    env.event("transcription.failed", event_id="t2")
    assert env.meeting()["state"] == "done"


def test_meetstream_reply_without_bot_id_is_retried(env):
    env.create_bot.mock(return_value=httpx.Response(201, text="<html>"))
    env.text("https://meet.google.com/abc-defg-hij")
    meeting = env.meeting()
    assert meeting["state"] == "create_bot" and meeting["attempts"] == 1


def test_saved_private_ai_address_refused_when_used(env):
    from app.db import iso, now

    owner = env.state.db.user_by_number("15550001111")
    env.state.db.set_user(owner["id"], ai_provider="openai_compatible", ai_model="m",
                          ai_base_url="https://127.0.0.1/v1", ai_key_enc=env.state.keybox.seal("k"))
    env.text("https://meet.google.com/abc-defg-hij")
    env.event("transcription.processed", event_id="t1")
    meeting = env.meeting()
    assert meeting["state"] == "failed" and "private network" in meeting["last_error"]


def test_ai_address_lookup_failure_is_retried(env, monkeypatch):
    import socket

    def no_dns(*_, **__):
        raise OSError("temporary failure in name resolution")

    owner = env.state.db.user_by_number("15550001111")
    env.state.db.set_user(owner["id"], ai_provider="openai_compatible", ai_model="m",
                          ai_base_url="https://ai.example.com/v1", ai_key_enc=env.state.keybox.seal("k"))
    monkeypatch.setattr(socket, "getaddrinfo", no_dns)
    env.text("https://meet.google.com/abc-defg-hij")
    env.event("transcription.processed", event_id="t1")
    meeting = env.meeting()
    assert meeting["state"] == "writing_notes" and meeting["attempts"] == 1


def test_ai_call_goes_to_the_checked_address(env, monkeypatch):
    import json
    import socket

    import httpx

    from conftest import NOTES

    def public_dns(host, *_, **__):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]

    owner = env.state.db.user_by_number("15550001111")
    env.state.db.set_user(owner["id"], ai_provider="openai_compatible", ai_model="m",
                          ai_base_url="https://ai.example.com/v1", ai_key_enc=env.state.keybox.seal("k"))
    monkeypatch.setattr(socket, "getaddrinfo", public_dns)
    ai = env.mock.post("https://93.184.216.34/v1/chat/completions").mock(
        return_value=httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(NOTES)}}]}))
    env.text("https://meet.google.com/abc-defg-hij")
    env.event("transcription.processed", event_id="t1")
    request = ai.calls.last.request
    assert request.headers["Host"] == "ai.example.com" and request.extensions["sni_hostname"] == "ai.example.com"
    assert env.meeting()["state"] == "done"


def test_unreadable_own_key_does_not_fall_back_to_default(env):
    from cryptography.fernet import Fernet
    from app.crypto import KeyBox

    owner = env.state.db.user_by_number("15550001111")
    other = KeyBox(Fernet.generate_key().decode())
    env.state.db.set_user(owner["id"], ai_provider="anthropic", ai_model="m", ai_key_enc=other.seal("k"))
    env.text("https://meet.google.com/abc-defg-hij")
    env.event("transcription.processed", event_id="t1")
    assert env.meeting()["state"] == "failed" and "login" in env.meeting()["last_error"]
    assert env.ai.call_count == 0


def test_odd_transcript_fields_are_skipped(env):
    env.transcript.mock(return_value=httpx.Response(200, json=[{"transcript": 123}, {"transcript": "", "words": 7},
                                                               {"speaker": "A", "transcript": "Ship it."}]))
    env.text("https://meet.google.com/abc-defg-hij")
    env.event("transcription.processed", event_id="t1")
    assert env.meeting()["state"] == "done"


def test_unreadable_transcript_is_retried(env):
    env.text("https://meet.google.com/abc-defg-hij")
    env.transcript.mock(return_value=httpx.Response(200, text="<html>busy</html>"))
    env.event("transcription.processed", event_id="t1")
    assert env.meeting()["state"] == "writing_notes" and "unreadable" in env.meeting()["last_error"]


def test_transcript_kept_in_speaking_order(env):
    def word(text, at):
        return {"word": text, "start_timestamp": {"absolute": at}}

    env.text("https://meet.google.com/abc-defg-hij")
    env.transcript.mock(return_value=httpx.Response(200, json=[
        {"participant": {"name": "Asha"}, "words": [word("Ship", 1.0), word("Friday?", 1.5), word("Agreed.", 9.0)]},
        {"participant": {"name": "Ben"}, "words": [word("Yes,", 4.0), word("Friday.", 4.5)]},
    ]))
    env.event("transcription.processed", event_id="t1")
    prompt = json.loads(env.ai.calls.last.request.content)["messages"][-1]["content"]
    assert prompt.index("Ship Friday?") < prompt.index("Yes, Friday.") < prompt.index("Agreed.")


def test_address_checks(monkeypatch):
    import asyncio
    import socket

    from app.routes.web import checked_address

    def dns(host, port):
        if host == "mixed.example.com":
            return [(0, 0, 0, "", (ip, port)) for ip in ("10.0.0.5", "93.184.216.34")]
        return [(0, 0, 0, "", ("10.0.0.5" if host == "ollama.lan" else "93.184.216.34", port))]

    monkeypatch.setattr(socket, "getaddrinfo", dns)
    check = lambda url, allow: asyncio.run(checked_address(url, allow))  # noqa: E731
    assert check("https://example.com:abc/v1", False)[0] == "That address is not valid"
    assert check("http://ollama.lan:11434/v1", True) == (None, "10.0.0.5")
    assert "https://" in check("http://mixed.example.com/v1", True)[0]
    assert check("https://mixed.example.com/v1", True) == (None, "93.184.216.34")
    assert "https://" in check("http://example.com/v1", True)[0]  # never send the key in the clear over the internet
    assert check("https://example.com/v1", True) == (None, "93.184.216.34")
    assert check("https://ollama.lan/v1", False)[0] == "That address is on a private network"


def test_turns_that_overlap_a_little_are_kept_as_they_are(env):
    def turn(name, text, start, end):
        return {"speaker": name, "transcript": text,
                "words": [{"word": "x", "start_timestamp": {"absolute": start}}, {"word": "y", "start_timestamp": {"absolute": end}}]}

    env.text("https://meet.google.com/abc-defg-hij")
    env.transcript.mock(return_value=httpx.Response(200, json=[
        turn("Asha", "Shall we ship on Friday?", 1.0, 4.2), turn("Ben", "Yes, Friday works.", 4.0, 6.0),
    ]))
    env.event("transcription.processed", event_id="t1")
    prompt = json.loads(env.ai.calls.last.request.content)["messages"][-1]["content"]
    assert "Shall we ship on Friday?" in prompt and "Yes, Friday works." in prompt
