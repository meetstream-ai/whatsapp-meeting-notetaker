import asyncio
import json

import httpx
import pytest
import respx

from app.config import Settings
from pydantic import SecretStr

from app.check import FAIL, OK, WARN, run_checks
from conftest import MS

GRAPH = "https://graph.facebook.com/v23.0"


@pytest.fixture
def services():
    with respx.mock(assert_all_called=False) as mock:
        mock.get(f"{MS}/billing/balance").mock(return_value=httpx.Response(200, json={"balance": 10}))
        mock.get(f"{GRAPH}/123").mock(
            return_value=httpx.Response(200, json={"display_phone_number": "+1 555-000-2222", "verified_name": "Notes"})
        )
        mock.get("https://testserver/health").mock(return_value=httpx.Response(200, json={"ok": True}))
        yield mock


def check(settings, create=False) -> dict[str, tuple[str, str]]:
    async def go():
        async with httpx.AsyncClient() as http:
            return await run_checks(settings, http, create)

    return {name: (status, detail) for status, name, detail in asyncio.run(go())}


def test_all_good(settings, services):
    results = check(settings)
    assert results["MeetStream API key"][0] == OK
    assert results["WhatsApp number"][0] == OK
    assert results["Public address"][0] == OK
    assert "HTTPS" not in results
    assert results["Templates"][0] == WARN  # no META_WABA_ID


def test_bad_meetstream_key(settings, services):
    services.get(f"{MS}/billing/balance").mock(return_value=httpx.Response(401, json={}))
    assert check(settings)["MeetStream API key"][0] == FAIL


def test_number_mismatch(settings, services):
    services.get(f"{GRAPH}/123").mock(return_value=httpx.Response(200, json={"display_phone_number": "+1 555 999 0000"}))
    status, detail = check(settings)["WhatsApp number"]
    assert status == FAIL and "NOTETAKER_NUMBER" in detail


def test_template_status_reported(settings, services):
    settings.meta_waba_id = "waba1"
    services.get(f"{GRAPH}/waba1/message_templates").mock(
        return_value=httpx.Response(200, json={"data": [
            {"name": "notes_ready", "language": "en", "status": "APPROVED", "category": "UTILITY"},
            {"name": "notes_error", "language": "en", "status": "PENDING", "category": "UTILITY"},
        ]})
    )
    results = check(settings)
    assert results["Template notes_ready"][0] == OK
    assert results["Template notes_error"] == (WARN, "PENDING")


def test_missing_template_created_only_when_asked(settings, services):
    settings.meta_waba_id = "waba1"
    services.get(f"{GRAPH}/waba1/message_templates").mock(return_value=httpx.Response(200, json={"data": []}))
    create = services.post(f"{GRAPH}/waba1/message_templates").mock(
        return_value=httpx.Response(200, json={"id": "t1", "status": "PENDING"})
    )
    assert check(settings)["Template notes_ready"][0] == FAIL
    assert create.call_count == 0

    results = check(settings, create=True)
    assert results["Template notes_ready"] == (WARN, "submitted for approval (PENDING)")
    sent = [json.loads(c.request.content) for c in create.calls]
    ready = next(t for t in sent if t["name"] == "notes_ready")
    assert ready["category"] == "UTILITY"
    assert ready["components"][1]["buttons"][0]["type"] == "QUICK_REPLY"
    assert all(t["components"][0]["example"]["body_text"] for t in sent)


def test_bad_encryption_key(settings, services):
    settings.encryption_key = type(settings.encryption_key)("not-a-key")
    assert check(settings)["Encryption key"][0] == FAIL


def test_missing_meetstream_key_says_not_set(settings, services):
    settings.meetstream_api_key = SecretStr("")
    status, detail = check(settings)["MeetStream API key"]
    assert status == FAIL and "not set" in detail


@pytest.mark.parametrize("field, value", [("session_secret", "short"), ("public_base_url", "http://example.com")])
def test_unsafe_settings_refused_at_startup(settings, field, value):
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        Settings(**{**settings.model_dump(), field: value})


def test_http_allowed_on_this_machine(settings):
    assert Settings(**{**settings.model_dump(), "public_base_url": "http://localhost:8000"})


def test_other_page_on_the_address_is_not_this_app(settings, services):
    services.get("https://testserver/health").mock(return_value=httpx.Response(200, text="<html>ngrok</html>"))
    assert check(settings)["Public address"][0] == WARN


def test_template_submit_timeout_keeps_the_report(settings, services):
    settings.meta_waba_id = "waba1"
    services.get(f"{GRAPH}/waba1/message_templates").mock(return_value=httpx.Response(200, json={"data": []}))
    services.post(f"{GRAPH}/waba1/message_templates").mock(side_effect=httpx.ReadTimeout("slow"))
    results = check(settings, create=True)
    assert results["Template notes_ready"][0] == FAIL and results["WhatsApp number"][0] == OK


def test_plain_http_graph_url_refused(settings):
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        Settings(**{**settings.model_dump(), "meta_graph_url": "http://graph.facebook.com/v23.0"})


def test_plain_http_meetstream_url_refused(settings):
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        Settings(**{**settings.model_dump(), "meetstream_base_url": "http://api.meetstream.ai/api/v1"})


@pytest.mark.parametrize("field", ["session_secret", "meta_app_secret", "meetstream_webhook_secret", "meta_verify_token"])
def test_comment_read_as_secret_refused(settings, field):
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        Settings(**{**settings.model_dump(), field: "               # random, at least 32 characters; signs the cookie"})


def test_templates_on_a_later_page_are_found(settings, services):
    settings.meta_waba_id = "waba1"
    later = f"{GRAPH}/waba1/message_templates?after=page2"
    services.get(later).mock(return_value=httpx.Response(200, json={"data": [
        {"name": "notes_error", "language": "en", "status": "APPROVED"},
    ]}))
    services.get(f"{GRAPH}/waba1/message_templates").mock(return_value=httpx.Response(200, json={
        "data": [{"name": "notes_ready", "language": "en", "status": "APPROVED"}], "paging": {"next": later},
    }))
    results = check(settings, create=True)
    assert results["Template notes_ready"][0] == OK and results["Template notes_error"][0] == OK
