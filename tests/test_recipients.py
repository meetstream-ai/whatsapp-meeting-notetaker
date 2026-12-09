import json

import httpx

from conftest import MS, OWNER

TEAMMATE, OUTSIDER, ABSENT = "447700900001", "447700900002", "447700900003"


def setup_team(env):
    db = env.state.db
    team = db.add_team("Sales", "INVITE01")
    owner = db.user_by_number(OWNER)
    db.set_user(owner["id"], team_id=team, share_rule="me_and_teammates")
    db.add_calendar_account(owner["id"], "google", "owner@acme.com")
    for number, email, in_team in (
        (TEAMMATE, "mate@acme.com", True),
        (OUTSIDER, "guest@other.com", False),  # attended, but not in the team
        (ABSENT, "absent@acme.com", True),  # in the team, but not in the meeting
    ):
        user = db.confirm_number(number)
        db.set_user(user["id"], team_id=team if in_team else None)
        db.add_calendar_account(user["id"], "google", email)
    env.mock.get(f"{MS}/bots/bot1/get_participants").mock(
        return_value=httpx.Response(
            200,
            json=[
                {"fullName": "Owner", "calendar_email": "owner@acme.com"},
                {"fullName": "Mate", "calendar_email": "Mate@acme.com"},
                {"fullName": "Guest", "calendar_email": "guest@other.com"},
                {"fullName": "Walk-in", "calendar_email": None},
            ],
        )
    )


def recipients(env) -> set[str]:
    return {m["to"] for m in env.sent() if m["type"] == "template" or "Meeting notes" in m.get("text", {}).get("body", "")}


def test_only_me_by_default(env):
    setup_team(env)
    env.state.db.set_user(env.state.db.user_by_number(OWNER)["id"], share_rule="only_me")
    env.text("https://meet.google.com/abc-defg-hij")
    env.event("transcription.processed", event_id="t1")
    assert recipients(env) == {OWNER}


def test_teammates_who_attended_get_the_notes(env):
    setup_team(env)
    env.text("https://meet.google.com/abc-defg-hij")
    env.event("transcription.processed", event_id="t1")
    assert recipients(env) == {OWNER, TEAMMATE}
    # The teammate has not messaged the notetaker, so gets the "notes ready" template.
    to_mate = [m for m in env.sent() if m["to"] == TEAMMATE]
    assert to_mate[0]["template"]["name"] == "notes_ready"


def test_teammate_tap_gets_notes(env):
    setup_team(env)
    env.text("https://meet.google.com/abc-defg-hij")
    env.event("transcription.processed", event_id="t1")
    env.tap(f"notes:{env.meeting()['id']}", sender=TEAMMATE)
    assert "Ship on Friday" in env.sent()[-1]["text"]["body"] and env.sent()[-1]["to"] == TEAMMATE


def test_missing_participant_list_still_reaches_owner(env):
    setup_team(env)
    env.mock.get(f"{MS}/bots/bot1/get_participants").mock(return_value=httpx.Response(404, json={"message": "none"}))
    env.text("https://meet.google.com/abc-defg-hij")
    env.event("transcription.processed", event_id="t1")
    assert recipients(env) == {OWNER}


def test_errors_go_to_the_owner_only(env):
    setup_team(env)
    env.text("https://meet.google.com/abc-defg-hij")
    env.event("audio.skipped", event_id="a1")
    assert {m["to"] for m in env.sent()} == {OWNER}


def test_users_own_ai_service_is_used(env):
    db = env.state.db
    owner = db.user_by_number(OWNER)
    db.set_user(owner["id"], ai_provider="anthropic", ai_model="claude-x", ai_key_enc=env.state.keybox.seal("user-key"))
    reply = {"content": [{"type": "text", "text": json.dumps({"summary": "Own key", "key_decisions": [],
                                                                 "discussion_points": [], "action_items": []})}]}
    anthropic = env.mock.post("https://api.anthropic.com/v1/messages").mock(return_value=httpx.Response(200, json=reply))
    env.text("https://meet.google.com/abc-defg-hij")
    env.event("transcription.processed", event_id="t1")
    assert anthropic.calls.last.request.headers["x-api-key"] == "user-key"
    assert env.ai.call_count == 0
    assert "Own key" in env.sent()[-1]["text"]["body"]


def test_no_ai_service_is_reported(env, settings):
    settings.ai_api_key = type(settings.ai_api_key)("")
    env.text("https://meet.google.com/abc-defg-hij")
    env.event("transcription.processed", event_id="t1")
    assert "no AI service is set up" in env.sent()[-1]["text"]["body"]


def test_grok_uses_xai(env):
    db = env.state.db
    owner = db.user_by_number(OWNER)
    db.set_user(owner["id"], ai_provider="grok", ai_model="grok-x", ai_key_enc=env.state.keybox.seal("xai-key"))
    reply = {"choices": [{"message": {"content": json.dumps({"summary": "From Grok", "key_decisions": [],
                                                                  "discussion_points": [], "action_items": []})}}]}
    grok = env.mock.post("https://api.x.ai/v1/chat/completions").mock(return_value=httpx.Response(200, json=reply))
    env.text("https://meet.google.com/abc-defg-hij")
    env.event("transcription.processed", event_id="t1")
    assert grok.calls.last.request.headers["Authorization"] == "Bearer xai-key"
    assert "From Grok" in env.sent()[-1]["text"]["body"]
