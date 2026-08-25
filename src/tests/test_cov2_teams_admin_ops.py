"""Behavioural coverage for the administrator surface of ``services.teams``.

Every test drives ``TeamService.admin_*`` directly so the authorization,
validation and audit guarantees are asserted independently of the HTTP layer.
"""

import json

import pytest

from application import db
from helpers import USER_PERM
from services.team_repository import TeamRepository, TeamTransaction
from services.team_security import InvalidTeamNameError
from services.teams import (
    ForbiddenTeamAction,
    StaleTeamVersionError,
    TeamNotFoundError,
    TeamService,
    TeamStateError,
    UserNotEligibleError,
)

ADMIN_ID = 90

# Creating a team also issues the captain's first join code, in the same
# transaction, so a freshly created team already has two audit rows.
TEAM_CREATED_AUDIT = ["team.created", "join_code.created"]


@pytest.fixture
def service(database):
    return TeamService(
        TeamRepository(db),
        token_pepper="pepper-for-admin-ops-tests",
        request_id_factory=lambda: "request-admin",
        network_digest_factory=lambda: "network-admin",
    )


def seed_user(
    user_id, username=None, *, verified=1, status="active", team_account=0, banned=0
):
    username = username or f"user{user_id}"
    db.execute(
        "INSERT INTO users "
        "(id,username,password,email,verified,account_status,team_account,banned) "
        "VALUES (?,?,?,?,?,?,?,?)",
        user_id,
        username,
        "not-used",
        f"{username}@example.test",
        verified,
        status,
        team_account,
        banned,
    )


def seed_admin(user_id=ADMIN_ID, perm=USER_PERM["ADMIN"]):
    seed_user(user_id, f"admin{user_id}")
    db.execute(
        "INSERT INTO user_perms (id,user_id,perm_id) VALUES (?,?,?)",
        900 + user_id,
        user_id,
        perm,
    )
    return user_id


def make_team(service, captain_id=1, name="Alpha Team", username="captain"):
    seed_user(captain_id, username)
    return service.create_team(captain_id, name)


def audit_rows(team_id=None):
    if team_id is None:
        return db.execute("SELECT * FROM team_audit_events ORDER BY id")
    return db.execute(
        "SELECT * FROM team_audit_events WHERE team_id=? ORDER BY id", team_id
    )


def auth_version(user_id):
    return db.execute("SELECT auth_version FROM users WHERE id=?", user_id)[0][
        "auth_version"
    ]


def membership_row(team_id, user_id):
    rows = db.execute(
        "SELECT * FROM team_memberships WHERE team_id=? AND user_id=? ORDER BY id DESC",
        team_id,
        user_id,
    )
    return rows[0] if rows else None


# ---------------------------------------------------------------------------
# admin_search / _require_admin
# ---------------------------------------------------------------------------
def test_admin_search_rejects_unknown_status_filter_before_touching_the_database(service):
    admin_id = seed_admin()
    with pytest.raises(TeamStateError) as excinfo:
        service.admin_search(admin_id, "", "deleted")
    assert "Invalid team status filter." in str(excinfo.value)


def test_admin_search_requires_administrator_permission(service):
    make_team(service)
    seed_user(2, "outsider")
    with pytest.raises(ForbiddenTeamAction) as excinfo:
        service.admin_search(2, "Alpha")
    assert "Administrator permission is required." in str(excinfo.value)


def test_admin_search_matches_name_member_and_status_filters(service):
    admin_id = seed_admin()
    team = make_team(service)
    assert [row["id"] for row in service.admin_search(admin_id, "  Alpha  ")] == [
        team["id"]
    ]
    by_member = service.admin_search(admin_id, "captain")
    assert by_member[0]["captain_username"] == "captain"
    assert by_member[0]["active_member_count"] == 1
    assert service.admin_search(admin_id, "", "active")[0]["id"] == team["id"]
    assert service.admin_search(admin_id, "", "suspended") == []
    assert service.admin_search(admin_id, "no-such-team") == []


def test_superadmin_permission_also_satisfies_require_admin(service):
    admin_id = seed_admin(91, USER_PERM["SUPERADMIN"])
    make_team(service)
    assert len(service.admin_search(admin_id)) == 1


# ---------------------------------------------------------------------------
# admin_set_status
# ---------------------------------------------------------------------------
def test_admin_set_status_rejects_unknown_status_and_thin_reasons(service):
    admin_id = seed_admin()
    team = make_team(service)
    with pytest.raises(TeamStateError) as excinfo:
        service.admin_set_status(admin_id, team["id"], "deleted", "abuse review")
    assert "Invalid team status." in str(excinfo.value)
    with pytest.raises(TeamStateError):
        service.admin_set_status(admin_id, team["id"], "suspended", "  ")
    with pytest.raises(TeamStateError):
        service.admin_set_status(admin_id, team["id"], "suspended", "x" * 501)
    assert (
        db.execute("SELECT status FROM teams WHERE id=?", team["id"])[0]["status"]
        == "active"
    )


def test_admin_set_status_checks_permission_team_and_version(service):
    admin_id = seed_admin()
    team = make_team(service)
    seed_user(2, "outsider")
    with pytest.raises(ForbiddenTeamAction):
        service.admin_set_status(2, team["id"], "suspended", "abuse review")
    with pytest.raises(TeamNotFoundError):
        service.admin_set_status(admin_id, 4242, "suspended", "abuse review")
    with pytest.raises(StaleTeamVersionError):
        service.admin_set_status(
            admin_id, team["id"], "suspended", "abuse review", expected_version=99
        )
    assert [row["action"] for row in audit_rows()] == TEAM_CREATED_AUDIT


def test_admin_suspension_revokes_join_codes_invitations_and_sessions(service):
    admin_id = seed_admin()
    team = make_team(service)
    seed_user(2, "invitee")
    invitation = service.invite_user(1, team["id"], "invitee")
    code = service.create_join_code(1, team["id"], expires_in=3600, uses=1)
    before_version = db.execute("SELECT version FROM teams WHERE id=?", team["id"])[0][
        "version"
    ]
    captain_auth_before = auth_version(1)

    result = service.admin_set_status(
        admin_id,
        team["id"],
        "suspended",
        "  abuse   review  ",
        expected_version=before_version,
    )

    assert result["status"] == "suspended"
    assert result["version"] == before_version + 1
    assert result["archived_at"] is None
    assert (
        db.execute("SELECT status FROM team_invitations WHERE id=?", invitation["id"])[0][
            "status"
        ]
        == "revoked"
    )
    assert (
        db.execute("SELECT revoked_at FROM team_join_codes WHERE id=?", code["id"])[0][
            "revoked_at"
        ]
        is not None
    )
    # The captain keeps an active membership but every session is invalidated.
    assert membership_row(team["id"], 1)["status"] == "active"
    assert auth_version(1) == captain_auth_before + 1

    event = audit_rows(team["id"])[-1]
    assert event["action"] == "admin.team_suspended"
    assert event["actor_user_id"] == admin_id
    assert event["reason"] == "abuse review"
    assert json.loads(event["before_json"]) == {"status": "active"}
    assert json.loads(event["after_json"]) == {"status": "suspended"}
    assert event["request_id"] == "request-admin"
    assert event["network_digest"] == "network-admin"


def test_admin_set_status_rejects_a_no_op_transition(service):
    admin_id = seed_admin()
    team = make_team(service)
    with pytest.raises(TeamStateError) as excinfo:
        service.admin_set_status(admin_id, team["id"], "active", "already active")
    assert "already has that status" in str(excinfo.value)
    assert [row["action"] for row in audit_rows()] == TEAM_CREATED_AUDIT


def test_admin_archive_ends_memberships_and_cannot_be_restored(service):
    admin_id = seed_admin()
    team = make_team(service)
    seed_user(2, "member2")
    code = service.create_join_code(1, team["id"], expires_in=3600, uses=1)["code"]
    service.join_with_code(2, code)
    member_auth_before = auth_version(2)

    archived = service.admin_set_status(admin_id, team["id"], "archived", "roster fraud")
    assert archived["status"] == "archived"
    assert archived["archived_at"] is not None
    assert (
        db.execute(
            "SELECT COUNT(*) AS count FROM team_memberships "
            "WHERE team_id=? AND status='active'",
            team["id"],
        )[0]["count"]
        == 0
    )
    assert membership_row(team["id"], 2)["status"] == "removed"
    assert auth_version(2) == member_auth_before + 1
    assert audit_rows(team["id"])[-1]["action"] == "admin.team_archived"

    for status in ("active", "suspended"):
        with pytest.raises(TeamStateError) as excinfo:
            service.admin_set_status(admin_id, team["id"], status, "undo please")
        assert "Archived teams cannot be restored." in str(excinfo.value)
    with pytest.raises(TeamStateError) as excinfo:
        service.admin_set_status(admin_id, team["id"], "archived", "undo please")
    assert "already has that status" in str(excinfo.value)
    # The freed-up captain may start over.
    assert service.create_team(1, "Second Team")["role"] == "captain"


# ---------------------------------------------------------------------------
# admin_rename
# ---------------------------------------------------------------------------
def test_admin_rename_validates_name_reason_permission_and_version(service):
    admin_id = seed_admin()
    team = make_team(service)
    seed_user(2, "outsider")
    with pytest.raises(InvalidTeamNameError):
        service.admin_rename(admin_id, team["id"], "no", "bad name")
    with pytest.raises(TeamStateError):
        service.admin_rename(admin_id, team["id"], "Renamed Team", "hi")
    with pytest.raises(ForbiddenTeamAction):
        service.admin_rename(2, team["id"], "Renamed Team", "policy violation")
    with pytest.raises(TeamNotFoundError):
        service.admin_rename(admin_id, 4242, "Renamed Team", "policy violation")
    with pytest.raises(StaleTeamVersionError):
        service.admin_rename(
            admin_id,
            team["id"],
            "Renamed Team",
            "policy violation",
            expected_version=99,
        )
    assert (
        db.execute("SELECT name FROM teams WHERE id=?", team["id"])[0]["name"]
        == "Alpha Team"
    )


def test_admin_rename_renames_archived_teams_and_audits_the_old_name(service):
    admin_id = seed_admin()
    team = make_team(service)
    service.admin_set_status(admin_id, team["id"], "archived", "policy violation")
    renamed = service.admin_rename(
        admin_id, team["id"], "  Renamed   Team  ", "offensive name"
    )
    assert renamed["name"] == "Renamed Team"
    assert renamed["normalized_name"] == "renamed team"
    event = audit_rows(team["id"])[-1]
    assert event["action"] == "admin.team_renamed"
    assert json.loads(event["before_json"]) == {"name": "Alpha Team"}
    assert json.loads(event["after_json"]) == {"name": "Renamed Team"}
    assert event["reason"] == "offensive name"


def test_admin_rename_refuses_to_collide_with_another_active_team(service):
    admin_id = seed_admin()
    first = make_team(service)
    second = make_team(service, captain_id=2, name="Beta Team", username="captain2")
    with pytest.raises(TeamStateError) as excinfo:
        service.admin_rename(admin_id, second["id"], "alpha team", "dedupe")
    assert "already in use" in str(excinfo.value)
    assert (
        db.execute("SELECT name FROM teams WHERE id=?", second["id"])[0]["name"]
        == "Beta Team"
    )
    assert (
        db.execute("SELECT name FROM teams WHERE id=?", first["id"])[0]["name"]
        == "Alpha Team"
    )


# ---------------------------------------------------------------------------
# admin_transfer_captaincy
# ---------------------------------------------------------------------------
def test_admin_transfer_captaincy_validates_actor_reason_team_and_version(service):
    admin_id = seed_admin()
    team = make_team(service)
    seed_user(2, "member2")
    code = service.create_join_code(1, team["id"], expires_in=3600, uses=1)["code"]
    service.join_with_code(2, code)
    with pytest.raises(TeamStateError):
        service.admin_transfer_captaincy(admin_id, team["id"], 2, "no")
    with pytest.raises(ForbiddenTeamAction):
        service.admin_transfer_captaincy(2, team["id"], 2, "captain unreachable")
    with pytest.raises(TeamNotFoundError):
        service.admin_transfer_captaincy(admin_id, 4242, 2, "captain unreachable")
    with pytest.raises(StaleTeamVersionError):
        service.admin_transfer_captaincy(
            admin_id, team["id"], 2, "captain unreachable", expected_version=99
        )
    assert (
        db.execute("SELECT captain_user_id FROM teams WHERE id=?", team["id"])[0][
            "captain_user_id"
        ]
        == 1
    )


def test_admin_transfer_captaincy_requires_a_different_active_member(service):
    admin_id = seed_admin()
    team = make_team(service)
    seed_user(2, "stranger")
    with pytest.raises(TeamStateError) as excinfo:
        service.admin_transfer_captaincy(admin_id, team["id"], 2, "captain unreachable")
    assert "Choose another active member as captain." in str(excinfo.value)
    with pytest.raises(TeamStateError):
        service.admin_transfer_captaincy(admin_id, team["id"], 1, "captain unreachable")

    # An archived team has no active memberships at all.
    service.admin_set_status(admin_id, team["id"], "archived", "captain unreachable")
    with pytest.raises(TeamStateError):
        service.admin_transfer_captaincy(admin_id, team["id"], 1, "captain unreachable")


def test_admin_transfer_captaincy_swaps_roles_and_invalidates_both_sessions(service):
    admin_id = seed_admin()
    team = make_team(service)
    seed_user(2, "member2")
    code = service.create_join_code(1, team["id"], expires_in=3600, uses=1)["code"]
    service.join_with_code(2, code)
    old_captain_auth = auth_version(1)
    new_captain_auth = auth_version(2)
    version = db.execute("SELECT version FROM teams WHERE id=?", team["id"])[0]["version"]

    result = service.admin_transfer_captaincy(
        admin_id, team["id"], 2, "captain unreachable", expected_version=version
    )

    assert result["captain_user_id"] == 2
    assert membership_row(team["id"], 1)["role"] == "co_captain"
    assert membership_row(team["id"], 2)["role"] == "captain"
    assert auth_version(1) == old_captain_auth + 1
    assert auth_version(2) == new_captain_auth + 1

    event = audit_rows(team["id"])[-1]
    assert event["action"] == "admin.captain_transferred"
    assert event["subject_user_id"] == 2
    assert json.loads(event["before_json"]) == {"captain_user_id": 1}
    assert json.loads(event["after_json"]) == {"captain_user_id": 2}
    assert event["reason"] == "captain unreachable"


# ---------------------------------------------------------------------------
# admin_remove_member
# ---------------------------------------------------------------------------
def test_admin_remove_member_validates_reason_permission_and_team(service):
    admin_id = seed_admin()
    team = make_team(service)
    seed_user(2, "member2")
    code = service.create_join_code(1, team["id"], expires_in=3600, uses=1)["code"]
    service.join_with_code(2, code)
    with pytest.raises(TeamStateError):
        service.admin_remove_member(admin_id, team["id"], 2, "no")
    with pytest.raises(ForbiddenTeamAction):
        service.admin_remove_member(2, team["id"], 2, "harassment report")
    with pytest.raises(TeamNotFoundError):
        service.admin_remove_member(admin_id, 4242, 2, "harassment report")
    assert membership_row(team["id"], 2)["status"] == "active"


def test_admin_remove_member_rejects_non_members_and_the_captain(service):
    admin_id = seed_admin()
    team = make_team(service)
    seed_user(2, "stranger")
    with pytest.raises(TeamStateError) as excinfo:
        service.admin_remove_member(admin_id, team["id"], 2, "harassment report")
    assert "not an active member" in str(excinfo.value)
    with pytest.raises(TeamStateError) as excinfo:
        service.admin_remove_member(admin_id, team["id"], 1, "harassment report")
    assert "Transfer captaincy before removing the captain." in str(excinfo.value)
    assert membership_row(team["id"], 1)["status"] == "active"


def test_admin_remove_member_ends_membership_and_frees_the_user(service):
    admin_id = seed_admin()
    team = make_team(service)
    seed_user(2, "member2")
    code = service.create_join_code(1, team["id"], expires_in=3600, uses=1)["code"]
    service.join_with_code(2, code)
    member_auth_before = auth_version(2)
    version_before = db.execute("SELECT version FROM teams WHERE id=?", team["id"])[0][
        "version"
    ]

    assert (
        service.admin_remove_member(admin_id, team["id"], 2, "harassment report") is None
    )

    assert membership_row(team["id"], 2)["status"] == "removed"
    assert membership_row(team["id"], 2)["ended_at"] is not None
    assert auth_version(2) == member_auth_before + 1
    assert (
        db.execute("SELECT version FROM teams WHERE id=?", team["id"])[0]["version"]
        == version_before + 1
    )

    event = audit_rows(team["id"])[-1]
    assert event["action"] == "admin.member_removed"
    assert event["subject_user_id"] == 2
    assert json.loads(event["before_json"]) == {"role": "member"}
    assert event["after_json"] is None
    assert event["reason"] == "harassment report"
    # The removed user is free to found a team of their own.
    assert service.create_team(2, "Beta Team")["role"] == "captain"


# ---------------------------------------------------------------------------
# admin_add_member
# ---------------------------------------------------------------------------
def test_admin_add_member_validates_reason_permission_and_active_team(service):
    admin_id = seed_admin()
    team = make_team(service)
    seed_user(2, "recruit")
    with pytest.raises(TeamStateError):
        service.admin_add_member(admin_id, team["id"], 2, "no")
    with pytest.raises(ForbiddenTeamAction):
        service.admin_add_member(2, team["id"], 2, "support request")
    with pytest.raises(TeamNotFoundError):
        service.admin_add_member(admin_id, 4242, 2, "support request")
    service.admin_set_status(admin_id, team["id"], "suspended", "under review")
    with pytest.raises(TeamStateError) as excinfo:
        service.admin_add_member(admin_id, team["id"], 2, "support request")
    assert "This team is not active." in str(excinfo.value)
    assert membership_row(team["id"], 2) is None


def test_admin_add_member_rejects_ineligible_or_already_placed_users(service):
    admin_id = seed_admin()
    team = make_team(service)
    seed_user(2, "unverified", verified=0)
    with pytest.raises(UserNotEligibleError):
        service.admin_add_member(admin_id, team["id"], 2, "support request")

    other = make_team(service, captain_id=3, name="Beta Team", username="captain3")
    with pytest.raises(TeamStateError) as excinfo:
        service.admin_add_member(admin_id, team["id"], 3, "support request")
    assert "already belongs to a team" in str(excinfo.value)
    assert membership_row(other["id"], 3)["status"] == "active"


def test_admin_add_member_places_the_user_and_revokes_their_invitations(service):
    admin_id = seed_admin()
    team = make_team(service)
    seed_user(2, "recruit")
    invitation = service.invite_user(1, team["id"], "recruit")
    recruit_auth_before = auth_version(2)
    version_before = db.execute("SELECT version FROM teams WHERE id=?", team["id"])[0][
        "version"
    ]

    assert (
        service.admin_add_member(admin_id, team["id"], 2, "  support   request  ") is None
    )

    membership = membership_row(team["id"], 2)
    assert membership["status"] == "active"
    assert membership["role"] == "member"
    assert membership["added_by_user_id"] == admin_id
    assert (
        db.execute("SELECT status FROM team_invitations WHERE id=?", invitation["id"])[0][
            "status"
        ]
        == "revoked"
    )
    assert auth_version(2) == recruit_auth_before + 1
    assert (
        db.execute("SELECT version FROM teams WHERE id=?", team["id"])[0]["version"]
        == version_before + 1
    )

    event = audit_rows(team["id"])[-1]
    assert event["action"] == "admin.member_added"
    assert event["subject_user_id"] == 2
    assert json.loads(event["after_json"]) == {"role": "member"}
    assert event["reason"] == "support request"


def test_admin_add_member_cannot_exceed_the_four_person_roster(service):
    admin_id = seed_admin()
    team = make_team(service)
    for user_id in (2, 3, 4, 5):
        seed_user(user_id, f"recruit{user_id}")
    for user_id in (2, 3, 4):
        service.admin_add_member(admin_id, team["id"], user_id, "support request")
    with pytest.raises(TeamStateError) as excinfo:
        service.admin_add_member(admin_id, team["id"], 5, "support request")
    assert "four active members" in str(excinfo.value)
    assert membership_row(team["id"], 5) is None
    assert (
        db.execute(
            "SELECT COUNT(*) AS count FROM team_memberships "
            "WHERE team_id=? AND status='active'",
            team["id"],
        )[0]["count"]
        == 4
    )
    # The failed attempt rolled back completely: no audit event, no session bump.
    assert [row["action"] for row in audit_rows(team["id"])].count(
        "admin.member_added"
    ) == 3
    assert auth_version(5) == 1


# ---------------------------------------------------------------------------
# admin_link_legacy_history
# ---------------------------------------------------------------------------
def seed_legacy_account(legacy_user_id=50, username="Old Shared Team"):
    db.execute(
        "INSERT INTO users (id,username,password,email,verified,team_account,"
        "account_status) VALUES (?,?,'x',?,1,1,'disabled')",
        legacy_user_id,
        f"__legacy_team_{legacy_user_id}",
        f"legacy-team-{legacy_user_id}@disabled.invalid",
    )
    db.execute(
        "INSERT INTO legacy_team_accounts "
        "(legacy_user_id,original_username,original_email,disabled_at,disabled_reason) "
        "VALUES (?,?,?,datetime('now'),'migration')",
        legacy_user_id,
        username,
        "old@example.test",
    )
    return legacy_user_id


def test_admin_link_legacy_history_validates_reason_permission_and_team(service):
    admin_id = seed_admin()
    team = make_team(service)
    seed_user(2, "outsider")
    legacy_id = seed_legacy_account()
    with pytest.raises(TeamStateError):
        service.admin_link_legacy_history(admin_id, team["id"], legacy_id, "no")
    with pytest.raises(ForbiddenTeamAction):
        service.admin_link_legacy_history(2, team["id"], legacy_id, "verified ownership")
    with pytest.raises(TeamNotFoundError):
        service.admin_link_legacy_history(admin_id, 4242, legacy_id, "verified ownership")
    assert (
        db.execute(
            "SELECT linked_team_id FROM legacy_team_accounts WHERE legacy_user_id=?",
            legacy_id,
        )[0]["linked_team_id"]
        is None
    )


def test_admin_link_legacy_history_rejects_an_unknown_legacy_identity(service):
    admin_id = seed_admin()
    team = make_team(service)
    with pytest.raises(TeamStateError) as excinfo:
        service.admin_link_legacy_history(admin_id, team["id"], 777, "verified ownership")
    assert "That legacy team identity does not exist." in str(excinfo.value)
    assert [row["action"] for row in audit_rows(team["id"])] == TEAM_CREATED_AUDIT


def test_admin_link_legacy_history_reports_a_lost_link_race(service, monkeypatch):
    admin_id = seed_admin()
    team = make_team(service)
    legacy_id = seed_legacy_account()
    monkeypatch.setattr(
        TeamTransaction, "link_legacy_account", lambda self, *args, **kwargs: False
    )
    with pytest.raises(TeamStateError) as excinfo:
        service.admin_link_legacy_history(
            admin_id, team["id"], legacy_id, "verified ownership"
        )
    assert "Legacy history could not be linked." in str(excinfo.value)
    assert [row["action"] for row in audit_rows(team["id"])] == TEAM_CREATED_AUDIT


def test_admin_link_legacy_history_links_and_relinks_without_moving_submissions(service):
    admin_id = seed_admin()
    team = make_team(service)
    other = make_team(service, captain_id=2, name="Beta Team", username="captain2")
    legacy_id = seed_legacy_account()
    db.execute(
        "INSERT INTO submissions (id,user_id,problem_id,correct) VALUES (99,?,'aime-1',1)",
        legacy_id,
    )

    assert (
        service.admin_link_legacy_history(
            admin_id, team["id"], legacy_id, "  verified   ownership  "
        )
        is None
    )

    stored = db.execute(
        "SELECT * FROM legacy_team_accounts WHERE legacy_user_id=?", legacy_id
    )[0]
    assert stored["linked_team_id"] == team["id"]
    assert stored["linked_by_user_id"] == admin_id
    assert stored["linked_reason"] == "verified ownership"
    assert stored["linked_at"] is not None
    assert (
        db.execute("SELECT user_id FROM submissions WHERE id=99")[0]["user_id"]
        == legacy_id
    )

    first_event = audit_rows(team["id"])[-1]
    assert first_event["action"] == "admin.legacy_history_linked"
    assert first_event["subject_user_id"] == legacy_id
    assert json.loads(first_event["before_json"]) == {"linked_team_id": None}
    assert json.loads(first_event["after_json"]) == {"linked_team_id": team["id"]}

    # Re-linking to a second team records the previous owner in the audit trail.
    service.admin_link_legacy_history(
        admin_id, other["id"], legacy_id, "ownership corrected"
    )
    second_event = audit_rows(other["id"])[-1]
    assert json.loads(second_event["before_json"]) == {"linked_team_id": team["id"]}
    assert json.loads(second_event["after_json"]) == {"linked_team_id": other["id"]}
    assert (
        db.execute(
            "SELECT linked_team_id FROM legacy_team_accounts WHERE legacy_user_id=?",
            legacy_id,
        )[0]["linked_team_id"]
        == other["id"]
    )
