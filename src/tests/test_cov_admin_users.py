"""Behavioural coverage for the admin user-management routes.

Targets ``views.admin``'s account actions: ``/admin/ban``,
``/admin/resetpass``, ``/admin/toggleadmcolor``, ``/admin/deleteuser`` and
``/admin/updateperms``.  Each test drives the real route through the Flask
test client and asserts on the resulting flash message, HTTP status and the
rows the route was supposed to change (or leave alone).
"""

import shutil
from pathlib import Path

import pytest
from werkzeug.security import generate_password_hash

from helpers import USER_PERM

PASSWORD = "CoverageAdmin123"
PW_HASH = generate_password_hash(PASSWORD)


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _add_user(database, uid, username, perms=(), team_account=0, banned=0, admin=0):
    database.execute(
        (
            "INSERT INTO users (id, username, password, email, join_date, banned, "
            "verified, twofa, team_account, admin) VALUES "
            "(:id, :u, :p, :e, datetime('now'), :b, 1, 0, :t, :a)"
        ),
        id=uid,
        u=username,
        p=PW_HASH,
        e=f"{username}@example.test",
        b=banned,
        t=team_account,
        a=admin,
    )
    for perm in perms:
        database.execute(
            "INSERT INTO user_perms (user_id, perm_id) VALUES (:u, :p)", u=uid, p=perm
        )


def _login(client, username):
    response = client.post("/login", data={"username": username, "password": PASSWORD})
    assert response.status_code == 302, "login should redirect on success"


@pytest.fixture
def admin_client(client, database):
    """A logged-in plain ADMIN (id 1) plus an ordinary target user (id 2)."""
    _add_user(database, 1, "adminuser", perms=[USER_PERM["ADMIN"]], admin=1)
    _add_user(database, 2, "target")
    _login(client, "adminuser")
    return client


@pytest.fixture
def super_client(client, database):
    """A logged-in SUPERADMIN (id 1) plus an ordinary target user (id 2)."""
    _add_user(
        database,
        1,
        "superuser",
        perms=[USER_PERM["SUPERADMIN"], USER_PERM["ADMIN"]],
        admin=1,
    )
    _add_user(database, 2, "target")
    _login(client, "superuser")
    return client


# ---------------------------------------------------------------------------
# /admin/ban
# ---------------------------------------------------------------------------


def test_ban_admin_rejected_for_plain_admin(admin_client, database):
    """A plain ADMIN may not ban another ADMIN; the row stays untouched."""
    database.execute(
        "INSERT INTO user_perms (user_id, perm_id) VALUES (2, :p)", p=USER_PERM["ADMIN"]
    )

    response = admin_client.post(
        "/admin/ban", data={"user_id": "2"}, follow_redirects=True
    )

    assert response.status_code == 200
    assert b"Only super-admins can ban admins" in response.data
    assert database.execute("SELECT banned FROM users WHERE id=2")[0]["banned"] == 0


def test_superadmin_can_ban_an_admin(super_client, database):
    """The same action succeeds when performed by a SUPERADMIN."""
    database.execute(
        "INSERT INTO user_perms (user_id, perm_id) VALUES (2, :p)", p=USER_PERM["ADMIN"]
    )

    response = super_client.post(
        "/admin/ban", data={"user_id": "2"}, follow_redirects=True
    )

    assert response.status_code == 200
    assert b"Successfully banned target" in response.data
    assert database.execute("SELECT banned FROM users WHERE id=2")[0]["banned"] == 1


# ---------------------------------------------------------------------------
# /admin/resetpass
# ---------------------------------------------------------------------------


def test_reset_password_without_user_id(admin_client, database):
    response = admin_client.post("/admin/resetpass", data={}, follow_redirects=True)

    assert response.status_code == 200
    assert b"Must provide user ID" in response.data
    assert (
        database.execute("SELECT password FROM users WHERE id=2")[0]["password"]
        == PW_HASH
    )


def test_reset_password_unknown_user(admin_client, database):
    response = admin_client.post(
        "/admin/resetpass", data={"user_id": "9999"}, follow_redirects=True
    )

    assert response.status_code == 200
    assert b"That user doesn&#39;t exist" in response.data


def test_reset_password_refuses_superadmin_target(admin_client, database):
    """Super-admin passwords can only be reset through the forgot-password flow."""
    database.execute(
        "INSERT INTO user_perms (user_id, perm_id) VALUES (2, :p)",
        p=USER_PERM["SUPERADMIN"],
    )

    response = admin_client.post(
        "/admin/resetpass", data={"user_id": "2"}, follow_redirects=True
    )

    assert response.status_code == 200
    assert b"Cannot reset super-admin passwords" in response.data
    assert (
        database.execute("SELECT password FROM users WHERE id=2")[0]["password"]
        == PW_HASH
    )


def test_reset_password_replaces_the_stored_hash(admin_client, database):
    response = admin_client.post(
        "/admin/resetpass", data={"user_id": "2"}, follow_redirects=True
    )

    assert response.status_code == 200
    assert b"was reset" in response.data
    new_hash = database.execute("SELECT password FROM users WHERE id=2")[0]["password"]
    assert new_hash != PW_HASH
    assert new_hash.startswith("pbkdf2:") or new_hash.startswith("scrypt:")


# ---------------------------------------------------------------------------
# /admin/toggleadmcolor
# ---------------------------------------------------------------------------


def test_toggle_admin_color_without_user_id(admin_client):
    response = admin_client.post("/admin/toggleadmcolor", data={}, follow_redirects=True)

    assert response.status_code == 200
    assert b"Must provide user ID" in response.data


def test_toggle_admin_color_unknown_user(admin_client, database):
    response = admin_client.post(
        "/admin/toggleadmcolor", data={"user_id": "4242"}, follow_redirects=True
    )

    assert response.status_code == 200
    assert b"That user doesn&#39;t exist" in response.data
    assert database.execute("SELECT id FROM users WHERE id=4242") == []


def test_toggle_admin_color_grants_then_revokes(admin_client, database):
    granted = admin_client.post(
        "/admin/toggleadmcolor", data={"user_id": "2"}, follow_redirects=True
    )

    assert granted.status_code == 200
    assert b"Granted admin colors to target." in granted.data
    assert database.execute("SELECT admin FROM users WHERE id=2")[0]["admin"] == 1

    revoked = admin_client.post(
        "/admin/toggleadmcolor", data={"user_id": "2"}, follow_redirects=True
    )

    assert revoked.status_code == 200
    assert b"Revoked admin colors to target." in revoked.data
    assert database.execute("SELECT admin FROM users WHERE id=2")[0]["admin"] == 0


# ---------------------------------------------------------------------------
# /admin/updateperms
# ---------------------------------------------------------------------------


def test_update_perms_without_user_id(admin_client):
    response = admin_client.post(
        "/admin/updateperms", data={"perms": ["1"]}, follow_redirects=True
    )

    assert response.status_code == 200
    assert b"Must provide user ID" in response.data


def test_update_perms_unknown_user(admin_client, database):
    response = admin_client.post(
        "/admin/updateperms?user_id=777", data={"perms": ["1"]}, follow_redirects=True
    )

    assert response.status_code == 200
    assert b"That user doesn&#39;t exist" in response.data
    assert database.execute("SELECT * FROM user_perms WHERE user_id=777") == []


def test_update_perms_rejects_team_accounts(admin_client, database):
    _add_user(database, 3, "teamacct", team_account=1)

    response = admin_client.post(
        "/admin/updateperms?user_id=3",
        data={"perms": [str(USER_PERM["SITE_TESTER"])]},
        follow_redirects=True,
    )

    assert response.status_code == 200
    assert b"Cannot give perms to a team account!" in response.data
    assert database.execute("SELECT * FROM user_perms WHERE user_id=3") == []


def test_update_perms_noop_when_nothing_changes(admin_client, database):
    database.execute(
        "INSERT INTO user_perms (user_id, perm_id) VALUES (2, :p)",
        p=USER_PERM["SITE_TESTER"],
    )

    response = admin_client.post(
        "/admin/updateperms?user_id=2",
        data={"perms": [str(USER_PERM["SITE_TESTER"])]},
        follow_redirects=True,
    )

    assert response.status_code == 200
    assert b"No perms were updated" in response.data
    rows = database.execute("SELECT perm_id FROM user_perms WHERE user_id=2")
    assert [row["perm_id"] for row in rows] == [USER_PERM["SITE_TESTER"]]


# ---------------------------------------------------------------------------
# /admin/deleteuser
# ---------------------------------------------------------------------------


def test_delete_user_without_user_id(admin_client, database):
    response = admin_client.post("/admin/deleteuser", data={}, follow_redirects=True)

    assert response.status_code == 200
    assert b"Must provide user ID" in response.data
    assert len(database.execute("SELECT id FROM users")) == 2


def test_delete_user_unknown_user(admin_client, database):
    response = admin_client.post(
        "/admin/deleteuser", data={"user_id": "31337"}, follow_redirects=True
    )

    assert response.status_code == 200
    assert b"That user doesn&#39;t exist" in response.data
    assert len(database.execute("SELECT id FROM users")) == 2


def test_delete_user_cannot_delete_self(admin_client, database):
    response = admin_client.post(
        "/admin/deleteuser", data={"user_id": "1"}, follow_redirects=True
    )

    assert response.status_code == 200
    assert b"Cannot delete yourself" in response.data
    assert database.execute("SELECT id FROM users WHERE id=1")


def test_delete_user_superadmin_target_requires_superadmin(admin_client, database):
    database.execute(
        "INSERT INTO user_perms (user_id, perm_id) VALUES (2, :p)",
        p=USER_PERM["SUPERADMIN"],
    )

    response = admin_client.post(
        "/admin/deleteuser", data={"user_id": "2"}, follow_redirects=True
    )

    assert response.status_code == 200
    assert b"Only the super-admin can delete super-admins" in response.data
    assert database.execute("SELECT id FROM users WHERE id=2")


def test_delete_user_blocked_while_owning_an_organization(admin_client, database):
    database.execute(
        "INSERT INTO organizations (id, name, owner_id, private) "
        "VALUES (5, 'Owned org', 2, 1)"
    )

    response = admin_client.post(
        "/admin/deleteuser", data={"user_id": "2"}, follow_redirects=True
    )

    assert response.status_code == 200
    assert b"Transfer or delete the user" in response.data
    assert database.execute("SELECT id FROM users WHERE id=2")
    assert database.execute("SELECT id FROM organizations WHERE id=5")


def test_delete_user_cascades_across_every_related_table(
    admin_client, database, tmp_path
):
    """The happy path removes the account, its rows everywhere, and its files."""
    database.execute(
        "INSERT INTO organizations (id, name, owner_id) "
        "VALUES (9, 'Someone elses org', 1)"
    )
    database.execute("INSERT INTO organization_members (org_id, user_id) VALUES (9, 2)")
    database.execute(
        "INSERT INTO submissions (user_id, problem_id, correct) VALUES (2, 'p1', 1)"
    )
    database.execute("INSERT INTO problem_solved (user_id, problem_id) VALUES (2, 'p1')")
    database.execute("INSERT INTO contest_users (contest_id, user_id) VALUES ('c1', 2)")
    database.execute(
        "INSERT INTO contest_solved (contest_id, user_id, problem_id) "
        "VALUES ('c1', 2, 'p1')"
    )
    database.execute(
        "INSERT INTO user_perms (user_id, perm_id) VALUES (2, :p)",
        p=USER_PERM["SITE_TESTER"],
    )
    database.execute(
        "INSERT INTO api_keys (apikey, apikeycreationdate, id, platform) "
        "VALUES ('hash', datetime('now'), 2, 'Extension')"
    )
    database.execute(
        "INSERT INTO rating_updates (user_id, contest_id, rating, date) "
        "VALUES (2, 'c1', 1500, datetime('now'))"
    )
    database.execute(
        "INSERT INTO game_times (user_id, game_type, last_play_time) "
        "VALUES (2, 'pvp', datetime('now'))"
    )
    database.execute(
        "INSERT INTO game_leaderboard (user_id, game_type, score) VALUES (2, 'pvp', 10)"
    )
    database.execute("INSERT INTO bookmarks (uid, pid) VALUES (2, 'p1')")
    database.execute(
        "INSERT INTO tournament_team_users (team_user_id, user_id, tournament_id) "
        "VALUES (2, 2, 1)"
    )
    database.execute(
        "INSERT INTO tournament_teams (team_user_id, tournament_id) VALUES (2, 1)"
    )
    database.execute("INSERT INTO interest (uid, pid, interest) VALUES (2, 'p1', 0.5)")
    # team_members is created lazily in production; make it exist so the
    # "detach instead of delete" branch runs.
    database.execute(
        "CREATE TABLE team_members ('id' integer PRIMARY KEY, "
        "'name' varchar(128) NOT NULL, 'user_id' integer)"
    )
    database.execute(
        "INSERT INTO team_members (id, name, user_id) VALUES (1, 'Target Person', 2)"
    )

    user_dir = Path("metadata/users") / "2"
    user_dir.mkdir(parents=True, exist_ok=True)
    (user_dir / "note.txt").write_text("hello")
    contest_dir = Path("dl") / "c1" / "2"
    contest_dir.mkdir(parents=True, exist_ok=True)
    (contest_dir / "upload.txt").write_text("payload")
    # A same-named *file* (not a directory) must be left alone by the glob.
    stray_parent = Path("dl") / "c2"
    stray_parent.mkdir(parents=True, exist_ok=True)
    stray_file = stray_parent / "2"
    stray_file.write_text("not a directory")

    try:
        response = admin_client.post(
            "/admin/deleteuser", data={"user_id": "2"}, follow_redirects=True
        )

        assert response.status_code == 200
        assert b"Deleted user target and associated data." in response.data
        assert database.execute("SELECT id FROM users WHERE id=2") == []
        for table, clause in (
            ("organization_members", "user_id=2"),
            ("submissions", "user_id=2"),
            ("problem_solved", "user_id=2"),
            ("contest_users", "user_id=2"),
            ("contest_solved", "user_id=2"),
            ("user_perms", "user_id=2"),
            ("api_keys", "id=2"),
            ("rating_updates", "user_id=2"),
            ("game_times", "user_id=2"),
            ("game_leaderboard", "user_id=2"),
            ("bookmarks", "uid=2"),
            ("tournament_team_users", "user_id=2"),
            ("tournament_teams", "team_user_id=2"),
            ("interest", "uid=2"),
        ):
            assert database.execute(f"SELECT * FROM {table} WHERE {clause}") == [], table
        # The team roster entry survives with its link cleared.
        member = database.execute("SELECT name, user_id FROM team_members WHERE id=1")
        assert member == [{"name": "Target Person", "user_id": None}]
        # Someone else's organization is untouched.
        assert database.execute("SELECT owner_id FROM organizations WHERE id=9")

        assert not user_dir.exists()
        assert not contest_dir.exists()
        assert stray_file.exists()
    finally:
        shutil.rmtree(Path("metadata/users"), ignore_errors=True)
        # team_members is not part of the shared test schema; leave the
        # database exactly as the fixture built it.
        database.execute("DROP TABLE IF EXISTS team_members")


class _FailingUserDeleteDB:
    """Proxy around the real handle that fails the final ``DELETE FROM users``.

    Every other statement -- including the ``BEGIN``/``ROLLBACK`` pair -- is
    forwarded untouched, so the transaction the route opened is genuinely
    rolled back by SQLite and the assertions below observe real state.
    """

    def __init__(self, real):
        self._real = real
        self.rolled_back = False

    def execute(self, statement, *args, **kwargs):
        normalized = " ".join(statement.split()).upper()
        if normalized.startswith("DELETE FROM USERS"):
            raise ValueError("simulated database failure")
        if normalized == "ROLLBACK":
            self.rolled_back = True
        return self._real.execute(statement, *args, **kwargs)

    def __getattr__(self, name):
        return getattr(self._real, name)


def test_delete_user_rolls_back_when_a_statement_fails(
    admin_client, database, monkeypatch
):
    """A failure mid-cascade rolls back and leaves every row in place."""
    from db import db as real_db
    import views.admin as admin_view

    database.execute(
        "INSERT INTO submissions (user_id, problem_id, correct) VALUES (2, 'p1', 1)"
    )
    database.execute("INSERT INTO bookmarks (uid, pid) VALUES (2, 'p1')")

    proxy = _FailingUserDeleteDB(real_db)
    monkeypatch.setattr(admin_view, "db", proxy)

    response = admin_client.post(
        "/admin/deleteuser", data={"user_id": "2"}, follow_redirects=True
    )

    assert response.status_code == 200
    assert b"Failed to delete user" in response.data
    assert proxy.rolled_back is True
    # The account and the rows the cascade had already deleted are all back.
    assert database.execute("SELECT id FROM users WHERE id=2")
    assert database.execute("SELECT * FROM submissions WHERE user_id=2")
    assert database.execute("SELECT * FROM bookmarks WHERE uid=2")
