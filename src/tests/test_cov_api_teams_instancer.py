"""Behavioural coverage for the team-member and instancer endpoints of views.api.

Two clusters live here:

* ``/api/team-members/<id>`` and ``/api/team-members/<id>/roles`` -- permission
  gating, the lazy ``user_id`` column migration, JSON vs form payloads and the
  field whitelist that keeps non-admins away from role columns.
* ``/api/instancer/{query,create,destroy}`` -- contest/problem visibility rules
  and the shared ``_instancer_post`` transport, whose HTTP layer is replaced by
  a fake so nothing ever leaves the machine.

The ``team_*`` tables are deliberately absent from the ``database`` fixture, so
each test builds the schema variant it needs (canonical, legacy or missing).

Every logged-in test seeds a real ``users`` row: the app-wide
``enforce_session_authorization_version`` before-request hook now revokes any
session whose account is missing, disabled or authorization-stale, so a bare
session dict is no longer a login.
"""

import json

import requests

from application import app
from helpers import USER_PERM


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _payload(response):
    return json.loads(response.data)


def _data(response):
    body = _payload(response)
    assert body["status"] == "success", body
    return body["data"]


def _message(response):
    body = _payload(response)
    assert body["status"] == "fail", body
    return body["message"]


def _login(client, database, uid=1, username=None, perms=()):
    """Seed a real, active user row and open a session for it.

    ``application.enforce_session_authorization_version`` runs on every request
    and calls ``validate_session_account()``, which clears any session whose
    ``user_id`` has no active/verified/non-team user row (or whose cached
    ``auth_version`` has drifted). A session dict alone is therefore no longer
    a login -- the account has to exist.
    """
    username = username or f"member{uid}"
    database.execute(
        "INSERT INTO users (id, username, password, email, verified, "
        "account_status, auth_version) VALUES (?, ?, 'x', ?, 1, 'active', 1)",
        uid,
        username,
        f"{username}@example.test",
    )
    with client.session_transaction() as session:
        session.clear()
        session["user_id"] = uid
        session["username"] = username
        session["auth_version"] = 1
        session["perms"] = {USER_PERM[p] for p in perms}


def _canonical_team_schema(database):
    """The schema team_data.py requires (mirrors tests/test_team.py)."""
    database.execute(
        "CREATE TABLE team_sections (id integer PRIMARY KEY AUTOINCREMENT, "
        "name varchar(128) NOT NULL, slug varchar(128) NOT NULL, "
        "sort_order integer NOT NULL DEFAULT(0))"
    )
    database.execute(
        "CREATE TABLE team_members (id integer PRIMARY KEY AUTOINCREMENT, "
        "section_id integer NOT NULL, user_id integer, "
        "display_name varchar(128) NOT NULL, birth_year integer, "
        "tops_username varchar(64), discord_username varchar(64), "
        "linkedin_url text, bio text, roles text, "
        "sort_order integer NOT NULL DEFAULT(0))"
    )
    database.execute(
        "CREATE TABLE team_flex_items (id integer PRIMARY KEY AUTOINCREMENT, "
        "member_id integer NOT NULL, content text NOT NULL, "
        "sort_order integer NOT NULL DEFAULT(0))"
    )
    database.execute(
        "INSERT INTO team_sections (id, name, slug, sort_order) "
        "VALUES (1, 'Directors', 'directors', 0)"
    )


def _member(database, member_id, display_name, *, user_id=None, bio="", roles="Member"):
    database.execute(
        "INSERT INTO team_members (id, section_id, user_id, display_name, bio, "
        "roles) VALUES (?, 1, ?, ?, ?, ?)",
        member_id,
        user_id,
        display_name,
        bio,
        roles,
    )


def _member_row(database, member_id):
    rows = database.execute("SELECT * FROM team_members WHERE id=?", member_id)
    assert len(rows) == 1
    return rows[0]


def _columns(database, table="team_members"):
    return {
        row["name"]
        for row in database.execute("SELECT name FROM pragma_table_info(?)", table)
    }


# ---------------------------------------------------------------------------
# /api/team-members/<id>  (update_team_member)
# ---------------------------------------------------------------------------


def test_update_team_member_requires_login(client, database):
    _canonical_team_schema(database)
    _member(database, 1, "Ada")

    result = client.post("/api/team-members/1", json={"bio": "hello"})

    assert result.status_code == 401
    assert _message(result) == "Unauthorized"
    assert _member_row(database, 1)["bio"] == ""


def test_update_team_member_revokes_session_of_deactivated_account(client, database):
    """A session outlives its account only until the next request."""
    _canonical_team_schema(database)
    _member(database, 1, "Ada", user_id=1, bio="old")
    _login(client, database, uid=1, perms=("ADMIN",))
    database.execute("UPDATE users SET account_status='disabled' WHERE id=1")

    result = client.post("/api/team-members/1", json={"bio": "hello"})

    assert result.status_code == 401
    assert _message(result) == "Unauthorized"
    assert _member_row(database, 1)["bio"] == "old"
    with client.session_transaction() as state:
        assert "user_id" not in state


def test_update_team_member_revokes_session_after_auth_version_bump(client, database):
    """Password / team-permission changes bump auth_version and log you out."""
    _canonical_team_schema(database)
    _member(database, 1, "Ada", user_id=1, bio="old")
    _login(client, database, uid=1, perms=("SUPERADMIN",))
    database.execute("UPDATE users SET auth_version=auth_version+1 WHERE id=1")

    result = client.post("/api/team-members/1", json={"bio": "hello"})

    assert result.status_code == 401
    assert _message(result) == "Unauthorized"
    assert _member_row(database, 1)["bio"] == "old"


def test_update_team_member_rejects_users_without_staff_perms(client, database):
    _canonical_team_schema(database)
    _member(database, 1, "Ada", user_id=1)
    _login(client, database, uid=1)

    result = client.post("/api/team-members/1", json={"bio": "hello"})

    assert result.status_code == 403
    assert _message(result) == "Unauthorized"
    assert _member_row(database, 1)["bio"] == ""


def test_update_team_member_reports_missing_team_tables(client, database):
    """No team_members table at all -> the route says so instead of 500ing."""
    assert _columns(database) == set()
    _login(client, database, perms=("ADMIN",))

    result = client.post("/api/team-members/1", json={"bio": "hello"})

    assert result.status_code == 404
    assert _message(result) == "Team members are not configured"


def test_update_team_member_adds_missing_user_id_column(client, database):
    """A legacy team_members table is migrated in place before the update."""
    database.execute(
        "CREATE TABLE team_members (id integer PRIMARY KEY AUTOINCREMENT, "
        "section_id integer NOT NULL, display_name varchar(128) NOT NULL, "
        "bio text, roles text)"
    )
    database.execute(
        "INSERT INTO team_members (id, section_id, display_name, bio, roles) "
        "VALUES (1, 1, 'Legacy', '', 'Member')"
    )
    assert "user_id" not in _columns(database)
    _login(client, database, perms=("SUPERADMIN",))

    result = client.post("/api/team-members/1", json={"bio": "migrated"})

    assert result.status_code == 200
    assert _data(result) == {"id": 1}
    assert "user_id" in _columns(database)
    assert _member_row(database, 1)["bio"] == "migrated"


def test_update_team_member_missing_member(client, database):
    _canonical_team_schema(database)
    _login(client, database, perms=("ADMIN",))

    result = client.post("/api/team-members/999", json={"bio": "hello"})

    assert result.status_code == 404
    assert _message(result) == "Team member not found"


def test_update_team_member_empty_json_payload(client, database):
    _canonical_team_schema(database)
    _member(database, 1, "Ada", user_id=1)
    _login(client, database, perms=("ADMIN",))

    result = client.post("/api/team-members/1", json={})

    assert result.status_code == 400
    assert _message(result) == "No fields provided"


def test_update_team_member_admin_updates_multiple_fields(client, database):
    _canonical_team_schema(database)
    _member(database, 1, "Ada", user_id=7, bio="old", roles="Member")
    _login(client, database, uid=2, perms=("ADMIN",))

    result = client.post(
        "/api/team-members/1",
        json={"bio": "new bio", "roles": "Director", "nonsense": "ignored"},
    )

    assert result.status_code == 200
    assert _data(result) == {"id": 1}
    row = _member_row(database, 1)
    assert row["bio"] == "new bio"
    assert row["roles"] == "Director"
    assert row["display_name"] == "Ada"


def test_update_team_member_staff_cannot_edit_unlinked_row(client, database):
    """A staff member may only edit the row linked to their own account."""
    _canonical_team_schema(database)
    _member(database, 1, "Ada", user_id=None, bio="old")
    _login(client, database, uid=5, perms=("SITE_TESTER",))

    result = client.post("/api/team-members/1", json={"bio": "mine now"})

    assert result.status_code == 403
    assert _message(result) == "Unauthorized"
    assert _member_row(database, 1)["bio"] == "old"


def test_update_team_member_staff_cannot_edit_someone_else(client, database):
    _canonical_team_schema(database)
    _member(database, 1, "Ada", user_id=9, bio="old")
    _login(client, database, uid=5, perms=("CONTENT_MANAGER",))

    result = client.post("/api/team-members/1", json={"bio": "mine now"})

    assert result.status_code == 403
    assert _message(result) == "Unauthorized"
    assert _member_row(database, 1)["bio"] == "old"


def test_update_team_member_staff_cannot_set_roles(client, database):
    _canonical_team_schema(database)
    _member(database, 1, "Ada", user_id=5, roles="Member")
    _login(client, database, uid=5, perms=("PROBLEM_MANAGER",))

    result = client.post("/api/team-members/1", json={"bio": "hi", "roles": "Director"})

    assert result.status_code == 403
    assert _message(result) == "Roles can only be updated by admins"
    row = _member_row(database, 1)
    assert row["roles"] == "Member"
    assert row["bio"] == ""


def test_update_team_member_staff_gets_no_editable_fields(client, database):
    """Non-admins can't touch id/user_id, so such a payload is rejected."""
    _canonical_team_schema(database)
    _member(database, 1, "Ada", user_id=5)
    _login(client, database, uid=5, perms=("SITE_TESTER",))

    result = client.post("/api/team-members/1", json={"id": 4, "user_id": 8})

    assert result.status_code == 400
    assert _message(result) == "No editable fields provided"
    row = _member_row(database, 1)
    assert row["id"] == 1
    assert row["user_id"] == 5


def test_update_team_member_staff_updates_own_row_via_form(client, database):
    """Form bodies (no JSON content type) go through the form payload branch."""
    _canonical_team_schema(database)
    _member(database, 1, "Ada", user_id=5, bio="old")
    _login(client, database, uid=5, perms=("SITE_TESTER",))

    result = client.post(
        "/api/team-members/1", data={"bio": "written by me", "discord_username": "ada#1"}
    )

    assert result.status_code == 200
    assert _data(result) == {"id": 1}
    row = _member_row(database, 1)
    assert row["bio"] == "written by me"
    assert row["discord_username"] == "ada#1"
    assert row["roles"] == "Member"


def test_update_team_member_form_post_with_no_fields(client, database):
    """An empty form body yields an empty dict, not None."""
    _canonical_team_schema(database)
    _member(database, 1, "Ada", user_id=5)
    _login(client, database, uid=5, perms=("SITE_TESTER",))

    result = client.post("/api/team-members/1", data={})

    assert result.status_code == 400
    assert _message(result) == "No fields provided"


# ---------------------------------------------------------------------------
# /api/team-members/<id>/roles  (update_team_member_roles)
# ---------------------------------------------------------------------------


def test_update_roles_requires_admin(client, database):
    _canonical_team_schema(database)
    _member(database, 1, "Ada", user_id=5, roles="Member")
    _login(client, database, uid=5, perms=("SITE_TESTER",))

    result = client.post("/api/team-members/1/roles", json={"roles": "Boss"})

    assert result.status_code == 403
    assert _message(result) == "Unauthorized"
    assert _member_row(database, 1)["roles"] == "Member"


def test_update_roles_reports_missing_team_tables(client, database):
    assert _columns(database) == set()
    _login(client, database, perms=("ADMIN",))

    result = client.post("/api/team-members/1/roles", json={"roles": "Boss"})

    assert result.status_code == 404
    assert _message(result) == "Team members are not configured"


def test_update_roles_requires_a_role_column(client, database):
    """A schema without role/roles columns cannot store roles."""
    database.execute(
        "CREATE TABLE team_members (id integer PRIMARY KEY AUTOINCREMENT, "
        "section_id integer NOT NULL, user_id integer, "
        "display_name varchar(128) NOT NULL)"
    )
    database.execute(
        "INSERT INTO team_members (id, section_id, display_name) VALUES (1, 1, 'Ada')"
    )
    _login(client, database, perms=("ADMIN",))

    result = client.post("/api/team-members/1/roles", json={"roles": "Boss"})

    assert result.status_code == 400
    assert _message(result) == "Roles are not configured for team members"


def test_update_roles_missing_member(client, database):
    _canonical_team_schema(database)
    _login(client, database, perms=("ADMIN",))

    result = client.post("/api/team-members/42/roles", json={"roles": "Boss"})

    assert result.status_code == 404
    assert _message(result) == "Team member not found"


def test_update_roles_rejects_non_role_fields(client, database):
    _canonical_team_schema(database)
    _member(database, 1, "Ada", user_id=5, bio="old", roles="Member")
    _login(client, database, perms=("SUPERADMIN",))

    result = client.post("/api/team-members/1/roles", json={"bio": "hacked"})

    assert result.status_code == 400
    assert _message(result) == "No role fields provided"
    row = _member_row(database, 1)
    assert row["bio"] == "old"
    assert row["roles"] == "Member"


def test_update_roles_writes_only_role_columns(client, database):
    _canonical_team_schema(database)
    _member(database, 1, "Ada", user_id=5, bio="old", roles="Member")
    _login(client, database, perms=("ADMIN",))

    result = client.post(
        "/api/team-members/1/roles",
        json={"roles": "Executive Director", "bio": "should be ignored"},
    )

    assert result.status_code == 200
    assert _data(result) == {"id": 1}
    row = _member_row(database, 1)
    assert row["roles"] == "Executive Director"
    assert row["bio"] == "old"


def test_update_roles_accepts_form_bodies(client, database):
    _canonical_team_schema(database)
    _member(database, 1, "Ada", user_id=5, roles="Member")
    _login(client, database, perms=("ADMIN",))

    result = client.post("/api/team-members/1/roles", data={"roles": "Lead"})

    assert result.status_code == 200
    assert _member_row(database, 1)["roles"] == "Lead"


# ---------------------------------------------------------------------------
# instancer fakes -- no test may ever touch the network
# ---------------------------------------------------------------------------


class _FakeResponse:
    def __init__(
        self, *, ok=True, status_code=200, payload=None, text="", json_error=False
    ):
        self.ok = ok
        self.status_code = status_code
        self.text = text
        self._payload = payload if payload is not None else {}
        self._json_error = json_error

    def json(self):
        if self._json_error:
            raise ValueError("Expecting value: line 1 column 1 (char 0)")
        return self._payload


class _FakeRequests:
    """Stands in for the `requests` module inside views.api."""

    RequestException = requests.RequestException

    def __init__(self, response=None, error=None):
        self.response = response if response is not None else _FakeResponse()
        self.error = error
        self.calls = []

    def post(self, url, headers=None, json=None, timeout=None):
        self.calls.append(
            {"url": url, "headers": headers, "body": json, "timeout": timeout}
        )
        if self.error is not None:
            raise self.error
        return self.response

    @property
    def call(self):
        assert len(self.calls) == 1, self.calls
        return self.calls[0]


def _instancer(
    monkeypatch, response=None, error=None, token="s3cret", host="http://instancer.test"
):
    fake = _FakeRequests(response=response, error=error)
    monkeypatch.setattr("views.api.requests", fake)
    monkeypatch.setitem(app.config, "INSTANCER_TOKEN", token)
    monkeypatch.setitem(app.config, "INSTANCER_HOST", host)
    return fake


def _contest(database, cid="ctf", *, offset_seconds=-3600):
    """Create a contest starting `offset_seconds` from now (negative = past)."""
    database.execute(
        "INSERT INTO contests (id, name, start, end) VALUES "
        "(?, ?, datetime('now', ?), datetime('now', '+1 day'))",
        cid,
        cid.upper(),
        f"{offset_seconds} seconds",
    )


def _contest_problem(database, cid, pid, *, draft=0, flag="flag{x}"):
    database.execute(
        "INSERT INTO contest_problems (contest_id, problem_id, name, "
        "point_value, category, flag, draft) VALUES (?, ?, ?, 10, 'Misc', ?, ?)",
        cid,
        pid,
        pid,
        flag,
        draft,
    )


def _problem(database, pid, *, draft=0, flag="flag{y}"):
    database.execute(
        "INSERT INTO problems (id, name, point_value, category, flag, draft, "
        "instanced) VALUES (?, ?, 10, 'Misc', ?, ?, 1)",
        pid,
        pid,
        flag,
        draft,
    )


# ---------------------------------------------------------------------------
# /api/instancer/query
# ---------------------------------------------------------------------------


def test_query_instancer_requires_login(client, database, monkeypatch):
    fake = _instancer(monkeypatch)

    result = client.get("/api/instancer/query?id=p1")

    assert result.status_code == 401
    assert _message(result) == "Unauthorized"
    assert fake.calls == []


def test_query_instancer_rejects_session_of_banned_account(client, database, monkeypatch):
    """A banned account's live session cannot spin up instances."""
    fake = _instancer(monkeypatch)
    _problem(database, "p1")
    _login(client, database, uid=4)
    database.execute("UPDATE users SET banned=1 WHERE id=4")

    result = client.get("/api/instancer/query?id=p1")

    assert result.status_code == 401
    assert _message(result) == "Unauthorized"
    assert fake.calls == []


def test_query_instancer_requires_id(client, database, monkeypatch):
    _instancer(monkeypatch)
    _login(client, database)

    result = client.get("/api/instancer/query")

    assert result.status_code == 400
    assert _message(result) == "Must provide instancer ID"


def test_query_instancer_contest_not_found(client, database, monkeypatch):
    fake = _instancer(monkeypatch)
    _login(client, database)

    result = client.get("/api/instancer/query?id=ghost/p1")

    assert result.status_code == 404
    assert _message(result) == "Contest not found"
    assert fake.calls == []


def test_query_instancer_blocks_before_contest_start(client, database, monkeypatch):
    fake = _instancer(monkeypatch)
    _contest(database, "ctf", offset_seconds=3600)
    _contest_problem(database, "ctf", "p1")
    _login(client, database)

    result = client.get("/api/instancer/query?id=ctf/p1")

    assert result.status_code == 403
    assert _message(result) == "The contest has not started"
    assert fake.calls == []


def test_query_instancer_content_manager_sees_unstarted_draft(
    client, database, monkeypatch
):
    """CONTENT_MANAGER bypasses both the start time and the draft gate."""
    fake = _instancer(monkeypatch, _FakeResponse(payload={"host": "a.test"}))
    _contest(database, "ctf", offset_seconds=3600)
    _contest_problem(database, "ctf", "p1", draft=1)
    _login(client, database, uid=3, perms=("CONTENT_MANAGER",))

    result = client.get("/api/instancer/query?id=ctf/p1")

    assert result.status_code == 200
    assert _data(result) == {"host": "a.test"}
    assert fake.call["url"] == "http://instancer.test/api/v1/query"
    assert fake.call["body"] == {"name": "ctf/p1", "player": 3}


def test_query_instancer_contest_problem_missing(client, database, monkeypatch):
    _instancer(monkeypatch)
    _contest(database, "ctf")
    _login(client, database)

    result = client.get("/api/instancer/query?id=ctf/nope")

    assert result.status_code == 404
    assert _message(result) == "Problem not found"


def test_query_instancer_hides_draft_contest_problem(client, database, monkeypatch):
    _instancer(monkeypatch)
    _contest(database, "ctf")
    _contest_problem(database, "ctf", "p1", draft=1)
    _login(client, database)

    result = client.get("/api/instancer/query?id=ctf/p1")

    assert result.status_code == 404
    assert _message(result) == "Problem not found"


def test_query_instancer_contest_problem_success(client, database, monkeypatch):
    fake = _instancer(monkeypatch, _FakeResponse(payload={"state": "running"}))
    _contest(database, "ctf")
    _contest_problem(database, "ctf", "p1")
    _login(client, database, uid=11)

    result = client.get("/api/instancer/query?id=ctf/p1")

    assert result.status_code == 200
    assert _data(result) == {"state": "running"}
    assert fake.call["body"] == {"name": "ctf/p1", "player": 11}
    assert fake.call["headers"] == {"Authorization": "Bearer s3cret"}
    assert fake.call["timeout"] == app.config.get("EXTERNAL_REQUEST_TIMEOUT", 8)


def test_query_instancer_standalone_problem_missing(client, database, monkeypatch):
    _instancer(monkeypatch)
    _login(client, database)

    result = client.get("/api/instancer/query?id=nope")

    assert result.status_code == 404
    assert _message(result) == "Problem not found"


def test_query_instancer_hides_draft_standalone_problem(client, database, monkeypatch):
    _instancer(monkeypatch)
    _problem(database, "p1", draft=1)
    _login(client, database)

    result = client.get("/api/instancer/query?id=p1")

    assert result.status_code == 404
    assert _message(result) == "Problem not found"


def test_query_instancer_standalone_problem_success(client, database, monkeypatch):
    fake = _instancer(monkeypatch, _FakeResponse(payload={"ttl": 300}))
    _problem(database, "p1")
    _login(client, database, uid=4)

    result = client.get("/api/instancer/query?id=p1")

    assert result.status_code == 200
    assert _data(result) == {"ttl": 300}
    assert fake.call["url"] == "http://instancer.test/api/v1/query"
    assert fake.call["body"] == {"name": "p1", "player": 4}


# ---------------------------------------------------------------------------
# _instancer_post transport failures (exercised through /api/instancer/query)
# ---------------------------------------------------------------------------


def test_instancer_transport_error_is_reported_as_502(client, database, monkeypatch):
    fake = _instancer(monkeypatch, error=requests.ConnectionError("connection refused"))
    _problem(database, "p1")
    _login(client, database)

    result = client.get("/api/instancer/query?id=p1")

    assert result.status_code == 502
    assert _message(result) == ("Failed to get a valid response from the instance server")
    assert len(fake.calls) == 1


def test_instancer_error_status_is_propagated(client, database, monkeypatch):
    _instancer(
        monkeypatch, _FakeResponse(ok=False, status_code=503, text="instancer down")
    )
    _problem(database, "p1")
    _login(client, database)

    result = client.get("/api/instancer/query?id=p1")

    assert result.status_code == 503
    assert _message(result) == ("Failed to get a valid response from the instance server")


def test_instancer_unparseable_body_is_reported_as_502(client, database, monkeypatch):
    _instancer(monkeypatch, _FakeResponse(json_error=True, text="<html>"))
    _problem(database, "p1")
    _login(client, database)

    result = client.get("/api/instancer/query?id=p1")

    assert result.status_code == 502
    assert _message(result) == ("Failed to get a valid response from the instance server")


# ---------------------------------------------------------------------------
# /api/instancer/create
# ---------------------------------------------------------------------------


def test_create_instancer_requires_id(client, database, monkeypatch):
    _instancer(monkeypatch)
    _login(client, database)

    result = client.get("/api/instancer/create")

    assert result.status_code == 400
    assert _message(result) == "Must provide instancer ID"


def test_create_instancer_contest_not_found(client, database, monkeypatch):
    fake = _instancer(monkeypatch)
    _login(client, database)

    result = client.get("/api/instancer/create?id=ghost/p1")

    assert result.status_code == 404
    assert _message(result) == "Contest not found"
    assert fake.calls == []


def test_create_instancer_blocks_before_contest_start(client, database, monkeypatch):
    fake = _instancer(monkeypatch)
    _contest(database, "ctf", offset_seconds=600)
    _contest_problem(database, "ctf", "p1")
    _login(client, database, perms=("CONTENT_MANAGER",))

    result = client.get("/api/instancer/create?id=ctf/p1")

    assert result.status_code == 403
    assert _message(result) == "The contest has not started"
    assert fake.calls == []


def test_create_instancer_admin_starts_unstarted_contest_instance(
    client, database, monkeypatch
):
    fake = _instancer(monkeypatch, _FakeResponse(payload={"port": 31337}))
    _contest(database, "ctf", offset_seconds=600)
    _contest_problem(database, "ctf", "p1", draft=1, flag="flag{contest}")
    _login(client, database, uid=2, perms=("ADMIN",))

    result = client.get("/api/instancer/create?id=ctf/p1")

    assert result.status_code == 200
    assert _data(result) == {"port": 31337}
    assert fake.call["url"] == "http://instancer.test/api/v1/create"
    assert fake.call["body"] == {"name": "ctf/p1", "player": 2, "flag": "flag{contest}"}


def test_create_instancer_hides_draft_contest_problem(client, database, monkeypatch):
    _instancer(monkeypatch)
    _contest(database, "ctf")
    _contest_problem(database, "ctf", "p1", draft=1)
    _login(client, database)

    result = client.get("/api/instancer/create?id=ctf/p1")

    assert result.status_code == 404
    assert _message(result) == "Problem not found"


def test_create_instancer_contest_problem_success(client, database, monkeypatch):
    fake = _instancer(monkeypatch, _FakeResponse(payload={"host": "b.test"}))
    _contest(database, "ctf")
    _contest_problem(database, "ctf", "p1", flag="flag{live}")
    _login(client, database, uid=8)

    result = client.get("/api/instancer/create?id=ctf/p1")

    assert result.status_code == 200
    assert _data(result) == {"host": "b.test"}
    assert fake.call["body"]["flag"] == "flag{live}"


def test_create_instancer_standalone_problem_missing(client, database, monkeypatch):
    _instancer(monkeypatch)
    _login(client, database)

    result = client.get("/api/instancer/create?id=nope")

    assert result.status_code == 404
    assert _message(result) == "Problem not found"


def test_create_instancer_hides_draft_from_regular_users(client, database, monkeypatch):
    _instancer(monkeypatch)
    _problem(database, "p1", draft=1)
    _login(client, database, perms=("SITE_TESTER",))

    result = client.get("/api/instancer/create?id=p1")

    assert result.status_code == 404
    assert _message(result) == "Problem not found"


def test_create_instancer_problem_manager_sees_draft(client, database, monkeypatch):
    fake = _instancer(monkeypatch, _FakeResponse(payload={"host": "c.test"}))
    _problem(database, "p1", draft=1, flag="flag{draft}")
    _login(client, database, uid=6, perms=("PROBLEM_MANAGER",))

    result = client.get("/api/instancer/create?id=p1")

    assert result.status_code == 200
    assert _data(result) == {"host": "c.test"}
    assert fake.call["body"] == {"name": "p1", "player": 6, "flag": "flag{draft}"}


# ---------------------------------------------------------------------------
# /api/instancer/destroy
# ---------------------------------------------------------------------------


def test_destroy_instancer_requires_id(client, database, monkeypatch):
    _instancer(monkeypatch)
    _login(client, database)

    result = client.get("/api/instancer/destroy")

    assert result.status_code == 400
    assert _message(result) == "Must provide instancer ID"


def test_destroy_instancer_contest_not_found(client, database, monkeypatch):
    fake = _instancer(monkeypatch)
    _login(client, database)

    result = client.get("/api/instancer/destroy?id=ghost/p1")

    assert result.status_code == 404
    assert _message(result) == "Contest not found"
    assert fake.calls == []


def test_destroy_instancer_blocks_before_contest_start(client, database, monkeypatch):
    fake = _instancer(monkeypatch)
    _contest(database, "ctf", offset_seconds=900)
    _contest_problem(database, "ctf", "p1")
    _login(client, database)

    result = client.get("/api/instancer/destroy?id=ctf/p1")

    assert result.status_code == 403
    assert _message(result) == "The contest has not started"
    assert fake.calls == []


def test_destroy_instancer_hides_draft_contest_problem(client, database, monkeypatch):
    _instancer(monkeypatch)
    _contest(database, "ctf")
    _contest_problem(database, "ctf", "p1", draft=1)
    _login(client, database, perms=("SITE_TESTER",))

    result = client.get("/api/instancer/destroy?id=ctf/p1")

    assert result.status_code == 404
    assert _message(result) == "Problem not found"


def test_destroy_instancer_admin_destroys_unstarted_draft(client, database, monkeypatch):
    fake = _instancer(monkeypatch, _FakeResponse(payload={"destroyed": True}))
    _contest(database, "ctf", offset_seconds=900)
    _contest_problem(database, "ctf", "p1", draft=1)
    _login(client, database, uid=2, perms=("SUPERADMIN",))

    result = client.get("/api/instancer/destroy?id=ctf/p1")

    assert result.status_code == 200
    assert _data(result) == {"destroyed": True}
    assert fake.call["url"] == "http://instancer.test/api/v1/destroy"
    assert fake.call["body"] == {"name": "ctf/p1", "player": 2}


def test_destroy_instancer_standalone_problem_missing(client, database, monkeypatch):
    _instancer(monkeypatch)
    _login(client, database)

    result = client.get("/api/instancer/destroy?id=nope")

    assert result.status_code == 404
    assert _message(result) == "Problem not found"


def test_destroy_instancer_hides_draft_from_regular_users(client, database, monkeypatch):
    _instancer(monkeypatch)
    _problem(database, "p1", draft=1)
    _login(client, database)

    result = client.get("/api/instancer/destroy?id=p1")

    assert result.status_code == 404
    assert _message(result) == "Problem not found"


def test_destroy_instancer_standalone_problem_success(client, database, monkeypatch):
    fake = _instancer(monkeypatch, _FakeResponse(payload={"destroyed": True}))
    _problem(database, "p1")
    _login(client, database, uid=12)

    result = client.get("/api/instancer/destroy?id=p1")

    assert result.status_code == 200
    assert _data(result) == {"destroyed": True}
    assert fake.call["url"] == "http://instancer.test/api/v1/destroy"
    assert fake.call["body"] == {"name": "p1", "player": 12}
    assert "flag" not in fake.call["body"]
