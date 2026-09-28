"""Rate limits must stop brute force without locking out shared networks."""
import pytest

import application
from application import app, limiter


@pytest.fixture
def limited():
    was_enabled = limiter.enabled
    app.config["WTF_CSRF_ENABLED"] = False
    limiter.enabled = True
    limiter.reset()
    yield app.test_client
    limiter.reset()
    limiter.enabled = was_enabled
    app.config["WTF_CSRF_ENABLED"] = True


def _login(client, username, password="wrong-password", ip="10.0.0.1"):
    return client.post(
        "/login",
        data={"username": username, "password": password},
        environ_base={"REMOTE_ADDR": ip},
    )


def test_repeated_failures_on_one_account_are_throttled(limited):
    client = limited()
    codes = [_login(client, "victim").status_code for _ in range(12)]
    assert 429 not in codes[:10]
    assert codes[10] == 429 and codes[11] == 429


def test_one_attacker_cannot_lock_the_account_for_everyone(limited):
    attacker, owner = limited(), limited()
    for _ in range(11):
        _login(attacker, "victim", ip="203.0.113.9")
    assert _login(owner, "victim", ip="198.51.100.4").status_code != 429


def test_classmates_on_one_ip_are_not_locked_out_by_each_other(limited):
    for n in range(40):
        client = limited()
        # every student mistypes once, then others keep going
        assert _login(client, f"student{n}", ip="10.9.9.9").status_code != 429


def test_successful_logins_never_count(limited, monkeypatch):
    # Every attempt "succeeds" (redirect): no amount of them is limited.
    monkeypatch.setattr(application, "login_chk", lambda rows: 0)
    monkeypatch.setattr(application.db, "execute", _fake_execute(application.db.execute))
    for n in range(25):
        r = _login(limited(), "someone", password="right", ip="10.1.1.1")
        assert r.status_code != 429


def _fake_execute(real):
    def execute(sql, *args, **kwargs):
        if sql.startswith("SELECT * FROM users WHERE username"):
            return [{"id": 1, "username": "someone", "auth_version": 1}]
        if sql.startswith("SELECT perm_id FROM user_perms"):
            return []
        return real(sql, *args, **kwargs)
    return execute


def test_logged_in_users_are_limited_individually():
    from services import ratelimit
    with app.test_request_context(environ_base={"REMOTE_ADDR": "10.2.2.2"}):
        from flask import session
        assert ratelimit.client_key() == "ip:10.2.2.2"
        session["user_id"] = 42
        assert ratelimit.client_key() == "user:42"
