"""Behavioural coverage for the team-admin routes in ``views.admin``.

The ``team_*`` tables are deliberately absent from the shared ``database``
fixture, so every test here builds the schema it needs. Two shapes exist in the
codebase and both are exercised:

* the *canonical* schema (``team_sections`` / ``team_members`` /
  ``team_flex_items``) enforced by ``team_data.require_team_schema`` and used by
  the ``/admin/team`` dashboard routes, and
* the *legacy profile* schema that ``_handle_team_member_form`` writes to
  (``full_name`` / ``roles_text`` / ``position`` / ``active`` columns plus the
  ``team_member_details`` / ``team_member_additional_info`` /
  ``team_member_flex_items`` child tables).

The competition-team console (``/admin/teams``) that replaced the deleted
``/admin/createteamaccount`` form is covered at the end of the module; its
tables *are* part of the shared fixture.
"""

import json
import time

import pytest
from werkzeug.security import generate_password_hash

from application import app
from helpers import USER_PERM
from services.team_security import InvalidTeamNameError
from services.teams import (
    ForbiddenTeamAction,
    TeamError,
    TeamNotFoundError,
    TeamStateError,
    UserNotEligibleError,
)
from views import admin as admin_view


PASSWORD = "team-admin-pw"


# ---------------------------------------------------------------------------
# schema / fixture helpers
# ---------------------------------------------------------------------------


def _create_canonical_team_schema(database, legacy_section=False):
    """The schema ``team_data.require_team_schema`` accepts.

    ``legacy_section`` adds the old free-text ``section`` column that
    ``admin_team_add_member`` / ``admin_team_update_member`` keep in sync via
    ``_legacy_section_value``.
    """
    extra = ", section varchar(128)" if legacy_section else ""
    database.execute(
        "CREATE TABLE team_sections (id integer PRIMARY KEY AUTOINCREMENT, "
        "name varchar(128) NOT NULL, slug varchar(128) NOT NULL, "
        "sort_order integer NOT NULL DEFAULT(0))"
    )
    database.execute(
        "CREATE TABLE team_members (id integer PRIMARY KEY AUTOINCREMENT, "
        "section_id integer NOT NULL, user_id integer, display_name varchar(128), "
        "birth_year integer, tops_username varchar(64), discord_username varchar(64), "
        "linkedin_url text, bio text, roles text, "
        f"sort_order integer NOT NULL DEFAULT(0){extra})"
    )
    database.execute(
        "CREATE TABLE team_flex_items (id integer PRIMARY KEY AUTOINCREMENT, "
        "member_id integer NOT NULL, content text NOT NULL, "
        "sort_order integer NOT NULL DEFAULT(0))"
    )


def _create_member_form_schema(database):
    """Canonical schema plus everything ``_handle_team_member_form`` writes."""
    database.execute(
        "CREATE TABLE team_sections (id integer PRIMARY KEY AUTOINCREMENT, "
        "name varchar(128) NOT NULL, slug varchar(128) NOT NULL, "
        "sort_order integer NOT NULL DEFAULT(0))"
    )
    database.execute(
        "CREATE TABLE team_members (id integer PRIMARY KEY AUTOINCREMENT, "
        "section_id integer NOT NULL, user_id integer, display_name varchar(128), "
        "birth_year integer, tops_username varchar(64), discord_username varchar(64), "
        "linkedin_url text, bio text, roles text, "
        "sort_order integer NOT NULL DEFAULT(0), full_name varchar(128), "
        "roles_text text, position integer NOT NULL DEFAULT(0), "
        "active boolean NOT NULL DEFAULT(1))"
    )
    database.execute(
        "CREATE TABLE team_flex_items (id integer PRIMARY KEY AUTOINCREMENT, "
        "member_id integer NOT NULL, content text NOT NULL, "
        "sort_order integer NOT NULL DEFAULT(0))"
    )
    database.execute(
        "CREATE TABLE team_member_details (id integer PRIMARY KEY AUTOINCREMENT, "
        "member_id integer NOT NULL, label text NOT NULL, value text, "
        "position integer NOT NULL DEFAULT(0))"
    )
    database.execute(
        "CREATE TABLE team_member_additional_info (id integer PRIMARY KEY AUTOINCREMENT, "
        "member_id integer NOT NULL, content text NOT NULL, "
        "position integer NOT NULL DEFAULT(0))"
    )
    database.execute(
        "CREATE TABLE team_member_flex_items (id integer PRIMARY KEY AUTOINCREMENT, "
        "member_id integer NOT NULL, content text NOT NULL, "
        "position integer NOT NULL DEFAULT(0))"
    )


def _add_user(database, uid, username, perms=()):
    database.execute(
        (
            "INSERT INTO users (id, username, password, email, join_date, verified) "
            "VALUES (?, ?, ?, ?, datetime('now'), 1)"
        ),
        uid,
        username,
        generate_password_hash(PASSWORD),
        f"{username}@example.com",
    )
    for perm in perms:
        database.execute(
            "INSERT INTO user_perms (user_id, perm_id) VALUES (?, ?)",
            uid,
            USER_PERM[perm],
        )


def _login(client, username):
    response = client.post("/login", data={"username": username, "password": PASSWORD})
    assert response.status_code == 302, (
        "login failed, later assertions would be meaningless"
    )


@pytest.fixture
def team_admin(client, database):
    """An admin (id 1) and a plain user (id 2), with the admin logged in."""
    _add_user(database, 1, "teamadmin", perms=("ADMIN",))
    _add_user(database, 2, "member_user")
    _login(client, "teamadmin")
    return database


def _install_member_form_helpers(monkeypatch, database):
    """Supply the two names ``_handle_team_member_form`` references but that the
    module never defines (see ``test_team_member_form_is_missing_its_helpers``).

    The stubs implement the contract the view and ``team_member_edit.html``
    expect, reading from the real database so the assertions stay behavioural.
    """

    def list_team_sections():
        return database.execute("SELECT * FROM team_sections ORDER BY sort_order, id")

    def fetch_team_member(member_id):
        rows = database.execute("SELECT * FROM team_members WHERE id=?", member_id)
        if not rows:
            return None
        member = dict(rows[0])
        member["details"] = database.execute(
            "SELECT * FROM team_member_details WHERE member_id=? ORDER BY position",
            member_id,
        )
        member["additional_info"] = database.execute(
            "SELECT * FROM team_member_additional_info WHERE member_id=? ORDER BY position",
            member_id,
        )
        member["flex_items"] = database.execute(
            "SELECT * FROM team_member_flex_items WHERE member_id=? ORDER BY position",
            member_id,
        )
        return member

    monkeypatch.setattr(
        admin_view, "list_team_sections", list_team_sections, raising=False
    )
    monkeypatch.setattr(admin_view, "fetch_team_member", fetch_team_member, raising=False)


# ---------------------------------------------------------------------------
# resolve_user_identifier
# ---------------------------------------------------------------------------


def test_resolve_user_identifier_blank_id_username_and_misses(database):
    _add_user(database, 7, "linkme")

    assert admin_view.resolve_user_identifier(None) == (None, None)
    assert admin_view.resolve_user_identifier("") == (None, None)
    # Whitespace-only input is treated exactly like an omitted field.
    assert admin_view.resolve_user_identifier("   \t ") == (None, None)

    # Numeric input is looked up by id, anything else by username.
    assert admin_view.resolve_user_identifier(" 7 ") == (7, None)
    assert admin_view.resolve_user_identifier("linkme") == (7, None)

    user_id, error = admin_view.resolve_user_identifier("404")
    assert user_id is None
    assert error == "No user found for '404'."

    user_id, error = admin_view.resolve_user_identifier("ghost")
    assert user_id is None
    assert error == "No user found for 'ghost'."


# ---------------------------------------------------------------------------
# _require_team_schema
# ---------------------------------------------------------------------------


def test_team_routes_500_when_team_tables_are_missing(client, team_admin):
    """Every team route aborts with 500 rather than an opaque SQL error."""
    assert not team_admin.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='team_members'"
    )

    assert client.post("/admin/team/member/1/delete").status_code == 500
    assert (
        client.post(
            "/admin/team/member/add", data={"section_id": "1", "display_name": "x"}
        ).status_code
        == 500
    )
    assert (
        client.post("/admin/team/section/1/order", data={"order": "[]"}).status_code
        == 500
    )
    assert (
        client.post("/admin/team/member/1/update", data={"display_name": "x"}).status_code
        == 500
    )
    assert client.get("/admin/team").status_code == 500


# ---------------------------------------------------------------------------
# admin_team_add_member
# ---------------------------------------------------------------------------


def test_admin_team_add_member_rejects_invalid_input(client, team_admin):
    _create_canonical_team_schema(team_admin)
    team_admin.execute(
        "INSERT INTO team_sections (id, name, slug, sort_order) VALUES (1, 'Devs', 'devs', 0)"
    )

    missing = client.post(
        "/admin/team/member/add",
        data={"section_id": "", "display_name": ""},
        follow_redirects=True,
    )
    assert b"Section and display name are required." in missing.data

    bad_section = client.post(
        "/admin/team/member/add",
        data={"section_id": "99", "display_name": "Nobody"},
        follow_redirects=True,
    )
    assert b"Selected section does not exist." in bad_section.data

    bad_user = client.post(
        "/admin/team/member/add",
        data={"section_id": "1", "display_name": "Nobody", "linked_user": "not_a_user"},
        follow_redirects=True,
    )
    assert b"No user found for &#39;not_a_user&#39;." in bad_user.data

    assert team_admin.execute("SELECT COUNT(*) AS c FROM team_members")[0]["c"] == 0


def test_admin_team_add_member_persists_links_flex_items_and_sort_order(
    client, team_admin
):
    # legacy_section=True so the mirrored free-text column is exercised too.
    _create_canonical_team_schema(team_admin, legacy_section=True)
    team_admin.execute(
        "INSERT INTO team_sections (id, name, slug, sort_order) VALUES (1, 'Devs', 'devs', 0)"
    )
    team_admin.execute(
        "INSERT INTO team_members (id, section_id, display_name, sort_order) "
        "VALUES (5, 1, 'Existing', 3)"
    )

    response = client.post(
        "/admin/team/member/add",
        data={
            "section_id": "1",
            "display_name": "  New Person  ",
            "linked_user": "member_user",
            "birth_year": "2004",
            "tops_username": "newperson",
            "discord_username": "newperson#1",
            # javascript: URLs must be dropped by safe_profile_url, not stored.
            "linkedin_url": "javascript:alert(1)",
            "bio": "Bio text",
            "roles": "Developer",
            "flex_items[]": ["First", "  ", "Second"],
        },
    )
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/admin/team")

    member = team_admin.execute(
        "SELECT * FROM team_members WHERE display_name='New Person'"
    )[0]
    assert member["user_id"] == 2
    assert member["birth_year"] == 2004
    assert member["tops_username"] == "newperson"
    assert member["linkedin_url"] is None
    assert member["roles"] == "Developer"
    # The legacy text column is populated from the section's slug.
    assert member["section"] == "devs"
    # sort_order continues after the highest existing member in the section.
    assert member["sort_order"] == 4

    items = team_admin.execute(
        "SELECT content, sort_order FROM team_flex_items WHERE member_id=? ORDER BY sort_order",
        member["id"],
    )
    assert [item["content"] for item in items] == ["First", "Second"]
    assert [item["sort_order"] for item in items] == [0, 1]


def test_admin_team_add_member_requires_admin(client, database):
    _add_user(database, 2, "member_user")
    _create_canonical_team_schema(database)
    _login(client, "member_user")

    response = client.post(
        "/admin/team/member/add", data={"section_id": "1", "display_name": "Sneaky"}
    )
    assert response.status_code == 302
    assert response.headers["Location"] == "/"
    assert database.execute("SELECT COUNT(*) AS c FROM team_members")[0]["c"] == 0


# ---------------------------------------------------------------------------
# admin_team_update_member
# ---------------------------------------------------------------------------


def test_admin_team_update_member_missing_and_invalid_input(client, team_admin):
    _create_canonical_team_schema(team_admin)
    team_admin.execute(
        "INSERT INTO team_sections (id, name, slug, sort_order) VALUES (1, 'Devs', 'devs', 0)"
    )
    team_admin.execute(
        "INSERT INTO team_members (id, section_id, display_name) VALUES (1, 1, 'Real Member')"
    )

    missing = client.post(
        "/admin/team/member/999/update",
        data={"display_name": "Ghost"},
        follow_redirects=True,
    )
    assert b"Team member not found." in missing.data

    blank = client.post(
        "/admin/team/member/1/update", data={"display_name": "   "}, follow_redirects=True
    )
    assert b"Display name is required." in blank.data

    bad_user = client.post(
        "/admin/team/member/1/update",
        data={"display_name": "Renamed", "linked_user": "nobody"},
        follow_redirects=True,
    )
    assert b"No user found for &#39;nobody&#39;." in bad_user.data

    # None of the failing requests may touch the row.
    assert (
        team_admin.execute("SELECT display_name FROM team_members WHERE id=1")[0][
            "display_name"
        ]
        == "Real Member"
    )


def test_admin_team_update_member_admin_updates_every_field(client, team_admin):
    _create_canonical_team_schema(team_admin)
    team_admin.execute(
        "INSERT INTO team_sections (id, name, slug, sort_order) VALUES (1, 'Devs', 'devs', 0)"
    )
    team_admin.execute(
        "INSERT INTO team_sections (id, name, slug, sort_order) VALUES (2, 'Setters', 'setters', 1)"
    )
    team_admin.execute(
        "INSERT INTO team_members (id, section_id, display_name, roles) "
        "VALUES (1, 1, 'Old Name', 'Old Role')"
    )
    team_admin.execute(
        "INSERT INTO team_flex_items (member_id, content, sort_order) VALUES (1, 'stale', 0)"
    )

    response = client.post(
        "/admin/team/member/1/update",
        data={
            "section_id": "2",
            "linked_user": "2",
            "display_name": "New Name",
            "birth_year": "1999",
            "tops_username": "tops",
            "discord_username": "disc",
            "linkedin_url": "https://linkedin.com/in/example",
            "bio": "Updated bio",
            "roles": "New Role",
            "flex_items[]": ["alpha", "", "beta"],
        },
    )
    assert response.status_code == 302

    member = team_admin.execute("SELECT * FROM team_members WHERE id=1")[0]
    assert member["section_id"] == 2
    assert member["user_id"] == 2
    assert member["display_name"] == "New Name"
    assert member["roles"] == "New Role"
    assert member["linkedin_url"] == "https://linkedin.com/in/example"
    assert member["bio"] == "Updated bio"

    items = team_admin.execute(
        "SELECT content FROM team_flex_items WHERE member_id=1 ORDER BY sort_order"
    )
    # The stale row is replaced, not appended to.
    assert [item["content"] for item in items] == ["alpha", "beta"]


def test_admin_team_update_member_non_admin_can_only_edit_own_profile(client, database):
    _add_user(database, 2, "member_user")
    _add_user(database, 3, "other_user")
    _create_canonical_team_schema(database)
    database.execute(
        "INSERT INTO team_sections (id, name, slug, sort_order) VALUES (1, 'Devs', 'devs', 0)"
    )
    database.execute(
        "INSERT INTO team_members (id, section_id, user_id, display_name, roles) "
        "VALUES (1, 1, 2, 'Mine', 'Keeper')"
    )
    database.execute(
        "INSERT INTO team_members (id, section_id, user_id, display_name) "
        "VALUES (2, 1, 3, 'Theirs')"
    )
    _login(client, "member_user")

    forbidden = client.post(
        "/admin/team/member/2/update", data={"display_name": "Hijacked"}
    )
    assert forbidden.status_code == 302
    assert forbidden.headers["Location"] == "/"
    assert (
        database.execute("SELECT display_name FROM team_members WHERE id=2")[0][
            "display_name"
        ]
        == "Theirs"
    )

    own = client.post(
        "/admin/team/member/1/update",
        data={
            "display_name": "My New Name",
            "bio": "Hello",
            "roles": "Escalated",
            "section_id": "99",
            "linked_user": "3",
        },
    )
    assert own.status_code == 302

    member = database.execute("SELECT * FROM team_members WHERE id=1")[0]
    assert member["display_name"] == "My New Name"
    assert member["bio"] == "Hello"
    # Non-admins cannot change roles, section or the linked account.
    assert member["roles"] == "Keeper"
    assert member["section_id"] == 1
    assert member["user_id"] == 2


def test_admin_team_update_member_legacy_section_column(client, team_admin):
    """The legacy ``section`` text column mirrors the section slug, and becomes
    NULL when the posted section id does not exist (``_legacy_section_value``)."""
    _create_canonical_team_schema(team_admin, legacy_section=True)
    team_admin.execute(
        "INSERT INTO team_sections (id, name, slug, sort_order) VALUES (1, 'Devs', 'devs', 0)"
    )
    team_admin.execute(
        "INSERT INTO team_members (id, section_id, display_name, section) "
        "VALUES (1, 1, 'Member', 'stale-slug')"
    )

    assert (
        client.post(
            "/admin/team/member/1/update",
            data={"display_name": "Member", "section_id": "1"},
        ).status_code
        == 302
    )
    assert (
        team_admin.execute("SELECT section FROM team_members WHERE id=1")[0]["section"]
        == "devs"
    )

    assert (
        client.post(
            "/admin/team/member/1/update",
            data={"display_name": "Member", "section_id": "42"},
        ).status_code
        == 302
    )
    row = team_admin.execute("SELECT section_id, section FROM team_members WHERE id=1")[0]
    assert row["section_id"] == 42
    assert row["section"] is None


# ---------------------------------------------------------------------------
# admin_team_delete_member
# ---------------------------------------------------------------------------


def test_admin_team_delete_member_removes_member_and_flex_items(client, team_admin):
    _create_canonical_team_schema(team_admin)
    team_admin.execute(
        "INSERT INTO team_sections (id, name, slug, sort_order) VALUES (1, 'Devs', 'devs', 0)"
    )
    for member_id, name in ((1, "Doomed"), (2, "Survivor")):
        team_admin.execute(
            "INSERT INTO team_members (id, section_id, display_name) VALUES (?, 1, ?)",
            member_id,
            name,
        )
        team_admin.execute(
            "INSERT INTO team_flex_items (member_id, content, sort_order) VALUES (?, ?, 0)",
            member_id,
            f"{name} item",
        )

    response = client.post("/admin/team/member/1/delete", follow_redirects=True)
    assert response.status_code == 200
    assert b"Team member removed." in response.data

    assert [
        row["display_name"]
        for row in team_admin.execute("SELECT display_name FROM team_members")
    ] == ["Survivor"]
    assert [
        row["content"]
        for row in team_admin.execute("SELECT content FROM team_flex_items")
    ] == ["Survivor item"]


# ---------------------------------------------------------------------------
# admin_team_reorder_section
# ---------------------------------------------------------------------------


def test_admin_team_reorder_section_applies_requested_order(client, team_admin):
    _create_canonical_team_schema(team_admin)
    team_admin.execute(
        "INSERT INTO team_sections (id, name, slug, sort_order) VALUES (1, 'Devs', 'devs', 0)"
    )
    for member_id in (1, 2, 3):
        team_admin.execute(
            "INSERT INTO team_members (id, section_id, display_name, sort_order) "
            "VALUES (?, 1, ?, 0)",
            member_id,
            f"M{member_id}",
        )
    # A member in another section must be untouched by the reorder.
    team_admin.execute(
        "INSERT INTO team_members (id, section_id, display_name, sort_order) "
        "VALUES (9, 2, 'Elsewhere', 7)"
    )

    response = client.post(
        "/admin/team/section/1/order",
        data={"order": json.dumps([3, 999, 1])},
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert b"Section order updated." in response.data

    order = {
        row["id"]: row["sort_order"]
        for row in team_admin.execute("SELECT id, sort_order FROM team_members")
    }
    # Listed-and-existing ids first, unlisted survivors appended in id order.
    assert order[3] == 0
    assert order[1] == 1
    assert order[2] == 2
    assert order[9] == 7


def test_admin_team_reorder_section_ignores_malformed_payload(client, team_admin):
    _create_canonical_team_schema(team_admin)
    team_admin.execute(
        "INSERT INTO team_sections (id, name, slug, sort_order) VALUES (1, 'Devs', 'devs', 0)"
    )
    for member_id, sort_order in ((1, 5), (2, 4)):
        team_admin.execute(
            "INSERT INTO team_members (id, section_id, display_name, sort_order) "
            "VALUES (?, 1, ?, ?)",
            member_id,
            f"M{member_id}",
            sort_order,
        )

    assert (
        client.post(
            "/admin/team/section/1/order", data={"order": "{not json"}
        ).status_code
        == 302
    )

    # Undecodable JSON degrades to "no explicit order": members keep their
    # relative id order and get compacted sort values.
    order = {
        row["id"]: row["sort_order"]
        for row in team_admin.execute("SELECT id, sort_order FROM team_members")
    }
    assert order == {1: 0, 2: 1}


# ---------------------------------------------------------------------------
# _render_team_dashboard / admin_team
# ---------------------------------------------------------------------------


def test_team_dashboard_renders_members_flex_items_and_linked_usernames(
    client, team_admin
):
    _create_canonical_team_schema(team_admin)
    team_admin.execute(
        "INSERT INTO team_sections (id, name, slug, sort_order) VALUES (1, 'Devs', 'devs', 0)"
    )
    team_admin.execute(
        "INSERT INTO team_sections (id, name, slug, sort_order) VALUES (2, 'Empty', 'empty', 1)"
    )
    team_admin.execute(
        "INSERT INTO team_members (id, section_id, user_id, display_name, roles) "
        "VALUES (1, 1, 2, 'Linked Person', 'Developer')"
    )
    # A member whose section no longer exists must be skipped, not crash.
    team_admin.execute(
        "INSERT INTO team_members (id, section_id, display_name) VALUES (2, 77, 'Orphan')"
    )
    team_admin.execute(
        "INSERT INTO team_flex_items (member_id, content, sort_order) "
        "VALUES (1, 'Loves graph theory', 0)"
    )

    response = client.get("/admin/team")
    assert response.status_code == 200
    body = response.data.decode()
    assert "Linked Person" in body
    assert "Loves graph theory" in body
    # The linked account is resolved to a username for the admin form.
    assert 'value="member_user"' in body
    # Admins see empty sections too; orphaned members appear nowhere.
    assert "Empty" in body
    assert "Orphan" not in body


def test_admin_team_endpoint_scopes_dashboard_to_the_logged_in_member(client, database):
    """``admin.admin_team`` is shadowed by ``admin.team_dashboard`` in the URL
    map (both register ``/admin/team``), so it is dispatched directly here."""
    _add_user(database, 2, "member_user")
    _add_user(database, 3, "other_user")
    _create_canonical_team_schema(database)
    database.execute(
        "INSERT INTO team_sections (id, name, slug, sort_order) VALUES (1, 'Devs', 'devs', 0)"
    )
    database.execute(
        "INSERT INTO team_members (id, section_id, user_id, display_name) "
        "VALUES (1, 1, 2, 'My Profile')"
    )
    database.execute(
        "INSERT INTO team_members (id, section_id, user_id, display_name) "
        "VALUES (2, 1, 3, 'Someone Else')"
    )
    database.execute(
        "INSERT INTO team_flex_items (member_id, content, sort_order) VALUES (1, 'Mine only', 0)"
    )

    from flask import session as flask_session

    with app.test_request_context("/admin/team"):
        flask_session["user_id"] = 2
        flask_session["username"] = "member_user"
        flask_session["perms"] = set()
        body = admin_view.admin_team()
    assert "My Profile" in body
    assert "Mine only" in body
    assert "Someone Else" not in body

    # A logged-in user with no team profile is bounced off the editor.
    with app.test_request_context("/admin/team"):
        flask_session["user_id"] = 99
        flask_session["username"] = "nobody"
        flask_session["perms"] = set()
        response = admin_view.admin_team()
    assert response.status_code == 302
    assert response.headers["Location"] == "/"


# ---------------------------------------------------------------------------
# create_team_account - the retired shared-login creator
#
# The security hardening on ``main`` deleted
# ``templates/admin/createteamaccount.html`` and reduced the view to a redirect
# onto the self-service competition-team console. There is no longer any input
# validation, password hashing or ``metadata/users`` profile scaffolding to
# test: the point of the route now is that it creates *nothing*.
# ---------------------------------------------------------------------------


def _user_snapshot(database):
    return sorted(
        row["username"] for row in database.execute("SELECT username FROM users")
    )


def test_create_team_account_get_redirects_to_the_competition_console(client, team_admin):
    response = client.get("/admin/createteamaccount")
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/admin/teams")

    # ...and following it lands on the competition console, not a creation form.
    landed = client.get("/admin/createteamaccount", follow_redirects=True)
    assert landed.status_code == 200
    assert b"Competition teams" in landed.data
    assert b"createteamaccount" not in landed.data
    assert _user_snapshot(team_admin) == ["member_user", "teamadmin"]


@pytest.mark.parametrize(
    "payload",
    [
        # Formerly rejected with 400 "Invalid username".
        {
            "username": "",
            "password": "longenough",
            "confirmation": "longenough",
            "email": "a@b.com",
        },
        # Formerly rejected with 400 "Password must be at least 8 characters".
        {
            "username": "team",
            "password": "short",
            "confirmation": "short",
            "email": "a@b.com",
        },
        # Formerly rejected with 409 "Username already exists".
        {
            "username": "teamadmin",
            "password": "longenough",
            "confirmation": "longenough",
            "email": "fresh@example.com",
        },
        # Formerly the success case: a bracketed name bypassed verify_text and
        # produced a verified team_account user plus a profile directory.
        {
            "username": "MATHCOUNTS[2024]",
            "password": "longenough",
            "confirmation": "longenough",
            "email": "Team@Example.com",
        },
    ],
    ids=["blank-username", "short-password", "duplicate-username", "formerly-valid"],
)
def test_create_team_account_post_no_longer_branches_on_its_payload(
    client, team_admin, payload
):
    """Valid and invalid payloads are now indistinguishable: one redirect, no
    row written, so no shared team login can be minted from this endpoint."""
    response = client.post("/admin/createteamaccount", data=payload)
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/admin/teams")

    assert _user_snapshot(team_admin) == ["member_user", "teamadmin"]
    assert (
        team_admin.execute("SELECT COUNT(*) AS c FROM users WHERE team_account=1")[0]["c"]
        == 0
    )


def test_create_team_account_is_still_admin_only(client, database):
    _add_user(database, 2, "member_user")
    _login(client, "member_user")

    response = client.post(
        "/admin/createteamaccount",
        data={
            "username": "sneaky",
            "password": "longenough",
            "confirmation": "longenough",
            "email": "sneaky@example.com",
        },
    )
    assert response.status_code == 302
    # admin_required bounces to the site root, *not* to /admin/teams.
    assert response.headers["Location"] == "/"
    assert _user_snapshot(database) == ["member_user"]


# ---------------------------------------------------------------------------
# competition team administration (the replacement subsystem)
# ---------------------------------------------------------------------------


def _seed_competition_team(client, name="Alpha Squad"):
    """Create a real team through the self-service route, then restore the
    admin session so the /admin/teams console can be exercised."""
    _login(client, "member_user")
    response = client.post("/teams", data={"name": name})
    assert response.status_code == 302, "team creation is a precondition here"
    _login(client, "teamadmin")


def _confirm_password(client):
    with client.session_transaction() as state:
        state["password_confirmed_at"] = int(time.time())


def test_competition_teams_rejects_an_unknown_status_filter(client, team_admin):
    """``admin_search`` raises ``TeamStateError`` for a filter outside the
    allow-list; the view turns that into 409 rather than a 500."""
    _seed_competition_team(client)

    ok = client.get("/admin/teams?q=Alpha&status=active")
    assert ok.status_code == 200
    assert b"Alpha Squad" in ok.data

    rejected = client.get("/admin/teams?status=deleted")
    assert rejected.status_code == 409
    assert b"Invalid team status filter." in rejected.data
    # The console still works afterwards; the filter was rejected, not the user.
    assert client.get("/admin/teams").status_code == 200


def test_competition_team_detail_reports_unknown_team_as_404(client, team_admin):
    _seed_competition_team(client)

    found = client.get("/admin/teams/1")
    assert found.status_code == 200
    assert b"Alpha Squad" in found.data

    missing = client.get("/admin/teams/9999")
    assert missing.status_code == 404
    assert b"Team not found." in missing.data


def test_competition_team_console_rechecks_permissions_against_the_database(
    client, team_admin
):
    """The session perm set gets a request past ``admin_required``, but the
    service re-reads ``user_perms``; a revoked admin is refused with 403."""
    _seed_competition_team(client)
    team_admin.execute("DELETE FROM user_perms WHERE user_id=1")

    listing = client.get("/admin/teams")
    assert listing.status_code == 403
    assert b"Administrator permission is required." in listing.data

    detail = client.get("/admin/teams/1")
    assert detail.status_code == 403
    assert b"Administrator permission is required." in detail.data


def test_competition_team_rename_rejects_an_invalid_name_with_400(client, team_admin):
    _seed_competition_team(client)
    _confirm_password(client)

    response = client.post(
        "/admin/teams/1/rename",
        data={"name": "no", "reason": "typo in the roster"},
    )
    assert response.status_code == 400
    assert b"Team names must be 3-48 characters" in response.data
    assert team_admin.execute("SELECT name FROM teams WHERE id=1")[0]["name"] == (
        "Alpha Squad"
    )

    accepted = client.post(
        "/admin/teams/1/rename",
        data={"name": "Beta Squad", "reason": "captain requested rename"},
    )
    assert accepted.status_code == 302
    assert accepted.headers["Location"].endswith("/admin/teams/1")
    assert team_admin.execute("SELECT name FROM teams WHERE id=1")[0]["name"] == (
        "Beta Squad"
    )


def test_competition_team_captain_transfer_rejects_a_missing_user_id(client, team_admin):
    """``int(None)`` raises ``TypeError``, which is neither a ``TeamError`` nor a
    ``ValueError``; the fallback arm of ``_competition_team_error`` answers 400."""
    _seed_competition_team(client)
    _confirm_password(client)
    captain_before = team_admin.execute("SELECT captain_user_id FROM teams WHERE id=1")[
        0
    ]["captain_user_id"]

    response = client.post(
        "/admin/teams/1/captain", data={"reason": "captain went inactive"}
    )
    assert response.status_code == 400
    assert (
        team_admin.execute("SELECT captain_user_id FROM teams WHERE id=1")[0][
            "captain_user_id"
        ]
        == captain_before
    )


@pytest.mark.parametrize(
    "error, expected",
    [
        (TeamNotFoundError("gone"), ("gone", 404)),
        (ForbiddenTeamAction("not yours"), ("not yours", 403)),
        (UserNotEligibleError("not eligible"), ("not eligible", 403)),
        (TeamStateError("conflict"), ("conflict", 409)),
        (InvalidTeamNameError("bad name"), ("bad name", 400)),
        (ValueError("bad value"), ("bad value", 400)),
        # An unclassified failure still degrades to a client error, never 500.
        (TeamError("unclassified"), ("unclassified", 400)),
    ],
)
def test_competition_team_error_maps_every_domain_failure_to_a_status(error, expected):
    """The whole mapping in one place, including the arms the routes above
    cannot reach. The message is echoed verbatim so admins see the real cause."""
    assert admin_view._competition_team_error(error) == expected


def test_admin_team_rate_key_is_scoped_per_administrator(client, database):
    """The limiter key must isolate admins from each other rather than sharing
    one bucket, and must still work before a session exists."""
    _add_user(database, 1, "teamadmin", perms=("ADMIN",))
    _login(client, "teamadmin")

    with app.test_request_context("/admin/teams/1/status"):
        from flask import session as flask_session

        flask_session["user_id"] = 1
        assert admin_view._admin_team_rate_key() == "team-admin:1"
        flask_session["user_id"] = 2
        assert admin_view._admin_team_rate_key() == "team-admin:2"

    # Anonymous callers fall back to the peer address, so one unauthenticated
    # client cannot exhaust every other client's allowance.
    with app.test_request_context(
        "/admin/teams/1/status", environ_base={"REMOTE_ADDR": "203.0.113.9"}
    ):
        assert admin_view._admin_team_rate_key() == "team-admin:203.0.113.9"


# ---------------------------------------------------------------------------
# _handle_team_member_form
# ---------------------------------------------------------------------------


def test_team_member_form_is_missing_its_helpers(client, team_admin):
    """``_handle_team_member_form`` calls ``list_team_sections()``, which the
    module never defines and never imports, so the editor is dead on arrival."""
    _create_member_form_schema(team_admin)

    with pytest.raises(NameError, match="list_team_sections"):
        client.get("/admin/team/member/new")


def test_team_member_form_get_renders_new_and_edit(client, team_admin, monkeypatch):
    _create_member_form_schema(team_admin)
    team_admin.execute(
        "INSERT INTO team_sections (id, name, slug, sort_order) VALUES (1, 'Devs', 'devs', 0)"
    )
    team_admin.execute(
        "INSERT INTO team_members (id, section_id, full_name, roles_text, position, active) "
        "VALUES (4, 1, 'Ada Lovelace', 'Analyst', 2, 1)"
    )
    team_admin.execute(
        "INSERT INTO team_member_details (member_id, label, value, position) "
        "VALUES (4, 'School', 'Analytical Engine High', 1)"
    )
    _install_member_form_helpers(monkeypatch, team_admin)

    new_page = client.get("/admin/team/member/new")
    assert new_page.status_code == 200
    assert b"Add Team Member" in new_page.data
    assert b"Devs" in new_page.data

    edit_page = client.get("/admin/team/member/4")
    assert edit_page.status_code == 200
    body = edit_page.data.decode()
    assert "Edit Team Member" in body
    assert 'value="Ada Lovelace"' in body
    assert "School: Analytical Engine High" in body


def test_team_member_form_rejects_missing_required_fields(
    client, team_admin, monkeypatch
):
    _create_member_form_schema(team_admin)
    team_admin.execute(
        "INSERT INTO team_sections (id, name, slug, sort_order) VALUES (1, 'Devs', 'devs', 0)"
    )
    _install_member_form_helpers(monkeypatch, team_admin)

    response = client.post(
        "/admin/team/member/new", data={"full_name": "   ", "section_id": "1"}
    )
    assert response.status_code == 400
    assert b"Name and section are required." in response.data
    assert team_admin.execute("SELECT COUNT(*) AS c FROM team_members")[0]["c"] == 0


def test_team_member_form_creates_member_with_children(client, team_admin, monkeypatch):
    _create_member_form_schema(team_admin)
    team_admin.execute(
        "INSERT INTO team_sections (id, name, slug, sort_order) VALUES (1, 'Devs', 'devs', 0)"
    )
    _install_member_form_helpers(monkeypatch, team_admin)

    response = client.post(
        "/admin/team/member/new",
        data={
            "full_name": "  Grace Hopper  ",
            "section_id": "1",
            "linkedin_url": "https://linkedin.com/in/grace",
            "roles_text": " Compiler Pioneer ",
            "position": "3",
            "active": "on",
            "details": "School: Yale\n: dropped\nNo separator\n\n",
            "additional_info": "First line\n\n  Second line  ",
            "flex_items": "Nanoseconds\n\nCOBOL",
        },
    )
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/admin/team")

    member = team_admin.execute("SELECT * FROM team_members")[0]
    assert member["full_name"] == "Grace Hopper"
    assert member["section_id"] == 1
    assert member["roles_text"] == "Compiler Pioneer"
    assert member["position"] == 3
    assert member["active"] == 1
    assert member["linkedin_url"] == "https://linkedin.com/in/grace"

    details = team_admin.execute(
        "SELECT label, value, position FROM team_member_details ORDER BY position"
    )
    # "label: value" is split; the blank-label line is dropped and a line with
    # no separator keeps an empty value.
    assert [(d["label"], d["value"]) for d in details] == [
        ("School", "Yale"),
        ("No separator", ""),
    ]
    assert [d["position"] for d in details] == [1, 2]

    info = team_admin.execute(
        "SELECT content, position FROM team_member_additional_info ORDER BY position"
    )
    assert [i["content"] for i in info] == ["First line", "Second line"]

    flex = team_admin.execute(
        "SELECT content, position FROM team_member_flex_items ORDER BY position"
    )
    assert [f["content"] for f in flex] == ["Nanoseconds", "COBOL"]
    assert [f["position"] for f in flex] == [1, 2]


def test_team_member_form_update_replaces_children(client, team_admin, monkeypatch):
    _create_member_form_schema(team_admin)
    team_admin.execute(
        "INSERT INTO team_sections (id, name, slug, sort_order) VALUES (1, 'Devs', 'devs', 0)"
    )
    team_admin.execute(
        "INSERT INTO team_sections (id, name, slug, sort_order) VALUES (2, 'Setters', 'set', 1)"
    )
    team_admin.execute(
        "INSERT INTO team_members (id, section_id, full_name, roles_text, position, active) "
        "VALUES (4, 1, 'Old Name', 'Old Role', 0, 1)"
    )
    team_admin.execute(
        "INSERT INTO team_member_details (member_id, label, value, position) "
        "VALUES (4, 'Stale', 'Detail', 1)"
    )
    team_admin.execute(
        "INSERT INTO team_member_additional_info (member_id, content, position) "
        "VALUES (4, 'Stale info', 1)"
    )
    team_admin.execute(
        "INSERT INTO team_member_flex_items (member_id, content, position) "
        "VALUES (4, 'Stale flex', 1)"
    )
    _install_member_form_helpers(monkeypatch, team_admin)

    response = client.post(
        "/admin/team/member/4",
        data={
            "full_name": "New Name",
            "section_id": "2",
            "roles_text": "",
            "position": "",
            "details": "Fresh: Detail",
            "additional_info": "Fresh info",
            "flex_items": "Fresh flex",
        },
    )
    assert response.status_code == 302

    members = team_admin.execute("SELECT * FROM team_members")
    assert len(members) == 1, "editing must update in place, not insert a second row"
    assert members[0]["full_name"] == "New Name"
    assert members[0]["section_id"] == 2
    assert members[0]["roles_text"] is None
    assert members[0]["position"] == 0
    # The unchecked "active" checkbox deactivates the profile.
    assert members[0]["active"] == 0

    assert [
        d["label"] for d in team_admin.execute("SELECT label FROM team_member_details")
    ] == ["Fresh"]
    assert [
        i["content"]
        for i in team_admin.execute("SELECT content FROM team_member_additional_info")
    ] == ["Fresh info"]
    assert [
        f["content"]
        for f in team_admin.execute("SELECT content FROM team_member_flex_items")
    ] == ["Fresh flex"]
