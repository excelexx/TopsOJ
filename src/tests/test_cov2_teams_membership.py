"""Behavioural coverage for the membership lifecycle in ``services.teams``.

These tests drive invitation acceptance/decline, join codes, role changes and
roster removal through the real repository so that every guard clause is
observed through database state, audit rows and raised exceptions rather than
through mocks of the service itself.
"""

from contextlib import contextmanager

import pytest

from application import db
from services.team_repository import TeamRepository
from services.teams import (
    MAX_CODE_LIFETIME,
    _utc_timestamp,
    ForbiddenTeamAction,
    InvalidCredentialError,
    StaleTeamVersionError,
    TeamNotFoundError,
    TeamService,
    TeamStateError,
    UserNotEligibleError,
)


PEPPER = "membership-pepper-0123456789"

# Creating a team also issues the captain's first join code, in the same
# transaction, so a freshly created team already has two audit rows.
TEAM_CREATED_AUDIT = ["team.created", "join_code.created"]


# ---------------------------------------------------------------------------
# Fixtures and helpers
# ---------------------------------------------------------------------------


def build_service(
    repository, *, request_id="req-membership", network_digest="net-membership",
    **overrides
):
    return TeamService(
        repository,
        token_pepper=PEPPER,
        request_id_factory=lambda: request_id,
        network_digest_factory=lambda: network_digest,
        **overrides,
    )


@pytest.fixture
def service(database):
    return build_service(TeamRepository(db))


class _StubTransaction:
    """Real transaction with a handful of repository calls overridden."""

    def __init__(self, inner, overrides):
        self.inner = inner
        self.overrides = overrides

    def __getattr__(self, name):
        overrides = self.__dict__["overrides"]
        if name in overrides:
            return overrides[name]
        return getattr(self.__dict__["inner"], name)


class _StubRepository:
    def __init__(self, inner, **overrides):
        self.inner = inner
        self.overrides = overrides

    @contextmanager
    def transaction(self):
        with self.inner.transaction() as tx:
            yield _StubTransaction(tx, self.overrides)


def racing_service(**overrides):
    """A service whose transaction simulates a concurrent state change."""
    return build_service(_StubRepository(TeamRepository(db), **overrides))


def seed_user(
    user_id, username=None, *, verified=1, banned=0, status="active", team_account=0
):
    username = username or f"user{user_id}"
    db.execute(
        "INSERT INTO users "
        "(id,username,password,email,verified,banned,account_status,team_account) "
        "VALUES (?,?,?,?,?,?,?,?)",
        user_id,
        username,
        "not-used",
        f"{username}@example.test",
        verified,
        banned,
        status,
        team_account,
    )


def make_team(service, captain_id=1, name="Alpha Team"):
    seed_user(captain_id)
    return service.create_team(captain_id, name)


def audit_rows(service, team_id):
    with service.repository.transaction() as tx:
        return tx.audit_events(team_id)


def audit_actions(service, team_id):
    return [row["action"] for row in audit_rows(service, team_id)]


def team_row(team_id):
    return db.execute("SELECT * FROM teams WHERE id=?", team_id)[0]


def membership_rows(team_id):
    return db.execute(
        "SELECT * FROM team_memberships WHERE team_id=? ORDER BY id", team_id
    )


def invitation_row(invitation_id):
    return db.execute("SELECT * FROM team_invitations WHERE id=?", invitation_id)[0]


def auth_version(user_id):
    return db.execute("SELECT auth_version FROM users WHERE id=?", user_id)[0][
        "auth_version"
    ]


def fill_roster(service, team, user_ids):
    """Add ``user_ids`` to ``team`` through a single multi-use join code."""
    for user_id in user_ids:
        seed_user(user_id)
    code = service.create_join_code(
        team["captain_user_id"], team["id"], expires_in=3600, uses=len(user_ids)
    )["code"]
    for user_id in user_ids:
        service.join_with_code(user_id, code)


# ---------------------------------------------------------------------------
# Construction, lookup and audit plumbing
# ---------------------------------------------------------------------------


def test_service_requires_a_strong_token_pepper(database):
    with pytest.raises(ValueError) as short:
        TeamService(TeamRepository(db), token_pepper="too-short")
    assert "TOPSOJ_TEAM_TOKEN_PEPPER" in str(short.value)
    with pytest.raises(ValueError):
        TeamService(TeamRepository(db), token_pepper=None)


def test_unknown_team_id_is_reported_as_not_found(service):
    seed_user(1)
    with pytest.raises(TeamNotFoundError) as info:
        service.rename_team(1, 424242, "Ghost Squad")
    assert "Team not found." in str(info.value)
    with pytest.raises(TeamNotFoundError):
        service.revoke_join_code(1, 424242)


def test_audit_generates_a_request_id_when_the_factory_is_blank(database):
    blank = build_service(TeamRepository(db), request_id="", network_digest=None)
    seed_user(1)
    team = blank.create_team(1, "Fallback Squad")

    rows = audit_rows(blank, team["id"])
    assert [row["action"] for row in rows] == TEAM_CREATED_AUDIT
    request_id = rows[0]["request_id"]
    assert len(request_id) == 32
    int(request_id, 16)  # a uuid4 hex fallback, not the empty factory value
    assert rows[0]["network_digest"] is None


def test_creating_a_team_with_a_taken_name_is_a_state_error(service):
    make_team(service, 1, "Alpha Team")
    seed_user(2)
    with pytest.raises(TeamStateError) as info:
        service.create_team(2, "  alpha   team ")
    assert "already in use" in str(info.value)
    assert db.execute("SELECT COUNT(*) AS c FROM teams")[0]["c"] == 1


# ---------------------------------------------------------------------------
# invite_user
# ---------------------------------------------------------------------------


def test_invite_is_refused_once_the_roster_is_full(service):
    team = make_team(service)
    fill_roster(service, team, [2, 3, 4])
    seed_user(5, "outsider")

    with pytest.raises(TeamStateError) as info:
        service.invite_user(1, team["id"], "outsider")
    assert "four members" in str(info.value)
    assert db.execute("SELECT COUNT(*) AS c FROM team_invitations")[0]["c"] == 0


def test_invite_rejects_unknown_ineligible_and_self_targets(service):
    team = make_team(service)
    seed_user(2, "unverified", verified=0)
    seed_user(3, "legacyteam", team_account=1)
    seed_user(4, "bannedguy", banned=1)

    for username in ("nosuchuser", "unverified", "legacyteam", "bannedguy", "user1"):
        with pytest.raises(UserNotEligibleError) as info:
            service.invite_user(1, team["id"], username)
        assert "cannot be invited" in str(info.value)
    assert db.execute("SELECT COUNT(*) AS c FROM team_invitations")[0]["c"] == 0


def test_invite_rejects_a_user_who_already_belongs_to_a_team(service):
    first = make_team(service, 1, "Alpha Team")
    seed_user(2, "rival")
    second = service.create_team(2, "Beta Team")
    fill_roster(service, second, [3])

    with pytest.raises(TeamStateError) as info:
        service.invite_user(1, first["id"], "user3")
    assert "already belongs to a team" in str(info.value)


def test_second_pending_invitation_for_the_same_user_is_rejected(service):
    team = make_team(service)
    seed_user(2, "target")
    first = service.invite_user(1, team["id"], "target")

    with pytest.raises(TeamStateError) as info:
        service.invite_user(1, team["id"], "target")
    assert "pending invitation" in str(info.value)
    assert db.execute("SELECT COUNT(*) AS c FROM team_invitations")[0]["c"] == 1
    assert invitation_row(first["id"])["status"] == "pending"


# ---------------------------------------------------------------------------
# accept_invitation (token)
# ---------------------------------------------------------------------------


def test_accept_invitation_rejects_malformed_unknown_and_foreign_tokens(service):
    team = make_team(service)
    seed_user(2, "target")
    seed_user(3, "outsider")
    invite = service.invite_user(1, team["id"], "target")

    for token in ("", None, 12345):
        with pytest.raises(InvalidCredentialError) as info:
            service.accept_invitation(2, token)
        assert "Invalid or expired invitation." in str(info.value)
    with pytest.raises(InvalidCredentialError):
        service.accept_invitation(2, "not-a-real-token")
    with pytest.raises(ForbiddenTeamAction) as foreign:
        service.accept_invitation(3, invite["token"])
    assert "belongs to another user" in str(foreign.value)
    assert invitation_row(invite["id"])["status"] == "pending"
    assert len(membership_rows(team["id"])) == 1


def test_accept_invitation_rejects_a_user_who_founded_their_own_team(service):
    first = make_team(service, 1, "Alpha Team")
    seed_user(2, "target")
    invite = service.invite_user(1, first["id"], "target")

    # Founding a team leaves the earlier invitation pending, so acceptance has
    # to be refused on the membership check rather than on the token.
    own = service.create_team(2, "Beta Team")
    assert invitation_row(invite["id"])["status"] == "pending"

    with pytest.raises(TeamStateError) as info:
        service.accept_invitation(2, invite["token"])
    assert "already belong to an active team" in str(info.value)
    assert invitation_row(invite["id"])["status"] == "pending"
    assert len(membership_rows(first["id"])) == 1
    assert [row["role"] for row in membership_rows(own["id"])] == ["captain"]


def test_accept_invitation_rolls_back_when_the_invitation_is_resolved_first(service):
    team = make_team(service)
    seed_user(2, "target")
    invite = service.invite_user(1, team["id"], "target")

    racing = racing_service(resolve_invitation=lambda *args, **kwargs: False)
    with pytest.raises(InvalidCredentialError):
        racing.accept_invitation(2, invite["token"])

    # The membership insert must not survive the failed resolution.
    assert [row["user_id"] for row in membership_rows(team["id"])] == [1]
    assert "invitation.accepted" not in audit_actions(service, team["id"])


def test_accept_invitation_reports_capacity_reached_by_other_members(service):
    team = make_team(service)
    tokens = {}
    for user_id in (2, 3, 4, 5):
        seed_user(user_id)
        tokens[user_id] = service.invite_user(1, team["id"], f"user{user_id}")["token"]

    for user_id in (2, 3, 4):
        assert service.accept_invitation(user_id, tokens[user_id])["role"] == "member"

    with pytest.raises(TeamStateError) as info:
        service.accept_invitation(5, tokens[5])
    assert "four active members" in str(info.value)
    assert (
        len([row for row in membership_rows(team["id"]) if row["status"] == "active"])
        == 4
    )


# ---------------------------------------------------------------------------
# accept_invitation_by_id
# ---------------------------------------------------------------------------


def test_accept_invitation_by_id_success_writes_membership_and_audit(service):
    team = make_team(service)
    seed_user(2, "target")
    invite = service.invite_user(1, team["id"], "target")
    before_version = team_row(team["id"])["version"]

    joined = service.accept_invitation_by_id(2, invite["id"])
    assert joined["role"] == "member"
    assert joined["id"] == team["id"]
    assert invitation_row(invite["id"])["status"] == "accepted"
    assert invitation_row(invite["id"])["resolved_at"] is not None
    assert team_row(team["id"])["version"] > before_version
    assert auth_version(2) == 2
    assert audit_actions(service, team["id"])[-1] == "invitation.accepted"


def test_accept_invitation_by_id_rejects_unknown_resolved_and_foreign_rows(service):
    team = make_team(service)
    seed_user(2, "target")
    seed_user(3, "outsider")
    invite = service.invite_user(1, team["id"], "target")

    with pytest.raises(InvalidCredentialError):
        service.accept_invitation_by_id(2, 999999)
    with pytest.raises(ForbiddenTeamAction) as info:
        service.accept_invitation_by_id(3, invite["id"])
    assert "belongs to another user" in str(info.value)

    service.decline_invitation_by_id(2, invite["id"])
    with pytest.raises(InvalidCredentialError):
        service.accept_invitation_by_id(2, invite["id"])


def test_accept_invitation_by_id_rejects_user_already_on_a_team(service):
    first = make_team(service, 1, "Alpha Team")
    seed_user(2, "target")
    invite = service.invite_user(1, first["id"], "target")
    own = service.create_team(2, "Beta Team")

    with pytest.raises(TeamStateError) as info:
        service.accept_invitation_by_id(2, invite["id"])
    assert "already belong to an active team" in str(info.value)
    assert invitation_row(invite["id"])["status"] == "pending"
    assert team_row(own["id"])["captain_user_id"] == 2


def test_accept_invitation_by_id_rolls_back_on_a_resolution_race(service):
    team = make_team(service)
    seed_user(2, "target")
    invite = service.invite_user(1, team["id"], "target")

    racing = racing_service(resolve_invitation=lambda *args, **kwargs: False)
    with pytest.raises(InvalidCredentialError):
        racing.accept_invitation_by_id(2, invite["id"])
    assert [row["user_id"] for row in membership_rows(team["id"])] == [1]
    assert invitation_row(invite["id"])["status"] == "pending"


def test_accept_invitation_by_id_reports_a_full_roster(service):
    team = make_team(service)
    invites = {}
    for user_id in (2, 3, 4, 5):
        seed_user(user_id)
        invites[user_id] = service.invite_user(1, team["id"], f"user{user_id}")["id"]
    for user_id in (2, 3, 4):
        service.accept_invitation_by_id(user_id, invites[user_id])

    with pytest.raises(TeamStateError) as info:
        service.accept_invitation_by_id(5, invites[5])
    assert "four active members" in str(info.value)


# ---------------------------------------------------------------------------
# decline_invitation / decline_invitation_by_id
# ---------------------------------------------------------------------------


def test_decline_invitation_by_token_resolves_and_audits(service):
    team = make_team(service)
    seed_user(2, "target")
    invite = service.invite_user(1, team["id"], "target")

    assert service.decline_invitation(2, invite["token"]) is None
    row = invitation_row(invite["id"])
    assert row["status"] == "declined"
    assert row["resolved_at"] is not None
    assert audit_actions(service, team["id"])[-1] == "invitation.declined"
    assert audit_rows(service, team["id"])[-1]["subject_user_id"] == 2
    assert len(membership_rows(team["id"])) == 1

    # A declined invitation is no longer usable by anyone.
    with pytest.raises(InvalidCredentialError):
        service.decline_invitation(2, invite["token"])
    with pytest.raises(InvalidCredentialError):
        service.accept_invitation(2, invite["token"])


def test_decline_invitation_rejects_bad_tokens_and_foreign_targets(service):
    team = make_team(service)
    seed_user(2, "target")
    seed_user(3, "outsider")
    invite = service.invite_user(1, team["id"], "target")

    for token in ("", None):
        with pytest.raises(InvalidCredentialError) as info:
            service.decline_invitation(2, token)
        assert "Invalid or expired invitation." in str(info.value)
    with pytest.raises(InvalidCredentialError):
        service.decline_invitation(2, "unknown-token-value")
    with pytest.raises(ForbiddenTeamAction) as info:
        service.decline_invitation(3, invite["token"])
    assert "belongs to another user" in str(info.value)
    assert invitation_row(invite["id"])["status"] == "pending"


def test_decline_invitation_by_token_surfaces_a_resolution_race(service):
    team = make_team(service)
    seed_user(2, "target")
    invite = service.invite_user(1, team["id"], "target")

    racing = racing_service(resolve_invitation=lambda *args, **kwargs: False)
    with pytest.raises(InvalidCredentialError):
        racing.decline_invitation(2, invite["token"])
    assert invitation_row(invite["id"])["status"] == "pending"
    assert "invitation.declined" not in audit_actions(service, team["id"])


def test_decline_invitation_by_id_resolves_and_audits(service):
    team = make_team(service)
    seed_user(2, "target")
    invite = service.invite_user(1, team["id"], "target")

    assert service.decline_invitation_by_id(2, invite["id"]) is None
    assert invitation_row(invite["id"])["status"] == "declined"
    events = audit_rows(service, team["id"])
    assert events[-1]["action"] == "invitation.declined"
    assert events[-1]["team_id"] == team["id"]
    assert events[-1]["actor_user_id"] == 2


def test_decline_invitation_by_id_rejects_unknown_and_foreign_rows(service):
    team = make_team(service)
    seed_user(2, "target")
    seed_user(3, "outsider")
    invite = service.invite_user(1, team["id"], "target")

    with pytest.raises(InvalidCredentialError) as info:
        service.decline_invitation_by_id(2, 987654)
    assert "Invalid or expired invitation." in str(info.value)
    with pytest.raises(ForbiddenTeamAction):
        service.decline_invitation_by_id(3, invite["id"])
    assert invitation_row(invite["id"])["status"] == "pending"


def test_decline_invitation_by_id_surfaces_a_resolution_race(service):
    team = make_team(service)
    seed_user(2, "target")
    invite = service.invite_user(1, team["id"], "target")

    racing = racing_service(resolve_invitation=lambda *args, **kwargs: False)
    with pytest.raises(InvalidCredentialError):
        racing.decline_invitation_by_id(2, invite["id"])
    assert invitation_row(invite["id"])["status"] == "pending"


# ---------------------------------------------------------------------------
# create_join_code / revoke_join_code / join_with_code
# ---------------------------------------------------------------------------


def test_create_join_code_validates_lifetime_and_use_count(service):
    team = make_team(service)

    for expires_in in (59, 7 * 24 * 60 * 60 + 1):
        with pytest.raises(TeamStateError) as info:
            service.create_join_code(1, team["id"], expires_in=expires_in)
        assert "1 minute and 7 days" in str(info.value)
    for uses in (0, 5):
        with pytest.raises(TeamStateError) as info:
            service.create_join_code(1, team["id"], expires_in=3600, uses=uses)
        assert "Invalid join-code use count." in str(info.value)
    # Only the code minted with the team survives; every rejected call wrote
    # nothing.
    assert db.execute("SELECT COUNT(*) AS c FROM team_join_codes")[0]["c"] == 1


def test_create_join_code_cannot_exceed_open_roster_slots(service):
    team = make_team(service)
    with pytest.raises(TeamStateError) as info:
        service.create_join_code(1, team["id"], expires_in=3600, uses=4)
    assert "open roster slots" in str(info.value)

    fill_roster(service, team, [2, 3, 4])
    with pytest.raises(TeamStateError) as info:
        service.create_join_code(1, team["id"], expires_in=3600, uses=1)
    assert "open roster slots" in str(info.value)


def test_create_join_code_replaces_the_previous_live_code(service):
    team = make_team(service)
    seed_user(2)
    first = service.create_join_code(1, team["id"], expires_in=3600, uses=1)
    second = service.create_join_code(1, team["id"], expires_in=3600, uses=1)

    assert first["code"] != second["code"]
    revoked = db.execute(
        "SELECT revoked_at FROM team_join_codes WHERE id=?", first["id"]
    )[0]
    assert revoked["revoked_at"] is not None
    with pytest.raises(InvalidCredentialError):
        service.join_with_code(2, first["code"])
    assert service.join_with_code(2, second["code"])["role"] == "member"
    # One from create_team, plus the two issued here.
    assert audit_actions(service, team["id"]).count("join_code.created") == 3


def test_create_join_code_reports_an_existing_active_code(service):
    team = make_team(service)
    service.create_join_code(1, team["id"], expires_in=3600, uses=1)

    # Simulate the revocation losing a race with a concurrent issuer.
    racing = racing_service(revoke_live_join_codes=lambda team_id: None)
    with pytest.raises(TeamStateError) as info:
        racing.create_join_code(1, team["id"], expires_in=3600, uses=1)
    assert "active join code" in str(info.value)
    # The team's code and the one just issued; the racing call rolled back.
    assert db.execute("SELECT COUNT(*) AS c FROM team_join_codes")[0]["c"] == 2


def test_create_join_code_rejects_stale_versions_and_non_managers(service):
    team = make_team(service)
    fill_roster(service, team, [2])

    with pytest.raises(StaleTeamVersionError):
        service.create_join_code(
            1, team["id"], expires_in=3600, uses=1, expected_version=team["version"] - 1
        )
    with pytest.raises(ForbiddenTeamAction):
        service.create_join_code(2, team["id"], expires_in=3600, uses=1)


def test_revoke_join_code_disables_the_code_and_audits(service):
    team = make_team(service)
    seed_user(2)
    issued = service.create_join_code(1, team["id"], expires_in=3600, uses=1)
    before_version = team_row(team["id"])["version"]

    assert service.revoke_join_code(1, team["id"]) is None
    row = db.execute("SELECT * FROM team_join_codes WHERE id=?", issued["id"])[0]
    assert row["revoked_at"] is not None
    assert team_row(team["id"])["version"] > before_version
    assert audit_actions(service, team["id"])[-1] == "join_code.revoked"
    with pytest.raises(InvalidCredentialError):
        service.join_with_code(2, issued["code"])


def test_revoke_join_code_requires_a_manager_and_a_fresh_version(service):
    team = make_team(service)
    fill_roster(service, team, [2])
    issued = service.create_join_code(1, team["id"], expires_in=3600, uses=1)

    with pytest.raises(ForbiddenTeamAction) as info:
        service.revoke_join_code(2, team["id"])
    assert "do not have permission" in str(info.value)
    with pytest.raises(StaleTeamVersionError) as stale:
        service.revoke_join_code(1, team["id"], expected_version=1)
    assert "reload and try again" in str(stale.value)
    assert (
        db.execute("SELECT revoked_at FROM team_join_codes WHERE id=?", issued["id"])[0][
            "revoked_at"
        ]
        is None
    )


def test_join_with_code_rejects_malformed_and_expired_codes(service):
    team = make_team(service)
    seed_user(2)
    issued = service.create_join_code(1, team["id"], expires_in=3600, uses=1)

    for token in ("", None):
        with pytest.raises(InvalidCredentialError) as info:
            service.join_with_code(2, token)
        assert "Invalid or expired join code." in str(info.value)
    with pytest.raises(InvalidCredentialError):
        service.join_with_code(2, "no-such-code")

    db.execute(
        "UPDATE team_join_codes SET expires_at=? WHERE id=?",
        "2000-01-01 00:00:00",
        issued["id"],
    )
    with pytest.raises(InvalidCredentialError):
        service.join_with_code(2, issued["code"])
    assert len(membership_rows(team["id"])) == 1


def test_join_with_code_rejects_a_user_already_on_a_team(service):
    first = make_team(service, 1, "Alpha Team")
    seed_user(2, "othercap")
    second = service.create_team(2, "Beta Team")
    issued = service.create_join_code(1, first["id"], expires_in=3600, uses=1)

    with pytest.raises(TeamStateError) as info:
        service.join_with_code(2, issued["code"])
    assert "already belong to an active team" in str(info.value)
    assert len(membership_rows(second["id"])) == 1


def test_join_with_code_rolls_back_when_the_code_is_consumed_first(service):
    team = make_team(service)
    seed_user(2)
    issued = service.create_join_code(1, team["id"], expires_in=3600, uses=1)

    racing = racing_service(consume_join_code=lambda code_id: False)
    with pytest.raises(InvalidCredentialError):
        racing.join_with_code(2, issued["code"])
    assert [row["user_id"] for row in membership_rows(team["id"])] == [1]
    assert "join_code.used" not in audit_actions(service, team["id"])


def test_join_with_code_reports_a_roster_filled_by_invitations(service):
    team = make_team(service)
    for user_id in (2, 3, 4, 5):
        seed_user(user_id)
    issued = service.create_join_code(1, team["id"], expires_in=3600, uses=3)

    for user_id in (2, 3, 4):
        token = service.invite_user(1, team["id"], f"user{user_id}")["token"]
        service.accept_invitation(user_id, token)

    with pytest.raises(TeamStateError) as info:
        service.join_with_code(5, issued["code"])
    assert "four active members" in str(info.value)
    assert (
        db.execute("SELECT remaining_uses FROM team_join_codes WHERE id=?", issued["id"])[
            0
        ]["remaining_uses"]
        == 3
    )


# ---------------------------------------------------------------------------
# change_member_role / remove_member / transfer_captaincy / leave_team
# ---------------------------------------------------------------------------


def test_change_member_role_rejects_the_captain_and_non_members(service):
    team = make_team(service)
    fill_roster(service, team, [2])
    seed_user(3, "stranger")

    with pytest.raises(TeamStateError) as info:
        service.change_member_role(1, team["id"], 1, "co_captain")
    assert "cannot be changed" in str(info.value)
    with pytest.raises(TeamStateError):
        service.change_member_role(1, team["id"], 3, "member")
    with pytest.raises(TeamStateError) as invalid:
        service.change_member_role(1, team["id"], 2, "captain")
    assert "member and co-captain" in str(invalid.value)

    roles = {row["user_id"]: row["role"] for row in membership_rows(team["id"])}
    assert roles == {1: "captain", 2: "member"}


def test_captain_can_remove_a_co_captain_and_the_change_is_audited(service):
    team = make_team(service)
    fill_roster(service, team, [2, 3])
    service.change_member_role(1, team["id"], 2, "co_captain")
    before_version = team_row(team["id"])["version"]
    before_auth = auth_version(2)

    assert service.remove_member(1, team["id"], 2) is None

    removed = [row for row in membership_rows(team["id"]) if row["user_id"] == 2][0]
    assert removed["status"] == "removed"
    assert removed["ended_at"] is not None
    assert auth_version(2) == before_auth + 1
    assert team_row(team["id"])["version"] > before_version
    event = audit_rows(service, team["id"])[-1]
    assert event["action"] == "member.removed"
    assert event["subject_user_id"] == 2
    assert event["before_json"] == '{"role":"co_captain"}'


def test_co_captain_may_remove_members_only(service):
    team = make_team(service)
    fill_roster(service, team, [2, 3, 4])
    service.change_member_role(1, team["id"], 2, "co_captain")
    service.change_member_role(1, team["id"], 3, "co_captain")

    with pytest.raises(ForbiddenTeamAction) as info:
        service.remove_member(2, team["id"], 3)
    assert "ordinary members only" in str(info.value)
    assert [
        row["status"] for row in membership_rows(team["id"]) if row["user_id"] == 3
    ] == ["active"]

    assert service.remove_member(2, team["id"], 4) is None
    assert [
        row["status"] for row in membership_rows(team["id"]) if row["user_id"] == 4
    ] == ["removed"]
    assert audit_rows(service, team["id"])[-1]["actor_user_id"] == 2


def test_remove_member_refuses_captain_self_and_outsiders(service):
    team = make_team(service)
    fill_roster(service, team, [2])
    seed_user(3, "stranger")

    # The captain may manage the roster but cannot remove themselves, an
    # outsider, or the captaincy itself.
    for target in (1, 3):
        with pytest.raises(ForbiddenTeamAction) as info:
            service.remove_member(1, team["id"], target)
        assert "cannot be removed" in str(info.value)

    # An ordinary member has no roster permission at all.
    with pytest.raises(ForbiddenTeamAction) as denied:
        service.remove_member(2, team["id"], 1)
    assert "do not have permission" in str(denied.value)

    service.change_member_role(1, team["id"], 2, "co_captain")
    with pytest.raises(ForbiddenTeamAction):
        service.remove_member(2, team["id"], 2)
    assert (
        len([row for row in membership_rows(team["id"]) if row["status"] == "active"])
        == 2
    )


def test_transfer_captaincy_requires_another_active_member(service):
    team = make_team(service)
    fill_roster(service, team, [2])
    seed_user(3, "stranger")

    with pytest.raises(TeamStateError) as info:
        service.transfer_captaincy(1, team["id"], 1)
    assert "Choose another active member." in str(info.value)
    with pytest.raises(TeamStateError) as missing:
        service.transfer_captaincy(1, team["id"], 3)
    assert "must be an active member" in str(missing.value)
    assert team_row(team["id"])["captain_user_id"] == 1

    transferred = service.transfer_captaincy(1, team["id"], 2)
    assert transferred["captain_user_id"] == 2
    roles = {row["user_id"]: row["role"] for row in membership_rows(team["id"])}
    assert roles == {1: "co_captain", 2: "captain"}


def test_leave_team_requires_an_active_membership(service):
    make_team(service)
    seed_user(2, "loner")

    with pytest.raises(TeamStateError) as info:
        service.leave_team(2)
    assert "do not belong to an active team" in str(info.value)


# ---------------------------------------------------------------------------
# rename_team
# ---------------------------------------------------------------------------


def test_captain_can_rename_the_team_and_the_rename_is_audited(service):
    team = make_team(service, 1, "Alpha Team")
    before_version = team_row(team["id"])["version"]

    renamed = service.rename_team(1, team["id"], "  Alpha   Reborn  ")
    assert renamed["name"] == "Alpha Reborn"
    assert renamed["normalized_name"] == "alpha reborn"
    assert renamed["version"] > before_version
    event = audit_rows(service, team["id"])[-1]
    assert event["action"] == "team.renamed"
    assert event["before_json"] == '{"name":"Alpha Team"}'
    assert event["after_json"] == '{"name":"Alpha Reborn"}'


def test_rename_team_requires_the_captain_and_a_fresh_version(service):
    team = make_team(service, 1, "Alpha Team")
    fill_roster(service, team, [2])
    service.change_member_role(1, team["id"], 2, "co_captain")

    with pytest.raises(ForbiddenTeamAction) as info:
        service.rename_team(2, team["id"], "Co Captain Coup")
    assert "do not have permission" in str(info.value)
    with pytest.raises(StaleTeamVersionError):
        service.rename_team(1, team["id"], "Stale Rename", expected_version=1)
    assert team_row(team["id"])["name"] == "Alpha Team"


def test_rename_team_rejects_a_name_another_team_already_uses(service):
    first = make_team(service, 1, "Alpha Team")
    seed_user(2, "othercap")
    second = service.create_team(2, "Beta Team")

    with pytest.raises(TeamStateError) as info:
        service.rename_team(2, second["id"], "alpha team")
    assert "already in use" in str(info.value)
    assert team_row(second["id"])["name"] == "Beta Team"
    assert team_row(first["id"])["name"] == "Alpha Team"


def test_create_team_still_works_when_code_settings_are_restrictive(database):
    """Team creation must not fail because the join-code settings are odd.

    The code rides along with the team; a use ceiling or a lifetime outside
    the code rules is clamped rather than allowed to abort the creation the
    captain actually asked for.
    """
    seed_user(1)
    restrictive = build_service(
        TeamRepository(db), code_lifetime=30 * 24 * 60 * 60, max_code_uses=1
    )
    team = restrictive.create_team(1, "Clamped Squad")
    assert team["role"] == "captain"
    assert team["join_code"]

    row = db.execute(
        "SELECT remaining_uses, expires_at FROM team_join_codes WHERE team_id=?",
        team["id"],
    )[0]
    assert row["remaining_uses"] == 1  # clamped down to max_code_uses
    # And clamped to the seven-day ceiling rather than the configured 30 days.
    assert row["expires_at"] <= _utc_timestamp(MAX_CODE_LIFETIME)
