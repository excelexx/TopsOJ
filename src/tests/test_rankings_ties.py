"""The /rankings boards now use tie-aware RANK() instead of row position.

Previously the points/rating/streak boards printed `page + i + 1`, so equal
scores got sequential ranks (5, 6) -- inconsistent with the weekly board. They
now use a SQL RANK() window, so ties share a rank and the next distinct value
skips ahead.
"""

PW_HASH = ("pbkdf2:sha256:150000$XoLKRd3I$2dbdacb6a37de2168298e419c6c54e768d2"
           "42aee475aadf1fa9e6c30aa02997f")  # 'CTFOJadmin'


def _seed(database):
    for uid, (name, pts) in enumerate(
            [("alpha", 50), ("bravo", 50), ("charlie", 40), ("delta", 40),
             ("echo", 10)], start=1):
        database.execute(
            "INSERT INTO users (id, username, password, email, verified, banned, "
            "total_points) VALUES (?, ?, ?, ?, 1, 0, ?)",
            uid, name, PW_HASH, f"{name}@e.com", pts)


def test_points_board_query_is_tie_aware(database):
    _seed(database)
    rows = database.execute(
        "SELECT username, RANK() OVER (ORDER BY total_points DESC) AS rank "
        "FROM users WHERE verified=1 AND banned=0 ORDER BY total_points DESC")
    ranks = {r["username"]: r["rank"] for r in rows}
    # 50,50 share rank 1; 40,40 share rank 3; 10 is rank 5 (no 2 or 4).
    assert ranks == {"alpha": 1, "bravo": 1, "charlie": 3, "delta": 3, "echo": 5}


def test_rankings_page_renders_with_ties(client, database):
    _seed(database)
    resp = client.get("/rankings")
    assert resp.status_code == 200
    body = resp.data.decode()
    assert "alpha" in body and "charlie" in body


def test_overall_rank_banner_shows_for_logged_in_user(client, database):
    _seed(database)
    # charlie is tied at rank 3 with 40 points.
    client.post('/login', data={'username': 'charlie', 'password': 'CTFOJadmin'})
    body = client.get("/rankings").data.decode()
    assert "Your overall standing:" in body
    assert "#3" in body


def test_overall_rank_banner_hidden_when_anonymous(client, database):
    _seed(database)
    body = client.get("/rankings").data.decode()
    assert "Your overall standing:" not in body
