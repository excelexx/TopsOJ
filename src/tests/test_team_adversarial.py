import threading
import time

import pytest

from application import db
from services.team_repository import TeamRepository
from services.teams import (
    ForbiddenTeamAction,
    InvalidCredentialError,
    TeamService,
    TeamStateError,
)
from test_team_admin import confirm_recent_password, login_admin
from test_team_routes import PASSWORD, login_as, seed_user


@pytest.fixture
def service(database):
    return TeamService(TeamRepository(db), token_pepper="adversarial-test-pepper")


def make_team(service):
    seed_user(1, "captain")
    return service.create_team(1, "Secure Team")


def test_parallel_single_use_code_cannot_be_double_spent(service):
    team = make_team(service)
    seed_user(2, "joiner2")
    seed_user(3, "joiner3")
    code = service.create_join_code(1, team["id"], expires_in=3600, uses=1)["code"]
    barrier = threading.Barrier(2)
    outcomes = []

    def join(user_id):
        barrier.wait()
        try:
            service.join_with_code(user_id, code)
            outcomes.append("joined")
        except InvalidCredentialError:
            outcomes.append("rejected")

    threads = [threading.Thread(target=join, args=(user_id,)) for user_id in (2, 3)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
    assert sorted(outcomes) == ["joined", "rejected"]


def test_expired_revoked_and_suspended_team_codes_all_fail(service):
    team = make_team(service)
    seed_user(2, "joiner")
    code = service.create_join_code(1, team["id"], expires_in=3600, uses=1)["code"]
    db.execute("UPDATE team_join_codes SET expires_at=datetime('now','-1 second')")
    with pytest.raises(InvalidCredentialError):
        service.join_with_code(2, code)

    fresh = service.create_join_code(1, team["id"], expires_in=3600, uses=1)["code"]
    db.execute("UPDATE teams SET status='suspended' WHERE id=?", team["id"])
    with pytest.raises(TeamStateError):
        service.join_with_code(2, fresh)


def test_captain_cannot_remove_self_or_assign_arbitrary_role(service):
    team = make_team(service)
    with pytest.raises(ForbiddenTeamAction):
        service.remove_member(1, team["id"], 1)
    with pytest.raises(TeamStateError):
        service.change_member_role(1, team["id"], 1, "superadmin")


def test_stale_team_version_cannot_mutate_route(client, database):
    seed_user(1, "captain")
    login_as(client, 1, "captain")
    client.post("/teams", data={"name": "Secure Team"})
    confirm_recent_password(client)
    response = client.post(
        "/teams/1/rename",
        data={"name": "Stale Rename", "version": 999},
    )
    assert response.status_code == 409
    assert database.execute("SELECT name FROM teams WHERE id=1")[0]["name"] == "Secure Team"


def test_reauthentication_next_url_cannot_escape_site(client, database):
    seed_user(1, "captain")
    login_as(client, 1, "captain")
    response = client.post(
        "/teams/confirm-password",
        data={"password": PASSWORD, "next": "//evil.example/phish"},
    )
    assert response.status_code == 302
    assert response.location.endswith("/teams/") or response.location.endswith("/teams")


def test_admin_override_without_reason_is_rejected_without_partial_state(client, database):
    seed_user(1, "captain")
    login_as(client, 1, "captain")
    client.post("/teams", data={"name": "Secure Team"})
    login_admin(client, database)
    confirm_recent_password(client)
    response = client.post(
        "/admin/teams/1/status", data={"status": "suspended", "reason": ""}
    )
    assert response.status_code == 409
    assert database.execute("SELECT status FROM teams WHERE id=1")[0]["status"] == "active"


def test_join_code_plaintext_never_enters_audit_log(service):
    team = make_team(service)
    issued = service.create_join_code(1, team["id"], expires_in=3600, uses=1)
    audit_blob = " ".join(
        str(value)
        for row in db.execute("SELECT * FROM team_audit_events")
        for value in row.values()
        if value is not None
    )
    assert issued["code"] not in audit_blob
    assert service.digest_token(issued["code"]) not in audit_blob
