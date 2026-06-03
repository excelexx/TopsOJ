"""Feature: problem upvotes (community curation)."""

import json

from services.problem_feedback import ensure_problem_upvotes_table

PW_HASH = ("pbkdf2:sha256:150000$XoLKRd3I$2dbdacb6a37de2168298e419c6c54e768d2"
           "42aee475aadf1fa9e6c30aa02997f")  # 'CTFOJadmin'


def _setup(client, database, login_as="u"):
    for uid, name in ((1, "u"), (2, "v")):
        database.execute(
            "INSERT INTO users (id, username, password, email, verified) "
            "VALUES (?, ?, ?, ?, 1)", uid, name, PW_HASH, f"{name}@e.com")
    database.execute(
        "INSERT INTO problems (id, name, point_value, flag) VALUES ('p1','P',5,'f')")
    ensure_problem_upvotes_table(database)
    if login_as:
        client.post('/login', data={'username': login_as, 'password': 'CTFOJadmin'})


def test_upvote_requires_login(client, database):
    _setup(client, database, login_as=None)
    assert client.post("/problem/p1/upvote").status_code in (401, 302)


def test_upvote_unknown_problem_404(client, database):
    _setup(client, database)
    assert client.post("/problem/ghost/upvote").status_code == 404


def test_upvote_toggle_and_count(client, database):
    _setup(client, database)
    first = json.loads(client.post("/problem/p1/upvote").data)["data"]
    assert first == {"count": 1, "upvoted": True}
    # toggle off
    second = json.loads(client.post("/problem/p1/upvote").data)["data"]
    assert second == {"count": 0, "upvoted": False}
    assert database.execute("SELECT COUNT(*) AS c FROM problem_upvotes")[0]["c"] == 0


def test_upvote_count_aggregates_across_users(client, database):
    _setup(client, database, login_as="u")
    client.post("/problem/p1/upvote")                 # user 1 upvotes
    database.execute(                                  # user 2 upvotes
        "INSERT INTO problem_upvotes (problem_id, user_id) VALUES ('p1', 2)")
    # anonymous GET sees the count, upvoted False
    info = json.loads(client.get("/problem/p1/upvote").data)["data"]
    assert info == {"count": 2, "upvoted": True}        # caller (user 1) upvoted


def test_upvote_is_idempotent_insert(client, database):
    _setup(client, database)
    client.post("/problem/p1/upvote")
    # a direct duplicate insert is ignored (UNIQUE ... ON CONFLICT IGNORE)
    database.execute("INSERT INTO problem_upvotes (problem_id, user_id) VALUES ('p1', 1)")
    assert database.execute("SELECT COUNT(*) AS c FROM problem_upvotes")[0]["c"] == 1


def test_top_rated_sort_orders_by_upvotes(client, database):
    # Two public problems; p_high gets more upvotes than p_low.
    for uid in (1, 2, 3):
        database.execute(
            "INSERT INTO users (id, username, password, email, verified) "
            "VALUES (?, ?, ?, ?, 1)", uid, f"u{uid}", PW_HASH, f"u{uid}@e.com")
    for pid in ("p_low", "p_high"):
        database.execute(
            "INSERT INTO problems (id, name, point_value, flag, draft, private) "
            "VALUES (?, ?, 5, 'f', 0, 0)", pid, pid)
    ensure_problem_upvotes_table(database)
    database.execute("INSERT INTO problem_upvotes (problem_id, user_id) VALUES ('p_low', 1)")
    for uid in (1, 2, 3):
        database.execute(
            "INSERT INTO problem_upvotes (problem_id, user_id) VALUES ('p_high', ?)", uid)

    body = client.get("/problems?order=-upvotes").data.decode()
    assert body.find("p_high") != -1 and body.find("p_low") != -1
    # most-upvoted appears earlier in the rendered list
    assert body.find("p_high") < body.find("p_low")

