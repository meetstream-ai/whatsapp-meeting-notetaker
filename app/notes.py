"""Transcript in, meeting notes out, and the notes laid out as WhatsApp messages."""

import json
from urllib.parse import urlparse

import httpx

from app.errors import PermanentError, TemporaryError

SYSTEM = """You write meeting notes from a transcript. Use only what was said.
Never invent an owner, a date, a reason or a decision; give an owner or a due
date only when the transcript says it, and otherwise leave it empty.
Write the notes in the language most of the meeting was spoken in.
Reply with a JSON object and nothing else:
{"summary": "a short paragraph: why the meeting happened, the main topics and the outcome",
 "key_decisions": ["each decision that was explicitly made"],
 "discussion_points": ["each main topic discussed, with the gist of what was said"],
 "action_items": [{"task": "what will be done", "owner": "who, or empty", "due": "when, or empty"}]}
Use an empty list when nothing fits a part."""

PARTS = [
    ("key_decisions", "Key decisions"),
    ("discussion_points", "Discussion points"),
    ("action_items", "Action items"),
]


def transcript_text(segments: list[dict]) -> str:
    return "\n".join(f"{s['speaker']}: {s['text']}" for s in segments)


def parse_notes(reply: str) -> dict:
    """The notes from a model's reply. A malformed reply is a temporary failure:
    asking again usually works."""
    if not isinstance(reply, str):
        raise TemporaryError("the AI reply was not text")
    start, end = reply.find("{"), reply.rfind("}")
    try:
        data = json.loads(reply[start : end + 1]) if start != -1 else None
    except ValueError:
        data = None
    if not isinstance(data, dict) or not isinstance(data.get("summary"), str):
        raise TemporaryError("the AI reply was not valid notes JSON")
    notes = {"summary": data["summary"].strip()}
    for key, _ in PARTS:
        items = data.get(key, [])
        if not isinstance(items, list):
            raise TemporaryError(f"the AI reply has no list for {key}")
        if key == "action_items":
            notes[key] = [a for a in (action_item(i) for i in items) if a["task"]]
        else:
            notes[key] = [str(i).strip() for i in items if str(i).strip()]
    return notes


def action_item(item) -> dict:
    """{"task", "owner", "due"}, from the model's object or a plain string."""
    if isinstance(item, dict):
        return {k: str(item.get(k) or "").strip() for k in ("task", "owner", "due")}
    return {"task": str(item).strip(), "owner": "", "due": ""}


def action_line(item) -> str:
    a = action_item(item)
    details = ", ".join(filter(None, [a["owner"], f"due {a['due']}" if a["due"] else ""]))
    return f"{a['task']} ({details})" if details else a["task"]


def _http_error(provider: str, resp: httpx.Response) -> Exception:
    if resp.status_code in (408, 409, 429) or resp.status_code >= 500:
        return TemporaryError(f"{provider}: HTTP {resp.status_code}")
    return PermanentError(f"the AI service ({provider}) refused the request (HTTP {resp.status_code}); check the API key and model")


GROK_URL = "https://api.x.ai/v1"  # xAI's API takes OpenAI's chat format


class NoteWriter:
    """Calls the chosen AI service over its HTTP API."""

    def __init__(self, provider: str, api_key: str, model: str, base_url: str, http: httpx.AsyncClient,
                 pin: str | None = None):
        if provider not in ("openai", "anthropic", "gemini", "grok", "openai_compatible"):
            raise ValueError(f"unknown AI provider: {provider}")
        self.provider, self._key, self._model, self._http = provider, api_key, model, http
        self._base = (base_url or "https://api.openai.com/v1").rstrip("/")
        self._pin = pin  # OpenAI-compatible: the checked IP to connect to

    async def write(self, segments: list[dict]) -> dict:
        prompt = f"Transcript:\n{transcript_text(segments)}"
        try:
            # Grok and OpenAI-compatible services take OpenAI's request format.
            method = "_openai" if self.provider in ("openai", "grok", "openai_compatible") else f"_{self.provider}"
            reply = await getattr(self, method)(prompt)
        except httpx.HTTPError as exc:
            raise TemporaryError(f"{self.provider}: {type(exc).__name__}") from exc
        except (KeyError, IndexError, TypeError, ValueError, AttributeError) as exc:  # a reply not in the documented shape
            raise TemporaryError(f"{self.provider}: unreadable reply ({type(exc).__name__})") from exc
        return parse_notes(reply)

    async def _openai(self, prompt: str) -> str:
        base = {"openai_compatible": self._base, "grok": GROK_URL}.get(self.provider, "https://api.openai.com/v1")
        url, headers, extensions = f"{base}/chat/completions", {"Authorization": f"Bearer {self._key}"}, {}
        if self.provider == "openai_compatible" and self._pin:
            # Connect to the IP that was checked; TLS still verifies the certificate for the real name.
            parts = urlparse(url)
            ip = f"[{self._pin}]" if ":" in self._pin else self._pin
            url = parts._replace(netloc=f"{ip}:{parts.port}" if parts.port else ip).geturl()
            headers["Host"] = f"{parts.hostname}:{parts.port}" if parts.port else parts.hostname
            extensions = {"sni_hostname": parts.hostname}
        if extensions:
            # Own connection: the shared pool is keyed by IP, and could reuse one verified for another name.
            async with httpx.AsyncClient() as client:
                resp = await self._post_openai(client, url, headers, extensions, prompt)
        else:
            resp = await self._post_openai(self._http, url, headers, extensions, prompt)
        if resp.status_code >= 400:
            raise _http_error(self.provider, resp)
        return resp.json()["choices"][0]["message"]["content"] or ""

    async def _post_openai(self, client: httpx.AsyncClient, url: str, headers: dict, extensions: dict, prompt: str):
        return await client.post(
            url,
            headers=headers,
            extensions=extensions,
            json={
                "model": self._model,
                "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}],
                "response_format": {"type": "json_object"},
            },
            timeout=120,
        )

    async def _anthropic(self, prompt: str) -> str:
        resp = await self._http.post(
            "https://api.anthropic.com/v1/messages",
            headers={"x-api-key": self._key, "anthropic-version": "2023-06-01"},
            json={
                "model": self._model,
                "max_tokens": 4096,
                "system": SYSTEM,
                "messages": [{"role": "user", "content": prompt}],
            },
            timeout=120,
        )
        if resp.status_code >= 400:
            raise _http_error(self.provider, resp)
        return "".join(b.get("text", "") for b in resp.json().get("content", []) if b.get("type") == "text")

    async def _gemini(self, prompt: str) -> str:
        resp = await self._http.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{self._model}:generateContent",
            headers={"x-goog-api-key": self._key},
            json={
                "systemInstruction": {"parts": [{"text": SYSTEM}]},
                "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                "generationConfig": {"responseMimeType": "application/json"},
            },
            timeout=120,
        )
        if resp.status_code >= 400:
            raise _http_error(self.provider, resp)
        candidates = resp.json().get("candidates") or [{}]
        return "".join(p.get("text", "") for p in (candidates[0].get("content") or {}).get("parts", []))


def format_notes(notes: dict, title: str, when: str) -> list[str]:
    """The notes as WhatsApp text, one string per section."""
    header = f"*Meeting notes: {title}*\n_{when}_"
    if notes.get("attendees"):
        header += "\nAttendees: " + ", ".join(notes["attendees"])
    sections = [header, f"*Summary*\n{notes['summary'] or 'None recorded.'}"]
    for key, heading in PARTS:
        items = [action_line(i) for i in notes[key]] if key == "action_items" else notes[key]
        lines = [f"• {item}" for item in items] or ["None recorded."]
        sections.append(f"*{heading}*\n" + "\n".join(lines))
    return sections


def split_messages(sections: list[str], limit: int) -> list[str]:
    """Join sections into as few messages as fit under the limit, breaking at
    section boundaries, then lines, then characters. Parts are numbered "(1/3)"."""
    room = limit - 10  # space for the "(1/3) " prefix
    pieces: list[str] = []
    for section in sections:
        if len(section) <= room:
            pieces.append(section)
            continue
        for line in section.split("\n"):
            pieces += [line[i : i + room] for i in range(0, len(line), room)] or [""]
    messages: list[str] = []
    for piece in pieces:
        joiner = "\n\n" if piece in sections else "\n"
        if messages and len(messages[-1]) + len(joiner) + len(piece) <= room:
            messages[-1] += joiner + piece
        else:
            messages.append(piece)
    if len(messages) > 1:
        messages = [f"({i}/{len(messages)}) {m}" for i, m in enumerate(messages, 1)]
    return messages
