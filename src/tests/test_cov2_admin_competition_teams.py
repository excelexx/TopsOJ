"""Behavioural coverage for the competition-team mutation routes in ``views.admin``.

These are the five ``POST`` endpoints an administrator uses to repair a team
out-of-band: ``/admin/teams/<id>/rename``, ``.../captain``, ``.../members/add``,
``.../members/<uid>/remove`` and ``.../legacy-link``.  Every one of them is
guarded twice -- ``admin_required`` on the session and ``_admin_team_reauth``
on a *recent* password confirmation -- and then delegates to
``services.teams.TeamService``, whose exceptions are mapped to HTTP status
codes by ``_competition_team_error``.

The tests below drive each guard, each error class the mapper distinguishes
(404 / 403 / 409 / 400) and each success path, asserting on the response, the
redirect target, and the resulting database rows (team, memberships,
``users.auth_version`` and the ``team_audit_events`` trail).
"""

import json
import time

import pytest
from werkzeug.security import generate_password_hash

from application import db
from helpers import USER_PERM


PASSWORD = "competition-team-admin-pw"

ADMIN_ID = 1
ADMIN_NAME = "root"


# ---------------------------------------------------------------------------
# seeding helpers
# ---------------------------------------------------------------------------


def _seed_user(
    user_id,
    username,
    *,
    admin=False,
    verified=1,
    banned=0,
    team_account=0,
    account_status="active",
):
    db.execute(
        (
            "INSERT INTO users (id,username,password,email,verified,banned,"
            "team_account,account_status,auth_version) "
            "VALUES (?,?,?,?,?,?,?,?,1)"
        ),
        user_id,
        username,
        generate_password_hash(PASSWORD),
        f"{username}@example.test",
        verified,
        banned,
        team_account,
        account_status,
    )
    if admin:
        db.execute(
            "INSERT INTO user_perms (id,user_id,perm_id) VALUES (?,?,?)",
            user_id,
            user_id,
            USER_PERM["ADMIN"],
        )


def _seed_admin():
    _seed_user(ADMIN_ID, ADMIN_NAME, admin=True)


def _seed_team(team_id, name, captain_id, *, status="active", members=()):
    """Create a team plus its captain membership and any extra members."""
    db.execute(
        (
            "INSERT INTO teams (id,name,normalized_name,status,captain_user_id,"
            "created_by_user_id) VALUES (?,?,?,?,?,?)"
        ),
        team_id,
        name,
        name.casefold(),
        status,
        captain_id,
        captain_id,
    )
    db.execute(
        (
            "INSERT INTO team_memberships (team_id,user_id,role,added_by_user_id) "
            "VALUES (?,?,'captain',?)"
        ),
        team_id,
        captain_id,
        captain_id,
    )
    for user_id, role in members:
        db.execute(
            (
                "INSERT INTO team_memberships (team_id,user_id,role,added_by_user_id) "
                "VALUES (?,?,?,?)"
            ),
            team_id,
            user_id,
            role,
            captain_id,
        )


def _login_admin(
    client,
    *,
    user_id=ADMIN_ID,
    username=ADMIN_NAME,
    perms=(USER_PERM["ADMIN"],),
    confirmed=True,
):
    with client.session_transaction() as state:
        state.clear()
        state["user_id"] = user_id
        state["username"] = username
        state["auth_version"] = 1
        state["perms"] = set(perms)
        if confirmed:
            state["password_confirmed_at"] = int(time.time())


def _team(team_id=1):
    return db.execute("SELECT * FROM teams WHERE id=?", team_id)[0]


def _membership(team_id, user_id):
    rows = db.execute(
        "SELECT * FROM team_memberships WHERE team_id=? AND user_id=? ORDER BY id DESC",
        team_id,
        user_id,
    )
    return rows[0] if rows else None


def _auth_version(user_id):
    return db.execute("SELECT auth_version FROM users WHERE id=?", user_id)[0][
        "auth_version"
    ]


def _audit(action=None):
    if action is None:
        return db.execute("SELECT * FROM team_audit_events ORDER BY id")
    return db.execute(
        "SELECT * FROM team_audit_events WHERE action=? ORDER BY id", action
    )


@pytest.fixture
def basic_team(client, database):
    """One admin, a two-person team (captain 2 / member 3) and a spare user 4."""
    _seed_admin()
    _seed_user(2, "captain")
    _seed_user(3, "member")
    _seed_user(4, "loner")
    _seed_team(1, "Alpha Squad", 2, members=[(3, "member")])
    _login_admin(client)
    return client


# ---------------------------------------------------------------------------
# /admin/teams/<id>/rename
# ---------------------------------------------------------------------------


def test_rename_requires_recent_password_confirmation(client, database):
    _seed_admin()
    _seed_user(2, "captain")
    _seed_team(1, "Alpha Squad", 2)
    _login_admin(client, confirmed=False)

    response = client.post(
        "/admin/teams/1/rename", data={"name": "Beta Squad", "reason": "court order"}
    )

    assert response.status_code == 428
    assert b"Recent password confirmation required" in response.data
    assert _team()["name"] == "Alpha Squad"
    assert _audit() == []


def test_rename_rejects_invalid_team_name(basic_team):
    response = basic_team.post(
        "/admin/teams/1/rename", data={"name": "no", "reason": "typo fix"}
    )

    assert response.status_code == 400
    assert b"3-48 characters" in response.data
    assert _team()["name"] == "Alpha Squad"
    assert _audit("admin.team_renamed") == []


def test_rename_requires_an_administrator_reason(basic_team):
    response = basic_team.post(
        "/admin/teams/1/rename", data={"name": "Beta Squad", "reason": "x"}
    )

    assert response.status_code == 409
    assert b"reason of 3-500 characters" in response.data
    assert _team()["name"] == "Alpha Squad"


def test_rename_rejects_stale_version(basic_team):
    response = basic_team.post(
        "/admin/teams/1/rename",
        data={"name": "Beta Squad", "reason": "support ticket 91", "version": "99"},
    )

    # StaleTeamVersionError is a sibling of TeamStateError, so the mapper falls
    # through to its 400 default rather than reporting a 409 conflict.
    assert response.status_code == 400
    assert b"reload and try again" in response.data
    assert _team()["name"] == "Alpha Squad"


def test_rename_rejects_a_name_another_team_already_uses(basic_team):
    _seed_user(5, "rival")
    _seed_team(2, "Beta Squad", 5)

    response = basic_team.post(
        "/admin/teams/1/rename",
        data={"name": "Beta Squad", "reason": "requested by captain"},
    )

    assert response.status_code == 409
    assert _team(1)["name"] == "Alpha Squad"
    assert _team(2)["name"] == "Beta Squad"


def test_rename_unknown_team_is_not_found(basic_team):
    response = basic_team.post(
        "/admin/teams/404/rename",
        data={"name": "Ghost Squad", "reason": "cleanup sweep"},
    )

    assert response.status_code == 404
    assert b"Team not found." in response.data


def test_rename_without_database_admin_permission_is_forbidden(client, database):
    # The session claims ADMIN (so ``admin_required`` passes) but the account has
    # no user_perms row, so the service refuses the action.
    _seed_user(ADMIN_ID, ADMIN_NAME)
    _seed_user(2, "captain")
    _seed_team(1, "Alpha Squad", 2)
    _login_admin(client)

    response = client.post(
        "/admin/teams/1/rename",
        data={"name": "Beta Squad", "reason": "impersonation attempt"},
    )

    assert response.status_code == 403
    assert b"Administrator permission is required." in response.data
    assert _team()["name"] == "Alpha Squad"


def test_rename_succeeds_and_records_an_audit_event(basic_team):
    version = _team()["version"]

    response = basic_team.post(
        "/admin/teams/1/rename",
        data={
            "name": "  Beta   Squad ",
            "reason": "  duplicate  branding  ",
            "version": str(version),
        },
    )

    assert response.status_code == 302
    assert response.headers["Location"].endswith("/admin/teams/1")

    team = _team()
    assert team["name"] == "Beta Squad"
    assert team["normalized_name"] == "beta squad"
    assert team["version"] == version + 1

    event = _audit("admin.team_renamed")[0]
    assert event["actor_user_id"] == ADMIN_ID
    assert event["reason"] == "duplicate branding"
    assert json.loads(event["before_json"]) == {"name": "Alpha Squad"}
    assert json.loads(event["after_json"]) == {"name": "Beta Squad"}
    assert event["request_id"]


# ---------------------------------------------------------------------------
# /admin/teams/<id>/captain
# ---------------------------------------------------------------------------


def test_captain_transfer_requires_recent_password_confirmation(client, database):
    _seed_admin()
    _seed_user(2, "captain")
    _seed_user(3, "member")
    _seed_team(1, "Alpha Squad", 2, members=[(3, "member")])
    _login_admin(client, confirmed=False)

    response = client.post(
        "/admin/teams/1/captain", data={"user_id": "3", "reason": "captain inactive"}
    )

    assert response.status_code == 428
    assert _team()["captain_user_id"] == 2


def test_captain_transfer_rejects_a_missing_user_id(basic_team):
    response = basic_team.post("/admin/teams/1/captain", data={"reason": "handover"})

    assert response.status_code == 400
    assert _team()["captain_user_id"] == 2


def test_captain_transfer_rejects_a_non_numeric_user_id(basic_team):
    response = basic_team.post(
        "/admin/teams/1/captain", data={"user_id": "three", "reason": "handover"}
    )

    assert response.status_code == 400
    assert _team()["captain_user_id"] == 2


def test_captain_transfer_rejects_a_non_member_target(basic_team):
    response = basic_team.post(
        "/admin/teams/1/captain", data={"user_id": "4", "reason": "handover request"}
    )

    assert response.status_code == 409
    assert b"another active member" in response.data
    assert _team()["captain_user_id"] == 2
    assert _membership(1, 4) is None


def test_captain_transfer_to_the_incumbent_is_rejected(basic_team):
    response = basic_team.post(
        "/admin/teams/1/captain", data={"user_id": "2", "reason": "no-op handover"}
    )

    assert response.status_code == 409
    assert _membership(1, 2)["role"] == "captain"


def test_captain_transfer_unknown_team_is_not_found(basic_team):
    response = basic_team.post(
        "/admin/teams/404/captain", data={"user_id": "3", "reason": "handover request"}
    )

    assert response.status_code == 404


def test_captain_transfer_succeeds_and_rotates_sessions(basic_team):
    before_captain = _auth_version(2)
    before_target = _auth_version(3)
    version = _team()["version"]

    response = basic_team.post(
        "/admin/teams/1/captain",
        data={"user_id": "3", "reason": "captain unreachable", "version": str(version)},
    )

    assert response.status_code == 302
    assert response.headers["Location"].endswith("/admin/teams/1")

    assert _team()["captain_user_id"] == 3
    assert _membership(1, 3)["role"] == "captain"
    assert _membership(1, 2)["role"] == "co_captain"
    assert _auth_version(2) == before_captain + 1
    assert _auth_version(3) == before_target + 1

    event = _audit("admin.captain_transferred")[0]
    assert event["subject_user_id"] == 3
    assert event["reason"] == "captain unreachable"
    assert json.loads(event["before_json"]) == {"captain_user_id": 2}
    assert json.loads(event["after_json"]) == {"captain_user_id": 3}


# ---------------------------------------------------------------------------
# /admin/teams/<id>/members/add
# ---------------------------------------------------------------------------


def test_add_member_requires_recent_password_confirmation(client, database):
    _seed_admin()
    _seed_user(2, "captain")
    _seed_user(4, "loner")
    _seed_team(1, "Alpha Squad", 2)
    _login_admin(client, confirmed=False)

    response = client.post(
        "/admin/teams/1/members/add", data={"user_id": "4", "reason": "manual repair"}
    )

    assert response.status_code == 428
    assert _membership(1, 4) is None


def test_add_member_rejects_a_missing_user_id(basic_team):
    response = basic_team.post("/admin/teams/1/members/add", data={"reason": "repair"})

    assert response.status_code == 400
    assert db.execute("SELECT COUNT(*) AS cnt FROM team_memberships")[0]["cnt"] == 2


def test_add_member_rejects_an_unverified_account(basic_team):
    _seed_user(5, "pending", verified=0)

    response = basic_team.post(
        "/admin/teams/1/members/add",
        data={"user_id": "5", "reason": "support request"},
    )

    assert response.status_code == 403
    assert b"verified, enabled individual account" in response.data
    assert _membership(1, 5) is None


def test_add_member_rejects_a_user_already_on_a_team(basic_team):
    _seed_user(5, "rival")
    _seed_team(2, "Beta Squad", 5)

    response = basic_team.post(
        "/admin/teams/1/members/add",
        data={"user_id": "5", "reason": "poaching attempt"},
    )

    assert response.status_code == 409
    assert b"already belongs to a team" in response.data
    assert _membership(1, 5) is None
    assert _membership(2, 5)["role"] == "captain"


def test_add_member_rejects_a_suspended_team(basic_team):
    db.execute("UPDATE teams SET status='suspended' WHERE id=1")

    response = basic_team.post(
        "/admin/teams/1/members/add", data={"user_id": "4", "reason": "manual repair"}
    )

    assert response.status_code == 409
    assert b"not active" in response.data
    assert _membership(1, 4) is None


def test_add_member_rejects_a_full_team(basic_team):
    _seed_user(5, "third")
    _seed_user(6, "fourth")
    db.execute(
        (
            "INSERT INTO team_memberships (team_id,user_id,role,added_by_user_id) "
            "VALUES (1,5,'member',2),(1,6,'member',2)"
        )
    )

    response = basic_team.post(
        "/admin/teams/1/members/add", data={"user_id": "4", "reason": "one too many"}
    )

    assert response.status_code == 409
    assert _membership(1, 4) is None
    assert (
        db.execute(
            "SELECT COUNT(*) AS cnt FROM team_memberships WHERE team_id=1 "
            "AND status='active'"
        )[0]["cnt"]
        == 4
    )


def test_add_member_succeeds_and_revokes_pending_invitations(basic_team):
    db.execute(
        (
            "INSERT INTO team_invitations (team_id,target_user_id,invited_by_user_id,"
            "token_digest,status,expires_at) "
            "VALUES (1,4,2,'digest-for-loner','pending',datetime('now','+1 day'))"
        )
    )
    before = _auth_version(4)

    response = basic_team.post(
        "/admin/teams/1/members/add",
        data={"user_id": "4", "reason": "captain lost account access"},
    )

    assert response.status_code == 302
    assert response.headers["Location"].endswith("/admin/teams/1")

    membership = _membership(1, 4)
    assert membership["role"] == "member"
    assert membership["status"] == "active"
    assert membership["added_by_user_id"] == ADMIN_ID
    assert _auth_version(4) == before + 1
    assert db.execute("SELECT status FROM team_invitations")[0]["status"] == "revoked"

    event = _audit("admin.member_added")[0]
    assert event["subject_user_id"] == 4
    assert event["reason"] == "captain lost account access"
    assert json.loads(event["after_json"]) == {"role": "member"}


# ---------------------------------------------------------------------------
# /admin/teams/<id>/members/<uid>/remove
# ---------------------------------------------------------------------------


def test_remove_member_requires_recent_password_confirmation(client, database):
    _seed_admin()
    _seed_user(2, "captain")
    _seed_user(3, "member")
    _seed_team(1, "Alpha Squad", 2, members=[(3, "member")])
    _login_admin(client, confirmed=False)

    response = client.post(
        "/admin/teams/1/members/3/remove", data={"reason": "code of conduct"}
    )

    assert response.status_code == 428
    assert _membership(1, 3)["status"] == "active"


def test_remove_member_refuses_to_remove_the_captain(basic_team):
    response = basic_team.post(
        "/admin/teams/1/members/2/remove", data={"reason": "code of conduct"}
    )

    assert response.status_code == 409
    assert b"Transfer captaincy before removing the captain." in response.data
    assert _membership(1, 2)["status"] == "active"


def test_remove_member_rejects_a_user_who_is_not_a_member(basic_team):
    response = basic_team.post(
        "/admin/teams/1/members/4/remove", data={"reason": "mistaken identity"}
    )

    assert response.status_code == 409
    assert b"not an active member" in response.data


def test_remove_member_requires_a_reason(basic_team):
    response = basic_team.post("/admin/teams/1/members/3/remove", data={})

    assert response.status_code == 409
    assert b"reason of 3-500 characters" in response.data
    assert _membership(1, 3)["status"] == "active"


def test_remove_member_unknown_team_is_not_found(basic_team):
    response = basic_team.post(
        "/admin/teams/404/members/3/remove", data={"reason": "cleanup sweep"}
    )

    assert response.status_code == 404
    assert _membership(1, 3)["status"] == "active"


def test_remove_member_succeeds_and_ends_the_membership(basic_team):
    before = _auth_version(3)
    version = _team()["version"]

    response = basic_team.post(
        "/admin/teams/1/members/3/remove", data={"reason": "code of conduct case 12"}
    )

    assert response.status_code == 302
    assert response.headers["Location"].endswith("/admin/teams/1")

    membership = _membership(1, 3)
    assert membership["status"] == "removed"
    assert membership["ended_at"] is not None
    assert _auth_version(3) == before + 1
    assert _team()["version"] == version + 1

    event = _audit("admin.member_removed")[0]
    assert event["subject_user_id"] == 3
    assert event["reason"] == "code of conduct case 12"
    assert json.loads(event["before_json"]) == {"role": "member"}


# ---------------------------------------------------------------------------
# /admin/teams/<id>/legacy-link
# ---------------------------------------------------------------------------


def _seed_legacy_account(legacy_user_id, username, *, linked_team_id=None):
    db.execute(
        (
            "INSERT INTO legacy_team_accounts (legacy_user_id,original_username,"
            "original_email,disabled_at,disabled_reason,linked_team_id) "
            "VALUES (?,?,?,datetime('now'),'shared login disabled',?)"
        ),
        legacy_user_id,
        username,
        f"{username}@example.test",
        linked_team_id,
    )


def test_legacy_link_requires_recent_password_confirmation(client, database):
    _seed_admin()
    _seed_user(2, "captain")
    _seed_team(1, "Alpha Squad", 2)
    _seed_legacy_account(90, "oldteam")
    _login_admin(client, confirmed=False)

    response = client.post(
        "/admin/teams/1/legacy-link",
        data={"legacy_user_id": "90", "reason": "history merge"},
    )

    assert response.status_code == 428
    assert (
        db.execute("SELECT linked_team_id FROM legacy_team_accounts")[0]["linked_team_id"]
        is None
    )


def test_legacy_link_rejects_a_missing_legacy_user_id(basic_team):
    _seed_legacy_account(90, "oldteam")

    response = basic_team.post(
        "/admin/teams/1/legacy-link", data={"reason": "history merge"}
    )

    assert response.status_code == 400
    assert (
        db.execute("SELECT linked_team_id FROM legacy_team_accounts")[0]["linked_team_id"]
        is None
    )


def test_legacy_link_rejects_an_unknown_legacy_identity(basic_team):
    response = basic_team.post(
        "/admin/teams/1/legacy-link",
        data={"legacy_user_id": "9999", "reason": "history merge"},
    )

    assert response.status_code == 409
    assert b"legacy team identity does not exist" in response.data


def test_legacy_link_unknown_team_is_not_found(basic_team):
    _seed_legacy_account(90, "oldteam")

    response = basic_team.post(
        "/admin/teams/404/legacy-link",
        data={"legacy_user_id": "90", "reason": "history merge"},
    )

    assert response.status_code == 404
    assert (
        db.execute("SELECT linked_team_id FROM legacy_team_accounts")[0]["linked_team_id"]
        is None
    )


def test_legacy_link_succeeds_without_rewriting_original_history(basic_team):
    _seed_legacy_account(90, "oldteam")
    db.execute(
        (
            "INSERT INTO submissions (id,user_id,problem_id,correct,submitted) "
            "VALUES (1,90,'oldproblem',1,'42')"
        )
    )

    response = basic_team.post(
        "/admin/teams/1/legacy-link",
        data={"legacy_user_id": "90", "reason": "2024 roster continuity"},
    )

    assert response.status_code == 302
    assert response.headers["Location"].endswith("/admin/teams/1")

    legacy = db.execute("SELECT * FROM legacy_team_accounts")[0]
    assert legacy["linked_team_id"] == 1
    assert legacy["linked_by_user_id"] == ADMIN_ID
    assert legacy["linked_reason"] == "2024 roster continuity"
    assert legacy["linked_at"] is not None
    # The submission history stays attached to the original legacy account.
    assert db.execute("SELECT user_id FROM submissions WHERE id=1")[0]["user_id"] == 90

    event = _audit("admin.legacy_history_linked")[0]
    assert event["subject_user_id"] == 90
    assert json.loads(event["before_json"]) == {"linked_team_id": None}
    assert json.loads(event["after_json"]) == {"linked_team_id": 1}
