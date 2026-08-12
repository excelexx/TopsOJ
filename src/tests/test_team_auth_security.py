import time

from werkzeug.security import generate_password_hash

from application import app, db
from helpers import (
    api_logged_in,
    confirm_password_for_session,
    password_confirmation_is_recent,
    sha256sum,
)


PASSWORD = "correct horse battery staple"


def seed_user(
    user_id,
    username,
    *,
    account_status="active",
    twofa=0,
    team_account=0,
):
    db.execute(
        "INSERT INTO users "
        "(id,username,password,email,verified,account_status,twofa,team_account) "
        "VALUES (?,?,?,?,1,?,?,?)",
        user_id,
        username,
        generate_password_hash(PASSWORD),
        f"{username}@example.test",
        account_status,
        twofa,
        team_account,
    )


def test_disabled_and_legacy_team_users_cannot_login(client, database):
    seed_user(1, "disabled", account_status="disabled")
    seed_user(2, "legacy", team_account=1)
    for username in ("disabled", "legacy"):
        response = client.post(
            "/login", data={"username": username, "password": PASSWORD}
        )
        assert response.status_code == 403
        with client.session_transaction() as state:
            assert "user_id" not in state


def test_obsolete_twofa_flag_no_longer_interrupts_login(client, database):
    seed_user(1, "twofa-user", twofa=1)
    response = client.post(
        "/login", data={"username": "twofa-user", "password": PASSWORD}
    )
    assert response.status_code == 302
    with client.session_transaction() as state:
        assert state["user_id"] == 1
        assert state["auth_version"] == 1


def test_obsolete_twofa_endpoints_are_removed(client, database):
    assert client.get("/confirmlogin/obsolete").status_code == 404
    assert client.get("/settings/toggle2fa").status_code == 404


def test_auth_version_change_invalidates_existing_session(client, database):
    seed_user(1, "member")
    client.post("/login", data={"username": "member", "password": PASSWORD})
    db.execute("UPDATE users SET auth_version=auth_version+1 WHERE id=1")
    response = client.get("/settings", follow_redirects=False)
    assert response.status_code == 302
    assert "/login-required" in response.location
    with client.session_transaction() as state:
        assert "user_id" not in state


def test_disabled_account_api_key_is_rejected(client, database):
    seed_user(1, "disabled", account_status="disabled")
    plaintext = "topsoj-test-api-key"
    db.execute(
        "INSERT INTO api_keys (apikey,apikeycreationdate,id,platform) "
        "VALUES (?,datetime('now'),1,'Mobile')",
        sha256sum(plaintext),
    )
    with app.test_request_context(
        "/api/test", headers={"Authorization": f"Bearer {plaintext}"}
    ):
        assert api_logged_in() is False


def test_recent_password_confirmation_is_short_lived(client, database):
    seed_user(1, "captain")
    with app.test_request_context("/teams/confirm-password", method="POST"):
        from flask import session

        session["user_id"] = 1
        assert password_confirmation_is_recent() is False
        assert confirm_password_for_session(PASSWORD) is True
        assert password_confirmation_is_recent() is True
        session["password_confirmed_at"] = int(time.time()) - 901
        assert password_confirmation_is_recent(max_age=900) is False


def test_wrong_recent_password_does_not_mark_session(client, database):
    seed_user(1, "captain")
    with app.test_request_context("/teams/confirm-password", method="POST"):
        from flask import session

        session["user_id"] = 1
        assert confirm_password_for_session("wrong password") is False
        assert "password_confirmed_at" not in session
