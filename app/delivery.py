"""Sends one delivery: a meeting's notes, or an error message, to one recipient."""

import asyncio
import logging
from collections import defaultdict
from datetime import timedelta
from zoneinfo import ZoneInfo

from app.db import DB, iso, now, parse
from app.errors import PermanentError, TemporaryError
from app.links import PLATFORM_NAMES
from app.notes import format_notes, split_messages
from app.retry import next_attempt
from app.whatsapp import WhatsApp, WindowClosed, in_window

log = logging.getLogger(__name__)
TO_OWNER = "group failed"  # a notes delivery's reason once the group send gave up: send to the owner
TO_GROUP = "group"  # a notes delivery's reason while its parts go to the owner's group
RESENDS = 2  # times notes are sent again after WhatsApp reports a part was not delivered


def title_and_time(meeting: dict, timezone: str) -> tuple[str, str]:
    title = meeting.get("title") or PLATFORM_NAMES.get(meeting["platform"], "Meeting")
    when = parse(meeting.get("start_time") or meeting["created_at"]).astimezone(ZoneInfo(timezone))
    return title, f"{when:%d %b %Y, %H:%M} ({timezone})"


class Deliverer:
    def __init__(self, settings, db: DB, whatsapp: WhatsApp):
        self._s, self._db, self._wa = settings, db, whatsapp
        self._locks: defaultdict[int, asyncio.Lock] = defaultdict(asyncio.Lock)

    async def advance(self, delivery_id: int) -> None:
        async with self._locks[delivery_id]:
            for _ in range(2):  # a second pass only after the window turned out to be closed
                d = self._db.delivery(delivery_id)
                if not d or d["state"] != "pending":
                    return
                if d["resend_pending"]:
                    self._db.set_delivery(
                        delivery_id, resend_pending=0, resends=d["resends"] + 1,
                        send_generation=d["send_generation"] + 1, attempts=0, first_failure_at=None,
                    )
                    d = self._db.delivery(delivery_id)
                try:
                    if d["kind"] == "notes":
                        await self._send_notes(d)
                    else:
                        await self._send_error(d)
                    return
                except WindowClosed:
                    self._db.touch_inbound(d["user_id"], None)
                except TemporaryError as exc:
                    self._retry_or_fail(d, str(exc))
                    return
                except PermanentError as exc:
                    log.warning("delivery %s failed: %s", delivery_id, exc)
                    self._db.set_delivery(delivery_id, state="failed", last_error=str(exc), next_attempt_at=None)
                    return
                except Exception as exc:  # a bug must not stall this delivery or the retry pass
                    log.exception("delivery %s: unexpected error", delivery_id)
                    self._retry_or_fail(d, f"unexpected error ({type(exc).__name__})")
                    return

    def _retry_or_fail(self, d: dict, error: str) -> None:
        first = parse(d["first_failure_at"]) or now()
        at = next_attempt(first, d["attempts"] + 1)
        if at is None:
            # WhatsApp itself kept failing, so the user cannot be told (an accepted risk).
            log.warning("delivery %s gave up after 24 hours: %s", d["id"], error)
            self._db.set_delivery(d["id"], state="failed", last_error=error, next_attempt_at=None)
            return
        self._db.set_delivery(
            d["id"], attempts=d["attempts"] + 1, first_failure_at=iso(first), next_attempt_at=iso(at), last_error=error
        )

    async def _send_notes(self, d: dict) -> None:
        meeting = self._db.meeting(d["meeting_id"])
        user = self._db.user(d["user_id"])
        notes = self._db.notes(d["meeting_id"])
        if notes is None:
            self._db.set_delivery(d["id"], state="expired", next_attempt_at=None)
            return
        title, when = title_and_time(meeting, self._s.timezone)
        messages = split_messages(format_notes(notes, title, when), self._s.whatsapp_message_limit)
        notice = ""
        # Parts already sent went to one place; a retry keeps to it, or starts again at part 1 elsewhere.
        # Only the owner's own meetings go to their group: a teammate's shared notes come to them alone.
        group = user["share_rule"] == "my_group" and user["wa_group_id"] and d["user_id"] == meeting["user_id"]
        if group and (d["reason"] == TO_GROUP or (d["reason"] is None and d["parts_sent"] == 0)):
            if d["reason"] != TO_GROUP:
                self._db.set_delivery(d["id"], reason=TO_GROUP)
            try:
                await self._send_parts(d, messages, lambda text: self._wa.send_group_text(user["wa_group_id"], text))
                return
            except (PermanentError, WindowClosed) as exc:  # e.g. not an Official Business Account
                log.warning("delivery %s: the group could not be sent the notes, sending to the owner: %s", d["id"], exc)
                self._db.set_delivery(d["id"], reason=TO_OWNER, parts_sent=0, send_generation=d["send_generation"] + 1)
                d = self._db.delivery(d["id"])
                notice = "Your notes could not be posted in your WhatsApp group, so they come here instead."
        elif d["reason"] == TO_GROUP:  # the group was deleted or no longer chosen part-way through
            self._db.set_delivery(d["id"], reason=TO_OWNER, parts_sent=0, send_generation=d["send_generation"] + 1)
            d = self._db.delivery(d["id"])
            notice = "Your notes could not be posted in your WhatsApp group, so they come here instead."
        if not in_window(user):
            wamid = await self._wa.send_template(
                user["number"], self._s.notes_ready_template, [title, when], button_payload=f"notes:{meeting['id']}"
            )
            self._db.record_sent(wamid, d["id"])
            self._db.set_delivery(d["id"], state="waiting_for_tap", next_attempt_at=None)
            return
        if notice:
            await self._wa.send_text(user["number"], notice)
        await self._send_parts(d, messages, lambda text: self._wa.send_text(user["number"], text))

    async def _send_parts(self, d: dict, messages: list[str], send) -> None:
        # Continue after the parts already sent, so a retry does not repeat them.
        for index in range(d["parts_sent"], len(messages)):
            wamid = await send(messages[index])
            self._db.record_sent(wamid, d["id"])
            self._db.set_delivery(d["id"], parts_sent=index + 1)
        self._db.set_delivery(d["id"], state="sent", next_attempt_at=None)
        # Kept a little longer, so a part WhatsApp later reports undelivered can be sent again.
        self._db.delete_delivered_notes(d["meeting_id"], after=timedelta(hours=1))

    async def on_failed(self, wamid: str, error: str) -> None:
        """WhatsApp reported after the fact that a message could not be delivered. Waits for
        any send of the same delivery to finish, so the two never write over each other."""
        delivery = self._db.delivery_for_message(wamid)
        if not delivery:
            return
        async with self._locks[delivery["id"]]:
            if not self._db.delivery_for_message(wamid):  # another attempt superseded the message while we waited
                return
            d = self._db.delivery(delivery["id"])
            log.warning("WhatsApp could not deliver message for delivery %s: %s", d["id"], error)
            if d["state"] in ("failed", "expired") or d["resend_pending"]:
                return
            if d["kind"] == "notes" and d["resends"] < RESENDS and self._db.keep_notes(d["meeting_id"]):
                self._db.set_delivery(  # send all the notes again: one part is missing
                    d["id"], state="pending", parts_sent=0, resend_pending=1,
                    next_attempt_at=iso(now() + timedelta(minutes=5)), last_error=f"not delivered: {error}",
                )
                return
            self._db.set_delivery(d["id"], state="failed", last_error=error, next_attempt_at=None)

    async def _send_error(self, d: dict) -> None:
        meeting = self._db.meeting(d["meeting_id"])
        user = self._db.user(d["user_id"])
        title, when = title_and_time(meeting, self._s.timezone)
        reason = d["reason"] or "an unknown error"
        if in_window(user):
            wamid = await self._wa.send_text(
                user["number"], f"Notes for your {title} ({when}) could not be produced: {reason}"
            )
        else:
            wamid = await self._wa.send_template(user["number"], self._s.notes_error_template, [f"{title}, {when}", reason])
        self._db.record_sent(wamid, d["id"])
        self._db.set_delivery(d["id"], state="sent", next_attempt_at=None)
