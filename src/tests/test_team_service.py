import pytest

from application import db
from services.team_repository import TeamRepository
from services.teams import (
    ForbiddenTeamAction,
    InvalidCredentialError,
    TeamService,
    TeamStateError,
    UserNotEligibleError,
)


@pytest.fixture
def service(database):
    return TeamService(
        TeamRepository(db),
        token_pepper="pepper-for-tests",
        request_id_factory=lambda: "request-test",
        network_digest_factory=lambda: "network-test",
    )


def seed_user(user_id, username=None, *, verified=1, status="active", team_account=0):
    username = username or f"user{user_id}"
    db.execute(
        "INSERT INTO users "
        "(id,username,password,email,verified,account_status,team_account) "
        "VALUES (?,?,?,?,?,?,?)",
        user_id,
        username,
        "not-used",
        f"{username}@example.test",
        verified,
        status,
        team_account,
    )


def create_team(service, captain_id=1, name="Alpha Team"):
    seed_user(captain_id)
    return service.create_team(captain_id, name)


def test_create_team_requires_verified_enabled_individual_user(service):
    seed_user(1, verified=0)
    seed_user(2, status="disabled")
    seed_user(3, team_account=1)
    for user_id in (1, 2, 3):
        with pytest.raises(UserNotEligibleError):
            service.create_team(user_id, f"Team {user_id}")


def test_create_team_is_audited_and_user_cannot_create_second(service):
    team = create_team(service)
    assert team["name"] == "Alpha Team"
    assert team["role"] == "captain"
    with pytest.raises(TeamStateError):
        service.create_team(1, "Second Team")

    with service.repository.transaction() as tx:
        events = tx.audit_events(team["id"])
        assert events[0]["action"] == "team.created"
        assert events[0]["request_id"] == "request-test"
        assert tx.get_user(1)["auth_version"] == 2


def test_invitation_is_targeted_digest_only_and_replay_safe(service):
    team = create_team(service)
    seed_user(2, "target")
    invite = service.invite_user(1, team["id"], "target")
    assert invite["token"]

    with service.repository.transaction() as tx:
        stored = tx.invitation_by_digest(service.digest_token(invite["token"]))
        assert invite["token"] not in stored["token_digest"]

    with pytest.raises(ForbiddenTeamAction):
        seed_user(3, "outsider")
        service.accept_invitation(3, invite["token"])

    joined = service.accept_invitation(2, invite["token"])
    assert joined["role"] == "member"
    with pytest.raises(InvalidCredentialError):
        service.accept_invitation(2, invite["token"])


def test_join_code_is_never_stored_plaintext_and_cannot_be_replayed(service):
    team = create_team(service)
    seed_user(2)
    seed_user(3)
    issued = service.create_join_code(1, team["id"], expires_in=3600, uses=1)
    with service.repository.transaction() as tx:
        stored = tx.join_code_by_digest(service.digest_token(issued["code"]))
        assert issued["code"] not in stored["code_digest"]

    assert service.join_with_code(2, issued["code"])["role"] == "member"
    with pytest.raises(InvalidCredentialError):
        service.join_with_code(3, issued["code"])


def test_co_captain_can_invite_but_cannot_transfer_captaincy(service):
    team = create_team(service)
    seed_user(2)
    seed_user(3)
    code = service.create_join_code(1, team["id"], expires_in=3600, uses=2)["code"]
    service.join_with_code(2, code)
    service.change_member_role(1, team["id"], 2, "co_captain")
    assert service.invite_user(2, team["id"], "user3")["token"]
    with pytest.raises(ForbiddenTeamAction):
        service.transfer_captaincy(2, team["id"], 2)


def test_captain_transfer_is_singular_and_previous_captain_can_leave(service):
    team = create_team(service)
    seed_user(2)
    code = service.create_join_code(1, team["id"], expires_in=3600, uses=1)["code"]
    service.join_with_code(2, code)
    transferred = service.transfer_captaincy(1, team["id"], 2)
    assert transferred["captain_user_id"] == 2
    service.leave_team(1)

    with service.repository.transaction() as tx:
        members = tx.active_members(team["id"])
        assert [(row["user_id"], row["role"]) for row in members] == [(2, "captain")]


def test_member_cannot_manage_roster_and_captain_cannot_leave(service):
    team = create_team(service)
    seed_user(2)
    seed_user(3)
    code = service.create_join_code(1, team["id"], expires_in=3600, uses=2)["code"]
    service.join_with_code(2, code)
    with pytest.raises(ForbiddenTeamAction):
        service.invite_user(2, team["id"], "user3")
    with pytest.raises(TeamStateError):
        service.leave_team(1)


def test_archive_revokes_credentials_and_blocks_future_join(service):
    team = create_team(service)
    seed_user(2)
    code = service.create_join_code(1, team["id"], expires_in=3600, uses=1)["code"]
    service.archive_team(1, team["id"])
    with pytest.raises(InvalidCredentialError):
        service.join_with_code(2, code)
    assert service.create_team(1, "Replacement Team")["role"] == "captain"
