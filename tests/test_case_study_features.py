"""Features adopted from other notetakers (see docs/case_study.md)."""

import json
import re
from datetime import timedelta

import httpx

from app.db import iso, now
from app.notes import format_notes, parse_notes
from conftest import MS, OWNER
from test_scheduler import event, run, setup
from test_web import csrf_of, sign_in

MEET = "https://meet.google.com/abc-defg-hij"


# --- recording notice ----------------------------------------------------------

def test_bot_announces_itself_in_chat(env):
    env.text(MEET)
    body = json.loads(env.create_bot.calls.last.request.content)
    assert "recording this meeting" in body["bot_message"]


def test_whatsapp_call_links_get_no_bot(env):
    env.text("https://call.whatsapp.com/voice/AbC123")
    assert env.create_bot.call_count == 0


def test_calendar_bots_announce_too(env):
    _, schedule = setup(env, [event("e1")])
    run(env)
    assert "recording this meeting" in json.loads(schedule.calls.last.request.content)["bot_config"]["bot_message"]


# --- "stop" --------------------------------------------------------------------

def test_stop_removes_bot_from_live_meeting(env):
    env.text(MEET)
    remove = env.mock.get(f"{MS}/bots/bot1/remove_bot").mock(return_value=httpx.Response(202, json={}))
    env.text("stop")
    assert remove.call_count == 1
    reply = env.sent()[-1]["text"]["body"]
    assert "Stopped" in reply and "notes of what was recorded will follow" in reply
    # Notes still come after the bot leaves.
    env.event("transcription.processed", event_id="t1")
    assert env.meeting()["state"] == "done"


def test_stop_recovers_a_bot_whose_create_reply_was_lost(env):
    env.create_bot.mock(side_effect=httpx.ReadTimeout("lost reply"))
    env.text(MEET)
    meeting = env.meeting()
    listing = env.mock.get(f"{MS}/bots", params={"custom_attr[meeting_id]": meeting["id"]}).mock(
        return_value=httpx.Response(200, json={"bots": []})
    )
    remove = env.mock.get(f"{MS}/bots/bot1/remove_bot").mock(return_value=httpx.Response(202, json={}))
    env.text("stop")
    assert "checking if a bot was created" in env.sent()[-1]["text"]["body"]
    env.run_due()
    assert env.meeting()["state"] == "stop_creating" and not remove.called
    listing.mock(return_value=httpx.Response(200, json={"bots": [{"BotID": "bot1"}]}))
    env.mock.get(f"{MS}/bots/bot1/status").mock(return_value=httpx.Response(200, json={
        "status": "InMeeting", "custom_attributes": {"meeting_id": meeting["id"], "user_id": str(meeting["user_id"])},
    }))
    env.state.db._run("UPDATE meetings SET next_attempt_at = ?", (iso(now() - timedelta(seconds=1)),))
    env.run_due()
    assert env.create_bot.call_count == 1 and remove.call_count == 1
    assert env.meeting()["bot_id"] == "bot1"
    env.event("transcription.processed", event_id="recovered")
    assert env.meeting()["state"] == "done"


def test_stop_saved_until_meetstream_answers(env):
    env.text(MEET)
    remove = env.mock.get(f"{MS}/bots/bot1/remove_bot").mock(return_value=httpx.Response(503, json={}))
    env.text("stop")
    assert "keeps trying" in env.sent()[-1]["text"]["body"]
    assert env.state.db.keys_starting("stop-bot:") == ["stop-bot:remove:bot1"]
    remove.mock(return_value=httpx.Response(202, json={}))
    env.run_due()
    assert remove.call_count == 2 and env.state.db.keys_starting("stop-bot:") == []


def test_stop_saved_before_a_crash_is_finished(env):
    env.text(MEET)
    env.state.db.first_time("stop-bot:remove:bot1")  # saved, then the app stopped before calling MeetStream
    remove = env.mock.get(f"{MS}/bots/bot1/remove_bot").mock(return_value=httpx.Response(202, json={}))
    env.run_due()
    assert remove.call_count == 1 and env.state.db.keys_starting("stop-bot:") == []


def test_refused_stop_is_not_retried(env):
    env.text(MEET)
    remove = env.mock.get(f"{MS}/bots/bot1/remove_bot").mock(return_value=httpx.Response(400, json={}))
    env.text("stop")
    assert "could not be stopped" in env.sent()[-1]["text"]["body"]
    env.run_due()
    assert remove.call_count == 1 and env.state.db.keys_starting("stop-bot:") == []


def test_stop_with_nothing_running(env):
    env.text("STOP")
    assert "not in any of your meetings" in env.sent()[-1]["text"]["body"]


def test_stop_cancels_calendar_bot_about_to_join(env):
    soon = {**event("e1"), "start_time": iso(now() + timedelta(minutes=5))}
    setup(env, [soon])
    run(env)
    cancel = env.mock.delete(f"{MS}/calendar/scheduled_bots/cal-bot-1").mock(return_value=httpx.Response(200, json={}))
    env.text("stop")
    assert cancel.call_count == 1
    assert env.meeting()["state"] == "skipped"
    assert "cancelled before it started" in env.sent()[-1]["text"]["body"]


def test_saved_calendar_stop_removes_a_bot_that_has_since_joined(env):
    setup(env, [{**event("e1"), "start_time": iso(now() + timedelta(minutes=5))}])
    run(env)
    db = env.state.db
    db.first_time("stop-bot:cancel:cal-bot-1")
    env.mock.delete(f"{MS}/calendar/scheduled_bots/cal-bot-1").mock(return_value=httpx.Response(404))
    env.mock.get(f"{MS}/bots/cal-bot-1/status").mock(return_value=httpx.Response(200, json={"status": "InMeeting"}))
    remove = env.mock.get(f"{MS}/bots/cal-bot-1/remove_bot").mock(return_value=httpx.Response(400))
    env.run_due()
    assert db.seen("stop-bot:cancel:cal-bot-1")
    remove.mock(return_value=httpx.Response(202, json={}))
    env.run_due()
    assert remove.call_count == 2 and not db.seen("stop-bot:cancel:cal-bot-1")
    assert env.meeting()["state"] == "scheduled"  # the recording can still produce notes


def test_stop_only_touches_own_meetings(env):
    other = env.state.db.confirm_number("447700900001")
    env.text(MEET)
    env.state.db._run("UPDATE meetings SET user_id = ?", (other["id"],))
    remove = env.mock.get(url__regex=rf"{MS}/bots/.+/remove_bot").mock(return_value=httpx.Response(200, json={}))
    env.text("stop")
    assert remove.call_count == 0


# --- skipping an upcoming meeting ----------------------------------------------

def _signed_in(env):
    env.text("login")
    sign_in(env, re.search(r"https://testserver(/login/\S+)", env.sent()[-1]["text"]["body"]).group(1))


def test_skip_upcoming_meeting_and_not_rebooked(env):
    e = event("e1")
    e["start_time"] = e["start_time"].replace("+00:00", "Z")
    _, schedule = setup(env, [e])
    run(env)
    _signed_in(env)
    page = env.client.get("/settings").text
    assert "Planning e1" in page and "Skip" in page
    cancel = env.mock.delete(f"{MS}/calendar/scheduled_bots/cal-bot-1").mock(return_value=httpx.Response(200, json={}))
    response = env.client.post("/meetings/skip", data={"csrf": csrf_of(page), "meeting_id": env.meeting()["id"]})
    assert "will skip" in response.text
    assert cancel.call_count == 1 and env.meeting()["state"] == "skipped"
    run(env)  # MeetStream now shows no bot on the event; the scheduler must not book it again
    assert schedule.call_count == 1
    assert "Planning e1" not in env.client.get("/settings").text


def test_cannot_skip_someone_elses_meeting(env):
    setup(env, [event("e1")])
    run(env)
    other = env.state.db.confirm_number("447700900001")
    env.state.db._run("UPDATE meetings SET user_id = ?", (other["id"],))
    _signed_in(env)
    page = env.client.get("/settings").text
    cancel = env.mock.delete(url__regex=rf"{MS}/calendar/scheduled_bots/.+").mock(return_value=httpx.Response(200, json={}))
    env.client.post("/meetings/skip", data={"csrf": csrf_of(page), "meeting_id": env.meeting()["id"]})
    assert cancel.call_count == 0


# --- richer notes --------------------------------------------------------------

def test_action_items_keep_owner_and_due_date():
    reply = json.dumps({
        "summary": "S", "key_decisions": [], "discussion_points": [],
        "action_items": [{"task": "Send the deck", "owner": "Asha", "due": "Friday"},
                         {"task": "Book a room", "owner": "", "due": ""}, "Plain string task"],
    })
    notes = parse_notes(reply)
    text = "\n".join(format_notes(notes, "T", "W"))
    assert "• Send the deck (Asha, due Friday)" in text
    assert "• Book a room\n" in text and "• Plain string task" in text


def test_attendees_listed_in_header(env):
    env.transcript.mock(return_value=httpx.Response(200, json=[
        {"speaker": "Asha", "transcript": "Let's ship."},
        {"speaker": "Ravi", "transcript": "Agreed."},
        {"speaker": "Asha", "transcript": "Friday then."},
        {"speaker": "Unknown", "transcript": "Mm."},
    ]))
    env.text(MEET)
    env.event("transcription.processed", event_id="t1")
    assert "Attendees: Asha, Ravi\n" in env.sent()[-1]["text"]["body"]


def test_prompt_asks_for_meetings_language(env):
    env.text(MEET)
    env.event("transcription.processed", event_id="t1")
    system = json.loads(env.ai.calls.last.request.content)["messages"][0]["content"]
    assert "language most of the meeting was spoken in" in system
    assert OWNER  # notes went to the owner


def test_stop_that_crashes_still_replies(env, monkeypatch):
    async def broken(user):
        raise RuntimeError("bug")

    monkeypatch.setattr(env.state.notetaker, "stop", broken)
    env.text("stop")
    assert "could not be stopped" in env.sent()[-1]["text"]["body"]
