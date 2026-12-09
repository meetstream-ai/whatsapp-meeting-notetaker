import hashlib
import hmac
import itertools
import json

import httpx
from cryptography.fernet import Fernet
import pytest
import respx
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app

OWNER = "15550001111"
MS = "https://api.meetstream.ai/api/v1"
WA_URL = "https://graph.facebook.com/v23.0/123/messages"
AI_URL = "https://api.openai.com/v1/chat/completions"

NOTES = {
    "summary": "The team agreed the launch plan.",
    "key_decisions": ["Ship on Friday"],
    "discussion_points": ["Launch timing"],
    "action_items": ["Asha writes the release notes by Thursday"],
}


@pytest.fixture
def settings(tmp_path):
    return Settings(
        _env_file=None,
        meetstream_api_key="ms-key",
        meetstream_webhook_secret="ms-secret",
        meta_access_token="meta-token",
        meta_phone_number_id="123",
        meta_app_secret="app-secret",
        meta_verify_token="verify-me",
        owner_whatsapp_number="+1 555 000 1111",
        notetaker_number="15550002222",
        public_base_url="https://testserver",
        session_secret="session-secret-at-least-32-characters",
        encryption_key=Fernet.generate_key().decode(),
        ai_provider="openai",
        ai_api_key="ai-key",
        ai_model="test-model",
        database_path=str(tmp_path / "test.db"),
        retry_loop=False,
        scheduler_loop=False,
        google_client_id="g-client",
        google_client_secret="g-secret",
        microsoft_client_id="m-client",
        microsoft_client_secret="m-secret",
    )


class Env:
    """The app under test plus mocked MeetStream, WhatsApp and AI services."""

    def __init__(self, client: TestClient, mock: respx.MockRouter):
        self.client, self.mock = client, mock
        self.state = client.app.state
        ids = itertools.count(1)
        self.wa = mock.post(WA_URL).mock(
            side_effect=lambda req: httpx.Response(200, json={"messages": [{"id": f"wamid.{next(ids)}"}]})
        )
        self.create_bot = mock.post(f"{MS}/bots/create_bot").mock(return_value=httpx.Response(201, json={"bot_id": "bot1"}))
        self.transcript = mock.get(f"{MS}/bots/bot1/get_transcript").mock(
            return_value=httpx.Response(200, json=[{"speaker": "Asha", "transcript": "Let's ship on Friday."}])
        )
        self.ai = mock.post(AI_URL).mock(
            return_value=httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(NOTES)}}]})
        )

    # --- sending webhooks into the app --------------------------------------

    def meetstream(self, payload: dict, secret: str = "ms-secret"):
        body = json.dumps(payload).encode()
        sig = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
        return self.client.post(
            "/webhooks/meetstream", content=body, headers={"X-MeetStream-Signature": sig, "Content-Type": "application/json"}
        )

    def whatsapp(self, messages=(), statuses=(), secret: str = "app-secret"):
        payload = {"entry": [{"changes": [{"value": {"messages": list(messages), "statuses": list(statuses)}}]}]}
        body = json.dumps(payload).encode()
        sig = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
        return self.client.post(
            "/webhooks/whatsapp", content=body, headers={"X-Hub-Signature-256": sig, "Content-Type": "application/json"}
        )

    _msg_ids = itertools.count(1)

    def text(self, body: str, sender: str = OWNER):
        return self.whatsapp([{"from": sender, "id": f"in.{next(self._msg_ids)}", "type": "text", "text": {"body": body}}])

    def tap(self, payload: str, sender: str = OWNER):
        return self.whatsapp(
            [{"from": sender, "id": f"in.{next(self._msg_ids)}", "type": "button", "button": {"payload": payload}}]
        )

    # --- helpers ------------------------------------------------------------

    def sent(self) -> list[dict]:
        """Messages WhatsApp accepted."""
        return [json.loads(c.request.content) for c in self.wa.calls if c.response.status_code < 400]

    def meeting(self) -> dict:
        return self.state.db._one("SELECT * FROM meetings")

    def event(self, name: str, **extra):
        meeting = self.meeting()
        payload = {"bot_event": name, "event": name, "bot_id": meeting["bot_id"],
                   "custom_attributes": {"meeting_id": meeting["id"], "user_id": str(meeting["user_id"])}, **extra}
        return self.meetstream(payload)

    def close_window(self):
        self.state.db._run("UPDATE users SET last_inbound_at = '2000-01-01T00:00:00+00:00'")

    def run_due(self):
        self.client.portal.call(self.state.notetaker.run_due)


@pytest.fixture
def env(settings):
    with respx.mock(assert_all_called=False) as mock:
        app = create_app(settings, http=httpx.AsyncClient())
        with TestClient(app, base_url="https://testserver") as client:
            yield Env(client, mock)
