import threading

import pytest

from application import db
from services.team_repository import (
    ActiveJoinCodeError,
    AlreadyOnTeamError,
    CaptainConflictError,
    DuplicateInvitationError,
    DuplicateTeamNameError,
    TeamCapacityError,
    TeamRepository,
)


@pytest.fixture
def repo(database):
    return TeamRepository(db)


def _seed_users(*user_ids):
    for user_id in user_ids:
        db.execute(
            "INSERT OR IGNORE INTO users "
            "(id,username,password,email,verified,account_status) "
            "VALUES (?,?,?,?,1,'active')",
            user_id,
            f"user{user_id}",
            "not-used",
            f"user{user_id}@example.test",
        )


def _create_team(repo, team_id, captain_id, name):
    _seed_users(captain_id)
    with repo.transaction() as tx:
        tx.create_team(team_id, name, name.casefold(), captain_id)
        tx.add_membership(team_id, captain_id, "captain", captain_id)


def test_repository_creates_and_reads_team(repo):
    _create_team(repo, 10, 1, "Alpha")
    with repo.transaction() as tx:
        assert tx.get_team(10)["name"] == "Alpha"
        assert tx.active_membership_for_user(1)["role"] == "captain"
        assert [row["user_id"] for row in tx.active_members(10)] == [1]


def test_repository_translates_second_active_team(repo):
    _create_team(repo, 10, 1, "Alpha")
    _create_team(repo, 20, 2, "Beta")
    with pytest.raises(AlreadyOnTeamError):
        with repo.transaction() as tx:
            tx.add_membership(20, 1, "member", 2)


def test_repository_translates_capacity_constraint(repo):
    _create_team(repo, 10, 1, "Alpha")
    _seed_users(2, 3, 4, 5)
    with repo.transaction() as tx:
        for user_id in (2, 3, 4):
            tx.add_membership(10, user_id, "member", 1)
    with pytest.raises(TeamCapacityError):
        with repo.transaction() as tx:
            tx.add_membership(10, 5, "member", 1)


def test_parallel_fifth_join_allows_only_one(repo):
    _create_team(repo, 10, 1, "Alpha")
    _seed_users(2, 3, 4, 5)
    with repo.transaction() as tx:
        tx.add_membership(10, 2, "member", 1)
        tx.add_membership(10, 3, "member", 1)

    barrier = threading.Barrier(2)
    outcomes = []

    def join(user_id):
        barrier.wait()
        try:
            with repo.transaction() as tx:
                tx.add_membership(10, user_id, "member", 1)
            outcomes.append("joined")
        except TeamCapacityError:
            outcomes.append("full")

    threads = [threading.Thread(target=join, args=(uid,)) for uid in (4, 5)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)

    assert sorted(outcomes) == ["full", "joined"]
    with repo.transaction() as tx:
        assert len(tx.active_members(10)) == 4


def test_transaction_rolls_back_state_and_audit_together(repo):
    _create_team(repo, 10, 1, "Alpha")
    _seed_users(2)
    with pytest.raises(RuntimeError):
        with repo.transaction() as tx:
            tx.add_membership(10, 2, "member", 1)
            tx.insert_audit(10, 1, 2, "member.joined", None, '{"role":"member"}', None,
                            "request-1", "network")
            raise RuntimeError("force rollback")

    with repo.transaction() as tx:
        assert tx.active_membership_for_user(2) is None
        assert tx.audit_events(10) == []


def test_repository_translates_name_and_captain_conflicts(repo):
    _create_team(repo, 10, 1, "Alpha")
    _seed_users(2)
    with pytest.raises(DuplicateTeamNameError):
        with repo.transaction() as tx:
            tx.create_team(20, "ALPHA", "alpha", 2)

    with pytest.raises(CaptainConflictError):
        with repo.transaction() as tx:
            tx.add_membership(10, 2, "captain", 1)


def test_invitation_lifecycle_and_duplicate_translation(repo):
    _create_team(repo, 10, 1, "Alpha")
    _seed_users(2)
    with repo.transaction() as tx:
        invitation_id = tx.create_invitation(
            10, 2, 1, "digest-a", "2099-01-01 00:00:00"
        )
        invitation = tx.invitation_by_digest("digest-a")
        assert invitation["id"] == invitation_id
        assert tx.pending_invitations_for_user(2)[0]["team_name"] == "Alpha"

    with pytest.raises(DuplicateInvitationError):
        with repo.transaction() as tx:
            tx.create_invitation(10, 2, 1, "digest-b", "2099-01-01 00:00:00")

    with repo.transaction() as tx:
        assert tx.resolve_invitation(invitation_id, "declined") is True
        assert tx.resolve_invitation(invitation_id, "accepted") is False


def test_join_code_is_atomic_and_only_one_can_be_live(repo):
    _create_team(repo, 10, 1, "Alpha")
    with repo.transaction() as tx:
        code_id = tx.create_join_code(
            10, 1, "code-a", "2099-01-01 00:00:00", 2
        )
        assert tx.join_code_by_digest("code-a")["remaining_uses"] == 2

    with pytest.raises(ActiveJoinCodeError):
        with repo.transaction() as tx:
            tx.create_join_code(10, 1, "code-b", "2099-01-01 00:00:00", 1)

    with repo.transaction() as tx:
        assert tx.consume_join_code(code_id) is True
        assert tx.consume_join_code(code_id) is True
        assert tx.consume_join_code(code_id) is False
        code = tx.join_code_by_digest("code-a")
        assert code["remaining_uses"] == 0
        assert code["revoked_at"] is not None


def test_membership_role_end_and_user_authorization_version(repo):
    _create_team(repo, 10, 1, "Alpha")
    _seed_users(2)
    with repo.transaction() as tx:
        membership_id = tx.add_membership(10, 2, "member", 1)
        tx.change_role(membership_id, "co_captain")
        tx.increment_user_auth_version(2)
        assert tx.active_membership(10, 2)["role"] == "co_captain"
        assert tx.get_user_by_username("USER2")["auth_version"] == 2
        tx.end_membership(membership_id, "removed")
        assert tx.active_membership(10, 2) is None
