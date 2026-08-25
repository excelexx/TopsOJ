"""Behavioural coverage for reauthentication helpers, the team repository
transaction surface, team token digests, legacy-team migration guards and the
team-pepper bootstrap in default_settings."""

import builtins
import json
import os
import runpy
import time

import pytest
from flask import session
from sqlalchemy.exc import IntegrityError
from werkzeug.security import generate_password_hash

import helpers
import migrate
from application import db
from services.team_repository import (
    CaptainConflictError,
    DuplicateTeamNameError,
    TeamRepository,
    _translate_integrity,
)
from services.team_security import digest_team_token, verify_team_token


PASSWORD = "correct horse battery staple"


@helpers.recent_password_required
def _guarded_view():
    """Stand-in for a route protected by the reauthentication decorator."""
    return "sensitive payload"


def _seed_user(user_id, username, **overrides):
    row = {
        "banned": 0,
        "verified": 1,
        "team_account": 0,
        "account_status": "active",
        "auth_version": 1,
    }
    row.update(overrides)
    db.execute(
        "INSERT INTO users (id,username,password,email,banned,verified,team_account,"
        "account_status,auth_version) VALUES (?,?,?,?,?,?,?,?,?)",
        user_id,
        username,
        generate_password_hash(PASSWORD),
        f"{username}@example.test",
        row["banned"],
        row["verified"],
        row["team_account"],
        row["account_status"],
        row["auth_version"],
    )


# ---------------------------------------------------------------------------
# helpers.validate_session_account / confirm_password_for_session
# ---------------------------------------------------------------------------
def test_validate_session_account_requires_a_positive_session_user(client):
    with client.application.test_request_context("/teams/manage"):
        assert helpers.validate_session_account() is False
        session["user_id"] = 0
        assert helpers.validate_session_account() is False
        session["user_id"] = None
        assert helpers.validate_session_account() is False


def test_confirm_password_for_session_rejects_anonymous_and_non_string(client, database):
    _seed_user(1, "alice")
    with client.application.test_request_context("/teams/confirm-password"):
        # No session user at all: never touches the database, never stamps a
        # confirmation time.
        assert helpers.confirm_password_for_session(PASSWORD) is False
        assert "password_confirmed_at" not in session

        session["user_id"] = 1
        for bogus in (None, 12345, b"bytes-are-not-a-password"):
            assert helpers.confirm_password_for_session(bogus) is False
        assert "password_confirmed_at" not in session

        # Sanity check that the same session accepts the real password, proving
        # the rejections above came from the guard and not a broken fixture.
        assert helpers.confirm_password_for_session(PASSWORD) is True
        assert isinstance(session["password_confirmed_at"], int)


# ---------------------------------------------------------------------------
# helpers.recent_password_required
# ---------------------------------------------------------------------------
def test_recent_password_required_rejects_unauthenticated_requests(client):
    app = client.application
    with app.test_request_context("/api/teams/settings"):
        response = _guarded_view()
        assert response.status_code == 401
        assert json.loads(response.get_data(as_text=True)) == {
            "status": "fail",
            "message": "Unauthorized",
        }

    with app.test_request_context("/teams/settings"):
        response = _guarded_view()
        assert response.status_code == 302
        assert response.headers["Location"] == "/login-required?next=/teams/settings"


def test_recent_password_required_rejects_stale_confirmation(client, database):
    app = client.application
    _seed_user(1, "alice")

    # Never confirmed at all -> API caller gets a machine-readable 403.
    with app.test_request_context("/api/teams/settings"):
        session["user_id"] = 1
        response = _guarded_view()
        assert response.status_code == 403
        assert json.loads(response.get_data(as_text=True))["message"] == (
            "Recent password confirmation required"
        )
        # validate_session_account() still upgraded the session on the way past.
        assert session["auth_version"] == 1
        assert session["username"] == "alice"

    # Confirmed, but longer ago than TEAM_REAUTH_SECONDS -> browser gets 428.
    with app.test_request_context("/teams/settings"):
        session["user_id"] = 1
        session["password_confirmed_at"] = time.time() - 10_000
        response = _guarded_view()
        assert response.status_code == 428
        # The status is the contract; the body is a page with a way out of it.
        body = response.get_data(as_text=True)
        assert "Recent password confirmation required" in body
        assert "/teams/confirm-password" in body


def test_recent_password_required_runs_view_after_fresh_confirmation(client, database):
    app = client.application
    _seed_user(1, "alice")
    with app.test_request_context("/teams/settings"):
        session["user_id"] = 1
        assert helpers.confirm_password_for_session(PASSWORD) is True
        assert _guarded_view() == "sensitive payload"

    # A password change elsewhere bumps auth_version, so the very next request
    # is treated as unauthenticated again.
    db.execute("UPDATE users SET auth_version=5 WHERE id=1")
    with app.test_request_context("/teams/settings"):
        session["user_id"] = 1
        session["auth_version"] = 1
        session["password_confirmed_at"] = time.time()
        response = _guarded_view()
        assert response.status_code == 302
        assert response.headers["Location"].startswith("/login-required?next=")


# ---------------------------------------------------------------------------
# helpers.api_login_chk
# ---------------------------------------------------------------------------
def _api_login_rows(**overrides):
    row = {
        "id": 7,
        "username": "ghost",
        "password": generate_password_hash(PASSWORD),
        "banned": 0,
        "verified": 1,
        "account_status": "active",
        "team_account": 0,
    }
    row.update(overrides)
    return [row]


@pytest.mark.parametrize(
    "overrides",
    [
        {"account_status": "disabled"},
        {"account_status": "locked"},
        {"team_account": 1},
    ],
)
def test_api_login_chk_refuses_disabled_and_shared_team_identities(client, overrides):
    rows = _api_login_rows(**overrides)
    with client.application.test_request_context(
        "/api/login", method="POST", data={"password": PASSWORD}
    ):
        assert helpers.api_login_chk(rows) == ("This account is disabled", 403)


def test_api_login_chk_allows_a_healthy_account(client):
    with client.application.test_request_context(
        "/api/login", method="POST", data={"password": PASSWORD}
    ):
        assert helpers.api_login_chk(_api_login_rows()) == ("login success", 0)


# ---------------------------------------------------------------------------
# services.team_repository
# ---------------------------------------------------------------------------
@pytest.fixture
def repo(database):
    return TeamRepository(db)


def _seed_team_users(*user_ids):
    for user_id in user_ids:
        db.execute(
            "INSERT OR IGNORE INTO users (id,username,password,email,verified,"
            "account_status) VALUES (?,?,?,?,1,'active')",
            user_id,
            f"user{user_id}",
            "not-used",
            f"user{user_id}@example.test",
        )


def _create_team(repo, team_id, captain_id, name):
    _seed_team_users(captain_id)
    with repo.transaction() as tx:
        tx.create_team(team_id, name, name.casefold(), captain_id)
        tx.add_membership(team_id, captain_id, "captain", captain_id)


def test_translate_integrity_passes_unknown_constraints_through():
    unrelated = IntegrityError(
        "INSERT INTO users", {}, Exception("UNIQUE constraint failed: users.username")
    )
    assert _translate_integrity(unrelated) is unrelated


def test_get_team_by_name_ignores_archived_teams(repo):
    _create_team(repo, 10, 1, "Alpha")
    with repo.transaction() as tx:
        assert tx.get_team_by_name("alpha")["id"] == 10
        assert tx.get_team_by_name("nope") is None
    with repo.transaction() as tx:
        tx.update_team(10, status="archived")
    with repo.transaction() as tx:
        assert tx.get_team_by_name("alpha") is None
        assert tx.get_team(10)["status"] == "archived"


def test_search_teams_filters_by_status_and_query(repo):
    _create_team(repo, 10, 1, "Alpha")
    _create_team(repo, 20, 2, "Beta")
    with repo.transaction() as tx:
        tx.update_team(20, status="suspended")

    with repo.transaction() as tx:
        active = tx.search_teams(status="active")
        assert [row["id"] for row in active] == [10]
        assert active[0]["captain_username"] == "user1"
        assert active[0]["active_member_count"] == 1

        assert [row["id"] for row in tx.search_teams(status="suspended")] == [20]
        assert tx.search_teams(status="archived") == []
        # A status filter combined with a query narrows further.
        assert tx.search_teams(query="Alpha", status="suspended") == []
        assert [row["id"] for row in tx.search_teams(query="Alpha")] == [10]
        assert {row["id"] for row in tx.search_teams()} == {10, 20}


def test_membership_by_id_reads_and_misses(repo):
    _create_team(repo, 10, 1, "Alpha")
    _seed_team_users(2)
    with repo.transaction() as tx:
        member_id = tx.add_membership(10, 2, "member", 1)
    with repo.transaction() as tx:
        captain_id = tx.active_membership(10, 1)["id"]
        assert tx.membership_by_id(captain_id)["role"] == "captain"
        assert tx.membership_by_id(member_id)["user_id"] == 2
        assert tx.membership_by_id(member_id + 100_000) is None


def test_change_role_rejects_a_second_captain(repo):
    _create_team(repo, 10, 1, "Alpha")
    _seed_team_users(2)
    with repo.transaction() as tx:
        member_id = tx.add_membership(10, 2, "member", 1)

    with pytest.raises(CaptainConflictError):
        with repo.transaction() as tx:
            tx.change_role(member_id, "captain")

    # The failed transaction rolled back, leaving the roster untouched.
    with repo.transaction() as tx:
        assert tx.membership_by_id(member_id)["role"] == "member"
        tx.change_role(member_id, "co_captain")
    with repo.transaction() as tx:
        assert tx.membership_by_id(member_id)["role"] == "co_captain"


def test_update_team_rejects_unsupported_columns(repo):
    _create_team(repo, 10, 1, "Alpha")
    with pytest.raises(ValueError, match="Unsupported team fields"):
        with repo.transaction() as tx:
            tx.update_team(10, captain_user_id=2, name="Alpha")
    with repo.transaction() as tx:
        assert tx.get_team(10)["captain_user_id"] == 1
        assert tx.get_team(10)["version"] == 1


def test_update_team_without_changes_is_a_no_op(repo):
    _create_team(repo, 10, 1, "Alpha")
    with repo.transaction() as tx:
        before = tx.get_team(10)
        assert tx.update_team(10) is None
        after = tx.get_team(10)
    assert after["version"] == before["version"] == 1
    assert after["updated_at"] == before["updated_at"]


def test_update_team_renames_and_blocks_duplicate_names(repo):
    _create_team(repo, 10, 1, "Alpha")
    _create_team(repo, 20, 2, "Beta")

    with repo.transaction() as tx:
        tx.update_team(10, name="Alpha Prime", normalized_name="alpha prime")
    with repo.transaction() as tx:
        team = tx.get_team(10)
        assert team["name"] == "Alpha Prime"
        assert team["normalized_name"] == "alpha prime"
        assert team["version"] == 2

    with pytest.raises(DuplicateTeamNameError):
        with repo.transaction() as tx:
            tx.update_team(20, name="Alpha Prime", normalized_name="alpha prime")
    with repo.transaction() as tx:
        assert tx.get_team(20)["name"] == "Beta"
        assert tx.get_team(20)["version"] == 1


def test_revoke_pending_invitations_requires_a_scope(repo):
    _create_team(repo, 10, 1, "Alpha")
    _seed_team_users(2)
    with repo.transaction() as tx:
        tx.create_invitation(10, 2, 1, "d" * 64, "2999-01-01 00:00:00")

    with pytest.raises(ValueError, match="A team or target user is required."):
        with repo.transaction() as tx:
            tx.revoke_pending_invitations()

    # The unscoped call raised before touching anything.
    with repo.transaction() as tx:
        assert tx.revoke_pending_invitations(team_id=10) == 1
        assert tx.revoke_pending_invitations(team_id=10) == 0


# ---------------------------------------------------------------------------
# services.team_security
# ---------------------------------------------------------------------------
def test_digest_team_token_requires_a_token_and_a_pepper():
    with pytest.raises(ValueError, match="pepper"):
        digest_team_token("", "pepper")
    with pytest.raises(ValueError, match="pepper"):
        digest_team_token(None, "pepper")
    with pytest.raises(ValueError, match="pepper"):
        digest_team_token(b"bytes", "pepper")
    with pytest.raises(ValueError, match="pepper"):
        digest_team_token("token", "")
    with pytest.raises(ValueError, match="pepper"):
        digest_team_token("token", None)
    assert len(digest_team_token("token", "pepper")) == 64


def test_verify_team_token_rejects_malformed_digests():
    digest = digest_team_token("token", "pepper")
    assert verify_team_token("token", digest, "pepper") is True
    # Anything that is not a 64-character string is refused before hashing, so
    # a None digest cannot raise out of digest_team_token().
    assert verify_team_token("token", None, "pepper") is False
    assert verify_team_token("token", digest[:-1], "pepper") is False
    assert verify_team_token("token", digest + "0", "pepper") is False
    assert verify_team_token("token", 12345, "pepper") is False
    # A well-formed but wrong digest still fails the constant-time compare.
    assert verify_team_token("other", digest, "pepper") is False
    assert verify_team_token("token", digest, "other-pepper") is False


# ---------------------------------------------------------------------------
# migrate
# ---------------------------------------------------------------------------
def _legacy_users_conn(tmp_path, name):
    conn = migrate.connect(tmp_path / name)
    conn.execute(
        "CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT NOT NULL, "
        "email TEXT, team_account INTEGER NOT NULL DEFAULT(0), "
        "account_status TEXT NOT NULL DEFAULT('active'), "
        "auth_version INTEGER NOT NULL DEFAULT(1), api TEXT)"
    )
    return conn


def test_legacy_team_migration_refuses_reserved_email_collision(tmp_path):
    conn = _legacy_users_conn(tmp_path, "email_collision.db")
    conn.execute(
        "INSERT INTO users (id,username,email,team_account) "
        "VALUES (5,'shared-team','team5@example.test',1)"
    )
    conn.execute(
        "INSERT INTO users (id,username,email,team_account) "
        "VALUES (6,'squatter','legacy-team-5@disabled.invalid',0)"
    )
    conn.commit()

    with pytest.raises(
        migrate.LegacyTeamMigrationError,
        match="Reserved email collision for legacy team user 5",
    ):
        migrate.migrate_legacy_team_accounts(conn, dry_run=False)

    # Nothing was rewritten before the guard fired.
    assert (
        conn.execute("SELECT username FROM users WHERE id=5").fetchone()["username"]
        == "shared-team"
    )
    conn.close()


def test_legacy_team_migration_refuses_tombstone_without_snapshot(tmp_path):
    conn = _legacy_users_conn(tmp_path, "no_snapshot.db")
    conn.execute(
        "INSERT INTO users (id,username,email,team_account) "
        "VALUES (5,'__legacy_team_5','legacy-team-5@disabled.invalid',1)"
    )
    conn.commit()

    with pytest.raises(
        migrate.LegacyTeamMigrationError, match="tombstoned without an identity snapshot"
    ):
        migrate.migrate_legacy_team_accounts(conn, dry_run=True)

    # Recording the snapshot makes the same database migrate cleanly.
    conn.execute(
        "CREATE TABLE legacy_team_accounts (legacy_user_id INTEGER PRIMARY KEY, "
        "original_username text NOT NULL, original_email text, "
        "disabled_at text NOT NULL, disabled_reason text NOT NULL, "
        "linked_team_id integer, linked_by_user_id integer, linked_reason text, "
        "linked_at text)"
    )
    conn.execute(
        "INSERT INTO legacy_team_accounts (legacy_user_id,original_username,"
        "original_email,disabled_at,disabled_reason) "
        "VALUES (5,'shared-team','team5@example.test',datetime('now'),'legacy')"
    )
    conn.commit()
    assert migrate.migrate_legacy_team_accounts(conn, dry_run=True) is not None
    conn.close()


def test_created_trigger_name_parses_and_degrades():
    statement = next(s for s in migrate.TRIGGER_MIGRATIONS if "IF NOT EXISTS" in s)
    name = migrate._created_trigger_name(statement)
    assert name and name.startswith("trg_")
    # Statements that are not CREATE TRIGGER IF NOT EXISTS yield no name rather
    # than raising, so callers can skip them.
    assert migrate._created_trigger_name("SELECT 1") == ""
    assert migrate._created_trigger_name("") == ""
    assert migrate._created_trigger_name("CREATE TRIGGER IF NOT EXISTS") == ""


# ---------------------------------------------------------------------------
# default_settings team-pepper bootstrap
# ---------------------------------------------------------------------------
def test_default_settings_survives_an_unwritable_team_pepper_file(monkeypatch, capsys):
    import default_settings

    pepper_basename = os.path.basename(default_settings._TEAM_TOKEN_PEPPER_FILE)
    real_open = builtins.open

    def guarded_open(file, *args, **kwargs):
        if (
            isinstance(file, (str, bytes, os.PathLike))
            and os.path.basename(os.fspath(file)) == pepper_basename
        ):
            raise OSError("team pepper file is read-only")
        return real_open(file, *args, **kwargs)

    monkeypatch.delenv("TOPSOJ_TEAM_TOKEN_PEPPER", raising=False)
    monkeypatch.setattr(builtins, "open", guarded_open)
    namespace = runpy.run_path(
        default_settings.__file__, run_name="default_settings_pepper_probe"
    )
    monkeypatch.undo()

    # The pepper could be neither read nor persisted, so a fresh 384-bit value
    # is used in memory and the OS error is surfaced on stderr.
    assert len(namespace["TEAM_TOKEN_PEPPER"]) == 96
    int(namespace["TEAM_TOKEN_PEPPER"], 16)
    assert namespace["TEAM_TOKEN_PEPPER"] != default_settings.TEAM_TOKEN_PEPPER
    assert "team pepper file is read-only" in capsys.readouterr().err


def test_default_settings_persists_a_freshly_generated_team_pepper(tmp_path, monkeypatch):
    """Read fails but the write succeeds, so a new pepper is generated and saved.

    _TEAM_TOKEN_PEPPER_FILE is absolute (module dir), so the write is redirected
    into tmp_path rather than being allowed to touch src/team_token_pepper.txt.
    """
    import default_settings

    pepper_basename = os.path.basename(default_settings._TEAM_TOKEN_PEPPER_FILE)
    destination = tmp_path / pepper_basename
    real_open = builtins.open

    def redirected_open(file, *args, **kwargs):
        if (
            isinstance(file, (str, bytes, os.PathLike))
            and os.path.basename(os.fspath(file)) == pepper_basename
        ):
            mode = args[0] if args else kwargs.get("mode", "r")
            if "r" in mode and "+" not in mode:
                raise OSError("no stored pepper yet")
            return real_open(destination, *args, **kwargs)
        return real_open(file, *args, **kwargs)

    monkeypatch.delenv("TOPSOJ_TEAM_TOKEN_PEPPER", raising=False)
    monkeypatch.setattr(builtins, "open", redirected_open)
    namespace = runpy.run_path(
        default_settings.__file__, run_name="default_settings_pepper_write"
    )
    monkeypatch.undo()

    generated = namespace["TEAM_TOKEN_PEPPER"]
    assert len(generated) == 96
    int(generated, 16)
    # The value the module kept in memory is exactly what it wrote to disk.
    assert destination.read_text(encoding="utf-8") == generated
