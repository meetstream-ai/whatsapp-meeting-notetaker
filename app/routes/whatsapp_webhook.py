"""GET and POST /webhooks/whatsapp: Meta's verification, incoming messages and delivery statuses."""

import hashlib
import hmac
import json
import logging
from datetime import UTC, datetime

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request
from fastapi.responses import PlainTextResponse

from app.accounts import code_in, new_login_link
from app.links import find_meeting_link
from app.whatsapp import GROUP_ID

router = APIRouter()
log = logging.getLogger(__name__)

HELP = (
    "Send me a Zoom, Google Meet or Teams link and I'll join, "
    "then send the meeting notes here when it ends. Send \"stop\" to take me out of a meeting, "
    "or \"login\" to open your settings."
)
WELCOME = (
    "Your number is confirmed and you'll get meeting notes here. "
    "Open your settings to choose your AI service (valid for 15 minutes, once):"
)


@router.get("/webhooks/whatsapp")
async def verify(request: Request) -> PlainTextResponse:
    q = request.query_params
    token = request.app.state.settings.meta_verify_token.get_secret_value()
    if q.get("hub.mode") == "subscribe" and hmac.compare_digest(q.get("hub.verify_token", ""), token):
        return PlainTextResponse(q.get("hub.challenge", ""))
    raise HTTPException(status_code=403, detail="verification failed")


def signature_ok(secret: str, body: bytes, header: str) -> bool:
    if not secret or not header.startswith("sha256="):  # an empty key would let anyone sign
        return False
    expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header.removeprefix("sha256="))


@router.post("/webhooks/whatsapp")
async def receive(request: Request, background: BackgroundTasks) -> dict:
    state = request.app.state
    body = await request.body()
    if not signature_ok(
        state.settings.meta_app_secret.get_secret_value(), body, request.headers.get("X-Hub-Signature-256", "")
    ):
        raise HTTPException(status_code=401, detail="bad signature")
    try:
        payload = json.loads(body)
    except ValueError:
        raise HTTPException(status_code=400, detail="not JSON")
    for entry in payload.get("entry") or []:
        for change in entry.get("changes") or []:
            value = change.get("value") or {}
            if change.get("field") == "group_lifecycle_update":
                for group in value.get("groups") or []:
                    if isinstance(group, dict):
                        group_event(state.db, group)
            for message in value.get("messages") or []:
                await handle_message(state, background, message)
            for status in value.get("statuses") or []:
                if status.get("status") == "failed" and state.db.first_time(f"wa-status:{status.get('id')}"):
                    code = ((status.get("errors") or [{}])[0]).get("code")
                    background.add_task(state.notetaker.on_delivery_failed, status.get("id", ""), f"error {code}")
    return {"ok": True}


def group_event(db, group: dict) -> None:
    """WhatsApp created (or deleted) a user's notes group."""
    group_id = group.get("group_id")
    group_id = group_id if isinstance(group_id, str) and GROUP_ID.fullmatch(group_id) else ""
    if group.get("type") == "group_create":
        user = db.user_by_group_request(str(group.get("request_id") or ""), str(group.get("subject") or ""))
        if not user:
            return
        if group.get("errors") or not group_id:
            log.warning("WhatsApp could not create the notes group of user %s: %s", user["id"], group.get("errors"))
            db.set_user(user["id"], wa_group_request=None)
            return
        link = group.get("invite_link")
        link = link if isinstance(link, str) and link.startswith("https://chat.whatsapp.com/") else None
        db.set_user(user["id"], wa_group_request=None, wa_group_id=group_id, wa_group_link=link)
    elif group.get("type") == "group_delete" and not group.get("errors") and group_id:
        user = db.user_by_group(group_id)
        if user:
            db.set_user(user["id"], wa_group_id=None, wa_group_link=None)


async def handle_message(state, background: BackgroundTasks, message: dict) -> None:
    number = "".join(c for c in message.get("from", "") if c.isdigit())
    kind = message.get("type")
    text = (message.get("text") or {}).get("body", "") if kind == "text" else ""
    user = state.db.user_by_number(number)
    confirmed = bool(user and user["opted_in_at"])
    code = code_in(text)
    if not confirmed and not code:
        return  # only confirmed numbers are served; anyone else must send a sign-up code
    if code and not confirmed:
        # WhatsApp shows which number sent the code: that proves the number and records the opt-in.
        user = state.db.redeem_code(f"wa:{message.get('id')}", code, number)
        if user:
            _touch(state, user, message)
            background.add_task(send_login, state, state.db.user(user["id"]), WELCOME)
        return
    if not state.db.first_time(f"wa:{message.get('id')}"):
        return
    _touch(state, user, message)
    user = state.db.user(user["id"])

    if kind == "text" and text.strip().lower() == "stop":
        # Stopped before WhatsApp gets its 200: the message is already marked seen, so a
        # crash after a background stop would lose it. Only the reply waits.
        try:
            reply = await state.notetaker.stop(user)
        except Exception:  # the message is marked seen: tell the user, so they can send "stop" again
            log.exception("stop failed")
            reply = "Sorry, the notetaker could not be stopped just now. Send \"stop\" again in a minute."
        background.add_task(_reply, state, user["number"], reply)
        return
    if kind == "text" and text.strip().lower() == "login":
        background.add_task(send_login, state, user, "Your sign-in link (valid for 15 minutes, once):")
        return
    if kind == "button":  # a quick-reply button on a template
        background.add_task(state.notetaker.on_button, user, (message.get("button") or {}).get("payload", ""))
    elif kind == "interactive":
        reply = (message.get("interactive") or {}).get("button_reply") or {}
        background.add_task(state.notetaker.on_button, user, reply.get("id", ""))
    elif kind == "text":
        found = find_meeting_link(text)
        if found:
            meeting_id = state.notetaker.queue_link(user, *found)  # saved now, so a crash cannot lose it
            background.add_task(state.notetaker.start_link, user, meeting_id)
        else:
            background.add_task(_reply, state, user["number"], HELP)


def _touch(state, user: dict, message: dict) -> None:
    sent_at = datetime.fromtimestamp(int(message["timestamp"]), UTC) if message.get("timestamp") else None
    state.db.touch_inbound(user["id"], sent_at or datetime.now(UTC))


async def send_login(state, user: dict, intro: str) -> None:
    link = new_login_link(state.db, state.settings.public_base_url, user["id"])
    await _reply(state, user["number"], f"{intro}\n{link}")


async def _reply(state, number: str, text: str) -> None:
    try:
        await state.whatsapp.send_text(number, text)
    except Exception as exc:
        log.warning("could not reply: %s", exc)
