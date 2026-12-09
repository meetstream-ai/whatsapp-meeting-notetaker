import asyncio

import httpx
import pytest
import respx

from app.errors import PermanentError, TemporaryError
from app.whatsapp import WhatsApp

URL = "https://graph.test/v1/123/messages"


@pytest.mark.parametrize("code,error", [(131005, TemporaryError), (190, TemporaryError), (100, PermanentError)])
def test_token_problems_are_retried(code, error):
    async def send():
        async with httpx.AsyncClient() as http:
            await WhatsApp("t", "123", "https://graph.test/v1", "en", http).send_text("1", "hi")

    with respx.mock:
        respx.post(URL).mock(return_value=httpx.Response(403, json={"error": {"code": code}}))
        with pytest.raises(error):
            asyncio.run(send())


@pytest.mark.parametrize("reply", [httpx.Response(200, text="ok"), httpx.Response(200, json=[]),
                                   httpx.Response(200, json={"messages": "x"})])
def test_odd_success_reply_still_counts_as_sent(reply):
    async def send():
        async with httpx.AsyncClient() as http:
            return await WhatsApp("t", "123", "https://graph.test/v1", "en", http).send_text("1", "hi")

    with respx.mock:
        respx.post(URL).mock(return_value=reply)
        assert asyncio.run(send()) == ""


def test_odd_error_reply_is_still_classified():
    async def send():
        async with httpx.AsyncClient() as http:
            await WhatsApp("t", "123", "https://graph.test/v1", "en", http).send_text("1", "hi")

    with respx.mock:
        respx.post(URL).mock(return_value=httpx.Response(400, json={"error": "bad"}))
        with pytest.raises(PermanentError):
            asyncio.run(send())


def test_redirect_is_not_a_send():
    async def send():
        async with httpx.AsyncClient() as http:
            await WhatsApp("t", "123", "https://graph.test/v1", "en", http).send_text("1", "hi")

    with respx.mock:
        respx.post(URL).mock(return_value=httpx.Response(307, headers={"Location": "https://elsewhere"}))
        with pytest.raises(PermanentError):
            asyncio.run(send())
