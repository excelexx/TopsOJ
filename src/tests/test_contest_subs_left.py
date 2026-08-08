"""Contest problem page shows a persistent 'submissions left' counter.

Previously the remaining-submissions count was only revealed in a flash after
submitting; now the problem page surfaces it up-front (and warns at zero).
"""

PW_HASH = ("pbkdf2:sha256:150000$XoLKRd3I$2dbdacb6a37de2168298e419c6c54e768d2"
           "42aee475aadf1fa9e6c30aa02997f")  # 'CTFOJadmin'


def _seed(database, sub_limit=3):
    database.execute(
        "INSERT INTO users (id, username, password, email, verified) "
        "VALUES (1, 'stu', ?, 's@e.com', 1)", PW_HASH)
    database.execute(
        "INSERT INTO contests (id, name, start, end, scoreboard_visible, private, "
        "use_window_timer, style, default_submission_limit) VALUES "
        "('c1', 'C', datetime('now','-1 hour'), datetime('now','+1 hour'), 1, 0, 0, "
        "'standard', -1)")
    database.execute(
        "INSERT INTO contest_problems (contest_id, problem_id, name, point_value, "
        "flag, submission_limit, file_submit) VALUES "
        "('c1', 'p01', 'Prob', 5, 'flag', ?, 0)", sub_limit)
    database.execute(
        "INSERT INTO contest_users (contest_id, user_id, points, hidden) "
        "VALUES ('c1', 1, 0, 0)")


def test_counter_shows_remaining(client, database):
    _seed(database, sub_limit=3)
    client.post('/login', data={'username': 'stu', 'password': 'CTFOJadmin'})
    # One prior submission this window -> 2 left.
    database.execute(
        "INSERT INTO submissions (user_id, problem_id, contest_id, correct, submitted, date) "
        "VALUES (1, 'p01', 'c1', 0, 'x', datetime('now'))")
    body = client.get("/contest/c1/problem/p01").data.decode()
    assert "<b>2</b> submissions left" in body


def test_counter_warns_at_zero(client, database):
    _seed(database, sub_limit=1)
    client.post('/login', data={'username': 'stu', 'password': 'CTFOJadmin'})
    database.execute(
        "INSERT INTO submissions (user_id, problem_id, contest_id, correct, submitted, date) "
        "VALUES (1, 'p01', 'c1', 0, 'x', datetime('now'))")
    body = client.get("/contest/c1/problem/p01").data.decode()
    assert "no submissions left" in body


def test_no_counter_when_unlimited(client, database):
    _seed(database, sub_limit=-1)
    client.post('/login', data={'username': 'stu', 'password': 'CTFOJadmin'})
    body = client.get("/contest/c1/problem/p01").data.decode()
    assert "submissions left" not in body
