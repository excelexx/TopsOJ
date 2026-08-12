import time

from helpers import USER_PERM
from test_team_routes import login_as, seed_user


def login_admin(client, database, user_id=9):
    seed_user(user_id, "siteadmin")
    database.execute(
        "INSERT INTO user_perms (id,user_id,perm_id) VALUES (?,?,?)",
        900 + user_id,
        user_id,
        USER_PERM["ADMIN"],
    )
    login_as(client, user_id, "siteadmin")
    with client.session_transaction() as state:
        state["perms"] = {USER_PERM["ADMIN"]}


def create_team(client):
    seed_user(1, "captain")
    login_as(client, 1, "captain")
    client.post("/teams", data={"name": "Alpha Team"})


def confirm_recent_password(client):
    with client.session_transaction() as state:
        state["password_confirmed_at"] = int(time.time())


def test_admin_can_search_and_inspect_private_teams(client, database):
    create_team(client)
    login_admin(client, database)
    response = client.get("/admin/teams?q=Alpha")
    assert response.status_code == 200
    assert b"Alpha Team" in response.data
    detail = client.get("/admin/teams/1")
    assert detail.status_code == 200
    assert b"captain" in detail.data


def test_admin_status_veto_requires_reauth_and_audited_reason(client, database):
    create_team(client)
    login_admin(client, database)
    response = client.post(
        "/admin/teams/1/status", data={"status": "suspended", "reason": "abuse"}
    )
    assert response.status_code == 428
    confirm_recent_password(client)
    response = client.post(
        "/admin/teams/1/status", data={"status": "suspended", "reason": "abuse review"}
    )
    assert response.status_code == 302
    assert database.execute("SELECT status FROM teams WHERE id=1")[0]["status"] == "suspended"
    event = database.execute(
        "SELECT action,reason FROM team_audit_events ORDER BY id DESC LIMIT 1"
    )[0]
    assert event == {"action": "admin.team_suspended", "reason": "abuse review"}


def test_admin_can_link_legacy_history_without_rewriting_submissions(client, database):
    create_team(client)
    database.execute(
        "INSERT INTO users (id,username,password,email,verified,team_account,account_status) "
        "VALUES (50,'__legacy_team_50','x','legacy-team-50@disabled.invalid',1,1,'disabled')"
    )
    database.execute(
        "INSERT INTO legacy_team_accounts "
        "(legacy_user_id,original_username,original_email,disabled_at,disabled_reason) "
        "VALUES (50,'Old Shared Team','old@example.test',datetime('now'),'migration')"
    )
    database.execute(
        "INSERT INTO submissions (id,user_id,problem_id,correct) VALUES (99,50,'aime-1',1)"
    )
    login_admin(client, database)
    confirm_recent_password(client)
    response = client.post(
        "/admin/teams/1/legacy-link",
        data={"legacy_user_id": 50, "reason": "verified ownership"},
    )
    assert response.status_code == 302
    assert database.execute(
        "SELECT linked_team_id FROM legacy_team_accounts WHERE legacy_user_id=50"
    )[0]["linked_team_id"] == 1
    assert database.execute("SELECT user_id FROM submissions WHERE id=99")[0]["user_id"] == 50


def test_old_team_account_creator_only_redirects(client, database):
    login_admin(client, database)
    response = client.post(
        "/admin/createteamaccount",
        data={"username": "shared", "password": "password123", "email": "x@y.z"},
    )
    assert response.status_code == 302
    assert response.location.endswith("/admin/teams")
    assert database.execute("SELECT COUNT(*) AS count FROM users WHERE team_account=1")[0]["count"] == 0


def test_non_admin_cannot_search_or_override_teams(client, database):
    create_team(client)
    seed_user(2, "outsider")
    login_as(client, 2, "outsider")
    assert client.get("/admin/teams").status_code == 302
    assert client.post(
        "/admin/teams/1/status", data={"status": "suspended", "reason": "nope"}
    ).status_code == 302
    assert database.execute("SELECT status FROM teams WHERE id=1")[0]["status"] == "active"
