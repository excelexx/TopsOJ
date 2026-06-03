"""Test-client coverage for /api/rankings.

The repo's existing test_api_rankings.py only runs against a live server (it is
skipped in CI), so this module exercises the endpoint through the Flask test
client with a seeded test database. It is the regression net for the
leaderboard SQL: ordering, tie-breaking, the verified/banned filter, paging,
the username-centered window, and the game-leaderboard variants.
"""

import json


def _add_user(database, uid, username, points, rating,
              verified=1, banned=0):
    database.execute(
        "INSERT INTO users (id, username, password, email, verified, banned, "
        "total_points, rating) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        uid, username, "x", f"{username}@example.com", verified, banned,
        points, rating)


def _ranks(client, **payload):
    resp = client.post("/api/rankings", data=payload)
    assert resp.status_code == 200
    body = json.loads(resp.data)
    assert body["status"] == "success"
    return body["data"]


def test_total_points_ordering_and_filter(client, database):
    _add_user(database, 1, "alice", 50, 1500)
    _add_user(database, 2, "bob", 40, 1400)
    _add_user(database, 3, "carol", 30, 1300)
    # Banned and unverified users must be excluded from the leaderboard.
    _add_user(database, 4, "banned_user", 999, 9999, banned=1)
    _add_user(database, 5, "unverified", 888, 8888, verified=0)

    data = _ranks(client, leaderboard_type="total points")

    assert data["length"] == 3
    assert [u["username"] for u in data["users"]] == ["alice", "bob", "carol"]
    assert [u["points"] for u in data["users"]] == [50, 40, 30]
    assert [u["ranking"] for u in data["users"]] == [1, 2, 3]


def test_total_points_tie_breaks_by_id(client, database):
    # Equal points -> lower id ranks first (ORDER BY total_points DESC, id ASC).
    _add_user(database, 10, "later", 100, 1000)
    _add_user(database, 2, "earlier", 100, 1000)

    data = _ranks(client, leaderboard_type="total points")

    assert [u["username"] for u in data["users"]] == ["earlier", "later"]
    assert [u["ranking"] for u in data["users"]] == [1, 2]


def test_rating_ordering(client, database):
    _add_user(database, 1, "alice", 10, 1200)
    _add_user(database, 2, "bob", 10, 1800)
    _add_user(database, 3, "carol", 10, 1500)

    data = _ranks(client, leaderboard_type="rating")

    assert [u["username"] for u in data["users"]] == ["bob", "carol", "alice"]
    assert [u["points"] for u in data["users"]] == [1800, 1500, 1200]


def test_default_leaderboard_type_is_total_points(client, database):
    _add_user(database, 1, "alice", 50, 1200)
    _add_user(database, 2, "bob", 40, 9999)

    # No leaderboard_type, and an invalid one, both fall back to total points.
    for payload in ({}, {"leaderboard_type": "bogus"}):
        data = _ranks(client, **payload)
        assert [u["username"] for u in data["users"]] == ["alice", "bob"]


def test_pagination(client, database):
    for i in range(1, 36):  # 35 users, points so id 1 ranks first
        _add_user(database, i, f"u{i:02d}", 1000 - i, 1000)

    page1 = _ranks(client, leaderboard_type="total points", page=1)
    page2 = _ranks(client, leaderboard_type="total points", page=2)

    assert len(page1["users"]) == 30
    assert len(page2["users"]) == 5
    assert page1["length"] == page2["length"] == 35
    assert page1["users"][0]["ranking"] == 1
    assert page2["users"][0]["ranking"] == 31
    assert page2["users"][-1]["ranking"] == 35


def test_username_mode_centered_window(client, database):
    for i in range(1, 11):  # 10 users; id 1 highest points -> rank 1
        _add_user(database, i, f"u{i:02d}", 1000 - i, 1000)

    # u05 is rank 5; window of 7 centered -> ranks 2..8.
    data = _ranks(client, leaderboard_type="total points", username="u05")

    rankings = [u["ranking"] for u in data["users"]]
    usernames = [u["username"] for u in data["users"]]
    assert rankings == [2, 3, 4, 5, 6, 7, 8]
    assert "u05" in usernames
    assert data["length"] == 10


def test_username_mode_unknown_user_returns_empty(client, database):
    _add_user(database, 1, "alice", 50, 1200)
    data = _ranks(client, leaderboard_type="total points", username="nobody")
    assert data["users"] == []


def test_triangulate_orders_by_score_ascending(client, database):
    _add_user(database, 1, "alice", 0, 1000)
    _add_user(database, 2, "bob", 0, 1000)
    _add_user(database, 3, "carol", 0, 1000)
    # Lower score is better for the timed games -> ORDER BY score ASC.
    database.execute("INSERT INTO game_leaderboard (user_id, game_type, score) "
                     "VALUES (1, 'triangulate', 30)")
    database.execute("INSERT INTO game_leaderboard (user_id, game_type, score) "
                     "VALUES (2, 'triangulate', 10)")
    database.execute("INSERT INTO game_leaderboard (user_id, game_type, score) "
                     "VALUES (3, 'triangulate', 20)")

    data = _ranks(client, leaderboard_type="triangulate")

    assert [u["username"] for u in data["users"]] == ["bob", "carol", "alice"]
    assert [u["points"] for u in data["users"]] == [10, 20, 30]
    assert [u["ranking"] for u in data["users"]] == [1, 2, 3]


def test_mental_math_uses_its_own_game_type(client, database):
    _add_user(database, 1, "alice", 0, 1000)
    _add_user(database, 2, "bob", 0, 1000)
    database.execute("INSERT INTO game_leaderboard (user_id, game_type, score) "
                     "VALUES (1, 'mentalmath', 5)")
    database.execute("INSERT INTO game_leaderboard (user_id, game_type, score) "
                     "VALUES (2, 'triangulate', 1)")  # different game, excluded

    data = _ranks(client, leaderboard_type="mental math")

    assert [u["username"] for u in data["users"]] == ["alice"]
    assert data["length"] == 1
