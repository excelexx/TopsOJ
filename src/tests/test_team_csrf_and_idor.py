from application import app
from test_team_routes import login_as, seed_user


def test_team_mutations_are_csrf_protected(client, database):
    seed_user(1, "captain")
    login_as(client, 1, "captain")
    original = app.config["WTF_CSRF_ENABLED"]
    app.config["WTF_CSRF_ENABLED"] = True
    try:
        response = client.post("/teams", data={"name": "Alpha Team"})
        assert response.status_code == 400
        assert database.execute("SELECT COUNT(*) AS count FROM teams")[0]["count"] == 0
    finally:
        app.config["WTF_CSRF_ENABLED"] = original


def test_invitation_idor_is_forbidden(client, database):
    seed_user(1, "captain")
    seed_user(2, "target")
    seed_user(3, "attacker")
    login_as(client, 1, "captain")
    client.post("/teams", data={"name": "Alpha Team"})
    client.post("/teams/1/invitations", data={"username": "target"})
    invitation_id = database.execute("SELECT id FROM team_invitations")[0]["id"]

    login_as(client, 3, "attacker")
    response = client.post(f"/teams/invitations/{invitation_id}/accept")
    assert response.status_code == 403
    assert database.execute(
        "SELECT status FROM team_invitations WHERE id=?", invitation_id
    )[0]["status"] == "pending"
