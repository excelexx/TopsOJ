"""The /problems listing now surfaces community difficulty (Rating) and likes
(Likes) as sortable columns, backed by batched aggregate queries. These tests
confirm the columns render with real values and that the new sort keys are
accepted end-to-end.
"""
from services.problem_feedback import (
    ensure_difficulty_votes_table, ensure_problem_upvotes_table)

PW_HASH = ("pbkdf2:sha256:150000$XoLKRd3I$2dbdacb6a37de2168298e419c6c54e768d2"
           "42aee475aadf1fa9e6c30aa02997f")  # 'CTFOJadmin'


def _setup(database):
    for uid, name in ((1, "u"), (2, "v")):
        database.execute(
            "INSERT INTO users (id, username, password, email, verified) "
            "VALUES (?, ?, ?, ?, 1)", uid, name, PW_HASH, f"{name}@e.com")
    database.execute(
        "INSERT INTO problems (id, name, point_value, flag, draft, category) "
        "VALUES ('p1','Alpha',5,'f',0,'algebra')")
    database.execute(
        "INSERT INTO problems (id, name, point_value, flag, draft, category) "
        "VALUES ('p2','Beta',7,'f',0,'geometry')")
    ensure_difficulty_votes_table(database)
    ensure_problem_upvotes_table(database)
    # p1: difficulty avg 4 (3 + 5), 2 likes; p2: unrated, no likes
    database.execute("INSERT INTO problem_difficulty_votes (problem_id, user_id, difficulty) VALUES ('p1',1,3)")
    database.execute("INSERT INTO problem_difficulty_votes (problem_id, user_id, difficulty) VALUES ('p1',2,5)")
    database.execute("INSERT INTO problem_upvotes (problem_id, user_id) VALUES ('p1',1)")
    database.execute("INSERT INTO problem_upvotes (problem_id, user_id) VALUES ('p1',2)")


def test_columns_render_with_values(client, database):
    _setup(database)
    body = client.get("/problems").data.decode()
    # Sortable headers present
    assert 'id="difficulty-col"' in body
    assert 'id="upvotes-col"' in body
    assert 'data-sort="difficulty"' in body
    assert 'data-sort="upvotes"' in body
    # p1's rating (avg 4.0) and like count (2) rendered; p2 shows the em-dash.
    assert "4.0" in body
    assert "&#9829; 2" in body or "♥ 2" in body


def test_sort_by_difficulty_and_upvotes_ok(client, database):
    _setup(database)
    for order in ("difficulty", "-difficulty", "upvotes", "-upvotes"):
        resp = client.get(f"/problems?order={order}")
        assert resp.status_code == 200, order
