import json
import re
from urllib.parse import parse_qs, unquote, urlparse

import httpx

from conftest import MS, OWNER
from test_web import csrf_of, sign_in

GOOGLE_TOKEN = "https://oauth2.googleapis.com/token"
GOOGLE_ME = "https://www.googleapis.com/oauth2/v3/userinfo"


def signed_in(env):
    env.text("login")
    path = re.search(r"https://testserver(/login/\S+)", env.sent()[-1]["text"]["body"]).group(1)
    sign_in(env, path)


def start_google(env) -> str:
    response = env.client.get("/calendar/connect/google", follow_redirects=False)
    target = urlparse(response.headers["location"])
    query = parse_qs(target.query)
    assert target.netloc == "accounts.google.com"
    assert query["access_type"] == ["offline"] and query["redirect_uri"] == ["https://testserver/calendar/callback/google"]
    assert "calendar.events.readonly" in query["scope"][0]
    return query["state"][0]


def mock_google(env, email="owner@acme.com", refresh="refresh-1"):
    env.mock.post(GOOGLE_TOKEN).mock(
        return_value=httpx.Response(200, json={"access_token": "at", "refresh_token": refresh})
    )
    env.mock.get(GOOGLE_ME).mock(return_value=httpx.Response(200, json={"email": email}))
    return env.mock.post(f"{MS}/calendar/create_calendar").mock(
        return_value=httpx.Response(200, json={"user_email": email})
    )


def test_connect_google(env):
    signed_in(env)
    create = mock_google(env, email="Owner@Acme.com")
    state = start_google(env)
    response = env.client.get(f"/calendar/callback/google?code=abc&state={state}", follow_redirects=False)
    assert "connected" in response.headers["location"]
    body = json.loads(create.calls.last.request.content)
    assert body == {"google_client_id": "g-client", "google_client_secret": "g-secret",
                    "google_refresh_token": "refresh-1", "replace": True}
    owner = env.state.db.user_by_number(OWNER)
    assert env.state.db.calendar_accounts(owner["id"])[0]["account_id"] == "owner@acme.com"
    assert "owner@acme.com" in env.client.get("/settings").text


def test_state_must_match(env):
    signed_in(env)
    create = mock_google(env)
    start_google(env)
    response = env.client.get("/calendar/callback/google?code=abc&state=forged", follow_redirects=False)
    assert "did+not+match" in response.headers["location"] or "did%20not%20match" in response.headers["location"]
    assert create.call_count == 0


def test_account_of_another_user_refused(env):
    db = env.state.db
    other = db.confirm_number("447700900001")
    db.add_calendar_account(other["id"], "google", "shared@acme.com")
    signed_in(env)
    create = mock_google(env, email="shared@acme.com")
    state = start_google(env)
    env.client.get(f"/calendar/callback/google?code=abc&state={state}")
    assert create.call_count == 0
    assert db.calendar_owner("google", "shared@acme.com") == other["id"]


def test_disconnect(env):
    signed_in(env)
    mock_google(env)
    state = start_google(env)
    env.client.get(f"/calendar/callback/google?code=abc&state={state}")
    delete = env.mock.delete(f"{MS}/calendar/connections/google/owner%40acme.com").mock(
        return_value=httpx.Response(200, json={"disconnected": True})
    )
    page = env.client.get("/settings").text
    env.client.post("/calendar/disconnect", data={"csrf": csrf_of(page), "provider": "google", "account_id": "owner@acme.com"})
    assert delete.call_count == 1
    assert env.state.db.calendar_accounts(env.state.db.user_by_number(OWNER)["id"]) == []


def test_cannot_disconnect_someone_elses_calendar(env):
    db = env.state.db
    other = db.confirm_number("447700900001")
    db.add_calendar_account(other["id"], "google", "theirs@acme.com")
    signed_in(env)
    delete = env.mock.delete(url__regex=rf"{MS}/calendar/connections/.+").mock(return_value=httpx.Response(200, json={}))
    page = env.client.get("/settings").text
    env.client.post("/calendar/disconnect", data={"csrf": csrf_of(page), "provider": "google", "account_id": "theirs@acme.com"})
    assert delete.call_count == 0


def test_joining_rule_saved(env):
    signed_in(env)
    page = env.client.get("/settings").text
    env.client.post("/settings/joining", data={"csrf": csrf_of(page), "join_rule": "hosted"})
    assert env.state.db.user_by_number(OWNER)["join_rule"] == "hosted"


OUTLOOK_TOKEN = "https://login.microsoftonline.com/common/oauth2/v2.0/token"
OUTLOOK_ME = "https://graph.microsoft.com/v1.0/me"


def start_outlook(env) -> str:
    response = env.client.get("/calendar/connect/outlook", follow_redirects=False)
    target = urlparse(response.headers["location"])
    query = parse_qs(target.query)
    assert target.netloc == "login.microsoftonline.com"
    assert query["redirect_uri"] == ["https://testserver/calendar/callback/outlook"]
    assert {"offline_access", "Calendars.Read"} <= set(query["scope"][0].split())
    return query["state"][0]


def mock_outlook(env, me, record=None):
    token = env.mock.post(OUTLOOK_TOKEN).mock(
        return_value=httpx.Response(200, json={"access_token": "at", "refresh_token": "ms-refresh"})
    )
    env.mock.get(OUTLOOK_ME).mock(return_value=httpx.Response(200, json=me))
    create = env.mock.post(f"{MS}/calendar/create_outlook_calendar").mock(
        return_value=httpx.Response(200, json=record or {})
    )
    return token, create


def test_connect_outlook(env):
    signed_in(env)
    token, create = mock_outlook(env, {"mail": None, "userPrincipalName": "Owner@Contoso.com"})
    state = start_outlook(env)
    response = env.client.get(f"/calendar/callback/outlook?code=abc&state={state}", follow_redirects=False)
    assert "connected" in response.headers["location"]
    assert "Calendars.Read" in parse_qs(token.calls.last.request.content.decode())["scope"][0]
    assert json.loads(create.calls.last.request.content) == {
        "microsoft_client_id": "m-client", "microsoft_client_secret": "m-secret",
        "microsoft_refresh_token": "ms-refresh", "replace": True}
    owner = env.state.db.user_by_number(OWNER)
    account = env.state.db.calendar_accounts(owner["id"])[0]
    assert (account["provider"], account["account_id"]) == ("outlook", "owner@contoso.com")


def test_outlook_uses_meetstreams_email(env):
    signed_in(env)
    mock_outlook(env, {"userPrincipalName": "live.com#owner@outlook.com"}, record={"account_id": "Owner@Outlook.com"})
    state = start_outlook(env)
    env.client.get(f"/calendar/callback/outlook?code=abc&state={state}")
    owner = env.state.db.user_by_number(OWNER)
    assert env.state.db.calendar_accounts(owner["id"])[0]["account_id"] == "owner@outlook.com"


def test_disconnect_outlook(env):
    signed_in(env)
    mock_outlook(env, {"mail": "owner@contoso.com"})
    state = start_outlook(env)
    env.client.get(f"/calendar/callback/outlook?code=abc&state={state}")
    delete = env.mock.delete(f"{MS}/calendar/connections/outlook/owner%40contoso.com").mock(
        return_value=httpx.Response(200, json={"disconnected": True})
    )
    page = env.client.get("/settings").text
    env.client.post("/calendar/disconnect", data={"csrf": csrf_of(page), "provider": "outlook", "account_id": "owner@contoso.com"})
    assert delete.call_count == 1
    owner = env.state.db.user_by_number(OWNER)
    assert env.state.db.calendar_accounts(owner["id"]) == []


def test_calendar_taken_by_another_user_in_a_race(env):
    db = env.state.db
    first, second = db.confirm_number("447700900001"), db.confirm_number("447700900002")
    assert db.add_calendar_account(first["id"], "google", "shared@acme.com")
    assert not db.add_calendar_account(second["id"], "google", "shared@acme.com")
    assert db.user(second["id"])["email"] is None
    assert db.add_calendar_account(first["id"], "google", "shared@acme.com")  # reconnecting your own still works


def test_calendar_access_unticked_is_refused(env):
    signed_in(env)
    create = mock_google(env)
    env.mock.post(GOOGLE_TOKEN).mock(return_value=httpx.Response(200, json={
        "access_token": "at", "refresh_token": "r", "scope": "openid https://www.googleapis.com/auth/userinfo.email"}))
    state = start_google(env)
    response = env.client.get(f"/calendar/callback/google?code=abc&state={state}", follow_redirects=False)
    assert "Calendar access was not granted" in unquote(response.headers["location"])
    assert env.state.db.calendar_owner("google", "owner@acme.com") is None
    assert not create.called


def test_failed_meetstream_connect_leaves_no_claim(env):
    signed_in(env)
    mock_google(env).mock(return_value=httpx.Response(400, json={"message": "bad token"}))
    state = start_google(env)
    response = env.client.get(f"/calendar/callback/google?code=abc&state={state}", follow_redirects=False)
    assert "could not connect" in unquote(response.headers["location"])
    assert env.state.db.calendar_owner("google", "owner@acme.com") is None


def test_unclear_meetstream_failure_keeps_the_claim(env):
    signed_in(env)
    mock_google(env).mock(return_value=httpx.Response(503))
    state = start_google(env)
    env.client.get(f"/calendar/callback/google?code=abc&state={state}", follow_redirects=False)
    owner = env.state.db.user_by_number(OWNER)
    assert env.state.db.calendar_owner("google", "owner@acme.com") == owner["id"]  # can still be disconnected


def test_outlook_alias_held_by_another_user_is_refused_before_replacing(env):
    signed_in(env)
    other = env.state.db.confirm_number("447700900001")
    env.state.db.add_calendar_account(other["id"], "outlook", "owner@contoso.com")
    _, create = mock_outlook(env, {"mail": "o.alias@contoso.com", "userPrincipalName": "owner@contoso.com"})
    state = start_outlook(env)
    response = env.client.get(f"/calendar/callback/outlook?code=abc&state={state}", follow_redirects=False)
    assert "already connected by another user" in response.headers["location"].replace("%20", " ")
    assert create.call_count == 0  # the other user's MeetStream connection was not replaced


def test_disconnect_during_connect_is_kept(env):
    signed_in(env)
    db = env.state.db
    owner = db.user_by_number(OWNER)

    def connect_while_user_disconnects(request):
        db.remove_calendar_account(owner["id"], "outlook", "owner@contoso.com")  # the settings page's disconnect
        return httpx.Response(200, json={"account_id": "canonical@contoso.com"})

    mock_outlook(env, {"mail": "owner@contoso.com"})
    env.mock.post(f"{MS}/calendar/create_outlook_calendar").mock(side_effect=connect_while_user_disconnects)
    undo = env.mock.delete(f"{MS}/calendar/connections/outlook/canonical%40contoso.com").mock(
        return_value=httpx.Response(200, json={"disconnected": True}))
    state = start_outlook(env)
    response = env.client.get(f"/calendar/callback/outlook?code=abc&state={state}", follow_redirects=False)
    assert "stays disconnected" in response.headers["location"].replace("%20", " ")
    assert undo.call_count == 1 and db.calendar_accounts(owner["id"]) == []


def test_settings_disconnect_waits_for_connect_and_uses_its_account_id(env, monkeypatch):
    import asyncio
    from types import SimpleNamespace

    from app.routes import calendar

    db = env.state.db
    owner = db.user_by_number(OWNER)
    alias, canonical = "alias@contoso.com", "canonical@contoso.com"

    async def check():
        started, finish = asyncio.Event(), asyncio.Event()
        calls = []

        async def exchange(*args):
            return "refresh-token", [alias, canonical], None

        async def connect(*args):
            started.set()
            await finish.wait()
            calls.append("connect")
            return {"account_id": canonical}

        async def disconnect(provider, account):
            calls.append(account)

        async def form():
            return {"csrf": "token", "provider": "outlook", "account_id": alias}

        monkeypatch.setattr(calendar, "_exchange", exchange)
        monkeypatch.setattr(env.state.meetstream, "connect_calendar", connect)
        monkeypatch.setattr(env.state.meetstream, "disconnect_calendar", disconnect)
        callback = SimpleNamespace(app=env.client.app, session={
            "user_id": owner["id"], "oauth": {"provider": "outlook", "state": "nonce"},
        })
        settings = SimpleNamespace(app=env.client.app, session={"user_id": owner["id"], "csrf": "token"}, form=form)
        connecting = asyncio.create_task(calendar.callback(callback, "outlook", code="code", state="nonce"))
        await started.wait()
        disconnecting = asyncio.create_task(calendar.disconnect(settings))
        await asyncio.sleep(0)
        assert not disconnecting.done()
        finish.set()
        await asyncio.gather(connecting, disconnecting)
        assert calls == ["connect", canonical]
        assert db.calendar_accounts(owner["id"]) == []

    env.client.portal.call(check)
