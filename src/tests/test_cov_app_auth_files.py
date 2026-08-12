"""Behavioural coverage for the auth / token / submission-file routes.

Covers the branches of application.py that the older suites never reach:

* ``/subfile/<contest_id>/<problem_id>/<uid>`` -- every authorisation gate,
  the path-traversal guard and the "newest file wins" download.
* ``/dl/<contest_id>/<problem_id>.zip`` for a contest that does not exist.
* ``/login`` captcha failure, the disabled-identity rejections and the
  annual-report session flag.
* ``/register`` weak-password and captcha rejections.
* ``/confirmregister`` and ``/cancelregister`` token handling (invalid,
  expired, no matching row, success).
* the removal of the legacy e-mail 2FA identities (``/confirmlogin/<token>``
  and ``/settings/toggle2fa``) and the session revocation that replaced them.
* ``/forgotpassword`` captcha failure and mail-delivery failure.
* ``/resetpassword/<token>`` short-password rejection.
* ``/settings/apikeys`` and ``/settings/delapikey/<apikey>``.
"""

import json
import os
import shutil
from datetime import datetime, timedelta, timezone

import pytest
from flask import session as flask_session
from werkzeug.exceptions import Forbidden
from werkzeug.security import check_password_hash, generate_password_hash

import application
from application import app
from helpers import USER_PERM, create_jwt

PASSWORD = "CTFOJadmin"
SECRET = "testing_secret_key"


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def make_user(database, uid, username, email=None, verified=1, twofa=0, perms=()):
    database.execute(
        (
            "INSERT INTO users (id, username, password, email, join_date, verified, twofa) "
            "VALUES (?, ?, ?, ?, datetime('now'), ?, ?)"
        ),
        uid,
        username,
        generate_password_hash(PASSWORD),
        email or f"{username}@example.com",
        verified,
        twofa,
    )
    for perm in perms:
        database.execute(
            "INSERT INTO user_perms (user_id, perm_id) VALUES (?, ?)",
            uid,
            USER_PERM[perm],
        )


def login(client, username, password=PASSWORD):
    return client.post("/login", data={"username": username, "password": password})


def make_contest(database, contest_id, private=0, private_org=None):
    now = datetime.now()
    database.execute(
        (
            "INSERT INTO contests (id, name, start, end, private, private_org) "
            "VALUES (?, ?, ?, ?, ?, ?)"
        ),
        contest_id,
        f"Contest {contest_id}",
        (now - timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S"),
        (now + timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S"),
        private,
        private_org,
    )


def make_contest_problem(database, contest_id, problem_id, draft=0):
    database.execute(
        (
            "INSERT INTO contest_problems (contest_id, problem_id, name, point_value, "
            "category, flag, draft) VALUES (?, ?, ?, 10, 'general', 'flag{x}', ?)"
        ),
        contest_id,
        problem_id,
        f"Problem {problem_id}",
        draft,
    )


@pytest.fixture
def app_root_is_cwd(monkeypatch):
    """Point ``app.root_path`` at the CWD, as it is in a real deployment.

    ``send_from_directory`` resolves its relative directory against
    ``app.root_path``, while the route's own ``os.path.exists`` check is
    CWD-relative. In production both are the same directory; under pytest the
    CWD is the throwaway test directory, so align them here. The Jinja loader
    is materialised first because it caches ``root_path`` on first use.
    """
    app.jinja_loader  # noqa: B018 -- force the cached_property to resolve
    monkeypatch.setattr(app, "root_path", os.path.abspath("."))


@pytest.fixture
def user_metadata_cleanup():
    """Remove the metadata/users/<uid> trees confirm_register creates."""
    created = []
    yield created
    for uid in created:
        shutil.rmtree(os.path.join("metadata", "users", str(uid)), ignore_errors=True)
    users_dir = os.path.join("metadata", "users")
    if os.path.isdir(users_dir) and not os.listdir(users_dir):
        os.rmdir(users_dir)


def write_submission_files(contest_id, uid, problem_id, names):
    """Create dl/<contest>/<uid>/<problem>/<name> for each name; return the dir."""
    folder = os.path.join("dl", str(contest_id), str(uid), str(problem_id))
    os.makedirs(folder, exist_ok=True)
    for name in names:
        with open(os.path.join(folder, name), "w") as handle:
            handle.write(f"contents of {name}")
    return folder


# ---------------------------------------------------------------------------
# /subfile/<contest_id>/<problem_id>/<uid>
# ---------------------------------------------------------------------------
def test_subfile_unknown_contest_renders_noexist_page(client, database):
    make_user(database, 1, "solver")
    login(client, "solver")

    result = client.get("/subfile/ghostcontest/p1/1")

    assert result.status_code == 404
    assert b"Nonexistent Contest" in result.data


def test_subfile_denies_other_users_submission(client, database):
    make_user(database, 1, "owner")
    make_user(database, 2, "nosy")
    make_contest(database, "sfc")
    make_contest_problem(database, "sfc", "p1")
    write_submission_files("sfc", 1, "p1", ["sub1.txt"])
    login(client, "nosy")

    result = client.get("/subfile/sfc/p1/1")

    assert result.status_code == 404


def test_subfile_allows_contest_admin_and_serves_newest_file(
    client, database, app_root_is_cwd
):
    make_user(database, 1, "owner")
    make_user(database, 2, "cadmin")
    make_contest(database, "sfc")
    make_contest_problem(database, "sfc", "p1")
    database.execute(
        "INSERT INTO contest_users (contest_id, user_id, admin) VALUES ('sfc', 2, 1)"
    )
    # Natural ordering must pick sub10, not the lexicographically last sub2.
    write_submission_files("sfc", 1, "p1", ["sub1.txt", "sub2.txt", "sub10.txt"])
    login(client, "cadmin")

    result = client.get("/subfile/sfc/p1/1")

    assert result.status_code == 200
    assert result.data == b"contents of sub10.txt"


def test_subfile_owner_can_download_own_submission(client, database, app_root_is_cwd):
    make_user(database, 1, "owner")
    make_contest(database, "sfc")
    make_contest_problem(database, "sfc", "p1")
    write_submission_files("sfc", 1, "p1", ["answer.txt"])
    login(client, "owner")

    result = client.get("/subfile/sfc/p1/1")

    assert result.status_code == 200
    assert result.data == b"contents of answer.txt"


def test_subfile_404_when_target_user_missing(client, database):
    make_user(database, 1, "admin", perms=("ADMIN",))
    make_contest(database, "sfc")
    make_contest_problem(database, "sfc", "p1")
    login(client, "admin")

    result = client.get("/subfile/sfc/p1/9999")

    assert result.status_code == 404


def test_subfile_404_for_private_contest_outside_org(client, database, app_root_is_cwd):
    make_user(database, 1, "outsider")
    make_contest(database, "privc", private=1, private_org=7)
    make_contest_problem(database, "privc", "p1")
    write_submission_files("privc", 1, "p1", ["answer.txt"])
    login(client, "outsider")

    result = client.get("/subfile/privc/p1/1")
    assert result.status_code == 404

    # Joining the owning organization unlocks the same URL.
    database.execute("INSERT INTO organization_members (org_id, user_id) VALUES (7, 1)")
    result = client.get("/subfile/privc/p1/1")
    assert result.status_code == 200
    assert result.data == b"contents of answer.txt"


def test_subfile_404_when_problem_not_in_contest(client, database):
    make_user(database, 1, "solver")
    make_contest(database, "sfc")
    login(client, "solver")

    result = client.get("/subfile/sfc/notaproblem/1")

    assert result.status_code == 404


def test_subfile_404_for_draft_problem_but_ok_for_admin(
    client, database, app_root_is_cwd
):
    make_user(database, 1, "solver")
    make_user(database, 2, "admin", perms=("ADMIN",))
    make_contest(database, "sfc")
    make_contest_problem(database, "sfc", "draftp", draft=1)
    write_submission_files("sfc", 1, "draftp", ["answer.txt"])

    login(client, "solver")
    assert client.get("/subfile/sfc/draftp/1").status_code == 404

    client.get("/logout")
    login(client, "admin")
    result = client.get("/subfile/sfc/draftp/1")
    assert result.status_code == 200
    assert result.data == b"contents of answer.txt"


def test_subfile_404_when_folder_missing(client, database):
    make_user(database, 1, "solver")
    make_contest(database, "sfc")
    make_contest_problem(database, "sfc", "p1")
    login(client, "solver")

    result = client.get("/subfile/sfc/p1/1")

    assert result.status_code == 404


def test_subfile_404_when_newest_entry_is_not_a_file(client, database):
    make_user(database, 1, "solver")
    make_contest(database, "sfc")
    make_contest_problem(database, "sfc", "p1")
    folder = write_submission_files("sfc", 1, "p1", [])
    os.makedirs(os.path.join(folder, "nested"), exist_ok=True)
    login(client, "solver")

    result = client.get("/subfile/sfc/p1/1")

    assert result.status_code == 404


def test_subfile_rejects_paths_escaping_the_dl_directory(client, database):
    """A problem id that walks out of dl/ is refused with 403, not served."""
    make_user(database, 1, "solver")
    make_contest(database, "sfc")
    escaping_id = "../../../etc"
    make_contest_problem(database, "sfc", escaping_id)

    with app.test_request_context("/subfile/sfc/x/1"):
        flask_session["user_id"] = 1
        flask_session["username"] = "solver"
        flask_session["perms"] = set()
        with pytest.raises(Forbidden):
            application.sub_file(contest_id="sfc", problem_id=escaping_id, uid="1")


# ---------------------------------------------------------------------------
# /dl/<contest_id>/<problem_id>.zip
# ---------------------------------------------------------------------------
def test_dl_contest_404_when_contest_missing(client, database):
    make_user(database, 1, "solver")
    login(client, "solver")

    result = client.get("/dl/ghostcontest/p1.zip")

    assert result.status_code == 404


# ---------------------------------------------------------------------------
# /login
# ---------------------------------------------------------------------------
def test_login_get_renders_the_form(client, database):
    result = client.get("/login")

    assert result.status_code == 200
    assert b'name="username"' in result.data


def test_login_requires_username_and_password(client, database):
    make_user(database, 1, "solver")

    result = client.post("/login", data={"username": "solver", "password": ""})

    assert result.status_code == 400
    assert b"cannot be blank" in result.data
    with client.session_transaction() as sess:
        assert "user_id" not in sess


def test_login_rejects_a_wrong_password(client, database):
    make_user(database, 1, "solver")

    result = login(client, "solver", password="not-the-password")

    assert result.status_code == 401
    assert b"Incorrect username/password" in result.data
    with client.session_transaction() as sess:
        assert "user_id" not in sess


def test_login_rejects_an_unverified_account(client, database):
    make_user(database, 1, "solver", verified=0)

    result = login(client, "solver")

    assert result.status_code == 403
    assert b"not confirmed your account" in result.data


def test_login_honours_a_safe_next_url(client, database):
    make_user(database, 1, "solver")

    result = client.post(
        "/login",
        data={"username": "solver", "password": PASSWORD, "next": "/problems"},
    )

    assert result.status_code == 302
    assert result.headers["Location"].endswith("/problems")


def test_login_ignores_an_offsite_next_url(client, database):
    make_user(database, 1, "solver")

    result = client.post(
        "/login",
        data={
            "username": "solver",
            "password": PASSWORD,
            "next": "//evil.example.com/steal",
        },
    )

    assert result.status_code == 302
    assert result.headers["Location"] == "/"


def test_login_rejected_when_captcha_fails(client, database, monkeypatch):
    make_user(database, 1, "solver")
    monkeypatch.setitem(app.config, "USE_CAPTCHA", True)
    monkeypatch.setattr(application, "check_captcha", lambda *a, **k: False)

    result = login(client, "solver")

    assert result.status_code == 400
    with client.session_transaction() as sess:
        assert "user_id" not in sess


def test_login_no_longer_sends_a_two_factor_email(client, database, monkeypatch):
    """The e-mail 2FA step was removed: a ``twofa=1`` row logs straight in.

    The stored ``twofa`` column survives for old rows but is no longer consulted,
    so no confirmation mail may be sent and the session must be fully
    established by the POST itself.
    """
    make_user(database, 1, "twofactor", twofa=1)
    sent = []
    monkeypatch.setitem(app.config, "TESTING", False)
    monkeypatch.setattr(application, "send_email", lambda *a, **k: sent.append(a) or True)

    result = login(client, "twofactor")

    assert result.status_code == 302
    assert result.headers["Location"] == "/"
    assert sent == []
    with client.session_transaction() as sess:
        assert sess["user_id"] == 1
        assert sess["username"] == "twofactor"
        assert sess["auth_version"] == 1


def test_login_rejects_a_team_account_identity(client, database):
    """Team logins moved to the teams subsystem; the shared identity is dead."""
    make_user(database, 1, "teamacct")
    database.execute("UPDATE users SET team_account=1 WHERE id=1")

    result = login(client, "teamacct")

    assert result.status_code == 403
    assert b"This account is disabled" in result.data
    with client.session_transaction() as sess:
        assert "user_id" not in sess


def test_login_rejects_a_non_active_account_status(client, database):
    make_user(database, 1, "retired")
    database.execute("UPDATE users SET account_status='disabled' WHERE id=1")

    result = login(client, "retired")

    assert result.status_code == 403
    assert b"This account is disabled" in result.data
    with client.session_transaction() as sess:
        assert "user_id" not in sess


def test_login_sets_wrapped_eligibility_when_report_released(
    client, database, monkeypatch, tmp_path
):
    make_user(database, 1, "solver")
    release_flag = tmp_path / "annual_report_release.txt"
    release_flag.write_text("released")
    monkeypatch.setitem(app.config, "ANNUAL_REPORT_RELEASE_FILE", str(release_flag))
    monkeypatch.setitem(app.config, "ANNUAL_REPORT_YEAR", 2025)
    database.execute(
        (
            "INSERT INTO submissions (user_id, problem_id, correct, date) "
            "VALUES (1, 'p1', 1, '2025-06-01 12:00:00')"
        )
    )

    login(client, "solver")

    with client.session_transaction() as sess:
        assert sess["user_id"] == 1
        assert sess["wrapped_eligible"] is True
        assert sess["wrapped_pending"] is True


def test_login_not_wrapped_eligible_without_solves(
    client, database, monkeypatch, tmp_path
):
    make_user(database, 1, "solver")
    release_flag = tmp_path / "annual_report_release.txt"
    release_flag.write_text("released")
    monkeypatch.setitem(app.config, "ANNUAL_REPORT_RELEASE_FILE", str(release_flag))
    monkeypatch.setitem(app.config, "ANNUAL_REPORT_YEAR", 2025)

    login(client, "solver")

    with client.session_transaction() as sess:
        assert sess["wrapped_eligible"] is False


# ---------------------------------------------------------------------------
# /register
# ---------------------------------------------------------------------------
def test_register_rejects_a_short_password(client, database):
    result = client.post(
        "/register",
        data={
            "username": "newbie",
            "password": "short",
            "confirmation": "short",
            "email": "newbie@example.com",
        },
    )

    assert result.status_code == 400
    assert b"at least 8 characters" in result.data
    assert database.execute("SELECT COUNT(*) AS c FROM users")[0]["c"] == 0


def test_register_creates_a_verified_account(client, database):
    result = client.post(
        "/register",
        data={
            "username": "newbie",
            "password": "correcthorse",
            "confirmation": "correcthorse",
            "email": "  NewBie@Example.com  ",
        },
    )

    assert result.status_code == 200
    assert b"account has been created" in result.data
    row = database.execute("SELECT * FROM users WHERE username='newbie'")[0]
    # The address is normalised before it is stored.
    assert row["email"] == "newbie@example.com"
    assert row["verified"] == 1
    assert check_password_hash(row["password"], "correcthorse")


def test_register_rejects_a_duplicate_username(client, database):
    make_user(database, 1, "taken", email="taken@example.com")

    result = client.post(
        "/register",
        data={
            "username": "taken",
            "password": "correcthorse",
            "confirmation": "correcthorse",
            "email": "fresh@example.com",
        },
    )

    assert result.status_code == 409
    assert b"Username already exists" in result.data
    assert database.execute("SELECT COUNT(*) AS c FROM users")[0]["c"] == 1


def test_register_rejects_a_duplicate_email(client, database):
    make_user(database, 1, "taken", email="taken@example.com")

    result = client.post(
        "/register",
        data={
            "username": "fresh",
            "password": "correcthorse",
            "confirmation": "correcthorse",
            "email": "taken@example.com",
        },
    )

    assert result.status_code == 409
    assert b"Email already exists" in result.data
    assert database.execute("SELECT COUNT(*) AS c FROM users")[0]["c"] == 1


def test_register_rejects_the_worst_password(client, database):
    result = client.post(
        "/register",
        data={
            "username": "newbie",
            "password": "12345678",
            "confirmation": "12345678",
            "email": "newbie@example.com",
        },
    )

    assert result.status_code == 400
    assert b"better than that" in result.data
    assert database.execute("SELECT COUNT(*) AS c FROM users")[0]["c"] == 0


def test_register_rejected_when_captcha_fails(client, database, monkeypatch):
    monkeypatch.setitem(app.config, "USE_CAPTCHA", True)
    monkeypatch.setattr(application, "check_captcha", lambda *a, **k: False)

    result = client.post(
        "/register",
        data={
            "username": "newbie",
            "password": "correcthorse",
            "confirmation": "correcthorse",
            "email": "newbie@example.com",
        },
    )

    assert result.status_code == 400
    assert database.execute("SELECT COUNT(*) AS c FROM users")[0]["c"] == 0


# ---------------------------------------------------------------------------
# /confirmregister/<token>
# ---------------------------------------------------------------------------
def test_confirm_register_rejects_garbage_token(client, database):
    result = client.get("/confirmregister/not-a-jwt", follow_redirects=True)

    assert result.status_code == 200
    assert b"Email verification link invalid" in result.data


def test_confirm_register_expired_token_deletes_pending_account(client, database):
    make_user(database, 1, "pending", email="pending@example.com", verified=0)
    token = create_jwt({"email": "pending@example.com"}, SECRET, -1)

    result = client.get("/confirmregister/" + token)

    assert result.status_code == 302
    assert result.headers["Location"].endswith("/register")
    assert database.execute("SELECT * FROM users WHERE id=1") == []


def test_confirm_register_rejects_already_verified_account(client, database):
    make_user(database, 1, "verified", email="verified@example.com", verified=1)
    token = create_jwt({"email": "verified@example.com"}, SECRET)

    result = client.get("/confirmregister/" + token, follow_redirects=True)

    assert b"Email verification link invalid" in result.data
    with client.session_transaction() as sess:
        assert "user_id" not in sess


def test_confirm_register_verifies_and_logs_in(
    client, database, monkeypatch, tmp_path, user_metadata_cleanup
):
    make_user(
        database, 5, "pending", email="pending@example.com", verified=0, perms=("ADMIN",)
    )
    user_metadata_cleanup.append(5)
    release_flag = tmp_path / "annual_report_release.txt"
    release_flag.write_text("released")
    monkeypatch.setitem(app.config, "ANNUAL_REPORT_RELEASE_FILE", str(release_flag))
    monkeypatch.setitem(app.config, "ANNUAL_REPORT_YEAR", 2025)
    token = create_jwt({"email": "pending@example.com"}, SECRET)

    result = client.get("/confirmregister/" + token)

    assert result.status_code == 302
    assert result.headers["Location"].endswith("/problem/helloworld")
    assert database.execute("SELECT verified FROM users WHERE id=5")[0]["verified"] == 1
    with client.session_transaction() as sess:
        assert sess["user_id"] == 5
        assert sess["username"] == "pending"
        assert sess["perms"] == {USER_PERM["ADMIN"]}
        assert sess["wrapped_eligible"] is False
    assert os.path.isfile(os.path.join("metadata", "users", "5", "profile.md"))
    assert os.path.isfile(os.path.join("metadata", "users", "5", "profile.html"))


def test_confirm_register_handles_row_vanishing_after_update(
    client, database, monkeypatch
):
    """The verified row disappearing between UPDATE and SELECT must not 500."""
    make_user(database, 1, "pending", email="pending@example.com", verified=0)
    real_db = application.db

    class VanishingDB:
        def __getattr__(self, name):
            return getattr(real_db, name)

        def execute(self, query, *args, **kwargs):
            if query.strip().startswith("SELECT * FROM users WHERE email=?"):
                return []
            return real_db.execute(query, *args, **kwargs)

    monkeypatch.setattr(application, "db", VanishingDB())
    token = create_jwt({"email": "pending@example.com"}, SECRET)

    result = client.get("/confirmregister/" + token, follow_redirects=True)

    assert result.status_code == 200
    assert b"Email verification link invalid" in result.data
    with client.session_transaction() as sess:
        assert "user_id" not in sess


# ---------------------------------------------------------------------------
# /cancelregister/<token>
# ---------------------------------------------------------------------------
def test_cancel_register_rejects_garbage_token(client, database):
    result = client.get("/cancelregister/not-a-jwt", follow_redirects=True)

    assert b"Email verification link invalid" in result.data


def test_cancel_register_rejects_expired_token(client, database):
    make_user(database, 1, "pending", email="pending@example.com", verified=0)
    token = create_jwt({"email": "pending@example.com"}, SECRET, -1)

    result = client.get("/cancelregister/" + token, follow_redirects=True)

    assert b"expired" in result.data
    # An expired cancellation link must not delete anything.
    assert len(database.execute("SELECT * FROM users WHERE id=1")) == 1


def test_cancel_register_rejects_verified_account(client, database):
    make_user(database, 1, "verified", email="verified@example.com", verified=1)
    token = create_jwt({"email": "verified@example.com"}, SECRET)

    result = client.get("/cancelregister/" + token, follow_redirects=True)

    assert b"Email verification link invalid" in result.data
    assert len(database.execute("SELECT * FROM users WHERE id=1")) == 1


def test_cancel_register_removes_pending_account(client, database):
    make_user(database, 1, "pending", email="pending@example.com", verified=0)
    token = create_jwt({"email": "pending@example.com"}, SECRET)

    result = client.get("/cancelregister/" + token, follow_redirects=True)

    assert b"successfully removed" in result.data
    assert database.execute("SELECT * FROM users WHERE id=1") == []


# ---------------------------------------------------------------------------
# The legacy e-mail-link identities, and the session revocation replacing them
# ---------------------------------------------------------------------------
def test_confirmlogin_route_no_longer_exists(client, database):
    """A signed, unexpired login token is no longer an authentication factor.

    ``/confirmlogin/<token>`` used to log a 2FA account in from a mailed JWT.
    The route was deleted, so the exact token the old flow issued must now be
    inert: no handler, no route, no session.
    """
    make_user(
        database,
        3,
        "twofactor",
        email="twofactor@example.com",
        twofa=1,
        perms=("CONTENT_MANAGER",),
    )
    token = create_jwt({"email": "twofactor@example.com"}, SECRET)

    result = client.get("/confirmlogin/" + token)

    assert result.status_code == 404
    with client.session_transaction() as sess:
        assert "user_id" not in sess
    assert "confirm_login" not in app.view_functions
    assert not [
        rule for rule in app.url_map.iter_rules() if rule.rule.startswith("/confirmlogin")
    ]


def test_toggle2fa_route_no_longer_exists(client, database):
    """The 2FA opt-in page is gone and the stored flag can no longer be set."""
    make_user(database, 1, "solver")
    login(client, "solver")

    assert client.get("/settings/toggle2fa").status_code == 404
    posted = client.post("/settings/toggle2fa", data={"password": PASSWORD})

    assert posted.status_code == 404
    assert database.execute("SELECT twofa FROM users WHERE id=1")[0]["twofa"] == 0


def test_session_is_revoked_when_the_auth_version_moves_on(client, database):
    """``enforce_session_authorization_version`` retires stale sessions.

    Bumping ``auth_version`` (what a password change now does) invalidates every
    session minted against the previous value on its very next request.
    """
    make_user(database, 1, "solver")
    login(client, "solver")
    assert client.get("/settings").status_code == 200

    database.execute("UPDATE users SET auth_version=auth_version+1 WHERE id=1")

    result = client.get("/settings")

    assert result.status_code == 302
    assert "/login-required" in result.headers["Location"]
    with client.session_transaction() as sess:
        assert "user_id" not in sess

    # The revoked session is sent to a real sign-in prompt that returns here.
    landing = client.get(result.headers["Location"])
    assert landing.status_code == 200
    assert b"/settings" in landing.data


def test_session_is_revoked_when_the_account_is_disabled(client, database):
    make_user(database, 1, "solver")
    login(client, "solver")
    assert client.get("/settings").status_code == 200

    database.execute("UPDATE users SET account_status='disabled' WHERE id=1")

    result = client.get("/settings")

    assert result.status_code == 302
    assert "/login-required" in result.headers["Location"]
    with client.session_transaction() as sess:
        assert "user_id" not in sess


# ---------------------------------------------------------------------------
# /forgotpassword
# ---------------------------------------------------------------------------
def test_forgotpassword_requires_an_email(client, database):
    result = client.post("/forgotpassword", data={"email": ""})

    assert result.status_code == 400
    assert b"cannot be blank" in result.data


def test_forgotpassword_rejected_when_captcha_fails(client, database, monkeypatch):
    make_user(database, 1, "solver", email="solver@example.com")
    monkeypatch.setitem(app.config, "USE_CAPTCHA", True)
    monkeypatch.setattr(application, "check_captcha", lambda *a, **k: False)

    result = client.post("/forgotpassword", data={"email": "solver@example.com"})

    assert result.status_code == 400
    assert b"password reset email" not in result.data


def test_forgotpassword_does_not_disclose_unknown_emails(client, database, monkeypatch):
    calls = []
    monkeypatch.setitem(app.config, "TESTING", False)
    monkeypatch.setattr(
        application, "send_email", lambda *a, **k: calls.append(a) or True
    )

    result = client.post("/forgotpassword", data={"email": "nobody@example.com"})

    assert result.status_code == 200
    assert b"If there is an account associated with that email" in result.data
    assert calls == []


def test_forgotpassword_sends_reset_email(client, database, monkeypatch):
    make_user(database, 1, "solver", email="solver@example.com")
    calls = []
    monkeypatch.setitem(app.config, "TESTING", False)
    monkeypatch.setattr(
        application, "send_email", lambda *a, **k: calls.append(a) or True
    )

    result = client.post("/forgotpassword", data={"email": "solver@example.com"})

    assert result.status_code == 200
    assert len(calls) == 1
    assert calls[0][2] == ["solver@example.com"]


def test_forgotpassword_reports_mail_delivery_failure(client, database, monkeypatch):
    make_user(database, 1, "solver", email="solver@example.com")
    monkeypatch.setitem(app.config, "TESTING", False)
    monkeypatch.setattr(application, "send_email", lambda *a, **k: False)

    result = client.post("/forgotpassword", data={"email": "solver@example.com"})

    assert result.status_code == 503
    assert b"unable to send the password reset email" in result.data


# ---------------------------------------------------------------------------
# /resetpassword/<token>
# ---------------------------------------------------------------------------
def test_reset_password_rejects_short_password(client, database):
    make_user(database, 1, "solver")
    token = create_jwt({"user_id": 1}, SECRET)

    result = client.post(
        "/resetpassword/" + token, data={"password": "short", "confirmation": "short"}
    )

    assert result.status_code == 400
    assert b"at least 8 characters" in result.data
    stored = database.execute("SELECT password FROM users WHERE id=1")[0]["password"]
    assert check_password_hash(stored, PASSWORD)


def test_reset_password_rejects_mismatched_confirmation(client, database):
    make_user(database, 1, "solver")
    token = create_jwt({"user_id": 1}, SECRET)

    result = client.post(
        "/resetpassword/" + token,
        data={"password": "longenough1", "confirmation": "longenough2"},
    )

    assert result.status_code == 400
    assert b"Passwords do not match" in result.data


def test_reset_password_updates_the_hash(client, database):
    make_user(database, 1, "solver")
    token = create_jwt({"user_id": 1}, SECRET)

    result = client.post(
        "/resetpassword/" + token,
        data={"password": "brandnewpass", "confirmation": "brandnewpass"},
    )

    assert result.status_code == 302
    assert result.headers["Location"].endswith("/login")
    stored = database.execute("SELECT password FROM users WHERE id=1")[0]["password"]
    assert check_password_hash(stored, "brandnewpass")


def test_reset_password_garbage_token_redirects(client, database):
    result = client.get("/resetpassword/not-a-jwt", follow_redirects=True)

    assert result.status_code == 200
    assert b"expired/invalid" in result.data


def test_reset_password_get_renders_the_form(client, database):
    make_user(database, 1, "solver")
    token = create_jwt({"user_id": 1}, SECRET)

    result = client.get("/resetpassword/" + token)

    assert result.status_code == 200
    assert b'name="password"' in result.data


def test_reset_password_expired_token_redirects(client, database):
    make_user(database, 1, "solver")
    token = create_jwt({"user_id": 1}, SECRET, -1)

    result = client.get("/resetpassword/" + token, follow_redirects=True)

    assert b"expired/invalid" in result.data


# ---------------------------------------------------------------------------
# /settings/apikeys and /settings/delapikey/<apikey>
# ---------------------------------------------------------------------------
def _insert_api_key(database, user_id, key, platform, age_days=0):
    created = (
        datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=age_days)
    ).strftime("%Y-%m-%d %H:%M:%S")
    database.execute(
        (
            "INSERT INTO api_keys (apikey, apikeycreationdate, id, platform) "
            "VALUES (?, ?, ?, ?)"
        ),
        key,
        created,
        user_id,
        platform,
    )


def test_getapikeys_requires_login(client, database):
    result = client.get("/settings/apikeys")

    assert result.status_code == 401
    assert json.loads(result.data)["status"] == "fail"


def test_getapikeys_lists_only_own_keys_with_expiry_flag(client, database):
    make_user(database, 1, "solver")
    make_user(database, 2, "other")
    _insert_api_key(database, 1, "freshkey", "web", age_days=0)
    _insert_api_key(database, 1, "oldkey", "cli", age_days=20)
    _insert_api_key(database, 2, "otherkey", "web", age_days=0)
    login(client, "solver")

    result = client.get("/settings/apikeys")

    assert result.status_code == 200
    payload = json.loads(result.data)
    assert payload["status"] == "success"
    keys = payload["data"]
    assert [row["apikey"] for row in keys] == ["freshkey", "oldkey"]
    assert keys[0]["platform"] == "web"
    assert keys[0]["is_expired"] == 0
    assert keys[1]["is_expired"] == 1


def test_getapikeys_returns_empty_list_without_keys(client, database):
    make_user(database, 1, "solver")
    login(client, "solver")

    result = client.get("/settings/apikeys")

    assert json.loads(result.data)["data"] == []


def test_delapikey_removes_only_the_callers_key(client, database):
    make_user(database, 1, "solver")
    make_user(database, 2, "other")
    _insert_api_key(database, 1, "minekey", "web")
    _insert_api_key(database, 2, "theirkey", "web")
    login(client, "solver")

    result = client.get("/settings/delapikey/minekey")

    assert result.status_code == 200
    assert json.loads(result.data)["data"] == "Successfully deleted"
    assert database.execute("SELECT * FROM api_keys WHERE apikey='minekey'") == []

    # A key belonging to somebody else is untouched.
    result = client.get("/settings/delapikey/theirkey")
    assert result.status_code == 200
    assert len(database.execute("SELECT * FROM api_keys WHERE apikey='theirkey'")) == 1


def test_delapikey_requires_login(client, database):
    _insert_api_key(database, 1, "minekey", "web")

    result = client.get("/settings/delapikey/minekey")

    assert result.status_code == 401
    assert len(database.execute("SELECT * FROM api_keys WHERE apikey='minekey'")) == 1
