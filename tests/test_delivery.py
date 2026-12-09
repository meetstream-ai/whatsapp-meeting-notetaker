import json

import httpx

from conftest import NOTES, OWNER


def test_partial_send_resumes_without_repeating(env, settings):
    settings.whatsapp_message_limit = 120  # force several parts
    env.text("https://meet.google.com/abc-defg-hij")
    calls = {"n": 0}
    ok = env.wa.side_effect

    def flaky(request):
        calls["n"] += 1
        if calls["n"] == 2:  # the second part fails once
            return httpx.Response(500, json={"error": {"code": 131000}})
        return ok(request)

    env.wa.mock(side_effect=flaky)
    env.event("transcription.processed", event_id="t1")
    delivery = env.state.db._one("SELECT * FROM deliveries")
    assert delivery["state"] == "pending" and delivery["parts_sent"] == 1

    env.state.db._run("UPDATE deliveries SET next_attempt_at = '2000-01-01T00:00:00+00:00'")
    env.run_due()
    parts = [m["text"]["body"] for m in env.sent() if m["type"] == "text"][1:]  # skip "Joining now"
    numbered = [p for p in parts if p.startswith("(")]
    total = int(numbered[0].split("/")[1].split(")")[0])
    assert len(numbered) == total  # each part delivered exactly once
    assert env.state.db._one("SELECT state FROM deliveries")["state"] == "sent"


def test_failed_parts_coalesce_and_transport_retries_do_not_spend_resends(env, settings):
    settings.whatsapp_message_limit = 120
    env.text("https://meet.google.com/abc-defg-hij")
    db = env.state.db
    ok = env.wa.side_effect
    env.wa.mock(side_effect=lambda request: httpx.Response(500, json={"error": {"code": 131000}}))
    env.event("transcription.processed", event_id="t1")

    def send_when_due():
        db._run("UPDATE deliveries SET next_attempt_at = '2000-01-01T00:00:00+00:00'")
        env.run_due()

    def delivery():
        return db._one("SELECT * FROM deliveries")

    def report_failed(generation):
        ids = db._all("SELECT wamid FROM sent_messages WHERE send_generation = ?", (generation,))
        assert len(ids) > 1
        env.whatsapp(statuses=[{"id": row["wamid"], "status": "failed"} for row in ids])

    send_when_due()
    assert delivery()["attempts"] == 2
    env.wa.mock(side_effect=ok)
    send_when_due()
    report_failed(0)
    assert delivery()["resends"] == 0 and delivery()["resend_pending"]
    send_when_due()
    report_failed(0)
    assert delivery()["state"] == "sent" and delivery()["resends"] == 1
    report_failed(1)
    send_when_due()
    assert delivery()["state"] == "sent" and delivery()["resends"] == 2
    report_failed(2)
    assert delivery()["state"] == "failed"


def test_closed_window_falls_back_to_template(env):
    env.text("https://meet.google.com/abc-defg-hij")
    ok = env.wa.side_effect

    def refuse_text(request):
        if json.loads(request.content)["type"] == "text":
            return httpx.Response(400, json={"error": {"code": 131047}})
        return ok(request)

    env.wa.mock(side_effect=refuse_text)
    env.event("transcription.processed", event_id="t1")
    assert env.sent()[-1]["template"]["name"] == "notes_ready"
    assert env.state.db._one("SELECT state FROM deliveries")["state"] == "waiting_for_tap"


def test_error_uses_template_outside_window(env):
    env.text("https://meet.google.com/abc-defg-hij")
    env.close_window()
    env.event("audio.skipped", event_id="a1")
    last = env.sent()[-1]
    assert last["template"]["name"] == "notes_error"
    reason = last["template"]["components"][0]["parameters"][1]["text"]
    assert reason == "no audio was captured in the meeting"
    assert "\n" not in last["template"]["components"][0]["parameters"][0]["text"]


def test_notes_have_all_four_parts(env):
    env.text("https://meet.google.com/abc-defg-hij")
    env.event("transcription.processed", event_id="t1")
    text = env.sent()[-1]["text"]["body"]
    for heading in ("*Summary*", "*Key decisions*", "*Discussion points*", "*Action items*"):
        assert heading in text
    assert NOTES["summary"] in text


def test_group_deleted_part_way_sends_all_parts_to_the_owner(env, settings):
    settings.whatsapp_message_limit = 120  # force several parts
    env.text("hi")
    owner = env.state.db.user_by_number(OWNER)
    env.state.db.set_user(owner["id"], share_rule="my_group", wa_group_id="G1")
    calls = {"n": 0}
    ok = env.wa.side_effect

    def flaky(request):
        if json.loads(request.content).get("recipient_type") == "group":
            calls["n"] += 1
            if calls["n"] == 2:  # the group's second part fails once
                return httpx.Response(500, json={"error": {"code": 131000}})
        return ok(request)

    env.wa.mock(side_effect=flaky)
    env.text("https://meet.google.com/abc-defg-hij")
    env.event("transcription.processed", event_id="t1")
    assert env.state.db._one("SELECT parts_sent FROM deliveries")["parts_sent"] == 1
    env.state.db.set_user(owner["id"], wa_group_id=None)  # WhatsApp reported the group deleted
    env.state.db._run("UPDATE deliveries SET next_attempt_at = '2000-01-01T00:00:00+00:00'")
    env.run_due()
    to_owner = [m["text"]["body"] for m in env.sent() if m["to"] == OWNER and m["type"] == "text"]
    numbered = [p for p in to_owner if p.startswith("(")]
    assert numbered[0].startswith("(1/") and len(numbered) == int(numbered[0].split("/")[1].split(")")[0])
    assert env.state.db._one("SELECT state FROM deliveries")["state"] == "sent"
