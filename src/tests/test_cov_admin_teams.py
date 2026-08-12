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
"""

import builtins
import json
import os

import pytest
from werkzeug.security import check_password_hash, generate_password_hash

from application import app
from helpers import USER_PERM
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
# create_team_account
# ---------------------------------------------------------------------------


def test_create_team_account_get_renders_form(client, team_admin):
    response = client.get("/admin/createteamaccount")
    assert response.status_code == 200
    assert b"<form" in response.data


@pytest.mark.parametrize(
    "payload, status, message",
    [
        (
            {
                "username": "",
                "password": "longenough",
                "confirmation": "longenough",
                "email": "a@b.com",
            },
            400,
            b"Invalid username",
        ),
        (
            {
                "username": "bad name!",
                "password": "longenough",
                "confirmation": "longenough",
                "email": "a@b.com",
            },
            400,
            b"Invalid username",
        ),
        (
            {
                "username": "team",
                "password": "short",
                "confirmation": "short",
                "email": "a@b.com",
            },
            400,
            b"Password must be at least 8 characters",
        ),
        (
            {
                "username": "team",
                "password": "longenough",
                "confirmation": "different",
                "email": "a@b.com",
            },
            400,
            b"Passwords do not match",
        ),
        (
            {
                "username": "team",
                "password": "longenough",
                "confirmation": "longenough",
                "email": "a+tag@b.com",
            },
            400,
            b"Plus character not allowed in email",
        ),
    ],
)
def test_create_team_account_rejects_bad_input(
    client, team_admin, payload, status, message
):
    response = client.post("/admin/createteamaccount", data=payload)
    assert response.status_code == status
    assert message in response.data
    assert (
        team_admin.execute("SELECT COUNT(*) AS c FROM users WHERE team_account=1")[0]["c"]
        == 0
    )


def test_create_team_account_rejects_duplicate_username_and_email(client, team_admin):
    team_admin.execute(
        (
            "INSERT INTO users (id, username, password, email, join_date, verified) "
            "VALUES (50, 'taken', 'x', 'taken@example.com', datetime('now'), 1)"
        )
    )

    duplicate_name = client.post(
        "/admin/createteamaccount",
        data={
            "username": "taken",
            "password": "longenough",
            "confirmation": "longenough",
            "email": "fresh@example.com",
        },
    )
    assert duplicate_name.status_code == 409
    assert b"Username already exists" in duplicate_name.data

    duplicate_email = client.post(
        "/admin/createteamaccount",
        data={
            "username": "fresh",
            "password": "longenough",
            "confirmation": "longenough",
            "email": "TAKEN@example.com",
        },
    )
    assert duplicate_email.status_code == 409
    assert b"Email already exists" in duplicate_email.data

    assert team_admin.execute("SELECT COUNT(*) AS c FROM users")[0]["c"] == 3


@pytest.fixture
def posix_style_user_paths(monkeypatch):
    """Let ``metadata/users/<...>`` writes work on Windows.

    ``create_team_account`` builds the directory name from the raw cs50 result
    list, i.e. ``metadata/users/[{'id': 3}]``. That is a legal name on the POSIX
    deployment targets but NTFS reads the ``:`` as an alternate-data-stream
    separator and rejects it, so the two filesystem primitives are wrapped to
    substitute the colon. Every intercepted path is recorded so the test can
    assert on the exact path the route asked for.
    """
    recorded = {"dirs": [], "files": []}
    real_makedirs = os.makedirs
    real_open = builtins.open

    def _nt_safe(path):
        return path.replace(":", "_")

    def fake_makedirs(name, *args, **kwargs):
        if isinstance(name, str) and name.startswith("metadata/users/"):
            recorded["dirs"].append(name)
            name = _nt_safe(name)
        return real_makedirs(name, *args, **kwargs)

    def fake_open(file, *args, **kwargs):
        if isinstance(file, str) and file.startswith("metadata/users/"):
            recorded["files"].append(file)
            file = _nt_safe(file)
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr(os, "makedirs", fake_makedirs)
    monkeypatch.setattr(builtins, "open", fake_open)
    return recorded


def test_create_team_account_creates_verified_team_user(
    client, team_admin, tmp_path, monkeypatch, posix_style_user_paths
):
    monkeypatch.chdir(tmp_path)

    response = client.post(
        "/admin/createteamaccount",
        data={
            "username": "MATHCOUNTS[2024]",
            "password": "longenough",
            "confirmation": "longenough",
            "email": "Team@Example.com",
        },
    )
    assert response.status_code == 200

    user = team_admin.execute("SELECT * FROM users WHERE username='MATHCOUNTS[2024]'")[0]
    # Bracketed team names bypass verify_text on purpose.
    assert user["team_account"] == 1
    assert user["verified"] == 1
    assert user["email"] == "team@example.com"
    assert check_password_hash(user["password"], "longenough")

    expected_dir = "metadata/users/" + str([{"id": user["id"]}])
    assert posix_style_user_paths["dirs"] == [expected_dir]
    assert posix_style_user_paths["files"] == [
        expected_dir + "/profile.md",
        expected_dir + "/profile.html",
    ]
    created = (
        tmp_path / "metadata" / "users" / (str([{"id": user["id"]}]).replace(":", "_"))
    )
    assert (created / "profile.md").exists()
    assert (created / "profile.html").exists()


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
