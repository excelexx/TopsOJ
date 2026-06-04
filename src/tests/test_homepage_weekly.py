"""Integration test for the homepage weekly leaderboard.

Exercises index()'s cached weekly-leaderboard query plus the in-Python
top-3/own-rank derivation (services.leaderboard.competition_rank) for a
logged-in user who has recent activity.
"""

# bcrypt/pbkdf2 hash of 'CTFOJadmin' reused from the other homepage/admin tests.
PW_HASH = ("pbkdf2:sha256:150000$XoLKRd3I$2dbdacb6a37de2168298e419c6c54e768d2"
           "42aee475aadf1fa9e6c30aa02997f")


def test_weekly_leaderboard_shows_recent_solver(client, database):
    database.execute(
        "INSERT INTO users (id, username, password, email, join_date, banned, "
        "verified, total_points) VALUES (1, 'weeklyhero', ?, 'wh@e.com', "
        "datetime('now'), 0, 1, 50)", PW_HASH)
    database.execute(
        "INSERT INTO problems (id, name, point_value, flag) VALUES ('p1', 'P', 50, 'f')")
    database.execute(
        "INSERT INTO submissions (date, user_id, problem_id, correct) "
        "VALUES (datetime('now'), 1, 'p1', 1)")

    client.post('/login', data={'username': 'weeklyhero', 'password': 'CTFOJadmin'})
    resp = client.get('/')

    assert resp.status_code == 200
    # The recent solver appears in the rendered weekly leaderboard.
    assert b'weeklyhero' in resp.data


def test_homepage_renders_for_user_without_weekly_activity(client, database):
    database.execute(
        "INSERT INTO users (id, username, password, email, join_date, banned, "
        "verified, total_points) VALUES (2, 'quietuser', ?, 'qu@e.com', "
        "datetime('now'), 0, 1, 0)", PW_HASH)
    client.post('/login', data={'username': 'quietuser', 'password': 'CTFOJadmin'})
    resp = client.get('/')
    # No weekly submissions -> empty own-rank list, but the page still renders.
    assert resp.status_code == 200
