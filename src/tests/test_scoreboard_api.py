"""Tests for the public contest scoreboard API.

This endpoint is polled frequently during live contests. The standings are
built straight from the contest_users/users JOIN (it used to also load the
whole users table to map ids to names -- removed). These tests lock in the
auth-by-key behavior and the standings ordering.
"""

import json


def _make_contest(database, key="scorekey"):
    database.execute(
        "INSERT INTO contests (id, name, start, end, scoreboard_key) "
        "VALUES ('c1', 'Test', '2000-01-01 00:00:00', '2000-01-02 00:00:00', ?)",
        key)


def _add_user(database, uid, username):
    database.execute(
        "INSERT INTO users (id, username, password, email, verified) "
        "VALUES (?, ?, 'x', ?, 1)", uid, username, f"{username}@e.com")


def _join_contest(database, uid, points, last_ac="2000-01-01 00:10:00"):
    database.execute(
        "INSERT INTO contest_users (contest_id, user_id, points, lastAC) "
        "VALUES ('c1', ?, ?, ?)", uid, points, last_ac)


def test_requires_key(client, database):
    _make_contest(database)
    resp = client.get("/api/contestpublic/scoreboard/c1")
    assert resp.status_code == 401


def test_wrong_key_rejected(client, database):
    _make_contest(database)
    resp = client.get("/api/contestpublic/scoreboard/c1?key=wrong")
    assert resp.status_code == 401


def test_unknown_contest(client, database):
    resp = client.get("/api/contestpublic/scoreboard/nope?key=x")
    assert resp.status_code == 404


def test_standings_ordered_by_points(client, database):
    _make_contest(database)
    _add_user(database, 1, "alice")
    _add_user(database, 2, "bob")
    _add_user(database, 3, "carol")
    _join_contest(database, 1, 30)
    _join_contest(database, 2, 50)
    _join_contest(database, 3, 10)

    resp = client.get("/api/contestpublic/scoreboard/c1?key=scorekey")
    assert resp.status_code == 200
    standings = json.loads(resp.data)["standings"]
    assert [s["team"] for s in standings] == ["bob", "alice", "carol"]
    assert [s["score"] for s in standings] == [50, 30, 10]
    assert [s["pos"] for s in standings] == [1, 2, 3]
