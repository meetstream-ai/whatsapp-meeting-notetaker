"""SQLite storage. Every query the app runs lives here."""

import json
import sqlite3
import threading
from datetime import UTC, datetime, timedelta

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    number TEXT UNIQUE NOT NULL,          -- digits only, with country code
    last_inbound_at TEXT,                 -- last message from them: opens the 24-hour window
    opted_in_at TEXT                      -- set when they confirmed their number
);
CREATE TABLE IF NOT EXISTS teams (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    invite_code TEXT UNIQUE NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS confirm_codes (
    code TEXT PRIMARY KEY,
    expires_at TEXT NOT NULL,
    used_at TEXT
);
CREATE TABLE IF NOT EXISTS calendar_accounts (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    provider TEXT NOT NULL,               -- google or outlook
    account_id TEXT NOT NULL,             -- the account's email, proven by the provider's sign-in
    connected_at TEXT NOT NULL,
    UNIQUE (provider, account_id)
);
CREATE TABLE IF NOT EXISTS login_links (
    token_hash TEXT PRIMARY KEY,          -- only the hash is stored
    user_id INTEGER NOT NULL REFERENCES users(id),
    expires_at TEXT NOT NULL,
    used_at TEXT
);
CREATE TABLE IF NOT EXISTS meetings (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    link TEXT NOT NULL,
    platform TEXT NOT NULL,
    created_at TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    bot_id TEXT UNIQUE,
    -- link: create_bot -> in_call -> writing_notes -> done
    -- calendar: scheduled -> transcribe -> writing_notes -> done
    -- or failed, or cancelled
    state TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    next_attempt_at TEXT,
    first_failure_at TEXT,
    last_error TEXT
);
CREATE TABLE IF NOT EXISTS notes (
    meeting_id TEXT PRIMARY KEY REFERENCES meetings(id),
    content TEXT NOT NULL,                -- JSON: summary, key_decisions, discussion_points, action_items
    expires_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS deliveries (
    id INTEGER PRIMARY KEY,
    meeting_id TEXT NOT NULL REFERENCES meetings(id),
    user_id INTEGER NOT NULL REFERENCES users(id),
    kind TEXT NOT NULL,                   -- notes or error
    reason TEXT,                          -- for errors: shown to the user
    -- pending -> waiting_for_tap -> pending -> sent; or failed, expired
    state TEXT NOT NULL,
    parts_sent INTEGER NOT NULL DEFAULT 0,
    attempts INTEGER NOT NULL DEFAULT 0,
    next_attempt_at TEXT,
    first_failure_at TEXT,
    last_error TEXT,
    UNIQUE (meeting_id, user_id, kind)
);
CREATE TABLE IF NOT EXISTS sent_messages (
    wamid TEXT PRIMARY KEY,               -- WhatsApp message id, to match delivery statuses
    delivery_id INTEGER NOT NULL REFERENCES deliveries(id)
);
CREATE TABLE IF NOT EXISTS processed_events (
    key TEXT PRIMARY KEY,
    at TEXT NOT NULL
);
"""

# Columns added to users in Stage 2; added to an existing Stage 1 database on start-up.
USER_COLUMNS = {
    "email": "TEXT",                      # from the user's connected calendar (Stage 3)
    "ai_provider": "TEXT",
    "ai_model": "TEXT",
    "ai_base_url": "TEXT",
    "ai_key_enc": "TEXT",                 # encrypted with ENCRYPTION_KEY
    "share_rule": "TEXT NOT NULL DEFAULT 'only_me'",  # only_me, me_and_teammates or my_group
    "team_id": "INTEGER REFERENCES teams(id)",
    "join_rule": "TEXT NOT NULL DEFAULT 'all'",  # calendar meetings: all, hosted or off (Stage 3)
    "wa_group_request": "TEXT",           # the notes group being created: its request id or subject
    "wa_group_id": "TEXT",                # the notes group, once WhatsApp has created it
    "wa_group_link": "TEXT",              # its invite link
}
# Columns added to meetings in Stage 3.
MEETING_COLUMNS = {
    "source": "TEXT NOT NULL DEFAULT 'link'",  # link or calendar
    "title": "TEXT",
    "event_id": "TEXT",
    "start_time": "TEXT",
    "create_started": "INTEGER NOT NULL DEFAULT 0",
}
DELIVERY_COLUMNS = {
    "resends": "INTEGER NOT NULL DEFAULT 0",
    "resend_pending": "INTEGER NOT NULL DEFAULT 0",
    "send_generation": "INTEGER NOT NULL DEFAULT 0",
}
SENT_MESSAGE_COLUMNS = {"send_generation": "INTEGER NOT NULL DEFAULT 0"}

NOTES_KEPT_FOR = timedelta(days=7)
CODE_VALID_FOR = timedelta(minutes=10)
LOGIN_VALID_FOR = timedelta(minutes=15)


def now() -> datetime:
    return datetime.now(UTC)


def iso(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat(timespec="seconds")


def parse(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def utc(value: str) -> str:
    """A calendar start time in the same UTC form as iso(), so text comparisons work."""
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return value
    return iso(moment if moment.tzinfo else moment.replace(tzinfo=UTC))


class DB:
    def __init__(self, path: str):
        self._conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._lock = threading.Lock()
        with self._lock:
            self._conn.executescript(SCHEMA)
            for table, columns in (
                ("users", USER_COLUMNS), ("meetings", MEETING_COLUMNS),
                ("deliveries", DELIVERY_COLUMNS), ("sent_messages", SENT_MESSAGE_COLUMNS),
            ):
                have = {r[1] for r in self._conn.execute(f"PRAGMA table_info({table})")}
                for column, kind in columns.items():
                    if column not in have:
                        self._conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")
                        if column == "create_started":
                            self._conn.execute("UPDATE meetings SET create_started = 1 WHERE state = 'create_bot'")

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def _run(self, sql: str, args: tuple = ()) -> sqlite3.Cursor:
        with self._lock:
            return self._conn.execute(sql, args)

    def _one(self, sql: str, args: tuple = ()) -> dict | None:
        row = self._run(sql, args).fetchone()
        return dict(row) if row else None

    def _all(self, sql: str, args: tuple = ()) -> list[dict]:
        return [dict(r) for r in self._run(sql, args).fetchall()]

    # --- events seen before -------------------------------------------------

    def seen(self, key: str) -> bool:
        return bool(self._one("SELECT 1 FROM processed_events WHERE key = ?", (key,)))

    def keys_starting(self, prefix: str) -> list[str]:
        return [r["key"] for r in self._all("SELECT key FROM processed_events WHERE substr(key, 1, length(?)) = ?", (prefix, prefix))]

    def forget(self, key: str) -> None:
        self._run("DELETE FROM processed_events WHERE key = ?", (key,))

    def first_time(self, key: str) -> bool:
        """Record an event key; False if it was already recorded."""
        cur = self._run("INSERT OR IGNORE INTO processed_events (key, at) VALUES (?, ?)", (key, iso(now())))
        return cur.rowcount == 1

    # --- users --------------------------------------------------------------

    def user_by_number(self, number: str) -> dict | None:
        return self._one("SELECT * FROM users WHERE number = ?", (number,))

    def user(self, user_id: int) -> dict:
        return self._one("SELECT * FROM users WHERE id = ?", (user_id,))

    def touch_inbound(self, user_id: int, at: datetime | None) -> None:
        """Record the user's latest message (a late, older one does not move it back); None clears it."""
        if at is None:
            self._run("UPDATE users SET last_inbound_at = NULL WHERE id = ?", (user_id,))
        else:
            self._run(
                "UPDATE users SET last_inbound_at = ? WHERE id = ? AND (last_inbound_at IS NULL OR last_inbound_at < ?)",
                (iso(at), user_id, iso(at)),
            )

    def user_by_group_request(self, request_id: str, subject: str) -> dict | None:
        return self._one("SELECT * FROM users WHERE wa_group_request IN (?, ?)", (request_id or None, subject or None))

    def swap_group_request(self, user_id: int, old: str, new: str | None) -> None:
        """Change a pending group request, unless WhatsApp's answer has already settled it."""
        self._run("UPDATE users SET wa_group_request = ? WHERE id = ? AND wa_group_request = ?", (new, user_id, old))

    def user_by_group(self, group_id: str) -> dict | None:
        return self._one("SELECT * FROM users WHERE wa_group_id = ?", (group_id,))

    def set_user(self, user_id: int, **fields) -> None:
        cols = ", ".join(f"{k} = ?" for k in fields)
        self._run(f"UPDATE users SET {cols} WHERE id = ?", (*fields.values(), user_id))

    def teammates_with_emails(self, team_id: int, emails: set[str], except_user: int) -> list[dict]:
        """Confirmed members of the team with a connected calendar account whose email is in `emails`."""
        members = self._all(
            "SELECT DISTINCT u.*, c.account_id AS calendar_email FROM users u"
            " JOIN calendar_accounts c ON c.user_id = u.id"
            " WHERE u.team_id = ? AND u.id != ? AND u.opted_in_at IS NOT NULL",
            (team_id, except_user),
        )
        found: dict[int, dict] = {}
        for m in members:
            if m["calendar_email"].lower() in emails:
                found[m["id"]] = m
        return list(found.values())

    # --- calendar accounts --------------------------------------------------

    def calendar_owner(self, provider: str, account_id: str) -> int | None:
        row = self._one(
            "SELECT user_id FROM calendar_accounts WHERE provider = ? AND account_id = ?", (provider, account_id.lower())
        )
        return row["user_id"] if row else None

    def add_calendar_account(self, user_id: int, provider: str, account_id: str) -> bool:
        """False when another user holds this account (they connected it first)."""
        self._run(
            "INSERT OR IGNORE INTO calendar_accounts (user_id, provider, account_id, connected_at) VALUES (?, ?, ?, ?)",
            (user_id, provider, account_id.lower(), iso(now())),
        )
        if self.calendar_owner(provider, account_id) != user_id:
            return False
        self._run("UPDATE users SET email = COALESCE(email, ?) WHERE id = ?", (account_id.lower(), user_id))
        return True

    def remove_calendar_account(self, user_id: int, provider: str, account_id: str) -> bool:
        cur = self._run(
            "DELETE FROM calendar_accounts WHERE user_id = ? AND provider = ? AND account_id = ?",
            (user_id, provider, account_id.lower()),
        )
        left = self._one("SELECT account_id FROM calendar_accounts WHERE user_id = ? ORDER BY id LIMIT 1", (user_id,))
        self._run("UPDATE users SET email = ? WHERE id = ?", (left["account_id"] if left else None, user_id))
        return cur.rowcount == 1

    def calendar_accounts(self, user_id: int | None = None) -> list[dict]:
        if user_id is None:
            return self._all(
                "SELECT c.*, u.join_rule FROM calendar_accounts c JOIN users u ON u.id = c.user_id"
                " WHERE u.opted_in_at IS NOT NULL ORDER BY c.id"
            )
        return self._all("SELECT * FROM calendar_accounts WHERE user_id = ? ORDER BY id", (user_id,))

    # --- number confirmation and sign-in -------------------------------------

    def add_code(self, code: str) -> None:
        self._run("INSERT INTO confirm_codes (code, expires_at) VALUES (?, ?)", (code, iso(now() + CODE_VALID_FOR)))

    def confirm_number(self, number: str) -> dict:
        """Create the user if new, and record that they confirmed and opted in."""
        self._run("INSERT OR IGNORE INTO users (number) VALUES (?)", (number,))
        self._run("UPDATE users SET opted_in_at = COALESCE(opted_in_at, ?) WHERE number = ?", (iso(now()), number))
        return self.user_by_number(number)

    def redeem_code(self, message_key: str, code: str, number: str) -> dict | None:
        """In one transaction: record the message, use the code and opt the number in.
        Returns the user, or None for a repeated message or an unusable code. If anything
        fails, nothing is kept, so WhatsApp's redelivery can finish the sign-up."""
        at = iso(now())
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                seen = self._conn.execute("INSERT OR IGNORE INTO processed_events (key, at) VALUES (?, ?)", (message_key, at))
                used = seen.rowcount == 1 and self._conn.execute(
                    "UPDATE confirm_codes SET used_at = ? WHERE code = ? AND used_at IS NULL AND expires_at > ?", (at, code, at)
                ).rowcount == 1
                if used:
                    self._conn.execute("INSERT OR IGNORE INTO users (number) VALUES (?)", (number,))
                    self._conn.execute("UPDATE users SET opted_in_at = COALESCE(opted_in_at, ?) WHERE number = ?", (at, number))
                self._conn.execute("COMMIT")
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
        return self.user_by_number(number) if used else None

    def add_login(self, token_hash: str, user_id: int) -> None:
        self._run(
            "INSERT INTO login_links (token_hash, user_id, expires_at) VALUES (?, ?, ?)",
            (token_hash, user_id, iso(now() + LOGIN_VALID_FOR)),
        )

    def login_valid(self, token_hash: str) -> bool:
        return bool(
            self._one(
                "SELECT 1 FROM login_links WHERE token_hash = ? AND used_at IS NULL AND expires_at > ?",
                (token_hash, iso(now())),
            )
        )

    def use_login(self, token_hash: str) -> int | None:
        """The user id for an unused, unexpired link, marking it used."""
        at = iso(now())
        row = self._one(
            "SELECT user_id FROM login_links WHERE token_hash = ? AND used_at IS NULL AND expires_at > ?",
            (token_hash, at),
        )
        if not row:
            return None
        cur = self._run(
            "UPDATE login_links SET used_at = ? WHERE token_hash = ? AND used_at IS NULL AND expires_at > ?",
            (at, token_hash, at),
        )
        return row["user_id"] if cur.rowcount == 1 else None

    # --- teams --------------------------------------------------------------

    def add_team(self, name: str, invite_code: str) -> int:
        return self._run(
            "INSERT INTO teams (name, invite_code, created_at) VALUES (?, ?, ?)", (name, invite_code, iso(now()))
        ).lastrowid

    def team(self, team_id: int | None) -> dict | None:
        return self._one("SELECT * FROM teams WHERE id = ?", (team_id,)) if team_id else None

    def team_by_code(self, invite_code: str) -> dict | None:
        return self._one("SELECT * FROM teams WHERE invite_code = ?", (invite_code,))

    def team_members(self, team_id: int) -> list[dict]:
        return self._all("SELECT id, number, email FROM users WHERE team_id = ? ORDER BY id", (team_id,))

    # --- meetings -----------------------------------------------------------

    def add_meeting(self, meeting_id: str, user_id: int, link: str, platform: str, key: str) -> dict:
        self._run(
            "INSERT INTO meetings (id, user_id, link, platform, created_at, idempotency_key, state,"
            " next_attempt_at) VALUES (?, ?, ?, ?, ?, ?, 'create_bot', ?)",
            (meeting_id, user_id, link, platform, iso(now()), key, iso(now())),
        )
        return self.meeting(meeting_id)

    def add_calendar_meeting(
        self, meeting_id: str, user_id: int, link: str, platform: str, bot_id: str, title: str, event_id: str, start: str
    ) -> None:
        self._run(
            "INSERT OR IGNORE INTO meetings (id, user_id, link, platform, created_at, idempotency_key, bot_id, state,"
            " source, title, event_id, start_time) VALUES (?, ?, ?, ?, ?, ?, ?, 'scheduled', 'calendar', ?, ?, ?)",
            (meeting_id, user_id, link, platform, iso(now()), meeting_id, bot_id, title, event_id, start and utc(start)),
        )

    def known_bots(self, bot_ids: list[str]) -> bool:
        if not bot_ids:
            return False
        marks = ",".join("?" * len(bot_ids))
        return bool(self._one(f"SELECT 1 FROM meetings WHERE bot_id IN ({marks})", tuple(bot_ids)))

    def follow_moved_event(self, bot_ids: list[str], start_time: str) -> None:
        """MeetStream moved a booked bot with its event: keep the meeting's start in step,
        and take back one given up on as stale."""
        marks = ",".join("?" * len(bot_ids))
        self._run(
            f"UPDATE meetings SET start_time = ?, state = 'scheduled' WHERE bot_id IN ({marks})"
            " AND source = 'calendar' AND state IN ('scheduled', 'cancelled')",
            (utc(start_time), *bot_ids),
        )

    def drop_stale_scheduled(self, before: datetime) -> int:
        """Calendar meetings whose bot never reported back a day after the start
        (the event was cancelled or moved away): stop waiting for them."""
        return self._run(
            "UPDATE meetings SET state = 'cancelled' WHERE state = 'scheduled' AND start_time < ?", (iso(before),)
        ).rowcount

    def active_meetings(self, user_id: int) -> list[dict]:
        """Meetings the user's bot may be in now: link meetings in a call, and
        calendar meetings from 10 minutes before their start to 6 hours after."""
        return self._all(
            "SELECT * FROM meetings WHERE user_id = ? AND bot_id IS NOT NULL AND (state = 'in_call'"
            " OR (state = 'scheduled' AND start_time <= ? AND start_time >= ?)) ORDER BY created_at",
            (user_id, iso(now() + timedelta(minutes=10)), iso(now() - timedelta(hours=6))),
        )

    def pending_bots(self, user_id: int) -> list[dict]:
        """Link meetings whose bot has not been created yet (waiting to retry)."""
        return self._all("SELECT * FROM meetings WHERE user_id = ? AND state = 'create_bot'", (user_id,))

    def upcoming_meetings(self, user_id: int) -> list[dict]:
        return self._all(
            "SELECT * FROM meetings WHERE user_id = ? AND state = 'scheduled' AND start_time > ? ORDER BY start_time",
            (user_id, iso(now())),
        )

    def meeting(self, meeting_id: str) -> dict | None:
        return self._one("SELECT * FROM meetings WHERE id = ?", (meeting_id,))

    def meeting_by_bot(self, bot_id: str) -> dict | None:
        return self._one("SELECT * FROM meetings WHERE bot_id = ?", (bot_id,))

    def set_meeting(self, meeting_id: str, **fields) -> None:
        cols = ", ".join(f"{k} = ?" for k in fields)
        self._run(f"UPDATE meetings SET {cols} WHERE id = ?", (*fields.values(), meeting_id))

    def silent_bots(self, older_than: datetime) -> list[dict]:
        """Bots that may have ended without telling us: link meetings in a call since
        before `older_than`, and calendar meetings that started before it."""
        return self._all(
            "SELECT * FROM meetings WHERE bot_id IS NOT NULL AND ((state = 'in_call' AND created_at <= ?)"
            " OR (state = 'scheduled' AND start_time <> '' AND start_time <= ?))",
            (iso(older_than), iso(older_than)),
        )

    def due_meetings(self) -> list[str]:
        rows = self._all(
            "SELECT id FROM meetings WHERE state IN ('create_bot', 'stop_creating', 'transcribe', 'writing_notes')"
            " AND next_attempt_at IS NOT NULL AND next_attempt_at <= ?",
            (iso(now()),),
        )
        return [r["id"] for r in rows]

    # --- notes --------------------------------------------------------------

    def save_notes(self, meeting_id: str, content: dict) -> None:
        self._run(
            "INSERT OR REPLACE INTO notes (meeting_id, content, expires_at) VALUES (?, ?, ?)",
            (meeting_id, json.dumps(content), iso(now() + NOTES_KEPT_FOR)),
        )

    def notes(self, meeting_id: str) -> dict | None:
        row = self._one("SELECT content FROM notes WHERE meeting_id = ? AND expires_at > ?", (meeting_id, iso(now())))
        return json.loads(row["content"]) if row else None

    def delete_expired_notes(self) -> int:
        """Delete notes past their 7 days; deliveries still waiting for a tap expire with them."""
        stamp = iso(now())
        self._run(
            "UPDATE deliveries SET state = 'expired' WHERE kind = 'notes' AND state IN ('pending', 'waiting_for_tap')"
            " AND meeting_id IN (SELECT meeting_id FROM notes WHERE expires_at <= ?)",
            (stamp,),
        )
        return self._run("DELETE FROM notes WHERE expires_at <= ?", (stamp,)).rowcount

    def delete_delivered_notes(self, meeting_id: str, after: timedelta = timedelta(0)) -> None:
        """Once every recipient has the notes, let them expire after a short wait."""
        self._run(
            "UPDATE notes SET expires_at = MIN(expires_at, ?) WHERE meeting_id = ? AND NOT EXISTS (SELECT 1 FROM deliveries"
            " WHERE meeting_id = ? AND kind = 'notes' AND state IN ('pending', 'waiting_for_tap'))",
            (iso(now() + after), meeting_id, meeting_id),
        )
        self.delete_expired_notes()

    def keep_notes(self, meeting_id: str) -> bool:
        """Keep a meeting's notes for their full 7 days again; False if they are already gone."""
        return bool(self._run(
            "UPDATE notes SET expires_at = ? WHERE meeting_id = ? AND expires_at > ?",
            (iso(now() + NOTES_KEPT_FOR), meeting_id, iso(now())),
        ).rowcount)

    # --- deliveries ---------------------------------------------------------

    def add_delivery(self, meeting_id: str, user_id: int, kind: str, reason: str | None = None) -> int | None:
        """One delivery per meeting, recipient and kind. None if it already exists."""
        cur = self._run(
            "INSERT OR IGNORE INTO deliveries (meeting_id, user_id, kind, reason, state, next_attempt_at)"
            " VALUES (?, ?, ?, ?, 'pending', ?)",
            (meeting_id, user_id, kind, reason, iso(now())),
        )
        return cur.lastrowid if cur.rowcount == 1 else None

    def delivery(self, delivery_id: int) -> dict | None:
        return self._one("SELECT * FROM deliveries WHERE id = ?", (delivery_id,))

    def find_delivery(self, meeting_id: str, user_id: int, kind: str) -> dict | None:
        return self._one(
            "SELECT * FROM deliveries WHERE meeting_id = ? AND user_id = ? AND kind = ?",
            (meeting_id, user_id, kind),
        )

    def set_delivery(self, delivery_id: int, **fields) -> None:
        cols = ", ".join(f"{k} = ?" for k in fields)
        self._run(f"UPDATE deliveries SET {cols} WHERE id = ?", (*fields.values(), delivery_id))

    def due_deliveries(self) -> list[int]:
        rows = self._all(
            "SELECT id FROM deliveries WHERE state = 'pending' AND next_attempt_at IS NOT NULL"
            " AND next_attempt_at <= ?",
            (iso(now()),),
        )
        return [r["id"] for r in rows]

    def record_sent(self, wamid: str, delivery_id: int) -> None:
        if wamid:
            self._run(
                "INSERT OR IGNORE INTO sent_messages (wamid, delivery_id, send_generation)"
                " SELECT ?, id, send_generation FROM deliveries WHERE id = ?",
                (wamid, delivery_id),
            )

    def delivery_for_message(self, wamid: str) -> dict | None:
        return self._one(
            "SELECT d.id FROM deliveries d JOIN sent_messages s ON s.delivery_id = d.id"
            " WHERE s.wamid = ? AND s.send_generation = d.send_generation",
            (wamid,),
        )
