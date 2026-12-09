"""Settings, read from the environment or a .env file. Secrets are never printed."""

from urllib.parse import urlparse

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # MeetStream
    meetstream_api_key: SecretStr
    meetstream_webhook_secret: SecretStr
    meetstream_base_url: str = "https://api.meetstream.ai/api/v1"
    bot_name: str = "WhatsApp Notetaker"
    # Posted in the meeting chat when the bot joins (Zoom, Google Meet, Teams).
    bot_message: str = (
        "Hi, I'm a notetaker. I'm recording this meeting to send notes to a participant on WhatsApp. "
        "If you don't want that, remove me from the participants list."
    )

    # WhatsApp Business Cloud API (Meta)
    meta_access_token: SecretStr
    meta_phone_number_id: str
    meta_app_secret: SecretStr
    meta_verify_token: SecretStr
    meta_graph_url: str = "https://graph.facebook.com/v23.0"
    meta_waba_id: str = ""  # WhatsApp Business Account ID; only for checking and creating templates
    template_language: str = "en"
    notes_ready_template: str = "notes_ready"
    notes_error_template: str = "notes_error"
    whatsapp_message_limit: int = 4000

    # The notetaker's own WhatsApp number, digits only: used for wa.me links on the sign-up page
    notetaker_number: str

    # Optional: a number confirmed at start-up without the sign-up code (digits, country code)
    owner_whatsapp_number: str = ""

    # Default AI service for users who have not set their own:
    # openai, anthropic, gemini or openai_compatible. Leave the key empty for no default.
    ai_provider: str = "openai"
    ai_api_key: SecretStr = SecretStr("")
    ai_model: str = ""
    ai_base_url: str = ""  # only for openai_compatible

    # Web pages
    public_base_url: str  # e.g. https://abc.ngrok.app, used in sign-in links
    session_secret: SecretStr  # signs the sign-in cookie
    encryption_key: SecretStr  # Fernet key that encrypts users' AI keys
    # Let users point an OpenAI-compatible service at private addresses (http:// only for those)
    # (for example Ollama on this machine). Leave off when others can sign up.
    allow_private_ai_urls: bool = False

    # Calendars (Stage 3). Your own Google and Microsoft apps; leave empty to hide that button.
    # Redirect addresses to register: <PUBLIC_BASE_URL>/calendar/callback/google and .../outlook
    google_client_id: str = ""
    google_client_secret: SecretStr = SecretStr("")
    microsoft_client_id: str = ""
    microsoft_client_secret: SecretStr = SecretStr("")
    scheduler_loop: bool = True
    scheduler_every_seconds: int = 300

    database_path: str = "notetaker.db"
    timezone: str = "UTC"  # used to show meeting times
    retry_loop: bool = True

    @field_validator("session_secret", "meetstream_webhook_secret", "meta_app_secret", "meta_verify_token")
    @classmethod
    def _not_a_comment(cls, v: SecretStr) -> SecretStr:
        # docker --env-file keeps "KEY=   # note" as the value: a public, guessable secret
        if v.get_secret_value().lstrip().startswith("#"):
            raise ValueError("looks like a comment, not a secret; put comments on their own line in .env")
        return v

    @field_validator("session_secret")
    @classmethod
    def _long_session_secret(cls, v: SecretStr) -> SecretStr:
        if len(v.get_secret_value()) < 32:  # a short or blank secret lets anyone forge the sign-in cookie
            raise ValueError("must be a random string of at least 32 characters")
        return v

    @field_validator("meta_graph_url", "meetstream_base_url")
    @classmethod
    def _https_graph_url(cls, v: str) -> str:
        if not v.startswith("https://"):  # the API key or token travels with every request
            raise ValueError("must start with https://")
        return v

    @field_validator("public_base_url")
    @classmethod
    def _https_base_url(cls, v: str) -> str:
        url = urlparse(v)
        if url.scheme != "https" and url.hostname not in ("localhost", "127.0.0.1"):
            raise ValueError("must start with https:// (sign-in links carry a token)")
        return v
