"""POST /webhooks/meetstream: signed events from the MeetStream workspace endpoint."""

import hashlib
import hmac
import json

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request

router = APIRouter()


def signature_ok(secret: str, body: bytes, header: str) -> bool:
    if not secret or not header.startswith("sha256="):  # an empty key would let anyone sign
        return False
    expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header.removeprefix("sha256="))


@router.post("/webhooks/meetstream")
async def meetstream_webhook(request: Request, background: BackgroundTasks) -> dict:
    state = request.app.state
    body = await request.body()  # the signature covers the raw bytes
    secret = state.settings.meetstream_webhook_secret.get_secret_value()
    if not signature_ok(secret, body, request.headers.get("X-MeetStream-Signature", "")):
        raise HTTPException(status_code=401, detail="bad signature")
    try:
        payload = json.loads(body)
    except ValueError:
        raise HTTPException(status_code=400, detail="not JSON")
    # Calendar-booked bots carry MeetStream's own custom_attributes, not ours, so
    # those are recognised by their bot id.
    if not isinstance(payload, dict) or not (
        "meeting_id" in (payload.get("custom_attributes") or {})
        or (payload.get("bot_id") and state.db.meeting_by_bot(str(payload["bot_id"])))
    ):
        return {"ok": True}  # another app's bot, or an event without a bot
    # MeetStream retries deliveries; act on each event once.
    key = payload.get("event_id") or "ms:" + hashlib.sha256(body).hexdigest()
    if state.db.first_time(f"ms:{key}"):
        background.add_task(state.notetaker.on_meetstream_event, payload)  # reply within 5 seconds
    return {"ok": True}
