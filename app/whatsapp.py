"""WhatsApp Business Cloud API: send text and template messages, and the notes group."""

import re
from datetime import timedelta

import httpx

from app.db import now, parse
from app.errors import PermanentError, TemporaryError

WINDOW = timedelta(hours=24)

# Meta error codes worth retrying: throttling and temporary service problems, plus
# token problems (190 expired, 131005 access denied), which wait for a fixed token.
TEMPORARY_CODES = {1, 2, 4, 17, 190, 80007, 130429, 131000, 131005, 131016, 131048, 131056, 133004}
OUTSIDE_WINDOW = 131047  # more than 24 hours since the user's last message
GROUP_ID = re.compile(r"[\w.@:-]{1,128}")  # goes into a URL path, so nothing else is accepted


class WindowClosed(Exception):
    """Free text was refused because the 24-hour window has closed."""


def in_window(user: dict) -> bool:
    last = parse(user.get("last_inbound_at"))
    return last is not None and now() - last < WINDOW


def one_line(text: str) -> str:
    """Template parameters may not contain newlines, tabs or long runs of spaces."""
    return " ".join(str(text).split())[:200]


class WhatsApp:
    def __init__(self, token: str, phone_number_id: str, graph_url: str, language: str, http: httpx.AsyncClient):
        self._base = graph_url.rstrip("/")
        self._phone = phone_number_id
        self._headers = {"Authorization": f"Bearer {token}"}
        self._language = language
        self._http = http

    async def _send(self, payload: dict) -> str:
        """Send one message; returns WhatsApp's message id."""
        body = await self._call("POST", f"{self._phone}/messages", payload)
        messages = body.get("messages")  # an odd reply only loses the message id
        first = messages[0] if isinstance(messages, list) and messages and isinstance(messages[0], dict) else {}
        return str(first.get("id", ""))

    async def _call(self, method: str, path: str, payload: dict | None = None) -> dict:
        """One Graph API call; returns the reply body (a dict) or raises."""
        json = {"messaging_product": "whatsapp", **payload} if payload is not None else None
        try:
            resp = await self._http.request(method, f"{self._base}/{path}", headers=self._headers, json=json)
        except httpx.HTTPError as exc:
            raise TemporaryError(f"WhatsApp: {type(exc).__name__}") from exc
        try:
            body = resp.json()
        except ValueError:
            body = None
        body = body if isinstance(body, dict) else {}
        if 200 <= resp.status_code < 300:  # a redirect is not success
            return body
        error = body.get("error") if isinstance(body.get("error"), dict) else {}
        code = error.get("code")
        if code == OUTSIDE_WINDOW:
            raise WindowClosed()
        if code in TEMPORARY_CODES or resp.status_code == 429 or resp.status_code >= 500:
            raise TemporaryError(f"WhatsApp error {code or resp.status_code}")
        raise PermanentError(f"WhatsApp refused the message (error {code or resp.status_code})")

    async def send_text(self, number: str, text: str) -> str:
        return await self._send({"to": number, "type": "text", "text": {"body": text, "preview_url": False}})

    async def send_template(
        self, number: str, name: str, parameters: list[str], button_payload: str | None = None
    ) -> str:
        components = [{"type": "body", "parameters": [{"type": "text", "text": one_line(p)} for p in parameters]}]
        if button_payload:
            components.append(
                {
                    "type": "button",
                    "sub_type": "quick_reply",
                    "index": "0",
                    "parameters": [{"type": "payload", "payload": button_payload}],
                }
            )
        template = {"name": name, "language": {"code": self._language}, "components": components}
        return await self._send({"to": number, "type": "template", "template": template})

    # --- the notes group (Groups API: needs an Official Business Account) ------

    async def create_group(self, subject: str) -> str:
        """Ask WhatsApp to create a group. The group id and invite link arrive later in a
        group_lifecycle_update webhook; returns its request id, or "" if none was given."""
        body = await self._call(
            "POST", f"{self._phone}/groups", {"subject": subject[:128], "join_approval_mode": "auto_approve"}
        )
        request_id = body.get("request_id")
        return str(request_id) if isinstance(request_id, (str, int)) else ""

    async def invite_link(self, group_id: str) -> str:
        if not GROUP_ID.fullmatch(group_id):
            raise PermanentError("not a group id")
        link = (await self._call("GET", f"{group_id}/invite_link")).get("invite_link")
        return link if isinstance(link, str) and link.startswith("https://chat.whatsapp.com/") else ""

    async def delete_group(self, group_id: str) -> None:
        if not GROUP_ID.fullmatch(group_id):
            raise PermanentError("not a group id")
        await self._call("DELETE", group_id)

    async def send_group_text(self, group_id: str, text: str) -> str:
        return await self._send(
            {"recipient_type": "group", "to": group_id, "type": "text", "text": {"body": text, "preview_url": False}}
        )
