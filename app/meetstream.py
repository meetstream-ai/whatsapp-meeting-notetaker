"""The parts of the MeetStream API this app uses."""

from datetime import UTC, datetime, timedelta
from urllib.parse import quote

import httpx

from app.errors import PermanentError, TemporaryError

DEFAULT_TRANSCRIBER = {"meetstream": {}}
RETENTION_HOURS = 48  # covers the 24-hour retry period with a margin
LEFT_STATUSES = {"stopped", "kicked", "notallowed", "denied", "failed", "error",
                 "mediaprocessing", "done", "mediaexpired", "cancelled"}


def _raise_for(resp: httpx.Response, action: str, final: tuple[int, ...] = ()) -> None:
    code = resp.status_code
    if 200 <= code < 300 or code == 507:  # 507: a repeated create_bot, returning the original bot
        return
    if code not in final and (code in (408, 409, 425, 429) or code >= 500):
        raise TemporaryError(f"MeetStream {action}: HTTP {code}")
    # 4xx, and redirects, which this client does not follow
    try:
        body = resp.json()
    except ValueError:
        body = None
    body = body if isinstance(body, dict) else {}
    detail = body.get("message") or body.get("error") or body.get("detail") or ""
    raise PermanentError(f"MeetStream could not {action}: {detail or f'HTTP {resp.status_code}'}")


def _json(resp: httpx.Response, action: str, shape: type = dict):
    """The reply body, or TemporaryError when it is not JSON of the expected shape."""
    try:
        body = resp.json()
    except ValueError:
        body = None
    if not isinstance(body, shape):
        raise TemporaryError(f"MeetStream {action}: unreadable reply")
    return body


def _words(item: dict) -> list[dict]:
    words = item.get("words")
    return [w for w in words if isinstance(w, dict)] if isinstance(words, list) else []


def _speaker(item: dict) -> str:
    participant = item.get("participant") if isinstance(item.get("participant"), dict) else {}
    return str(item.get("speaker") or participant.get("name") or "Unknown")


def _start(word: dict) -> float | None:
    stamp = word.get("start_timestamp")
    value = stamp.get("absolute", stamp.get("relative")) if isinstance(stamp, dict) else word.get("start")
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _out_of_order(items: list[dict]) -> bool:
    """True for one item per speaker, every word timed, and items that overlap in time.
    Ordinary turn-by-turn items are kept as they are, even when people talk over each other."""
    if any(isinstance(i.get("transcript"), str) and i["transcript"].strip() for i in items):
        return False
    times = [[_start(w) for w in _words(i)] for i in items]
    if len(items) < 2 or len({_speaker(i) for i in items}) != len(items) or any(not t or None in t for t in times):
        return False
    return any(max(a) > min(b) for a, b in zip(times, times[1:]))


def _turns_by_time(items: list[dict]) -> list[dict]:
    """All words sorted by time, one item for each run of words by the same speaker."""
    timed = sorted(
        ((_start(w), n, k), _speaker(i), w) for n, i in enumerate(items) for k, w in enumerate(_words(i))
    )
    turns: list[dict] = []
    for _, speaker, word in timed:
        if not turns or turns[-1]["speaker"] != speaker:
            turns.append({"speaker": speaker, "words": []})
        turns[-1]["words"].append(word)
    return turns


class MeetStream:
    def __init__(self, api_key: str, base_url: str, http: httpx.AsyncClient):
        self._base = base_url.rstrip("/")
        self._headers = {"Authorization": f"Token {api_key}"}
        self._http = http

    async def _call(
        self, method: str, path: str, action: str, final: tuple[int, ...] = (), *, allow_missing: bool = False, **kwargs
    ) -> httpx.Response:
        kwargs.setdefault("headers", self._headers)
        try:
            resp = await self._http.request(method, f"{self._base}{path}", **kwargs)
        except httpx.HTTPError as exc:
            raise TemporaryError(f"MeetStream {action}: {type(exc).__name__}") from exc
        if resp.status_code != 404 or not allow_missing:
            _raise_for(resp, action, final)
        return resp

    async def create_bot(
        self, link: str, bot_name: str, meeting_id: str, user_id: int, idempotency_key: str, bot_message: str = "",
    ) -> str:
        """Send a bot into the meeting now. Returns its bot id. The idempotency key
        is kept by the caller, so a retry returns the same bot instead of a second one."""
        body = {
            "meeting_link": link,
            "bot_name": bot_name,
            "video_required": False,
            "deduplication_key": f"meeting-{meeting_id}",
            "custom_attributes": {"meeting_id": meeting_id, "user_id": str(user_id)},
            "recording_config": {
                "retention": {"type": "timed", "hours": RETENTION_HOURS},
                "transcript": {"provider": DEFAULT_TRANSCRIBER},
            },
            "automatic_leave": {"everyone_left_timeout": 60},
        }
        if bot_message:
            body["bot_message"] = bot_message
        resp = await self._call(
            "POST", "/bots/create_bot", "send a bot", json=body, headers={**self._headers, "Idempotency-Key": idempotency_key}
        )
        bot_id = _json(resp, "send a bot").get("bot_id")
        if not bot_id:  # the idempotency key makes the retry return this same bot
            raise TemporaryError("MeetStream send a bot: no bot id in the reply")
        return str(bot_id)

    async def bot_status(self, bot_id: str) -> str:
        """The bot's current status, such as Joining, InMeeting, Done or NotAllowed."""
        return str(_json(await self._call("GET", f"/bots/{bot_id}/status", "check the bot"), "check the bot").get("status") or "")

    async def find_link_bot(self, meeting_id: str, user_id: int) -> str | None:
        """Look for a bot whose create reply was lost, without sending a new bot."""
        params = {"custom_attr[meeting_id]": meeting_id}
        cursors = set()
        while True:
            page = _json(await self._call("GET", "/bots", "find the bot", params=params), "find the bot")
            bots = page.get("bots")
            if not isinstance(bots, list):
                raise TemporaryError("MeetStream find the bot: unreadable bot list")
            for bot in bots:
                if not isinstance(bot, dict):
                    continue
                bot_id = bot.get("BotID") or bot.get("bot_id") or bot.get("id")
                if not isinstance(bot_id, str) or not bot_id:
                    continue
                attrs = bot.get("custom_attributes")
                if not isinstance(attrs, dict):
                    body = await self._bot_state(bot_id)
                    attrs = body.get("custom_attributes") if body else None
                if isinstance(attrs, dict) and attrs.get("meeting_id") == meeting_id and str(attrs.get("user_id")) == str(user_id):
                    return bot_id
            if not page.get("hasNextPage"):
                return None
            cursor = page.get("nextCursor")
            if not isinstance(cursor, str) or not cursor or cursor in cursors:
                raise TemporaryError("MeetStream find the bot: invalid page cursor")
            cursors.add(cursor)
            params = {**params, "cursor": cursor}

    async def bot_meeting_id(self, bot_id: str) -> str:
        """The meeting_id this app put in the bot's custom_attributes when booking it
        ("" if none); MeetStream keeps it for calendar bots too."""
        body = _json(await self._call("GET", f"/bots/{bot_id}/status", "check the bot"), "check the bot")
        attributes = body.get("custom_attributes")
        return str(attributes.get("meeting_id") or "") if isinstance(attributes, dict) else ""

    async def remove_bot(self, bot_id: str) -> None:
        """Ask a bot to leave its meeting. What it recorded is still processed."""
        await self._call("GET", f"/bots/{bot_id}/remove_bot", "remove the bot")

    async def _bot_state(self, bot_id: str) -> dict | None:
        resp = await self._call("GET", f"/bots/{bot_id}/status", "check the bot", allow_missing=True)
        return None if resp.status_code == 404 else _json(resp, "check the bot")

    async def _stop_status(self, bot_id: str) -> str:
        body = await self._bot_state(bot_id)
        return "cancelled" if body is None else str(body.get("status") or "").casefold()

    async def stop_recovered_bot(self, bot_id: str) -> None:
        try:
            await self.remove_bot(bot_id)
        except PermanentError:
            if await self._stop_status(bot_id) not in LEFT_STATUSES:
                raise

    async def cancel_scheduled(self, bot_id: str) -> bool:
        """Cancel a scheduled booking. A 404 can also mean the bot was dispatched."""
        resp = await self._call("DELETE", f"/calendar/scheduled_bots/{bot_id}", "cancel the bot", allow_missing=True)
        return resp.status_code != 404

    async def stop_calendar_bot(self, bot_id: str) -> bool:
        """Stop a calendar bot, returning True if it was cancelled before dispatch."""
        retry = None
        try:
            if await self.cancel_scheduled(bot_id):
                return True
        except TemporaryError as exc:
            retry = exc
        except PermanentError:
            pass
        # An unsuccessful scheduled cancellation can mean the bot already started.
        status = await self._stop_status(bot_id)
        if retry and status in ("", "scheduled"):
            raise retry
        if status == "cancelled":
            return True
        if status not in LEFT_STATUSES:
            await self.stop_recovered_bot(bot_id)
        return False

    # --- calendars (Stage 3) -------------------------------------------------

    async def connect_calendar(self, provider: str, client_id: str, client_secret: str, refresh_token: str) -> dict:
        """Hand a user's calendar to MeetStream. `replace` lets a user reconnect
        their own account; the caller checks the account is theirs first."""
        prefix = "google" if provider == "google" else "microsoft"
        path = "/calendar/create_calendar" if provider == "google" else "/calendar/create_outlook_calendar"
        body = {
            f"{prefix}_client_id": client_id,
            f"{prefix}_client_secret": client_secret,
            f"{prefix}_refresh_token": refresh_token,
            "replace": True,
        }
        return _json(await self._call("POST", path, "connect the calendar", json=body), "connect the calendar")

    async def disconnect_calendar(self, provider: str, account_id: str) -> None:
        """Also cancels the bots MeetStream scheduled from that calendar."""
        try:
            resp = await self._http.delete(
                f"{self._base}/calendar/connections/{provider}/{quote(account_id, safe='')}", headers=self._headers
            )
        except httpx.HTTPError as exc:
            raise TemporaryError(f"MeetStream disconnect: {type(exc).__name__}") from exc
        if resp.status_code != 404:  # 404: already disconnected
            _raise_for(resp, "disconnect the calendar")

    async def upcoming_events(self, provider: str, account_id: str, hours: int = 24) -> list[dict]:
        """Synced events on one connected account starting in the next `hours`."""
        start = datetime.now(UTC)
        params = {
            "provider": provider,
            "account_id": account_id,
            "time_min": start.isoformat(timespec="seconds"),
            "time_max": (start + timedelta(hours=hours)).isoformat(timespec="seconds"),
            "limit": "100",
        }
        events: list[dict] = []
        for _ in range(20):  # at most 2,000 events a day
            page = _json(await self._call("GET", "/calendar/events", "list calendar events", params=params), "list events")
            results = page.get("results")
            events += [e for e in results if isinstance(e, dict)] if isinstance(results, list) else []
            if not page.get("next"):
                break
            params = {**params, "cursor": page["next"]}
        return events

    async def schedule_event(self, event_id: str, bot_config: dict) -> str | None:
        """Book a bot for a synced event. Returns its bot id, or None when the
        event already has a bot booked (409)."""
        try:
            resp = await self._http.post(
                f"{self._base}/calendar/schedule/{quote(event_id, safe='')}",
                headers=self._headers,
                json={"bot_config": bot_config},
            )
        except httpx.HTTPError as exc:
            raise TemporaryError(f"MeetStream book a bot: {type(exc).__name__}") from exc
        if resp.status_code == 409 and "already scheduled" in resp.text:
            return None
        _raise_for(resp, "book a bot")
        bot_id = _json(resp, "book a bot").get("bot_id")
        if not bot_id:  # None means "booked by someone else" to the caller: only a 409 may say that
            raise TemporaryError("MeetStream book a bot: no bot id in the reply")
        return str(bot_id)

    async def transcribe(self, bot_id: str) -> None:
        """Calendar-booked bots only record: ask for the transcript after the call."""
        await self._call(
            "POST", f"/bots/{bot_id}/transcribe", "start the transcript", json={"provider": DEFAULT_TRANSCRIBER}
        )

    async def participant_emails(self, bot_id: str) -> set[str]:
        """Calendar emails MeetStream matched to people the bot saw, lower-cased.
        Only filled for meetings on a calendar connected to this MeetStream account."""
        resp = await self._call("GET", f"/bots/{bot_id}/get_participants", "list the participants")
        try:
            people = _json(resp, "list the participants", list)
        except TemporaryError:  # an odd reply: notes go to the owner only
            return set()
        return {p["calendar_email"].lower() for p in people if isinstance(p, dict) and isinstance(p.get("calendar_email"), str)}

    async def transcript(self, bot_id: str) -> list[dict]:
        """[{"speaker", "text"}] in speaking order. Raises TemporaryError while it is
        still processing and PermanentError when the run failed or never existed."""
        # 409: transcription was never enabled or the bot was never admitted. 422: the run failed.
        resp = await self._call("GET", f"/bots/{bot_id}/get_transcript", "get the transcript", final=(409, 422))
        if resp.status_code == 202:
            raise TemporaryError("transcript still processing")
        items = [i for i in _json(resp, "get the transcript", list) if isinstance(i, dict)]
        if _out_of_order(items):  # one item per speaker, each holding all their turns: rebuild the turns by time
            items = _turns_by_time(items)
        segments = []
        for item in items:
            words = _words(item)
            said = item.get("transcript") if isinstance(item.get("transcript"), str) else ""
            text = said.strip() or " ".join(
                str(w.get("punctuated_word") or w.get("word") or w.get("text") or "") for w in words
            ).strip()
            if text:
                segments.append({"speaker": _speaker(item), "text": text})
        return segments
