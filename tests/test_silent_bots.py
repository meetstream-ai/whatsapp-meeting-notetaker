"""Bots that end without MeetStream sending the final event."""

from datetime import timedelta

import httpx

from app.db import iso, now
from conftest import MS

ZOOM = "https://zoom.us/j/81234567890"


def quiet_for(env, minutes: int) -> None:
    env.state.db._run("UPDATE meetings SET created_at = ?", (iso(now() - timedelta(minutes=minutes)),))


def status(env, value: str):
    return env.mock.get(f"{MS}/bots/bot1/status").mock(return_value=httpx.Response(200, json={"status": value}))


def test_not_admitted_without_an_event_is_reported(env):
    env.text(ZOOM)
    quiet_for(env, 20)
    status(env, "NotAllowed")
    env.run_due()
    assert env.meeting()["state"] == "failed"
    assert "nobody admitted the bot" in env.sent()[-1]["text"]["body"]


def test_bot_still_in_the_meeting_is_left_alone(env):
    env.text(ZOOM)
    quiet_for(env, 20)
    check = status(env, "InMeeting")
    env.run_due()
    env.run_due()  # a second pass soon after does not ask again
    assert env.meeting()["state"] == "in_call"
    assert check.call_count == 1


def test_recent_bots_are_not_checked(env):
    env.text(ZOOM)
    check = status(env, "NotAllowed")
    env.run_due()
    assert check.call_count == 0 and env.meeting()["state"] == "in_call"


def test_bot_stopped_before_joining_is_closed_quietly(env):
    env.text(ZOOM)
    sent = len(env.sent())
    quiet_for(env, 20)
    status(env, "Stopped")
    env.run_due()
    assert env.meeting()["state"] == "in_call"  # a bot that recorded passes through Stopped too
    env.state.notetaker._checked.clear()
    env.run_due()
    assert env.meeting()["state"] == "cancelled"
    assert len(env.sent()) == sent  # no second message: the user already got "Stopped"


def test_failed_status_without_an_event_is_reported(env):
    env.text(ZOOM)
    quiet_for(env, 20)
    status(env, "FAILED")
    env.run_due()
    assert env.meeting()["state"] == "failed"
    assert "could not join" in env.sent()[-1]["text"]["body"]
