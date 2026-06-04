"""Profile page now shows a per-category solved/points breakdown and the full
list of solved problems. Private problems are only revealed to the profile
owner and admins.
"""

PW_HASH = ("pbkdf2:sha256:150000$XoLKRd3I$2dbdacb6a37de2168298e419c6c54e768d2"
           "42aee475aadf1fa9e6c30aa02997f")  # 'CTFOJadmin'


def _seed(database):
    database.execute(
        "INSERT INTO users (id, username, password, email, verified, total_points, "
        "problems_solved) VALUES (1, 'solver', ?, 's@e.com', 1, 16, 3)", PW_HASH)
    # Two algebra problems, one geometry, one private geometry.
    rows = [
        ("a1", "Linear", 3, "algebra", 0),
        ("a2", "Quadratic", 5, "algebra", 0),
        ("g1", "Triangle", 8, "geometry", 0),
        ("gp", "Secret Geo", 10, "geometry", 1),
    ]
    for pid, name, pts, cat, priv in rows:
        database.execute(
            "INSERT INTO problems (id, name, point_value, category, flag, draft, private) "
            "VALUES (?, ?, ?, ?, 'f', 0, ?)", pid, name, pts, cat, priv)
        database.execute(
            "INSERT INTO problem_solved (user_id, problem_id) VALUES (1, ?)", pid)


def test_category_breakdown_visible_to_public(client, database):
    _seed(database)
    body = client.get("/users/solver/profile").data.decode()
    assert "Solved by Category" in body
    assert "algebra" in body and "geometry" in body
    # algebra: 2 solved / 8 pts; the public total excludes the private problem
    # (8 algebra + 8 geometry = 16, private 10 hidden from anonymous viewer).
    assert "Secret Geo" not in body


def test_owner_sees_private_solves(client, database):
    _seed(database)
    client.post('/login', data={'username': 'solver', 'password': 'CTFOJadmin'})
    body = client.get("/users/solver/profile").data.decode()
    assert "Secret Geo" in body  # owner sees their private solve
    assert "Solved Problems (4)" in body


def test_public_list_excludes_private(client, database):
    _seed(database)
    # An anonymous viewer should only see the 3 public solves.
    body = client.get("/users/solver/profile").data.decode()
    assert "Solved Problems (3)" in body
    assert "Linear" in body and "Triangle" in body


def test_recent_activity_shows_latest_solves(client, database):
    _seed(database)
    # Correct submissions provide the solve timestamps.
    database.execute(
        "INSERT INTO submissions (user_id, problem_id, correct, submitted, date) "
        "VALUES (1, 'a1', 1, 'x', datetime('now','-2 days'))")
    database.execute(
        "INSERT INTO submissions (user_id, problem_id, correct, submitted, date) "
        "VALUES (1, 'g1', 1, 'x', datetime('now','-1 hour'))")
    body = client.get("/users/solver/profile").data.decode()
    assert "Recent Activity" in body
    # Most recent solve (Triangle/g1) appears before the older one (Linear/a1).
    assert body.index("Triangle") < body.index("Linear")
