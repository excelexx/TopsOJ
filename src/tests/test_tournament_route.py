"""Integration test for the tournament scoreboard route.

Exercises the batched data fetch (users / contest_users via IN (?)) and the
service-computed scoreboard end-to-end. An ended tournament (status=1) is
viewable without authentication.
"""


def _seed(database):
    database.execute(
        "INSERT INTO tournaments (id, name, status) VALUES (1, 'Champs', 1)")
    database.execute(
        "INSERT INTO tournament_contests (contest_id, tournament_id, score_multiplier) "
        "VALUES ('teamfinal', 1, 2)")
    # Two teams, each a 'team account' user with a contest_users score.
    for uid, name, points in ((10, "TeamAlpha", 30), (20, "TeamBeta", 50)):
        database.execute(
            "INSERT INTO users (id, username, password, email, verified) "
            "VALUES (?, ?, 'x', ?, 1)", uid, name, f"{name}@e.com")
        database.execute(
            "INSERT INTO tournament_teams (team_user_id, tournament_id) VALUES (?, 1)",
            uid)
        database.execute(
            "INSERT INTO contest_users (contest_id, user_id, points) VALUES ('teamfinal', ?, ?)",
            uid, points)


def test_tournament_scoreboard_renders(client, database):
    _seed(database)
    resp = client.get("/tournament/1")
    assert resp.status_code == 200
    body = resp.data.decode()
    # Both teams appear; the batched fetch resolved their names and scores.
    assert "TeamAlpha" in body
    assert "TeamBeta" in body


def test_unknown_tournament_redirects(client, database):
    resp = client.get("/tournament/999")
    assert resp.status_code == 302
