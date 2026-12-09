"""Every 5 minutes: book a bot for each upcoming calendar meeting that fits its
owner's joining rule. MeetStream then moves or cancels the bot if the event changes."""

import asyncio
import hashlib
import logging
from datetime import timedelta

from app.db import DB, now, utc
from app.errors import PermanentError, TemporaryError
from app.links import PLATFORM_NAMES, platform_of
from app.meetstream import RETENTION_HOURS, MeetStream

log = logging.getLogger(__name__)
CANCEL = "cancel-bot:"  # processed_events key for a cancel that must be retried


def declined(raw: dict, email: str) -> bool:
    for person in raw.get("attendees") or []:  # Google
        if isinstance(person, dict) and (person.get("self") or str(person.get("email", "")).lower() == email):
            return person.get("responseStatus") == "declined"
    status = raw.get("responseStatus")  # Outlook
    return isinstance(status, dict) and status.get("response") == "declined"


def organised_by(raw: dict, email: str) -> bool | None:
    """Whether the account organises the event; None when the event does not say."""
    if raw.get("isOrganizer") is not None:  # Outlook
        return bool(raw["isOrganizer"])
    organizer = raw.get("organizer")
    if isinstance(organizer, dict):
        if organizer.get("self"):  # Google
            return True
        address = organizer.get("email") or (organizer.get("emailAddress") or {}).get("address")
        if address:
            return address.lower() == email
    return None


def wanted(event: dict, account: dict) -> str | None:
    """The meeting's platform if this event should get a bot, else None."""
    platform = platform_of(event.get("meeting_url") or "")
    if not event.get("id") or event.get("is_deleted") or platform not in ("zoom", "google_meet", "teams"):
        return None
    raw, email = event.get("raw") or {}, account["account_id"]
    if declined(raw, email):
        return None
    # "Only meetings I organise" skips events that do not say who organises them.
    if account["join_rule"] == "hosted" and organised_by(raw, email) is not True:
        return None
    return platform


def meeting_id_for(user_id: int, event: dict) -> str:
    """The same for every pass, so a retried booking reuses MeetStream's bot."""
    return hashlib.sha256(f"{user_id}|{event['id']}|{event.get('start_time')}".encode()).hexdigest()[:32]


async def _booked_for(meetstream: MeetStream, bot_ids: list, meeting_ids: set[str]) -> tuple[str, str] | None:
    """The bot carrying one of our meeting ids, with that id. None if no bot does; raises
    TemporaryError if a bot could not be checked, so the event is looked at again next pass."""
    unsure = None
    for bot_id in bot_ids:
        try:
            found = await meetstream.bot_meeting_id(str(bot_id))
        except TemporaryError as exc:
            unsure = exc
            continue
        except PermanentError as exc:
            log.warning("could not check a bot already on an event: %s", exc)
            continue
        if found in meeting_ids:
            return str(bot_id), found
    if unsure:
        raise unsure
    return None


async def schedule_pass(settings, db: DB, meetstream: MeetStream) -> int:
    """Book bots for the next 24 hours. Returns how many were booked."""
    for key in db.keys_starting(CANCEL):  # bots booked as their calendar was disconnected
        try:
            await meetstream.stop_calendar_bot(key.removeprefix(CANCEL))
            db.forget(key)
        except (TemporaryError, PermanentError) as exc:
            log.warning("cancel still pending for a disconnected calendar's bot: %s", exc)
    booked = 0
    for account in db.calendar_accounts():
        if account["join_rule"] == "off":
            continue
        try:
            events = await meetstream.upcoming_events(account["provider"], account["account_id"])
        except (TemporaryError, PermanentError) as exc:
            log.warning("could not list events for a %s calendar: %s", account["provider"], exc)
            continue
        for event in events:
            platform = wanted(event, account)
            if not platform:
                continue
            bot_ids = [b.get("id") for b in event.get("bots") or [] if isinstance(b, dict) and b.get("id")]
            start = event.get("start_time")
            skip_key = f"cal-skip:{event['id']}:{utc(start or '')}"
            legacy_skip_key = f"cal-skip:{event['id']}:{start}"
            if db.known_bots(bot_ids):
                if event.get("start_time"):
                    db.follow_moved_event(bot_ids, event["start_time"])
                continue
            if db.seen(skip_key) or (legacy_skip_key != skip_key and db.seen(legacy_skip_key)):
                continue
            meeting_id = meeting_id_for(account["user_id"], event)
            # Every id tried for this event, kept across moves: a lost reply's bot carries the id it was booked with.
            tried_prefix = f"cal-tried:{account['user_id']}:{event['id']}:"
            tried = {key.removeprefix(tried_prefix) for key in db.keys_starting(tried_prefix)}
            db.first_time(tried_prefix + meeting_id)
            raw = event.get("raw") or {}
            title = str(raw.get("summary") or raw.get("subject") or PLATFORM_NAMES[platform])[:100]
            config = {
                "bot_name": settings.bot_name,
                "video_required": False,
                "deduplication_key": f"cal-{meeting_id}",
                "custom_attributes": {"meeting_id": meeting_id, "user_id": str(account["user_id"])},
                "recording_config": {"retention": {"type": "timed", "hours": RETENTION_HOURS}},
                "automatic_leave": {"everyone_left_timeout": 60},
            }
            if settings.bot_message:
                config["bot_message"] = settings.bot_message
            try:
                bot_id = await meetstream.schedule_event(event["id"], config)
            except TemporaryError as exc:
                log.warning("booking deferred to the next pass: %s", exc)
                continue
            except PermanentError as exc:
                log.warning("could not book a bot for an event: %s", exc)
                db.first_time(skip_key)
                continue
            if bot_id is None and tried:
                # Our earlier booking may have gone through with its reply lost: adopt the bot
                # that carries one of our meeting ids, which only our bookings could have set.
                try:
                    found = await _booked_for(meetstream, bot_ids, tried | {meeting_id})
                except TemporaryError as exc:
                    log.warning("booking check deferred to the next pass: %s", exc)
                    continue
                if found:
                    bot_id, meeting_id = found
            if bot_id is None:
                # Already booked, by another user of this MeetStream account; that user's
                # notes (and team sharing) cover it.
                db.first_time(skip_key)
                continue
            if db.calendar_owner(account["provider"], account["account_id"]) != account["user_id"]:
                # The user disconnected this calendar while we were booking: take the bot back.
                key = CANCEL + bot_id
                db.first_time(key)
                try:
                    await meetstream.stop_calendar_bot(bot_id)
                except (TemporaryError, PermanentError) as exc:
                    log.warning("could not cancel a bot booked during a disconnect; will retry: %s", exc)
                else:
                    db.forget(key)
                break
            db.add_calendar_meeting(
                meeting_id, account["user_id"], event["meeting_url"], platform, bot_id, title, event["id"],
                event.get("start_time") or "",
            )
            booked += 1
    db.drop_stale_scheduled(now() - timedelta(days=1))
    return booked


async def run_loop(settings, db: DB, meetstream: MeetStream) -> None:
    while True:
        try:
            await schedule_pass(settings, db, meetstream)
        except Exception:  # keep the loop alive
            log.exception("scheduler pass failed")
        await asyncio.sleep(settings.scheduler_every_seconds)
