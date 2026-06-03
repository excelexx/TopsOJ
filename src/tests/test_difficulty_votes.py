"""Feature: community problem difficulty voting (1-5)."""

import json

from services.problem_feedback import (
    validate_difficulty, difficulty_summary, ensure_difficulty_votes_table)

PW_HASH = ("pbkdf2:sha256:150000$XoLKRd3I$2dbdacb6a37de2168298e419c6c54e768d2"
           "42aee475aadf1fa9e6c30aa02997f")  # 'CTFOJadmin'


# --- pure helpers ------------------------------------------------------------

def test_validate_difficulty_range():
    assert validate_difficulty(1) == 1
    assert validate_difficulty("5") == 5
    assert validate_difficulty(0) is None
    assert validate_difficulty(6) is None
    assert validate_difficulty("x") is None
    assert validate_difficulty(None) is None


def test_difficulty_summary():
    assert difficulty_summary([3, 5, 4], your_vote=3) == {
        "average": 4.0, "count": 3, "your_vote": 3}
    assert difficulty_summary([], None) == {
        "average": None, "count": 0, "your_vote": None}
    assert difficulty_summary([2, 3])["average"] == 2.5


# --- route -------------------------------------------------------------------

def _setup(client, database):
    database.execute(
        "INSERT INTO users (id, username, password, email, verified) "
        "VALUES (1, 'u', ?, 'u@e.com', 1)", PW_HASH)
    database.execute(
        "INSERT INTO users (id, username, password, email, verified) "
        "VALUES (2, 'v', ?, 'v@e.com', 1)", PW_HASH)
    database.execute(
        "INSERT INTO problems (id, name, point_value, flag) VALUES ('p1','P',5,'f')")
    ensure_difficulty_votes_table(database)


def test_vote_requires_login(client, database):
    _setup(client, database)
    resp = client.post("/problem/p1/difficulty", json={"difficulty": 3})
    assert resp.status_code in (401, 302)  # login_required


def test_vote_validates_range(client, database):
    _setup(client, database)
    client.post('/login', data={'username': 'u', 'password': 'CTFOJadmin'})
    assert client.post("/problem/p1/difficulty", json={"difficulty": 9}).status_code == 400
    assert client.post("/problem/p1/difficulty", json={"difficulty": "nope"}).status_code == 400


def test_vote_unknown_problem_404(client, database):
    _setup(client, database)
    client.post('/login', data={'username': 'u', 'password': 'CTFOJadmin'})
    assert client.post("/problem/ghost/difficulty", json={"difficulty": 3}).status_code == 404


def test_vote_records_and_aggregates_and_is_updatable(client, database):
    _setup(client, database)
    client.post('/login', data={'username': 'u', 'password': 'CTFOJadmin'})
    body = json.loads(client.post("/problem/p1/difficulty", json={"difficulty": 4}).data)
    assert body["data"] == {"average": 4.0, "count": 1, "your_vote": 4}
    # Re-voting updates rather than duplicating (UNIQUE ... ON CONFLICT REPLACE).
    body = json.loads(client.post("/problem/p1/difficulty", json={"difficulty": 2}).data)
    assert body["data"] == {"average": 2.0, "count": 1, "your_vote": 2}
    # A second user's vote moves the average.
    database.execute(
        "INSERT INTO problem_difficulty_votes (problem_id, user_id, difficulty) "
        "VALUES ('p1', 2, 4)")
    info = json.loads(client.get("/problem/p1/difficulty").data)["data"]
    assert info["count"] == 2 and info["average"] == 3.0
