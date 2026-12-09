"""The settings pages: sign-up, sign-in by WhatsApp link, AI service, sharing and teams."""

import asyncio
import ipaddress
import secrets
import socket
from pathlib import Path
from urllib.parse import quote, urlparse

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from app.accounts import hash_token, new_signup_code, random_code
from app.crypto import masked
from app.delivery import title_and_time
from app.errors import PermanentError, TemporaryError

router = APIRouter()
templates = Jinja2Templates(directory=Path(__file__).resolve().parent.parent / "templates")

PROVIDERS = {
    "openai": "OpenAI",
    "anthropic": "Anthropic",
    "gemini": "Google Gemini",
    "grok": "xAI Grok",
    "openai_compatible": "OpenAI-compatible (OpenRouter, Groq, Ollama…)",
}
SHARE_RULES = {
    "only_me": "Only me",
    "me_and_teammates": "Me and teammates who were in the meeting",
    "my_group": "My WhatsApp notes group (set it up below)",
}


def _user(request: Request) -> dict | None:
    user_id = request.session.get("user_id")
    user = request.app.state.db.user(user_id) if user_id else None
    return user if user and user["opted_in_at"] else None


def _csrf(request: Request) -> str:
    if "csrf" not in request.session:
        request.session["csrf"] = secrets.token_urlsafe(24)
    return request.session["csrf"]


async def _form(request: Request) -> dict:
    """The submitted form, after checking it came from our own page."""
    form = dict(await request.form())
    expected = request.session.get("csrf", "")
    if not expected or not secrets.compare_digest(str(form.get("csrf", "")), expected):
        raise HTTPException(status_code=403, detail="form expired; reload the page")
    return form


def _back(message: str = "") -> RedirectResponse:
    return RedirectResponse(f"/settings?msg={quote(message)}" if message else "/settings", status_code=303)


async def checked_address(url: str, allow_private: bool) -> tuple[str | None, str | None]:
    """Why an OpenAI-compatible address cannot be used (or None), and the IP it was
    checked at. Blocks addresses on the server's own
    network unless allowed, so a user cannot make the server call them. Plain http:// is
    only for an allowed private address, so the key never crosses the internet unencrypted."""
    try:
        parts = urlparse(url)
        port = parts.port
    except ValueError:
        return "That address is not valid", None
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return "The address must start with https://", None
    if parts.scheme != "https" and not allow_private:
        return "The address must start with https://", None
    try:
        found = await asyncio.to_thread(socket.getaddrinfo, parts.hostname, port or (443 if parts.scheme == "https" else 80))
        addresses = [info[4][0] for info in found]
    except (OSError, UnicodeError):
        return "That address could not be found", None
    if not addresses:
        return "That address could not be found", None
    public = [a for a in addresses if ipaddress.ip_address(a.split("%")[0]).is_global]
    if parts.scheme == "http" and public:
        return "The address must start with https:// (http:// is only for a service on your own network)", None
    if len(public) != len(addresses) and not allow_private:
        return "That address is on a private network", None
    return None, (public or addresses)[0]


async def base_url_error(url: str, allow_private: bool) -> str | None:
    return (await checked_address(url, allow_private))[0]


@router.get("/")
async def home(request: Request) -> RedirectResponse:
    return RedirectResponse("/settings" if _user(request) else "/signup", status_code=303)


@router.get("/privacy", response_class=HTMLResponse)
async def privacy(request: Request):
    return templates.TemplateResponse(request, "privacy.html", {})


@router.get("/signup", response_class=HTMLResponse)
async def signup(request: Request):
    s = request.app.state.settings
    code = new_signup_code(request.app.state.db)
    text = f"JOIN {code}"
    return templates.TemplateResponse(
        request,
        "signup.html",
        {"code": text, "wa_link": f"https://wa.me/{s.notetaker_number}?text={quote(text)}", "number": s.notetaker_number},
    )


@router.get("/login/{token}", response_class=HTMLResponse)
async def login_page(request: Request, token: str):
    # Signing in needs a button press (POST), so a link preview cannot use up the link.
    valid = request.app.state.db.login_valid(hash_token(token))
    return templates.TemplateResponse(request, "signin.html", {"valid": valid, "token": token, "csrf": _csrf(request)})


@router.post("/login/{token}")
async def login(request: Request, token: str):
    await _form(request)
    user_id = request.app.state.db.use_login(hash_token(token))
    if not user_id:
        return RedirectResponse(f"/login/{token}", status_code=303)
    request.session.clear()
    request.session["user_id"] = user_id
    return RedirectResponse("/settings", status_code=303)


@router.post("/logout")
async def logout(request: Request):
    await _form(request)
    request.session.clear()
    return RedirectResponse("/signup", status_code=303)


@router.get("/settings", response_class=HTMLResponse)
async def settings_page(request: Request, msg: str = ""):
    user = _user(request)
    if not user:
        return RedirectResponse("/signup", status_code=303)
    state = request.app.state
    from app.routes.calendar import JOIN_RULES, available  # here: calendar.py imports this module

    team = state.db.team(user["team_id"])
    members = state.db.team_members(team["id"]) if team else []
    return templates.TemplateResponse(
        request,
        "settings.html",
        {
            "user": user,
            "csrf": _csrf(request),
            "msg": msg,
            "providers": PROVIDERS,
            "share_rules": SHARE_RULES,
            "key_hint": masked(state.keybox.open(user["ai_key_enc"])),
            "team": team,
            "members": [{"number": "…" + m["number"][-4:], "email": m["email"], "you": m["id"] == user["id"]} for m in members],
            "calendars": state.db.calendar_accounts(user["id"]),
            "upcoming": [
                {**m, "when": title_and_time(m, state.settings.timezone)[1]}
                for m in state.db.upcoming_meetings(user["id"])
            ],
            "calendar_providers": available(state.settings),
            "join_rules": JOIN_RULES,
        },
        headers={"Cache-Control": "no-store"},  # team emails and meetings: not for the back button after sign-out
    )


@router.post("/settings/ai")
async def save_ai(request: Request):
    user = _user(request)
    if not user:
        return RedirectResponse("/signup", status_code=303)
    form = await _form(request)
    state = request.app.state
    provider, model = form.get("provider", ""), str(form.get("model", "")).strip()
    base_url, key = str(form.get("base_url", "")).strip(), str(form.get("api_key", "")).strip()
    if provider not in PROVIDERS:
        return _back("Choose an AI service.")
    if not model:
        return _back("Enter a model name.")
    if provider == "openai_compatible":
        problem = await base_url_error(base_url, state.settings.allow_private_ai_urls)
        if problem:
            return _back(problem)
    else:
        base_url = ""
    if not key and not state.keybox.open(user["ai_key_enc"]):  # none saved, or ENCRYPTION_KEY changed
        return _back("Enter an API key.")
    fields = {"ai_provider": provider, "ai_model": model, "ai_base_url": base_url}
    if key:
        fields["ai_key_enc"] = state.keybox.seal(key)
    state.db.set_user(user["id"], **fields)
    return _back("AI service saved.")


@router.post("/settings/sharing")
async def save_sharing(request: Request):
    user = _user(request)
    if not user:
        return RedirectResponse("/signup", status_code=303)
    rule = (await _form(request)).get("share_rule")
    if rule not in SHARE_RULES:
        return _back("Choose who receives your notes.")
    if rule == "my_group" and not user["wa_group_id"]:
        return _back("Create your WhatsApp notes group first.")
    request.app.state.db.set_user(user["id"], share_rule=rule)
    return _back("Sharing saved.")


@router.post("/meetings/skip")
async def skip_meeting(request: Request):
    user = _user(request)
    if not user:
        return RedirectResponse("/signup", status_code=303)
    meeting_id = str((await _form(request)).get("meeting_id", ""))
    try:
        skipped = await request.app.state.notetaker.skip(user, meeting_id)
    except (PermanentError, TemporaryError) as exc:
        return _back(f"Could not skip it: {exc}")
    return _back("The notetaker will skip that meeting." if skipped else "That meeting can no longer be skipped.")


@router.post("/group/create")
async def create_group(request: Request):
    user = _user(request)
    if not user:
        return RedirectResponse("/signup", status_code=303)
    await _form(request)
    if user["wa_group_id"] or user["wa_group_request"]:
        return _back("You already have a notes group.")
    subject = f"Meeting notes {random_code(4)}"  # unique, to match WhatsApp's reply if it has no request id
    db = request.app.state.db
    db.set_user(user["id"], wa_group_request=subject)  # first, so a reply that beats the call below still matches
    try:
        request_id = await request.app.state.whatsapp.create_group(subject)
    except (PermanentError, TemporaryError) as exc:
        db.swap_group_request(user["id"], subject, None)
        return _back(f"WhatsApp could not create the group ({exc}). Groups need an Official Business Account.")
    if request_id:
        db.swap_group_request(user["id"], subject, request_id)
    return _back("WhatsApp is creating your group. Reload this page in a minute for its invite link.")


@router.post("/group/link")
async def group_link(request: Request):
    user = _user(request)
    if not user:
        return RedirectResponse("/signup", status_code=303)
    await _form(request)
    if not user["wa_group_id"]:
        return _back("You have no notes group yet.")
    try:
        link = await request.app.state.whatsapp.invite_link(user["wa_group_id"])
    except (PermanentError, TemporaryError) as exc:
        return _back(f"WhatsApp could not give the invite link ({exc}).")
    request.app.state.db.set_user(user["id"], wa_group_link=link or None)
    return _back("Invite link updated." if link else "WhatsApp gave no invite link.")


@router.post("/group/delete")
async def delete_group(request: Request):
    user = _user(request)
    if not user:
        return RedirectResponse("/signup", status_code=303)
    await _form(request)
    state = request.app.state
    if user["wa_group_id"]:
        try:
            await state.whatsapp.delete_group(user["wa_group_id"])
        except (PermanentError, TemporaryError) as exc:
            return _back(f"WhatsApp could not delete the group ({exc}); try again.")
    rule = "only_me" if user["share_rule"] == "my_group" else user["share_rule"]
    state.db.set_user(user["id"], wa_group_request=None, wa_group_id=None, wa_group_link=None, share_rule=rule)
    return _back("Notes group removed. Notes now come to you.")


@router.post("/team/create")
async def create_team(request: Request):
    user = _user(request)
    if not user:
        return RedirectResponse("/signup", status_code=303)
    name = str((await _form(request)).get("name", "")).strip()[:80]
    if not name:
        return _back("Enter a team name.")
    db = request.app.state.db
    team_id = db.add_team(name, random_code(8))
    db.set_user(user["id"], team_id=team_id)
    return _back(f"Team {name} created. Share the invite code with your teammates.")


@router.post("/team/join")
async def join_team(request: Request):
    user = _user(request)
    if not user:
        return RedirectResponse("/signup", status_code=303)
    code = str((await _form(request)).get("invite_code", "")).strip().upper()
    db = request.app.state.db
    team = db.team_by_code(code)
    if not team:
        return _back("No team has that invite code.")
    db.set_user(user["id"], team_id=team["id"])
    return _back(f"You joined {team['name']}.")


@router.post("/team/leave")
async def leave_team(request: Request):
    user = _user(request)
    if not user:
        return RedirectResponse("/signup", status_code=303)
    await _form(request)
    request.app.state.db.set_user(user["id"], team_id=None)
    return _back("You left the team.")
