"""Sign-up codes, one-time sign-in links and team invite codes."""

import hashlib
import re
import secrets
import sqlite3

from app.db import DB

# No 0/O or 1/I, so a code read off a screen is typed right.
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
JOIN = re.compile(r"\bJOIN\s+([A-Z0-9]{6})\b", re.IGNORECASE)


def random_code(length: int = 6) -> str:
    return "".join(secrets.choice(ALPHABET) for _ in range(length))


def new_signup_code(db: DB) -> str:
    for _ in range(5):  # a clash with an old code is rare; draw again
        code = random_code()
        try:
            db.add_code(code)
            return code
        except sqlite3.IntegrityError:
            continue
    raise RuntimeError("could not find a free sign-up code")


def code_in(text: str) -> str | None:
    found = JOIN.search(text or "")
    return found.group(1).upper() if found else None


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def new_login_link(db: DB, base_url: str, user_id: int) -> str:
    """A link that signs the user in once, within 15 minutes. Only its hash is stored."""
    token = secrets.token_urlsafe(32)
    db.add_login(hash_token(token), user_id)
    return f"{base_url.rstrip('/')}/login/{token}"
