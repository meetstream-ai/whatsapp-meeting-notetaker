"""Checks the setup before a demo: settings, MeetStream key, WhatsApp number and
templates, and whether the public address reaches this server.

    python -m app.check                     # report only
    python -m app.check --create-templates  # also submit missing templates to Meta for approval
"""

import asyncio
import sys

import httpx
from cryptography.fernet import Fernet
from pydantic import ValidationError

from app.config import Settings

OK, WARN, FAIL = "OK", "WARN", "FAIL"


def templates(settings) -> list[dict]:
    """The two templates the app sends, in the shape Meta's template API takes.
    Their parameters must match app/delivery.py."""
    return [
        {
            "name": settings.notes_ready_template,
            "language": settings.template_language,
            "category": "UTILITY",
            "components": [
                {
                    "type": "BODY",
                    "text": "Your notes for {{1}} on {{2}} are ready.",
                    "example": {"body_text": [["Zoom meeting", "2 Dec 2026, 10:00 (UTC)"]]},
                },
                {"type": "BUTTONS", "buttons": [{"type": "QUICK_REPLY", "text": "Send notes"}]},
            ],
        },
        {
            "name": settings.notes_error_template,
            "language": settings.template_language,
            "category": "UTILITY",
            "components": [
                {
                    "type": "BODY",
                    "text": "Notes for {{1}} could not be produced because {{2}}. Reply here if you need help.",
                    "example": {"body_text": [["Zoom meeting, 2 Dec 2026, 10:00 (UTC)", "no audio was captured"]]},
                }
            ],
        },
    ]


def _digits(value: str) -> str:
    return "".join(c for c in value if c.isdigit())


async def run_checks(s: Settings, http: httpx.AsyncClient, create_templates: bool = False) -> list[tuple[str, str, str]]:
    results: list[tuple[str, str, str]] = []

    def add(status: str, name: str, detail: str) -> None:
        results.append((status, name, detail))

    # Local settings
    try:
        Fernet(s.encryption_key.get_secret_value().encode())
        add(OK, "Encryption key", "valid")
    except ValueError:
        add(FAIL, "Encryption key", "not a Fernet key; see .env.example for how to make one")
    if not s.public_base_url.startswith("https://"):
        add(WARN, "HTTPS", "PUBLIC_BASE_URL is not https://; MeetStream and Meta need a public HTTPS address")

    # MeetStream
    if not s.meetstream_api_key.get_secret_value().strip():
        add(FAIL, "MeetStream API key", "not set; create one at app.meetstream.ai > API Keys, put it in MEETSTREAM_API_KEY")
    else:
        try:
            resp = await http.get(
                f"{s.meetstream_base_url.rstrip('/')}/billing/balance",
                headers={"Authorization": f"Token {s.meetstream_api_key.get_secret_value()}"},
            )
            if resp.status_code == 200:
                add(OK, "MeetStream API key", "accepted")
            elif resp.status_code in (401, 403):
                add(FAIL, "MeetStream API key", f"refused (HTTP {resp.status_code})")
            else:
                add(WARN, "MeetStream API key", f"unexpected HTTP {resp.status_code}")
        except httpx.HTTPError as exc:
            add(FAIL, "MeetStream API key", f"could not reach MeetStream ({type(exc).__name__})")
    add(WARN, "MeetStream dashboard", "check by hand: workspace webhook to /webhooks/meetstream, "
        "Auto-schedule bots off")

    # WhatsApp number
    graph = s.meta_graph_url.rstrip("/")
    auth = {"Authorization": f"Bearer {s.meta_access_token.get_secret_value()}"}
    missing = [n for n, v in (("META_ACCESS_TOKEN", s.meta_access_token.get_secret_value()),
                              ("META_PHONE_NUMBER_ID", s.meta_phone_number_id),
                              ("META_APP_SECRET", s.meta_app_secret.get_secret_value()),
                              ("NOTETAKER_NUMBER", s.notetaker_number)) if not v]
    if missing:
        add(FAIL, "WhatsApp number", "not set up yet; fill in " + ", ".join(missing))
        add(WARN, "Templates", "checked once the WhatsApp number is set up")
    else:
        try:
            resp = await http.get(
                f"{graph}/{s.meta_phone_number_id}",
                params={"fields": "display_phone_number,verified_name,quality_rating"},
                headers=auth,
            )
            if resp.status_code == 200:
                number = resp.json()
                shown = number.get("display_phone_number", "")
                if _digits(shown) == _digits(s.notetaker_number):
                    add(OK, "WhatsApp number", f"{shown} ({number.get('verified_name', 'no name')})")
                else:
                    add(FAIL, "WhatsApp number", f"Meta says {shown}, but NOTETAKER_NUMBER is {s.notetaker_number}")
            else:
                error = (resp.json().get("error") or {}).get("message", "") if resp.content else ""
                add(FAIL, "WhatsApp number", f"Meta refused (HTTP {resp.status_code}) {error}".strip())
        except (httpx.HTTPError, ValueError) as exc:
            add(FAIL, "WhatsApp number", f"could not reach Meta ({type(exc).__name__})")

        # Templates
        if not s.meta_waba_id:
            add(WARN, "Templates", "set META_WABA_ID to check them; they must be approved before notes can reach quiet users")
        else:
            await _check_templates(s, http, graph, auth, create_templates, add)

    # This server, through the public address
    try:
        resp = await http.get(f"{s.public_base_url.rstrip('/')}/health")
        try:
            ours = resp.status_code == 200 and resp.json() == {"ok": True}
        except ValueError:
            ours = False
        if ours:
            add(OK, "Public address", f"{s.public_base_url} reaches this app")
        elif resp.status_code == 200:
            add(WARN, "Public address", "something answered, but not this app; is the tunnel pointing at it?")
        else:
            add(WARN, "Public address", f"answered HTTP {resp.status_code}; is the app running behind it?")
    except httpx.HTTPError:
        add(WARN, "Public address", "no answer; start the app and the tunnel, then check again")

    # Optional parts
    calendars = [n for n, ok in (("Google", s.google_client_id), ("Outlook", s.microsoft_client_id)) if ok]
    add(OK if calendars else WARN, "Calendars", ", ".join(calendars) or "none set up; users can still send links")
    default_ai = s.ai_api_key.get_secret_value() and s.ai_model
    add(OK if default_ai else WARN, "Default AI service",
        f"{s.ai_provider} {s.ai_model}" if default_ai else "none; each user must add their own key in settings")
    return results


async def _check_templates(s, http, graph, auth, create: bool, add) -> None:
    existing: dict = {}
    url, params = f"{graph}/{s.meta_waba_id}/message_templates", {"fields": "name,status,language,category", "limit": "200"}
    try:
        for _ in range(50):  # every page, so a template past the first is not reported missing
            resp = await http.get(url, params=params, headers=auth)
            resp.raise_for_status()
            body = resp.json()
            existing.update({(t.get("name"), t.get("language")): t for t in body.get("data") or []})
            url, params = (body.get("paging") or {}).get("next"), None
            if not isinstance(url, str) or not url.startswith(graph + "/"):
                break
    except (httpx.HTTPError, ValueError, AttributeError) as exc:
        add(FAIL, "Templates", f"could not list them ({type(exc).__name__})")
        return
    for template in templates(s):
        name = template["name"]
        found = existing.get((name, template["language"]))
        if found:
            status = found.get("status", "UNKNOWN")
            category = found.get("category", "")
            level = OK if status == "APPROVED" else (FAIL if status in ("REJECTED", "DISABLED", "PAUSED") else WARN)
            note = f"{status}" + (f", category {category}" if category and category != "UTILITY" else "")
            add(level, f"Template {name}", note)
        elif create:
            try:
                created = await http.post(f"{graph}/{s.meta_waba_id}/message_templates", headers=auth, json=template)
                body = created.json() if created.content else {}
            except (httpx.HTTPError, ValueError) as exc:  # outcome unknown: do not submit again blindly
                add(FAIL, f"Template {name}", f"no clear answer from Meta ({type(exc).__name__}); check WhatsApp Manager")
                continue
            body = body if isinstance(body, dict) else {}
            if created.status_code < 400:
                add(WARN, f"Template {name}", f"submitted for approval ({body.get('status', 'PENDING')})")
            else:
                error = (body.get("error") or {}).get("message", "") if isinstance(body.get("error"), dict) else ""
                add(FAIL, f"Template {name}", f"Meta refused it: {error or created.status_code}")
        else:
            add(FAIL, f"Template {name}", "missing; run with --create-templates to submit it")


def main() -> int:
    try:
        settings = Settings()
    except ValidationError as exc:
        print("FAIL  Settings: these are missing or wrong in .env:")
        for error in exc.errors():
            print(f"        {'.'.join(str(p) for p in error['loc']).upper()}: {error['msg']}")
        return 1

    async def go():
        async with httpx.AsyncClient(timeout=20) as http:
            return await run_checks(settings, http, "--create-templates" in sys.argv)

    results = asyncio.run(go())
    for status, name, detail in results:
        print(f"{status:<5} {name}: {detail}")
    return 1 if any(status == FAIL for status, _, _ in results) else 0


if __name__ == "__main__":
    sys.exit(main())
