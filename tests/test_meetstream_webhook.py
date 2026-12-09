import json
from datetime import timedelta

from app.db import iso, now

ZOOM = "https://zoom.us/j/81234567890"


def test_bad_signature_rejected(env):
    assert env.meetstream({"bot_event": "bot.done"}, secret="wrong").status_code == 401


def test_link_to_notes_end_to_end(env):
    env.text(f"please join {ZOOM}")
    request = env.create_bot.calls.last.request
    body = json.loads(request.content)
    assert body["meeting_link"] == ZOOM
    assert body["recording_config"]["retention"] == {"type": "timed", "hours": 48}
    assert body["recording_config"]["transcript"]["provider"] == {"meetstream": {}}
    assert body["custom_attributes"]["meeting_id"] == env.meeting()["id"]
    assert request.headers["Idempotency-Key"]
    assert env.meeting()["state"] == "in_call"
    assert "Joining now" in env.sent()[0]["text"]["body"]

    assert env.event("transcription.processed", event_id="e1").status_code == 200
    assert env.meeting()["state"] == "done"
    notes = env.sent()[-1]["text"]["body"]
    assert "Ship on Friday" in notes and "Asha writes the release notes" in notes
    # Kept an hour after delivery, in case WhatsApp reports a part undelivered, then deleted.
    env.state.db._run("UPDATE notes SET expires_at = '2000-01-01T00:00:00+00:00' WHERE expires_at < ?",
                      (iso(now() + timedelta(hours=2)),))
    env.run_due()
    assert env.state.db.notes(env.meeting()["id"]) is None


def test_bot_uses_meetstream_transcripts_and_leaves_empty_calls(env):
    env.text("https://meet.google.com/abc-defg-hij")
    body = json.loads(env.create_bot.calls.last.request.content)
    assert body["recording_config"]["transcript"]["provider"] == {"meetstream": {}}
    assert body["automatic_leave"] == {"everyone_left_timeout": 60}


def test_repeated_event_acts_once(env):
    env.text(ZOOM)
    env.event("transcription.processed", event_id="same")
    env.event("transcription.processed", event_id="same")
    assert env.ai.call_count == 1
    assert len(env.sent()) == 2  # "Joining now" and the notes


def test_bot_done_without_transcript_event_still_writes_notes(env):
    env.text(ZOOM)
    env.event("bot.done", event_id="d1")
    assert env.meeting()["state"] == "done"


def test_ending_read_from_bot_event(env):
    env.text(ZOOM)
    meeting = env.meeting()
    env.meetstream(
        {"event": "bot.stopped", "bot_event": "bot.notallowed", "bot_id": "bot1",
         "custom_attributes": {"meeting_id": meeting["id"]}}
    )
    assert env.meeting()["state"] == "failed"
    assert "nobody admitted the bot" in env.sent()[-1]["text"]["body"]


def test_bot_stopped_event_does_not_end_the_meeting(env):
    env.text(ZOOM)
    env.event("bot.stopped", event_id="s1")  # sent whenever the bot leaves, before the transcript
    assert env.meeting()["state"] == "in_call"


def test_other_bots_ignored(env):
    env.text(ZOOM)
    env.meetstream({"bot_event": "transcription.processed", "bot_id": "someone-else",
                    "custom_attributes": {"meeting_id": env.meeting()["id"]}})
    env.meetstream({"bot_event": "transcription.processed", "bot_id": "unknown-bot"})
    assert env.meeting()["state"] == "in_call"


def test_empty_secret_rejects_everything():
    from app.routes.meetstream_webhook import signature_ok as ms_ok
    from app.routes.whatsapp_webhook import signature_ok as wa_ok
    import hashlib, hmac

    forged = "sha256=" + hmac.new(b"", b"{}", hashlib.sha256).hexdigest()
    assert not ms_ok("", b"{}", forged) and not wa_ok("", b"{}", forged)
