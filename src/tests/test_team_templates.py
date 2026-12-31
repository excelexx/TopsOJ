import time

from application import db
from test_team_routes import login_as, seed_user


def test_team_creation_explains_that_team_email_is_not_needed(client, database):
    seed_user(1, "captain")
    login_as(client, 1, "captain")

    response = client.get("/teams")

    assert response.status_code == 200
    assert b"Do not create a team email" in response.data
    assert b"do not share passwords" in response.data
    guide = " ".join(response.get_data(as_text=True).split())
    assert "join code" in guide
    assert "invite them by their TopsOJ usernames" in guide
    assert b"up to four" in response.data


def test_member_sees_roster_but_not_management_or_audit(client, database):
    seed_user(1, "captain")
    seed_user(2, "member")
    login_as(client, 1, "captain")
    client.post("/teams", data={"name": "Private Team"})
    with client.session_transaction() as state:
        state["password_confirmed_at"] = int(time.time())
    client.post("/teams/1/join-code", data={"expires_in": 3600, "uses": 1})
    with client.session_transaction() as state:
        code = state["new_team_join_code"]

    login_as(client, 2, "member")
    client.post("/teams/join", data={"code": code})
    response = client.get("/teams")
    assert b"captain" in response.data
    assert b"member" in response.data
    assert b"Invite by username" not in response.data
    assert b"Activity" not in response.data


def test_dashboard_never_renders_stored_credential_digest(client, database):
    seed_user(1, "captain")
    login_as(client, 1, "captain")
    client.post("/teams", data={"name": "Private Team"})
    with client.session_transaction() as state:
        state["password_confirmed_at"] = int(time.time())
    client.post("/teams/1/join-code", data={"expires_in": 3600, "uses": 1})
    digest = db.execute("SELECT code_digest FROM team_join_codes")[0]["code_digest"]
    response = client.get("/teams")
    assert digest.encode() not in response.data
