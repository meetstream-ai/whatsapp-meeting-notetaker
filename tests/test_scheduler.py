import json
from datetime import timedelta

import httpx

from app.db import iso, now
from app.scheduler import meeting_id_for, schedule_pass
from conftest import MS, OWNER

ACCOUNT = "owner@acme.com"


def event(event_id: str, raw: dict | None = None, url: str = "https://meet.google.com/abc-defg-hij", bots=()):
    return {
        "id": event_id,
        "start_time": iso(now() + timedelta(hours=2)),
        "meeting_url": url,
        "is_deleted": False,
        "account_id": ACCOUNT,
        "raw": raw or {"summary": f"Planning {event_id}"},
        "bots": list(bots),
    }


def setup(env, events: list[dict], rule: str = "all"):
    db = env.state.db
    owner = db.user_by_number(OWNER)
    db.add_calendar_account(owner["id"], "google", ACCOUNT)
    db.set_user(owner["id"], join_rule=rule)
    listing = env.mock.get(f"{MS}/calendar/events").mock(
        return_value=httpx.Response(200, json={"results": events, "next": None})
    )
    booked = iter(range(1, 100))
    schedule = env.mock.post(url__regex=rf"{MS}/calendar/schedule/.+").mock(
        side_effect=lambda req: httpx.Response(200, json={"scheduled": True, "bot_id": f"cal-bot-{next(booked)}"})
    )
    return listing, schedule


def run(env) -> int:
    return env.client.portal.call(schedule_pass, env.state.settings, env.state.db, env.state.meetstream)


def booked_events(schedule) -> list[str]:
    return [call.request.url.path.rsplit("/", 1)[1] for call in schedule.calls]


def test_books_meetings_with_links(env):
    listing, schedule = setup(env, [event("e1"), event("e2", url=""), event("e3", url="https://example.com/x")])
    assert run(env) == 1
    assert booked_events(schedule) == ["e1"]
    params = listing.calls.last.request.url.params
    assert params["provider"] == "google" and params["account_id"] == ACCOUNT
    config = json.loads(schedule.calls.last.request.content)["bot_config"]
    meeting = env.meeting()
    assert config["custom_attributes"] == {"meeting_id": meeting["id"], "user_id": str(meeting["user_id"])}
    assert config["recording_config"]["retention"]["hours"] == 48
    assert meeting["state"] == "scheduled" and meeting["title"] == "Planning e1" and meeting["bot_id"] == "cal-bot-1"


def test_second_pass_books_nothing_new(env):
    _, schedule = setup(env, [event("e1")])
    run(env)
    env.mock.get(f"{MS}/calendar/events").mock(
        return_value=httpx.Response(200, json={"results": [event("e1", bots=[{"id": "cal-bot-1"}])]})
    )
    run(env)
    assert schedule.call_count == 1


def test_declined_meetings_skipped(env):
    raw = {"attendees": [{"email": ACCOUNT, "self": True, "responseStatus": "declined"}]}
    outlook_raw = {"responseStatus": {"response": "declined"}}
    _, schedule = setup(env, [event("e1", raw), event("e2", outlook_raw), event("e3")])
    run(env)
    assert booked_events(schedule) == ["e3"]


def test_only_meetings_i_organise(env):
    events = [
        event("mine-google", {"organizer": {"email": ACCOUNT, "self": True}}),
        event("mine-outlook", {"isOrganizer": True}),
        event("theirs", {"organizer": {"email": "boss@acme.com"}}),
        event("unknown", {"summary": "No organiser given"}),
    ]
    _, schedule = setup(env, events, rule="hosted")
    run(env)
    assert sorted(booked_events(schedule)) == ["mine-google", "mine-outlook"]


def test_rule_off_books_nothing(env):
    listing, schedule = setup(env, [event("e1")], rule="off")
    run(env)
    assert listing.call_count == 0 and schedule.call_count == 0


def test_already_booked_by_someone_else_is_skipped_once(env):
    _, schedule = setup(env, [event("e1", bots=[{"id": "other-bot"}])])
    schedule.mock(return_value=httpx.Response(409, json={"error": "A bot is already scheduled for this event"}))
    run(env)
    run(env)
    assert schedule.call_count == 1
    assert env.meeting() is None


def test_temporary_failure_retried_next_pass(env):
    _, schedule = setup(env, [event("e1")])
    ok = schedule.side_effect
    schedule.mock(return_value=httpx.Response(503))
    run(env)
    schedule.mock(side_effect=ok)
    run(env)
    assert env.meeting()["state"] == "scheduled"


# What MeetStream really sends for calendar-booked bots: its own attributes, not ours.
CAL = {"custom_attributes": {"source": "calendar_schedule_api", "event_id": "e1"}}


def test_calendar_meeting_transcribed_then_noted(env):
    setup(env, [event("e1")])
    run(env)
    transcribe = env.mock.post(f"{MS}/bots/cal-bot-1/transcribe").mock(return_value=httpx.Response(200, json={}))
    env.mock.get(f"{MS}/bots/cal-bot-1/get_transcript").mock(
        return_value=httpx.Response(200, json=[{"speaker": "Asha", "transcript": "Ship Friday."}])
    )
    # Booked without a transcript, MeetStream reports it skipped: not an error for calendar bots.
    env.event("transcription.skipped", event_id="s1", **CAL)
    assert env.meeting()["state"] == "scheduled"
    env.event("audio.processed", event_id="a1", **CAL)
    assert json.loads(transcribe.calls.last.request.content) == {"provider": {"meetstream": {}}}
    assert env.meeting()["state"] == "writing_notes"
    env.event("transcription.processed", event_id="t1", **CAL)
    assert env.meeting()["state"] == "done"
    notes = env.sent()[-1]
    body = notes["text"]["body"] if notes["type"] == "text" else notes["template"]["components"][0]["parameters"][0]["text"]
    assert "Planning e1" in body


def test_failed_transcript_after_request_reported(env):
    setup(env, [event("e1")])
    run(env)
    env.mock.post(f"{MS}/bots/cal-bot-1/transcribe").mock(return_value=httpx.Response(200, json={}))
    env.event("bot.done", event_id="d1")
    env.event("transcription.failed", event_id="f1", message="provider rejected")
    assert env.meeting()["state"] == "failed"


def test_stale_scheduled_meetings_dropped(env):
    setup(env, [event("e1")])
    run(env)
    env.state.db._run("UPDATE meetings SET start_time = ?", (iso(now() - timedelta(days=2)),))
    env.mock.get(f"{MS}/calendar/events").mock(return_value=httpx.Response(200, json={"results": []}))
    run(env)
    assert env.meeting()["state"] == "cancelled"


def bot_attributes(env, bot_id: str, meeting_id: str):
    env.mock.get(f"{MS}/bots/{bot_id}/status").mock(return_value=httpx.Response(
        200, json={"bot_id": bot_id, "status": "Scheduled", "custom_attributes": {"meeting_id": meeting_id}}))


def test_lost_booking_reply_is_recovered(env):
    e = event("e1")
    listing, schedule = setup(env, [e])
    schedule.mock(side_effect=httpx.ReadTimeout("lost"))  # MeetStream booked it, but the reply never came
    assert run(env) == 0
    bots = [{"id": "someone-elses"}, {"id": "cal-bot-9"}]  # e.g. another app on the same MeetStream key
    listing.mock(return_value=httpx.Response(200, json={"results": [{**e, "bots": bots}], "next": None}))
    schedule.mock(side_effect=None, return_value=httpx.Response(409, text="Bot already scheduled for this event"))
    ours = meeting_id_for(env.state.db.user_by_number(OWNER)["id"], e)
    bot_attributes(env, "someone-elses", "another-meeting")
    bot_attributes(env, "cal-bot-9", ours)
    assert run(env) == 1
    assert env.meeting()["bot_id"] == "cal-bot-9" and env.meeting()["state"] == "scheduled"


def test_someone_elses_booking_is_still_skipped(env):
    _, schedule = setup(env, [event("e1", bots=[{"id": "other-bot"}])])
    schedule.mock(side_effect=None, return_value=httpx.Response(409, text="Bot already scheduled for this event"))
    assert run(env) == 0
    assert env.state.db._one("SELECT 1 FROM meetings") is None


def test_moved_event_keeps_its_meeting(env):
    e = event("e1")
    listing, _ = setup(env, [e])
    run(env)
    later = iso(now() + timedelta(days=3))
    env.state.db._run("UPDATE meetings SET state = 'cancelled'")  # given up on as stale before the event came back
    listing.mock(return_value=httpx.Response(200, json={"results": [{**e, "start_time": later, "bots": [{"id": "cal-bot-1"}]}], "next": None}))
    run(env)
    meeting = env.meeting()
    assert meeting["start_time"] == later and meeting["state"] == "scheduled"


def test_late_report_from_stale_meeting_still_gives_notes(env):
    setup(env, [event("e1")])
    run(env)
    env.state.db._run("UPDATE meetings SET state = 'cancelled'")
    env.mock.post(f"{MS}/bots/cal-bot-1/transcribe").mock(return_value=httpx.Response(200, json={}))
    env.meetstream({"event": "bot.done", "bot_id": "cal-bot-1"})
    assert env.meeting()["state"] == "writing_notes"


def test_bot_booked_during_disconnect_is_cancelled(env):
    _, schedule = setup(env, [event("e1")])
    db = env.state.db
    owner = db.user_by_number(OWNER)

    def book_then_disconnect(req):
        db.remove_calendar_account(owner["id"], "google", ACCOUNT)
        return httpx.Response(200, json={"bot_id": "cal-bot-1"})

    schedule.mock(side_effect=book_then_disconnect)
    def cancel_booking(req):
        assert db.seen("cancel-bot:cal-bot-1")
        return httpx.Response(204)

    cancel = env.mock.delete(f"{MS}/calendar/scheduled_bots/cal-bot-1").mock(side_effect=cancel_booking)
    assert run(env) == 0
    assert cancel.call_count == 1 and db._one("SELECT 1 FROM meetings") is None


def test_lost_reply_not_recovered_from_another_booking(env):
    e = event("e1")
    listing, schedule = setup(env, [e])
    schedule.mock(side_effect=httpx.ReadTimeout("lost"))
    run(env)
    listing.mock(return_value=httpx.Response(200, json={"results": [{**e, "bots": [{"id": "cal-bot-9"}]}], "next": None}))
    schedule.mock(side_effect=None, return_value=httpx.Response(409, text="Bot already scheduled for this event"))
    bot_attributes(env, "cal-bot-9", "another-users-meeting")
    assert run(env) == 0


def test_failed_cancel_after_disconnect_is_retried(env):
    _, schedule = setup(env, [event("e1")])
    db = env.state.db
    owner = db.user_by_number(OWNER)

    def book_then_disconnect(req):
        db.remove_calendar_account(owner["id"], "google", ACCOUNT)
        return httpx.Response(200, json={"bot_id": "cal-bot-1"})

    schedule.mock(side_effect=book_then_disconnect)
    cancel = env.mock.delete(f"{MS}/calendar/scheduled_bots/cal-bot-1").mock(return_value=httpx.Response(503))
    env.mock.get(f"{MS}/bots/cal-bot-1/status").mock(return_value=httpx.Response(200, json={"status": "Scheduled"}))
    run(env)
    cancel.mock(return_value=httpx.Response(204))
    run(env)
    assert cancel.call_count == 2 and db.keys_starting("cancel-bot:") == []


def test_booking_reply_without_bot_id_is_retried(env):
    _, schedule = setup(env, [event("e1")])
    schedule.mock(side_effect=None, return_value=httpx.Response(200, json={}))
    assert run(env) == 0
    assert not env.state.db.keys_starting("cal-skip:")


def test_start_time_with_offset_is_stored_in_utc():
    from app.db import utc

    assert utc("2026-03-20T22:00:00+05:30") == "2026-03-20T16:30:00+00:00"
    assert utc("2026-03-20T16:30:00Z") == "2026-03-20T16:30:00+00:00"
    assert utc("not a time") == "not a time"


def test_lost_booking_recovered_after_the_event_moved(env):
    e = event("e1")
    listing, schedule = setup(env, [e])
    schedule.mock(side_effect=httpx.ReadTimeout("lost"))
    run(env)
    first_id = meeting_id_for(env.state.db.user_by_number(OWNER)["id"], e)
    moved = {**e, "start_time": iso(now() + timedelta(hours=3)), "bots": [{"id": "cal-bot-9"}]}
    listing.mock(return_value=httpx.Response(200, json={"results": [moved], "next": None}))
    schedule.mock(side_effect=None, return_value=httpx.Response(409, text="Bot already scheduled for this event"))
    bot_attributes(env, "cal-bot-9", first_id)  # the bot keeps the id it was booked with
    assert run(env) == 1
    assert (env.meeting()["id"], env.meeting()["bot_id"]) == (first_id, "cal-bot-9")


def test_failed_bot_check_is_retried_next_pass(env):
    e = event("e1")
    listing, schedule = setup(env, [e])
    schedule.mock(side_effect=httpx.ReadTimeout("lost"))
    run(env)
    listing.mock(return_value=httpx.Response(200, json={"results": [{**e, "bots": [{"id": "cal-bot-9"}]}], "next": None}))
    schedule.mock(side_effect=None, return_value=httpx.Response(409, text="Bot already scheduled for this event"))
    status = env.mock.get(f"{MS}/bots/cal-bot-9/status").mock(return_value=httpx.Response(503))
    assert run(env) == 0
    assert not env.state.db.keys_starting("cal-skip:")
    status.mock(return_value=httpx.Response(200, json={
        "status": "Scheduled", "custom_attributes": {"meeting_id": meeting_id_for(env.state.db.user_by_number(OWNER)["id"], e)}}))
    assert run(env) == 1
