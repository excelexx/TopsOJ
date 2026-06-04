"""Discovery features: difficulty sort on the problem list + 'my notes' index."""

import json

from services.problem_feedback import (
    ensure_difficulty_votes_table, ensure_problem_notes_table)

PW_HASH = ("pbkdf2:sha256:150000$XoLKRd3I$2dbdacb6a37de2168298e419c6c54e768d2"
           "42aee475aadf1fa9e6c30aa02997f")  # 'CTFOJadmin'


def test_difficulty_sort_orders_by_average(client, database):
    for pid in ("p_easy", "p_hard"):
        database.execute(
            "INSERT INTO problems (id, name, point_value, flag, draft, private) "
            "VALUES (?, ?, 5, 'f', 0, 0)", pid, pid)
    ensure_difficulty_votes_table(database)
    database.execute("INSERT INTO problem_difficulty_votes (problem_id, user_id, difficulty) VALUES ('p_easy', 1, 1)")
    database.execute("INSERT INTO problem_difficulty_votes (problem_id, user_id, difficulty) VALUES ('p_hard', 1, 5)")

    body = client.get("/problems?order=-difficulty").data.decode()   # hardest first
    assert body.find("p_hard") != -1 and body.find("p_easy") != -1
    assert body.find("p_hard") < body.find("p_easy")


def _login(client, database, uid=1, name="u"):
    database.execute(
        "INSERT INTO users (id, username, password, email, verified) "
        "VALUES (?, ?, ?, ?, 1)", uid, name, PW_HASH, f"{name}@e.com")
    client.post('/login', data={'username': name, 'password': 'CTFOJadmin'})


def test_my_notes_requires_login(client, database):
    assert client.get("/problem/notes/mine").status_code in (401, 302)


def test_my_notes_lists_only_callers_notes(client, database):
    _login(client, database, uid=1, name="u")
    database.execute("INSERT INTO users (id, username, password, email, verified) "
                     "VALUES (2, 'v', ?, 'v@e.com', 1)", PW_HASH)
    for pid in ("p1", "p2"):
        database.execute(
            "INSERT INTO problems (id, name, point_value, flag) VALUES (?, ?, 5, 'f')",
            pid, f"Problem {pid}")
    ensure_problem_notes_table(database)
    database.execute("INSERT INTO problem_notes (problem_id, user_id, content) VALUES ('p1', 1, 'my note one')")
    database.execute("INSERT INTO problem_notes (problem_id, user_id, content) VALUES ('p2', 2, 'other users note')")

    notes = json.loads(client.get("/problem/notes/mine").data)["data"]["notes"]
    assert len(notes) == 1
    assert notes[0]["problem_id"] == "p1"
    assert notes[0]["problem_name"] == "Problem p1"
    assert notes[0]["snippet"] == "my note one"


def test_my_notes_empty_when_none(client, database):
    _login(client, database)
    ensure_problem_notes_table(database)
    assert json.loads(client.get("/problem/notes/mine").data)["data"]["notes"] == []
