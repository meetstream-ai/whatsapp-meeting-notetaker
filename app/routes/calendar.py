"""Connecting Google and Outlook calendars: the provider's sign-in, then handing
the account to MeetStream, which syncs its events."""

import logging
import secrets
from dataclasses import dataclass
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse

from app.errors import PermanentError, TemporaryError
from app.routes.web import _back, _form, _user

router = APIRouter()
log = logging.getLogger(__name__)

PROVIDERS = {
    "google": {
        "name": "Google Calendar",
        "authorize": "https://accounts.google.com/o/oauth2/v2/auth",
        "token": "https://oauth2.googleapis.com/token",
        "profile": "https://www.googleapis.com/oauth2/v3/userinfo",
        # The scopes MeetStream's Google guide asks for; all read-only.
        "scope": " ".join(
            "https://www.googleapis.com/auth/" + s
            for s in ("calendar.events.readonly", "calendar.readonly", "userinfo.email", "userinfo.profile")
        ),
        "extra": {"access_type": "offline", "prompt": "consent", "include_granted_scopes": "true"},
        "needs": "calendar.readonly",  # Google lets the user untick calendar access on the consent screen
    },
    "outlook": {
        "name": "Outlook Calendar",
        "authorize": "https://login.microsoftonline.com/common/oauth2/v2.0/authorize",
        "token": "https://login.microsoftonline.com/common/oauth2/v2.0/token",
        "profile": "https://graph.microsoft.com/v1.0/me",
        "scope": "offline_access openid profile email User.Read Calendars.Read",
        "extra": {"response_mode": "query", "prompt": "select_account"},
        "needs": "calendars.read",
    },
}
JOIN_RULES = {
    "all": "Every meeting with a link (except ones I declined)",
    "hosted": "Only meetings I organise",
    "off": "None: I'll send links myself",
}


@dataclass
class CalendarConnection:
    user_id: int
    email: str
    account_id: str


def credentials(settings, provider: str) -> tuple[str, str]:
    if provider == "google":
        return settings.google_client_id, settings.google_client_secret.get_secret_value()
    return settings.microsoft_client_id, settings.microsoft_client_secret.get_secret_value()


def available(settings) -> dict[str, str]:
    """Providers whose app credentials are set, for the settings page."""
    return {p: v["name"] for p, v in PROVIDERS.items() if all(credentials(settings, p))}


def _redirect_uri(settings, provider: str) -> str:
    return f"{settings.public_base_url.rstrip('/')}/calendar/callback/{provider}"


@router.get("/calendar/connect/{provider}")
async def connect(request: Request, provider: str):
    s = request.app.state.settings
    if not _user(request):
        return RedirectResponse("/signup", status_code=303)
    if provider not in available(s):
        return _back("That calendar is not available.")
    state = secrets.token_urlsafe(24)
    request.session["oauth"] = {"state": state, "provider": provider}
    p = PROVIDERS[provider]
    params = {
        "client_id": credentials(s, provider)[0],
        "redirect_uri": _redirect_uri(s, provider),
        "response_type": "code",
        "scope": p["scope"],
        "state": state,
        **p["extra"],
    }
    return RedirectResponse(f"{p['authorize']}?{urlencode(params)}", status_code=303)


@router.get("/calendar/callback/{provider}")
async def callback(request: Request, provider: str, code: str = "", state: str = "", error: str = ""):
    app = request.app.state
    user = _user(request)
    expected = request.session.pop("oauth", None) or {}
    if not user:
        return RedirectResponse("/signup", status_code=303)
    if error:
        return _back("The calendar was not connected: access was not granted.")
    if (
        provider not in PROVIDERS
        or expected.get("provider") != provider
        or not state
        or not secrets.compare_digest(state, expected.get("state", ""))
        or not code
    ):
        return _back("The calendar sign-in did not match; try again.")
    try:
        refresh_token, names, granted = await _exchange(app.http, app.settings, provider, code)
    except (httpx.HTTPError, KeyError, ValueError) as exc:
        log.warning("calendar sign-in failed for %s: %s", provider, type(exc).__name__)
        return _back("The calendar sign-in failed; try again.")
    if granted is not None and PROVIDERS[provider]["needs"] not in granted.lower():
        return _back("Calendar access was not granted. Connect again and tick the calendar boxes on the sign-in screen.")
    if not refresh_token:
        return _back("The provider sent no long-term access; remove the app's access in your account and try again.")
    # Outlook aliases can resolve to the same account, so use one lock per provider.
    async with app.calendar_locks[provider]:
        pending = CalendarConnection(user["id"], names[0], names[0])
        app.calendar_connecting[provider] = pending
        try:
            return await _connect_account(app, provider, pending, names, refresh_token)
        finally:
            del app.calendar_connecting[provider]


async def _connect_account(app, provider: str, pending: CalendarConnection, names: list[str], refresh_token: str):
    email, user_id = pending.email, pending.user_id
    # MeetStream may key the mailbox by any of its names: refuse before it replaces another user's connection.
    if any(app.db.calendar_owner(provider, name) not in (None, user_id) for name in names):
        return _back(f"{email} is already connected by another user.")
    had_it = app.db.calendar_owner(provider, email) == user_id
    # Claim it here before MeetStream replaces anything, so a race with another user ends here.
    if not app.db.add_calendar_account(user_id, provider, email):
        return _back(f"{email} is already connected by another user.")
    client_id, client_secret = credentials(app.settings, provider)
    try:
        record = await app.meetstream.connect_calendar(provider, client_id, client_secret, refresh_token)
    except (PermanentError, TemporaryError) as exc:
        # Only a clear refusal releases the claim: after a timeout or 5xx MeetStream may have
        # connected it, and keeping the claim lets the user disconnect it from settings.
        if isinstance(exc, PermanentError) and not had_it:
            app.db.remove_calendar_account(user_id, provider, email)
        return _back(f"MeetStream could not connect the calendar: {exc}")
    # MeetStream keys the account by the email it resolves itself.
    ms_email = next((record.get(k) for k in ("account_id", "user_email", "email") if record.get(k)), email)
    pending.account_id = account = str(ms_email).lower()
    if app.db.calendar_owner(provider, email) != user_id:
        if app.db.calendar_owner(provider, account) not in (None, user_id):
            return _back(f"{account} is already connected by another user.")
        try:
            await app.meetstream.disconnect_calendar(provider, account)
        except (PermanentError, TemporaryError) as exc:
            log.warning("could not undo a calendar connection that was disconnected meanwhile: %s", exc)
            app.db.add_calendar_account(user_id, provider, account)  # keep it removable from settings
            return _back(f"{email} was disconnected while connecting; disconnect it again to be sure.")
        return _back(f"{email} was disconnected while connecting, so it stays disconnected.")
    if account != email:
        if not app.db.add_calendar_account(user_id, provider, account):
            if not had_it:
                app.db.remove_calendar_account(user_id, provider, email)
            log.warning("MeetStream resolved a %s calendar already held by another user", provider)
            return _back(f"{account} is already connected by another user.")
        app.db.remove_calendar_account(user_id, provider, email)
    return _back(f"{account} connected. Its meetings get a bot by your joining rule.")


async def _exchange(http: httpx.AsyncClient, settings, provider: str, code: str) -> tuple[str, list[str], str | None]:
    """The refresh token for MeetStream, the account's email names the provider vouches
    for (main one first), and the scopes granted (None if the provider did not say)."""
    p = PROVIDERS[provider]
    client_id, client_secret = credentials(settings, provider)
    data = {
        "code": code,
        "client_id": client_id,
        "client_secret": client_secret,
        "redirect_uri": _redirect_uri(settings, provider),
        "grant_type": "authorization_code",
    }
    if provider == "outlook":
        data["scope"] = p["scope"]
    tokens = await http.post(p["token"], data=data)
    tokens.raise_for_status()
    body = tokens.json()
    profile = await http.get(p["profile"], headers={"Authorization": f"Bearer {body['access_token']}"})
    profile.raise_for_status()
    me = profile.json()
    names = [n.lower() for n in (me.get("email"), me.get("mail"), me.get("userPrincipalName")) if isinstance(n, str) and n]
    if not names:
        raise ValueError("no email")
    granted = body.get("scope")
    return body.get("refresh_token", ""), list(dict.fromkeys(names)), granted if isinstance(granted, str) else None


@router.post("/calendar/disconnect")
async def disconnect(request: Request):
    user = _user(request)
    if not user:
        return RedirectResponse("/signup", status_code=303)
    form = await _form(request)
    app = request.app.state
    provider, account = str(form.get("provider", "")), str(form.get("account_id", "")).lower()
    if provider not in PROVIDERS or app.db.calendar_owner(provider, account) != user["id"]:
        return _back("That calendar is not connected to your account.")
    pending = app.calendar_connecting.get(provider)
    async with app.calendar_locks[provider]:
        if pending and pending.user_id == user["id"] and pending.email == account:
            account = pending.account_id
        if app.db.calendar_owner(provider, account) != user["id"]:
            return _back("That calendar is not connected to your account.")
        try:
            await app.meetstream.disconnect_calendar(provider, account)
        except (PermanentError, TemporaryError) as exc:
            return _back(f"MeetStream could not disconnect it: {exc}")
        app.db.remove_calendar_account(user["id"], provider, account)
    return _back(f"{account} disconnected. Its booked bots were cancelled.")


@router.post("/settings/joining")
async def save_joining(request: Request):
    user = _user(request)
    if not user:
        return RedirectResponse("/signup", status_code=303)
    rule = (await _form(request)).get("join_rule")
    if rule not in JOIN_RULES:
        return _back("Choose which meetings get a bot.")
    request.app.state.db.set_user(user["id"], join_rule=rule)
    return _back("Joining rule saved. It applies to meetings booked from now on.")
