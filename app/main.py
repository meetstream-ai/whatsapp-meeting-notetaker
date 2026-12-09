"""The web server: webhooks from MeetStream and Meta, and the retry loop."""

import asyncio
import logging
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI
from starlette.middleware.sessions import SessionMiddleware

from app.config import Settings
from app.crypto import KeyBox
from app.db import DB
from app.meetstream import MeetStream
from app.pipeline import Notetaker
from app import scheduler
from app.retry import run_loop
from app.routes import calendar, meetstream_webhook, web, whatsapp_webhook
from app.whatsapp import WhatsApp


class _Sessions:
    """A signed sign-in cookie. Settings are read on first use, so importing this
    module does not need the environment."""

    def __init__(self, app, settings: Settings | None):
        self._app, self._settings, self._inner = app, settings, None

    async def __call__(self, scope, receive, send):
        if self._inner is None:
            s = self._settings or Settings()
            self._inner = SessionMiddleware(
                self._app,
                secret_key=s.session_secret.get_secret_value(),
                session_cookie="notetaker_session",
                max_age=7 * 24 * 3600,
                same_site="lax",
                https_only=s.public_base_url.startswith("https://"),
            )
        await self._inner(scope, receive, send)


def create_app(settings: Settings | None = None, http: httpx.AsyncClient | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        s = settings or Settings()
        client = http or httpx.AsyncClient(timeout=30)
        db, loops = None, []
        try:  # clean up on shutdown and when start-up fails partway
            db = DB(s.database_path)
            whatsapp = WhatsApp(
                s.meta_access_token.get_secret_value(), s.meta_phone_number_id, s.meta_graph_url, s.template_language, client
            )
            keybox = KeyBox(s.encryption_key.get_secret_value())
            meetstream = MeetStream(s.meetstream_api_key.get_secret_value(), s.meetstream_base_url, client)
            notetaker = Notetaker(s, db, meetstream, whatsapp, keybox, client)
            owner = "".join(c for c in s.owner_whatsapp_number if c.isdigit())
            if owner:
                db.confirm_number(owner)
            app.state.settings, app.state.db, app.state.whatsapp = s, db, whatsapp
            app.state.notetaker, app.state.keybox = notetaker, keybox
            app.state.meetstream, app.state.http = meetstream, client
            app.state.calendar_locks = {provider: asyncio.Lock() for provider in calendar.PROVIDERS}
            app.state.calendar_connecting = {}
            if s.retry_loop:
                loops.append(asyncio.create_task(run_loop(notetaker)))
            if s.scheduler_loop:
                loops.append(asyncio.create_task(scheduler.run_loop(s, db, meetstream)))
            yield
        finally:
            for loop in loops:
                loop.cancel()
            await asyncio.gather(*loops, return_exceptions=True)  # let them finish before closing what they use
            if db:
                db.close()
            if http is None:  # a client passed in belongs to the caller
                await client.aclose()

    app = FastAPI(title="WhatsApp Notetaker", lifespan=lifespan)
    app.add_middleware(_Sessions, settings=settings)
    app.include_router(meetstream_webhook.router)
    app.include_router(whatsapp_webhook.router)
    app.include_router(web.router)
    app.include_router(calendar.router)

    @app.get("/health")
    async def health() -> dict:
        return {"ok": True}

    return app


logging.basicConfig(level=logging.INFO)
app = create_app()
