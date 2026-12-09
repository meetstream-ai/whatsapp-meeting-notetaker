"""Moves a meeting from link to delivered notes:
create_bot -> in_call -> writing_notes -> done, or failed (with an error message)."""

import asyncio
import logging
import uuid
from collections import defaultdict
from datetime import timedelta

from app.crypto import KeyBox
from app.db import DB, iso, now, parse, utc
from app.delivery import Deliverer
from app.errors import PermanentError, TemporaryError
from app.links import PLATFORM_NAMES
from app.meetstream import MeetStream
from app.notes import NoteWriter
from app.retry import next_attempt
from app.whatsapp import WhatsApp

log = logging.getLogger(__name__)

# How the bot's ending is explained to the user, when it ends without a transcript.
ENDINGS = {
    "bot.denied": "the bot was denied entry to the meeting",
    "bot.notallowed": "nobody admitted the bot to the meeting",
    "bot.failed": "the bot could not join the meeting",
}

# MeetStream sometimes ends a bot without sending the final event; these statuses,
# read with a status check, stand in for it.
STATUS_EVENTS = {"NotAllowed": "bot.notallowed", "Denied": "bot.denied", "Done": "bot.done",
                 "Error": "bot.failed", "ERROR": "bot.failed", "Failed": "bot.failed", "FAILED": "bot.failed",
                 "Stopped": "status.stopped"}  # Stopped on two checks in a row: it left before joining
# A bot that recorded passes through Stopped on its way to MediaProcessing and Done.
STOP = "stop-bot:"  # processed_events key, saved before asking MeetStream, so a crash cannot lose a "stop"
SILENT_AFTER = timedelta(minutes=15)  # how long a bot may go quiet before we ask
CHECK_EVERY = timedelta(minutes=10)


def attendees(segments: list[dict]) -> list[str]:
    """Everyone who spoke, in order of first speaking."""
    names: list[str] = []
    for s in segments:
        name = (s.get("speaker") or "").strip()
        if name and name.lower() != "unknown" and name not in names:
            names.append(name)
    return names


class Notetaker:
    def __init__(self, settings, db: DB, meetstream: MeetStream, whatsapp: WhatsApp, keybox: KeyBox, http):
        self._s, self._db, self._ms, self._wa, self._keybox, self._http = settings, db, meetstream, whatsapp, keybox, http
        self.deliverer = Deliverer(settings, db, whatsapp)
        self._locks: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._checked: dict[str, object] = {}  # meeting id -> when its bot's status was last asked
        self._stopped_once: set[str] = set()  # meetings whose bot was Stopped at the last check

    async def writer_for(self, user: dict) -> NoteWriter:
        """The user's own AI service, else the default from the environment."""
        key = self._keybox.open(user["ai_key_enc"])
        if user["ai_provider"] and user["ai_key_enc"] and not key:
            # ENCRYPTION_KEY changed: do not send their meetings to the default service unasked.
            raise PermanentError('your saved AI key can no longer be read; send "login" and enter it again')
        if user["ai_provider"] and key:
            if user["ai_provider"] == "openai_compatible":
                from app.routes.web import checked_address  # here: web imports this module

                # Checked again on use: the name may now point elsewhere, or private addresses were turned off.
                problem, pin = await checked_address(user["ai_base_url"] or "", self._s.allow_private_ai_urls)
                if problem == "That address could not be found":  # may be a passing DNS fault: retry
                    raise TemporaryError("the AI service address could not be found")
                if problem:
                    raise PermanentError(f"your AI service address cannot be used: {problem}")
                return NoteWriter(user["ai_provider"], key, user["ai_model"], user["ai_base_url"] or "", self._http, pin)
            return NoteWriter(user["ai_provider"], key, user["ai_model"], user["ai_base_url"] or "", self._http)
        default = self._s.ai_api_key.get_secret_value()
        if default and self._s.ai_model:
            return NoteWriter(self._s.ai_provider, default, self._s.ai_model, self._s.ai_base_url, self._http)
        raise PermanentError('no AI service is set up; send "login" to open your settings and add one')

    async def recipients(self, m: dict, owner: dict) -> list[int]:
        """The meeting's owner, plus teammates who attended when the owner shares with them."""
        ids = [owner["id"]]
        if owner["share_rule"] != "me_and_teammates" or not owner["team_id"]:
            return ids
        try:
            emails = await self._ms.participant_emails(m["bot_id"])
        except PermanentError as exc:  # no participant list: the owner still gets the notes
            log.warning("no participants for meeting %s: %s", m["id"], exc)
            return ids
        ids += [t["id"] for t in self._db.teammates_with_emails(owner["team_id"], emails, owner["id"])]
        return ids

    # --- starting a meeting -------------------------------------------------

    def queue_link(self, user: dict, link: str, platform: str) -> str:
        """Save the meeting before WhatsApp is told the message arrived: the retry loop
        books its bot even if the app stops before start_link runs."""
        meeting_id = uuid.uuid4().hex
        self._db.add_meeting(meeting_id, user["id"], link, platform, key=uuid.uuid4().hex)
        return meeting_id

    async def handle_link(self, user: dict, link: str, platform: str) -> None:
        await self.start_link(user, self.queue_link(user, link, platform))

    async def start_link(self, user: dict, meeting_id: str) -> None:
        try:
            await self._wa.send_text(user["number"], "Joining now. I'll send the notes here when the meeting ends.")
        except Exception as exc:  # the reply is a courtesy; the bot still goes
            log.warning("could not send the joining reply: %s", exc)
        await self.advance(meeting_id)

    # --- the state machine --------------------------------------------------

    async def advance(self, meeting_id: str) -> None:
        async with self._locks[meeting_id]:
            meeting = self._db.meeting(meeting_id)
            if not meeting:
                return
            try:
                if meeting["state"] == "create_bot":
                    await self._create_bot(meeting)
                elif meeting["state"] == "stop_creating":
                    await self._recover_stopped_link(meeting)
                elif meeting["state"] == "transcribe":
                    await self._transcribe(meeting)
                elif meeting["state"] == "writing_notes":
                    await self._write_notes(meeting)
            except TemporaryError as exc:
                await self._retry_or_fail(meeting, str(exc))
            except PermanentError as exc:
                if meeting["state"] == "stop_creating":
                    await self._retry_or_fail(meeting, str(exc))
                else:
                    await self._fail(meeting, str(exc))
            except Exception as exc:  # a bug must not stall this meeting or the retry pass
                log.exception("meeting %s: unexpected error", meeting_id)
                await self._retry_or_fail(meeting, f"unexpected error ({type(exc).__name__})")

    async def _create_bot(self, m: dict) -> None:
        self._db.set_meeting(m["id"], create_started=1)
        bot_id = await self._ms.create_bot(
            m["link"], self._s.bot_name, m["id"], m["user_id"], m["idempotency_key"], bot_message=self._s.bot_message
        )
        self._db.set_meeting(
            m["id"], bot_id=bot_id, state="in_call", attempts=0, first_failure_at=None, next_attempt_at=None, last_error=None
        )

    async def _recover_stopped_link(self, m: dict, bot_id: str | None = None) -> None:
        if not bot_id:
            bot_id = await self._ms.find_link_bot(m["id"], m["user_id"])
        if not bot_id:
            first = parse(m["first_failure_at"]) or now()
            if next_attempt(first, m["attempts"] + 1) is None:
                self._db.set_meeting(m["id"], state="cancelled", next_attempt_at=None, last_error=None)
                return
            raise TemporaryError("waiting for MeetStream to confirm whether it created the bot")
        key = f"{STOP}recover:{bot_id}"
        self._db.first_time(key)
        self._db.set_meeting(m["id"], bot_id=bot_id, state="in_call", next_attempt_at=None, last_error=None)
        try:
            await self._finish_stop(key)
        except (TemporaryError, PermanentError) as exc:
            log.warning("recovered bot's stop is still pending: %s", exc)

    async def _transcribe(self, m: dict) -> None:
        await self._ms.transcribe(m["bot_id"])
        # Check back in a minute in case the transcript event is missed; the event
        # itself moves things on sooner. Until it is ready, fetching is a temporary failure.
        self._db.set_meeting(
            m["id"], state="writing_notes", attempts=0, first_failure_at=None, last_error=None,
            next_attempt_at=iso(now() + timedelta(minutes=1)),
        )

    async def _write_notes(self, m: dict) -> None:
        owner = self._db.user(m["user_id"])
        writer = await self.writer_for(owner)
        segments = await self._ms.transcript(m["bot_id"])
        if not segments:
            raise PermanentError("no speech was captured in the meeting")
        recipients = await self.recipients(m, owner)  # before the AI call, so a retry here costs nothing
        notes = await writer.write(segments)
        notes["attendees"] = attendees(segments)
        self._db.save_notes(m["id"], notes)
        # Deliveries before "done": if the process stops in between, the retry redoes the
        # meeting and the existing deliveries are kept (one per meeting, recipient and kind).
        new = [self._db.add_delivery(m["id"], user_id, "notes") for user_id in recipients]
        self._db.set_meeting(m["id"], state="done", next_attempt_at=None, last_error=None)
        for delivery_id in filter(None, new):
            await self.deliverer.advance(delivery_id)

    async def _retry_or_fail(self, m: dict, error: str) -> None:
        first = parse(m["first_failure_at"]) or now()
        at = next_attempt(first, m["attempts"] + 1)
        if at is None:
            await self._fail(m, f"it kept failing for 24 hours (last error: {error})")
            return
        self._db.set_meeting(
            m["id"], attempts=m["attempts"] + 1, first_failure_at=iso(first), next_attempt_at=iso(at), last_error=error
        )

    async def _fail(self, m: dict, reason: str) -> None:
        log.warning("meeting %s failed: %s", m["id"], reason)
        self._db.set_meeting(m["id"], state="failed", next_attempt_at=None, last_error=reason)
        delivery_id = self._db.add_delivery(m["id"], m["user_id"], "error", reason=reason)
        if delivery_id:
            await self.deliverer.advance(delivery_id)

    # --- MeetStream events --------------------------------------------------

    async def on_meetstream_event(self, payload: dict) -> None:
        name = payload.get("bot_event") or payload.get("event") or ""
        attributes = payload.get("custom_attributes") or {}
        meeting_id = attributes.get("meeting_id")
        if meeting_id:
            meeting = self._db.meeting(meeting_id)
        else:  # a calendar-booked bot: MeetStream replaces our custom_attributes
            meeting = self._db.meeting_by_bot(str(payload.get("bot_id") or ""))
        bot_id = payload.get("bot_id")
        if (meeting and meeting["state"] == "stop_creating" and isinstance(bot_id, str) and bot_id
                and str(attributes.get("user_id")) == str(meeting["user_id"])):
            async with self._locks[meeting["id"]]:
                meeting = self._db.meeting(meeting["id"])
                if meeting["state"] == "stop_creating":
                    await self._recover_stopped_link(meeting, bot_id)
                    meeting = self._db.meeting(meeting["id"])
        if not meeting or meeting["bot_id"] != bot_id:
            return  # not one of our bots
        meeting_id = meeting["id"]
        state, calendar = meeting["state"], meeting["source"] == "calendar"
        if calendar and state == "cancelled":  # given up on as stale, but its event had moved
            state = "scheduled"

        if state == "writing_notes":  # waiting for a transcript we asked for, or retrying
            if name == "transcription.processed":
                self._db.set_meeting(meeting_id, next_attempt_at=iso(now()))
                await self.advance(meeting_id)
            elif name in ("transcription.failed", "transcription.skipped"):
                async with self._locks[meeting_id]:  # advance() may be writing the notes right now
                    meeting = self._db.meeting(meeting_id)
                    if meeting["state"] == "writing_notes":
                        await self._fail(meeting, f"transcription failed ({payload.get('message') or 'no reason given'})")
            return
        if state not in ("in_call", "scheduled"):
            return  # done, failed or cancelled

        if calendar and name in ("audio.processed", "bot.done"):
            # Calendar-booked bots only record: ask MeetStream for the transcript now.
            self._db.set_meeting(meeting_id, state="transcribe", next_attempt_at=iso(now()))
            await self.advance(meeting_id)
        elif name == "transcription.processed" or (name == "bot.done" and not calendar):
            # bot.done is the last event for a bot: if the transcript event never
            # came, try anyway; MeetStream says if there is no transcript.
            self._db.set_meeting(meeting_id, state="writing_notes", next_attempt_at=iso(now()))
            await self.advance(meeting_id)
        elif name == "transcription.failed":
            await self._fail(meeting, f"transcription failed ({payload.get('message') or 'no reason given'})")
        elif name == "audio.skipped" or (name == "transcription.skipped" and not calendar):
            # A calendar bot reports transcription.skipped because it was booked without one.
            await self._fail(meeting, "no audio was captured in the meeting")
        elif name in ENDINGS:
            await self._fail(meeting, ENDINGS[name])
        elif name == "status.stopped":  # only from check_silent_bots: MeetStream's own bot.stopped comes after every call
            self._db.set_meeting(meeting_id, state="cancelled", next_attempt_at=None)

    # --- taking the bot out ----------------------------------------------------

    async def stop(self, user: dict) -> str:
        """The user's "stop": the bot leaves any meeting it is in now. A calendar
        bot that has not joined yet is cancelled. Returns the reply to send."""
        stopped = []
        for m in self._db.pending_bots(user["id"]):  # first, so a bot created meanwhile is removed below
            async with self._locks[m["id"]]:
                m = self._db.meeting(m["id"])
                if m["state"] != "create_bot":
                    continue
                title = PLATFORM_NAMES.get(m["platform"], "meeting")
                if m["create_started"]:
                    at = iso(now())
                    self._db.set_meeting(
                        m["id"], state="stop_creating", attempts=0, first_failure_at=at, next_attempt_at=at,
                    )
                    stopped.append(f"{title}: checking if a bot was created so it can be stopped")
                else:
                    self._db.set_meeting(m["id"], state="cancelled", next_attempt_at=None)
                    stopped.append(f"{title} (the bot had not joined yet)")
        for m in self._db.active_meetings(user["id"]):
            title = m["title"] or PLATFORM_NAMES.get(m["platform"], "meeting")
            kind = "cancel" if m["source"] == "calendar" else "remove"
            key = f"{STOP}{kind}:{m['bot_id']}"
            self._db.first_time(key)
            try:
                cancelled = await self._finish_stop(key)
                stopped.append(f"{title} (cancelled before it started)" if cancelled
                               else f"{title} (notes of what was recorded will follow)")
            except TemporaryError as exc:  # the key stays: the retry loop keeps trying
                log.warning("could not stop meeting %s yet: %s", m["id"], exc)
                stopped.append(f"{title}: MeetStream is not answering; the notetaker keeps trying to stop it")
            except PermanentError as exc:
                log.warning("could not stop meeting %s: %s", m["id"], exc)
                if kind == "cancel":
                    stopped.append(f"{title}: MeetStream refused the stop; the notetaker keeps trying")
                else:
                    stopped.append(f"{title}: could not be stopped, try again")
        if not stopped:
            return "The notetaker is not in any of your meetings right now."
        return "Stopped:\n" + "\n".join(f"• {s}" for s in stopped)

    async def skip(self, user: dict, meeting_id: str) -> bool:
        """Cancel an upcoming calendar meeting's bot; it is not booked again."""
        m = self._db.meeting(meeting_id)
        if not m or m["user_id"] != user["id"] or m["state"] != "scheduled":
            return False
        async with self._locks[f"stop:{m['bot_id']}"]:
            if not await self._ms.cancel_scheduled(m["bot_id"]):
                return False
            self._mark_calendar_stop(self._db.meeting(meeting_id), cancelled=True)
        return True

    async def _finish_stop(self, key: str) -> bool:
        """Carry out a saved stop. True means the calendar booking was cancelled."""
        kind, _, bot_id = key.removeprefix(STOP).partition(":")
        async with self._locks[f"stop:{bot_id}"]:
            if not self._db.seen(key):
                m = self._db.meeting_by_bot(bot_id)
                return bool(m and m["state"] == "skipped")
            cancelled = False
            try:
                # Old "remove" jobs can also belong to calendar meetings that had started.
                m = self._db.meeting_by_bot(bot_id)
                if kind == "cancel" or (m and m["source"] == "calendar"):
                    cancelled = await self._ms.stop_calendar_bot(bot_id)
                    m = self._db.meeting_by_bot(bot_id)
                    if m:
                        self._mark_calendar_stop(m, cancelled)
                elif kind == "recover":
                    await self._ms.stop_recovered_bot(bot_id)
                else:
                    await self._ms.remove_bot(bot_id)
            except PermanentError:
                if kind == "remove" and (not m or m["source"] != "calendar"):
                    self._db.forget(key)
                raise
            self._db.forget(key)
            return cancelled

    def _mark_calendar_stop(self, m: dict, cancelled: bool) -> None:
        if m["event_id"]:
            start = utc(m["start_time"] or "")
            self._db.first_time(f"cal-skip:{m['event_id']}:{start}")
        if cancelled and m["state"] == "scheduled":
            self._db.set_meeting(m["id"], state="skipped", next_attempt_at=None)

    async def retry_stops(self) -> None:
        for key in self._db.keys_starting(STOP):
            try:
                await self._finish_stop(key)
            except (TemporaryError, PermanentError) as exc:
                log.warning("saved stop %s: %s", key, exc)

    # --- WhatsApp button taps -----------------------------------------------

    async def on_button(self, user: dict, payload: str) -> None:
        if not payload.startswith("notes:"):
            return
        delivery = self._db.find_delivery(payload.removeprefix("notes:"), user["id"], "notes")
        if not delivery:
            return
        if delivery["state"] == "expired":
            await self._wa.send_text(user["number"], "Those notes were deleted after 7 days.")
        elif delivery["state"] == "waiting_for_tap":
            self._db.set_delivery(delivery["id"], state="pending", next_attempt_at=iso(now()))
            await self.deliverer.advance(delivery["id"])
        # Already sent or being sent: a second tap sends nothing.

    async def on_delivery_failed(self, wamid: str, error: str) -> None:
        """WhatsApp reported after the fact that a message could not be delivered."""
        await self.deliverer.on_failed(wamid, error)

    # --- the retry loop -----------------------------------------------------

    async def check_silent_bots(self) -> None:
        """Ask MeetStream about bots that have been quiet a while, and act on a final
        status as if its event had arrived."""
        for m in self._db.silent_bots(now() - SILENT_AFTER):
            last = self._checked.get(m["id"])
            if last and now() - last < CHECK_EVERY:
                continue
            self._checked[m["id"]] = now()
            try:
                status = await self._ms.bot_status(m["bot_id"])
            except (TemporaryError, PermanentError) as exc:
                log.warning("could not check the bot of meeting %s: %s", m["id"], exc)
                continue
            if status == "Stopped" and m["id"] not in self._stopped_once:
                self._stopped_once.add(m["id"])  # may be on its way to Done: look again next check
                continue
            self._stopped_once.discard(m["id"])
            if status in STATUS_EVENTS:
                log.info("bot of meeting %s ended (%s) without a final event", m["id"], status)
                await self.on_meetstream_event(
                    {"event": STATUS_EVENTS[status], "bot_id": m["bot_id"], "custom_attributes": {"meeting_id": m["id"]}}
                )

    async def run_due(self) -> None:
        await self.retry_stops()
        await self.check_silent_bots()
        for meeting_id in self._db.due_meetings():
            await self.advance(meeting_id)
        for delivery_id in self._db.due_deliveries():
            await self.deliverer.advance(delivery_id)
        self._db.delete_expired_notes()
