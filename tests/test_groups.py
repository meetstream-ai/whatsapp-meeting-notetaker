"""The WhatsApp notes group: created by the notetaker, then sent each meeting's notes."""

import asyncio
import hashlib
import hmac
import json
import re

import httpx

from app.routes.whatsapp_webhook import group_event
from app.db import iso, now
from conftest import NOTES, OWNER, WA_URL
from test_web import csrf_of, sign_in

GROUPS_URL = WA_URL.replace("/messages", "/groups")
MEET = "https://meet.google.com/abc-defg-hij"


def signed_in(env) -> str:
    env.text("login")
    path = re.search(r"https://testserver(/login/\S+)", env.sent()[-1]["text"]["body"]).group(1)
    sign_in(env, path)
    return csrf_of(env.client.get("/settings").text)


def owner(env) -> dict:
    return env.state.db.user_by_number(OWNER)


def group_webhook(env, group: dict):
    payload = {"entry": [{"changes": [{"field": "group_lifecycle_update", "value": {"groups": [group]}}]}]}
    body = json.dumps(payload).encode()
    sig = "sha256=" + hmac.new(b"app-secret", body, hashlib.sha256).hexdigest()
    return env.client.post("/webhooks/whatsapp", content=body,
                           headers={"X-Hub-Signature-256": sig, "Content-Type": "application/json"})


def test_create_group_then_webhook_gives_id_and_link(env):
    csrf = signed_in(env)
    create = env.mock.post(GROUPS_URL).mock(return_value=httpx.Response(200, json={"request_id": "req1"}))
    env.client.post("/group/create", data={"csrf": csrf})
    assert json.loads(create.calls.last.request.content)["subject"].startswith("Meeting notes ")
    assert owner(env)["wa_group_request"] == "req1"
    group_webhook(env, {"type": "group_create", "request_id": "req1", "group_id": "G1",
                        "invite_link": "https://chat.whatsapp.com/ABC"})
    user = owner(env)
    assert (user["wa_group_id"], user["wa_group_link"], user["wa_group_request"]) == ("G1", "https://chat.whatsapp.com/ABC", None)
    assert "https://chat.whatsapp.com/ABC" in env.client.get("/settings").text


def test_without_request_id_the_subject_matches(env):
    csrf = signed_in(env)
    create = env.mock.post(GROUPS_URL).mock(return_value=httpx.Response(200, json={}))
    env.client.post("/group/create", data={"csrf": csrf})
    subject = json.loads(create.calls.last.request.content)["subject"]
    group_webhook(env, {"type": "group_create", "request_id": "other", "subject": subject, "group_id": "G2"})
    assert owner(env)["wa_group_id"] == "G2"


def test_refused_create_stores_nothing(env):
    csrf = signed_in(env)
    env.mock.post(GROUPS_URL).mock(return_value=httpx.Response(400, json={"error": {"code": 100}}))
    response = env.client.post("/group/create", data={"csrf": csrf}, follow_redirects=False)
    assert "Official Business Account" in response.headers["location"].replace("%20", " ")
    assert owner(env)["wa_group_request"] is None


def test_failed_create_webhook_clears_the_request(env):
    signed_in(env)
    env.state.db.set_user(owner(env)["id"], wa_group_request="req1")
    group_webhook(env, {"type": "group_create", "request_id": "req1", "errors": [{"code": 1}]})
    assert owner(env)["wa_group_request"] is None and owner(env)["wa_group_id"] is None


def test_unsafe_group_id_ignored(env):
    signed_in(env)
    env.state.db.set_user(owner(env)["id"], wa_group_request="req1")
    group_webhook(env, {"type": "group_create", "request_id": "req1", "group_id": "../me/messages"})
    assert owner(env)["wa_group_id"] is None


def test_choosing_the_group_needs_a_group(env):
    csrf = signed_in(env)
    env.client.post("/settings/sharing", data={"csrf": csrf, "share_rule": "my_group"})
    assert owner(env)["share_rule"] == "only_me"


def test_notes_go_to_the_group(env):
    env.text("hi")
    env.state.db.set_user(owner(env)["id"], share_rule="my_group", wa_group_id="G1")
    env.text(MEET)
    env.event("transcription.processed", event_id="t1")
    last = env.sent()[-1]
    assert (last["recipient_type"], last["to"]) == ("group", "G1")
    assert "Ship on Friday" in last["text"]["body"]
    assert env.state.db._one("SELECT state FROM deliveries")["state"] == "sent"


def test_group_refusal_sends_the_notes_to_the_owner(env):
    env.text("hi")
    env.state.db.set_user(owner(env)["id"], share_rule="my_group", wa_group_id="G1")

    def reply(request):
        if json.loads(request.content).get("recipient_type") == "group":
            return httpx.Response(400, json={"error": {"code": 100}})  # e.g. not an Official Business Account
        return httpx.Response(200, json={"messages": [{"id": "wamid.x"}]})

    env.wa.mock(side_effect=reply)
    env.text(MEET)
    env.event("transcription.processed", event_id="t1")
    to_owner = [m["text"]["body"] for m in env.sent() if m["to"] == OWNER]
    assert "could not be posted in your WhatsApp group" in to_owner[-2]
    assert "Ship on Friday" in to_owner[-1]


def test_delete_group_resets_sharing(env):
    csrf = signed_in(env)
    env.state.db.set_user(owner(env)["id"], share_rule="my_group", wa_group_id="G1")
    delete = env.mock.delete(WA_URL.replace("123/messages", "G1")).mock(return_value=httpx.Response(200, json={}))
    env.client.post("/group/delete", data={"csrf": csrf})
    assert delete.called
    user = owner(env)
    assert (user["wa_group_id"], user["share_rule"]) == (None, "only_me")


def test_group_reply_that_beats_the_create_call_still_links(env):
    csrf = signed_in(env)

    def created(request):
        subject = json.loads(request.content)["subject"]
        group_event(env.state.db, {"type": "group_create", "request_id": "req1", "subject": subject, "group_id": "G3"})
        return httpx.Response(200, json={"request_id": "req1"})

    env.mock.post(GROUPS_URL).mock(side_effect=created)
    env.client.post("/group/create", data={"csrf": csrf})
    user = owner(env)
    assert (user["wa_group_id"], user["wa_group_request"]) == ("G3", None)


def test_shared_notes_do_not_go_to_a_teammates_group(env):
    env.text("hi")
    teammate = env.state.db.confirm_number("447700900001")
    env.state.db.set_user(teammate["id"], share_rule="my_group", wa_group_id="TEAMMATE-GROUP")
    env.text(MEET)
    meeting_id = env.meeting()["id"]
    delivery_id = env.state.db.add_delivery(meeting_id, teammate["id"], "notes")
    env.state.db._run("UPDATE users SET last_inbound_at = ? WHERE id = ?", (iso(now()), teammate["id"]))
    env.state.db.save_notes(meeting_id, NOTES)
    asyncio.run(env.state.notetaker.deliverer.advance(delivery_id))
    assert all(m.get("to") != "TEAMMATE-GROUP" for m in env.sent())
    assert any(m.get("to") == "447700900001" for m in env.sent())
