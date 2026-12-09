import re

from conftest import OWNER

NEW = "447700900123"


def sign_up(env, number: str = NEW) -> str:
    """Sign up through the page and WhatsApp; returns the sign-in link sent back."""
    page = env.client.get("/signup")
    code = re.search(r"JOIN ([A-Z0-9]{6})", page.text).group(1)
    assert f"wa.me/15550002222?text=JOIN%20{code}" in page.text
    env.text(f"JOIN {code}", sender=number)
    reply = env.sent()[-1]
    assert reply["to"] == number
    return re.search(r"https://testserver(/login/\S+)", reply["text"]["body"]).group(1)


def csrf_of(html: str) -> str:
    return re.search(r'name="csrf" value="([^"]+)"', html).group(1)


def sign_in(env, path: str):
    page = env.client.get(path)
    return env.client.post(path, data={"csrf": csrf_of(page.text)}, follow_redirects=False)


def test_code_confirms_number_and_records_opt_in(env):
    sign_up(env)
    user = env.state.db.user_by_number(NEW)
    assert user["opted_in_at"]


def test_unknown_number_without_code_is_ignored(env):
    env.text("https://meet.google.com/abc-defg-hij", sender=NEW)
    env.text("JOIN ZZZZZZ", sender=NEW)  # not a real code
    assert env.wa.call_count == 0
    assert env.state.db.user_by_number(NEW) is None


def test_code_works_once(env):
    page = env.client.get("/signup")
    code = re.search(r"JOIN ([A-Z0-9]{6})", page.text).group(1)
    env.text(f"JOIN {code}", sender=NEW)
    env.text(f"JOIN {code}", sender="447700900999")
    assert env.state.db.user_by_number("447700900999") is None


def test_sign_in_link_is_single_use(env):
    path = sign_up(env)
    assert env.client.get(path).status_code == 200
    first = sign_in(env, path)
    assert first.status_code == 303 and first.headers["location"] == "/settings"
    assert "Your notetaker settings" in env.client.get("/settings").text
    env.client.cookies.clear()
    assert "expired or was already used" in env.client.get(path).text


def test_expired_link_refused(env):
    path = sign_up(env)
    env.state.db._run("UPDATE login_links SET expires_at = '2000-01-01T00:00:00+00:00'")
    assert "expired or was already used" in env.client.get(path).text


def test_login_message_sends_a_new_link(env):
    env.text("login")
    assert "/login/" in env.sent()[-1]["text"]["body"]
    assert env.sent()[-1]["to"] == OWNER


def test_settings_need_sign_in(env):
    response = env.client.get("/settings", follow_redirects=False)
    assert response.headers["location"] == "/signup"


def test_forms_need_the_page_token(env):
    sign_in(env, sign_up(env))
    response = env.client.post("/settings/sharing", data={"share_rule": "only_me", "csrf": "forged"})
    assert response.status_code == 403


def test_ai_key_encrypted_and_masked(env):
    sign_in(env, sign_up(env))
    page = env.client.get("/settings")
    env.client.post(
        "/settings/ai",
        data={"csrf": csrf_of(page.text), "provider": "anthropic", "model": "m1", "api_key": "sk-secret-123456789"},
    )
    user = env.state.db.user_by_number(NEW)
    assert user["ai_provider"] == "anthropic" and "sk-secret" not in user["ai_key_enc"]
    page = env.client.get("/settings").text
    assert "6789" in page and "sk-secret-123456789" not in page

    # Leaving the key empty keeps the saved one.
    env.client.post("/settings/ai", data={"csrf": csrf_of(page), "provider": "anthropic", "model": "m2", "api_key": ""})
    assert env.state.keybox.open(env.state.db.user_by_number(NEW)["ai_key_enc"]) == "sk-secret-123456789"


def test_private_ai_address_refused(env):
    sign_in(env, sign_up(env))
    page = env.client.get("/settings").text
    response = env.client.post(
        "/settings/ai",
        data={"csrf": csrf_of(page), "provider": "openai_compatible", "model": "m", "api_key": "k",
              "base_url": "http://localhost:11434/v1"},
    )
    assert "https" in response.text
    assert env.state.db.user_by_number(NEW)["ai_provider"] is None


def test_team_create_join_leave(env):
    sign_in(env, sign_up(env))
    page = env.client.get("/settings").text
    env.client.post("/team/create", data={"csrf": csrf_of(page), "name": "Sales"})
    team = env.state.db._one("SELECT * FROM teams")
    assert env.state.db.user_by_number(NEW)["team_id"] == team["id"]

    other = "447700900777"
    env.client.cookies.clear()
    sign_in(env, sign_up(env, other))
    page = env.client.get("/settings").text
    env.client.post("/team/join", data={"csrf": csrf_of(page), "invite_code": team["invite_code"].lower()})
    assert env.state.db.user_by_number(other)["team_id"] == team["id"]
    assert "Sales" in env.client.get("/settings").text

    page = env.client.get("/settings").text
    env.client.post("/team/leave", data={"csrf": csrf_of(page)})
    assert env.state.db.user_by_number(other)["team_id"] is None


def test_saved_key_unreadable_after_encryption_key_change(env):
    from cryptography.fernet import Fernet
    from app.crypto import KeyBox

    sign_in(env, sign_up(env))
    page = env.client.get("/settings").text
    env.client.post("/settings/ai", data={"csrf": csrf_of(page), "provider": "anthropic", "model": "m1",
                                           "api_key": "sk-secret-123456789"})
    env.state.keybox = KeyBox(Fernet.generate_key().decode())  # ENCRYPTION_KEY was changed

    page = env.client.get("/settings").text
    assert "6789" not in page  # the old key is gone and the page does not pretend otherwise
    response = env.client.post("/settings/ai", data={"csrf": csrf_of(page), "provider": "anthropic",
                                                      "model": "m2", "api_key": ""})
    assert "Enter an API key" in response.text


def test_failed_sign_up_can_be_redelivered(env, monkeypatch):
    import sqlite3
    import pytest

    db = env.state.db
    code = re.search(r"JOIN ([A-Z0-9]{6})", env.client.get("/signup").text).group(1)
    real = db._conn
    class Broken:  # the opt-in write fails partway through
        def execute(self, sql, *args):
            if sql.startswith("UPDATE users SET opted_in_at"):
                raise sqlite3.OperationalError("disk I/O error")
            return real.execute(sql, *args)
    monkeypatch.setattr(db, "_conn", Broken())
    with pytest.raises(sqlite3.OperationalError):
        db.redeem_code("wa:in.x", code, NEW)
    monkeypatch.setattr(db, "_conn", real)
    assert db.redeem_code("wa:in.x", code, NEW)["opted_in_at"]  # the same message works the second time
    assert db.redeem_code("wa:in.x", code, NEW) is None  # and only once


def test_signup_code_clash_draws_again(env, monkeypatch):
    from app import accounts

    env.state.db.add_code("AAAAAA")
    draws = iter(["AAAAAA", "BBBBBB"])
    monkeypatch.setattr(accounts, "random_code", lambda: next(draws))
    assert accounts.new_signup_code(env.state.db) == "BBBBBB"


def test_settings_page_not_cached(env):
    sign_in(env, sign_up(env))
    assert env.client.get("/settings").headers["Cache-Control"] == "no-store"


def test_login_form_without_any_session_token_refused(env):
    link = sign_up(env)
    env.client.cookies.clear()  # no page visited, so the session holds no token
    assert env.client.post(link, data={"csrf": ""}, follow_redirects=False).status_code == 403


def test_older_message_does_not_move_window_back(env):
    from datetime import timedelta
    from app.db import iso, now

    user = env.state.db.confirm_number(NEW)
    late, early = now(), now() - timedelta(minutes=10)
    env.state.db.touch_inbound(user["id"], late)
    env.state.db.touch_inbound(user["id"], early)
    assert env.state.db.user(user["id"])["last_inbound_at"] == iso(late)
    env.state.db.touch_inbound(user["id"], None)
    assert env.state.db.user(user["id"])["last_inbound_at"] is None
