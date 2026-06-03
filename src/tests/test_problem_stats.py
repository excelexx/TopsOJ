"""Feature: consolidated /problem/<id>/stats engagement endpoint."""

import json

from services.problem_feedback import (
    ensure_difficulty_votes_table, ensure_problem_upvotes_table,
    ensure_problem_notes_table)

PW_HASH = ("pbkdf2:sha256:150000$XoLKRd3I$2dbdacb6a37de2168298e419c6c54e768d2"
           "42aee475aadf1fa9e6c30aa02997f")  # 'CTFOJadmin'


def _setup(database):
    for uid, name in ((1, "u"), (2, "v")):
        database.execute(
            "INSERT INTO users (id, username, password, email, verified) "
            "VALUES (?, ?, ?, ?, 1)", uid, name, PW_HASH, f"{name}@e.com")
    database.execute(
        "INSERT INTO problems (id, name, point_value, flag) VALUES ('p1','P',5,'f')")
    ensure_difficulty_votes_table(database)
    ensure_problem_upvotes_table(database)
    ensure_problem_notes_table(database)


def test_stats_empty(client, database):
    _setup(database)
    data = json.loads(client.get("/problem/p1/stats").data)["data"]
    assert data["difficulty"] == {"average": None, "count": 0, "your_vote": None}
    assert data["upvotes"] == {"count": 0, "upvoted": False}
    assert data["solves"] == 0
    assert data["has_note"] is False


def test_stats_aggregates_all_signals_for_caller(client, database):
    _setup(database)
    # two difficulty votes (avg 4), two upvotes, one solve, caller has a note
    database.execute("INSERT INTO problem_difficulty_votes (problem_id, user_id, difficulty) VALUES ('p1',1,3)")
    database.execute("INSERT INTO problem_difficulty_votes (problem_id, user_id, difficulty) VALUES ('p1',2,5)")
    database.execute("INSERT INTO problem_upvotes (problem_id, user_id) VALUES ('p1',1)")
    database.execute("INSERT INTO problem_upvotes (problem_id, user_id) VALUES ('p1',2)")
    database.execute("INSERT INTO problem_solved (user_id, problem_id) VALUES (2,'p1')")
    database.execute("INSERT INTO problem_notes (problem_id, user_id, content) VALUES ('p1',1,'note')")

    client.post('/login', data={'username': 'u', 'password': 'CTFOJadmin'})
    data = json.loads(client.get("/problem/p1/stats").data)["data"]
    assert data["difficulty"] == {"average": 4.0, "count": 2, "your_vote": 3}
    assert data["upvotes"] == {"count": 2, "upvoted": True}
    assert data["solves"] == 1
    assert data["has_note"] is True


def test_stats_anonymous_has_no_personal_state(client, database):
    _setup(database)
    database.execute("INSERT INTO problem_upvotes (problem_id, user_id) VALUES ('p1',1)")
    data = json.loads(client.get("/problem/p1/stats").data)["data"]
    assert data["upvotes"] == {"count": 1, "upvoted": False}
    assert data["has_note"] is False
    assert data["difficulty"]["your_vote"] is None
