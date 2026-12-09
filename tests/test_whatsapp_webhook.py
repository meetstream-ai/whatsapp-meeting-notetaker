import asyncio

from app.routes.whatsapp_webhook import handle_message
from conftest import OWNER


def test_verification_handshake(env):
    ok = env.client.get(
        "/webhooks/whatsapp", params={"hub.mode": "subscribe", "hub.verify_token": "verify-me", "hub.challenge": "42"}
    )
    assert ok.status_code == 200 and ok.text == "42"
    bad = env.client.get(
        "/webhooks/whatsapp", params={"hub.mode": "subscribe", "hub.verify_token": "nope", "hub.challenge": "42"}
    )
    assert bad.status_code == 403


def test_bad_signature_rejected(env):
    assert env.whatsapp([], secret="wrong").status_code == 401


def test_strangers_ignored(env):
    env.text("https://meet.google.com/abc-defg-hij", sender="15559999999")
    assert env.create_bot.call_count == 0
    assert env.wa.call_count == 0


def test_help_reply_for_other_text(env):
    env.text("hello")
    assert "Send me a Zoom" in env.sent()[0]["text"]["body"]


def test_repeated_message_handled_once(env):
    message = {"from": OWNER, "id": "dup", "type": "text", "text": {"body": "https://meet.google.com/abc-defg-hij"}}
    env.whatsapp([message])
    env.whatsapp([message])
    assert env.create_bot.call_count == 1


def test_quiet_user_taps_for_notes_once(env):
    env.text("https://meet.google.com/abc-defg-hij")
    env.close_window()
    env.event("transcription.processed", event_id="t1")
    template = env.sent()[-1]
    assert template["type"] == "template" and template["template"]["name"] == "notes_ready"
    payload = template["template"]["components"][1]["parameters"][0]["payload"]
    assert payload == f"notes:{env.meeting()['id']}"

    env.tap(payload)
    assert "Ship on Friday" in env.sent()[-1]["text"]["body"]
    count = env.wa.call_count
    env.tap(payload)  # a second tap sends nothing
    assert env.wa.call_count == count


def test_undelivered_notes_are_sent_again_then_given_up(env):
    env.text("https://meet.google.com/abc-defg-hij")
    env.event("transcription.processed", event_id="t1")
    for _ in range(2):
        wamid = env.state.db._one("SELECT wamid FROM sent_messages ORDER BY rowid DESC")["wamid"]
        env.whatsapp(statuses=[{"id": wamid, "status": "failed", "errors": [{"code": 131026}]}])
        assert env.state.db._one("SELECT state FROM deliveries")["state"] == "pending"
        env.state.db._run("UPDATE deliveries SET next_attempt_at = '2000-01-01T00:00:00+00:00'")
        env.run_due()
        assert env.state.db._one("SELECT state FROM deliveries")["state"] == "sent"
        assert "Ship on Friday" in env.sent()[-1]["text"]["body"]
    wamid = env.state.db._one("SELECT wamid FROM sent_messages ORDER BY rowid DESC")["wamid"]
    env.whatsapp(statuses=[{"id": wamid, "status": "failed", "errors": [{"code": 131026}]}])
    assert env.state.db._one("SELECT state FROM deliveries")["state"] == "failed"
    assert env.state.db.notes(env.meeting()["id"])  # kept for their 7 days, not deleted


def test_link_is_saved_before_the_reply_so_a_crash_cannot_lose_it(env):
    env.text("hi")
    user = env.state.db.user_by_number(OWNER)
    class NoBackground:  # the app stops before background work runs
        def add_task(self, *args):
            pass

    asyncio.run(handle_message(env.state, NoBackground(), {
        "from": user["number"], "id": "wamid.crash", "type": "text", "text": {"body": "https://zoom.us/j/81234567890"},
    }))
    assert env.meeting()["state"] == "create_bot"
    env.run_due()  # the retry loop after a restart
    assert env.meeting()["state"] == "in_call"
