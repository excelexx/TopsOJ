from werkzeug.security import generate_password_hash

from application import db


PASSWORD = "correct horse battery staple"


def seed_user(user_id, username):
    db.execute(
        "INSERT INTO users (id,username,password,email,verified) VALUES (?,?,?,?,1)",
        user_id,
        username,
        generate_password_hash(PASSWORD),
        f"{username}@example.test",
    )


def login_as(client, user_id, username, auth_version=1):
    with client.session_transaction() as state:
        state.clear()
        state["user_id"] = user_id
        state["username"] = username
        state["auth_version"] = auth_version
        state["perms"] = set()


def test_team_dashboard_requires_login(client, database):
    response = client.get("/teams", follow_redirects=False)
    assert response.status_code == 302
    assert "/login-required" in response.location


def test_user_can_create_team_and_view_private_dashboard(client, database):
    seed_user(1, "captain")
    login_as(client, 1, "captain")
    response = client.get("/teams")
    assert response.status_code == 200
    assert b"Create a team" in response.data

    response = client.post("/teams", data={"name": "Alpha Team"})
    assert response.status_code == 302
    team = db.execute("SELECT * FROM teams")[0]
    assert team["name"] == "Alpha Team"
    response = client.get("/teams")
    assert b"Alpha Team" in response.data
    assert b"captain" in response.data


def test_target_can_accept_invitation_from_inbox(client, database):
    seed_user(1, "captain")
    seed_user(2, "target")
    login_as(client, 1, "captain")
    client.post("/teams", data={"name": "Alpha Team"})
    response = client.post("/teams/1/invitations", data={"username": "target"})
    assert response.status_code == 302

    login_as(client, 2, "target")
    inbox = client.get("/teams")
    assert b"Alpha Team" in inbox.data
    invitation_id = db.execute("SELECT id FROM team_invitations")[0]["id"]
    response = client.post(f"/teams/invitations/{invitation_id}/accept")
    assert response.status_code == 302
    assert db.execute(
        "SELECT role FROM team_memberships WHERE user_id=2 AND status='active'"
    )[0]["role"] == "member"


def test_sensitive_route_requires_recent_password_after_authorization(client, database):
    seed_user(1, "captain")
    login_as(client, 1, "captain")
    client.post("/teams", data={"name": "Alpha Team"})
    response = client.post(
        "/teams/1/join-code", data={"expires_in": "3600", "uses": "1"}
    )
    assert response.status_code == 428

    response = client.post(
        "/teams/confirm-password",
        data={"password": PASSWORD, "next": "/teams"},
    )
    assert response.status_code == 302
    response = client.post(
        "/teams/1/join-code", data={"expires_in": "3600", "uses": "1"}
    )
    assert response.status_code == 302
    assert db.execute(
        "SELECT COUNT(*) AS count FROM team_join_codes WHERE revoked_at IS NULL"
    )[0]["count"] == 1


def test_outsider_cannot_mutate_team_or_probe_reauth(client, database):
    seed_user(1, "captain")
    seed_user(2, "outsider")
    login_as(client, 1, "captain")
    client.post("/teams", data={"name": "Alpha Team"})
    login_as(client, 2, "outsider")
    response = client.post("/teams/1/archive")
    assert response.status_code == 403
    assert db.execute("SELECT status FROM teams WHERE id=1")[0]["status"] == "active"


def test_get_requests_never_mutate_team_state(client, database):
    seed_user(1, "captain")
    login_as(client, 1, "captain")
    client.post("/teams", data={"name": "Alpha Team"})
    assert client.get("/teams/1/join-code").status_code == 405
    assert client.get("/teams/1/archive").status_code == 405
    assert client.get("/teams/leave").status_code == 405
