"""Regression tests for contest-view existence handling.

The scoreboard route used to compute contest_ended() from a fresh query
*before* the existence check, so contest_ended([]) raised an IndexError (500)
for a nonexistent contest instead of returning a 404.
"""

from helpers import USER_PERM
from datetime import datetime, timedelta, timezone

ADMIN_PW_HASH = ("pbkdf2:sha256:150000$XoLKRd3I$2dbdacb6a37de2168298e419c6c54e7"
                 "68d242aee475aadf1fa9e6c30aa02997f")  # 'CTFOJadmin'


def _login_admin(client, database):
    database.execute(
        "INSERT INTO users (id, username, password, email, verified) "
        "VALUES (1, 'admin', ?, 'a@e.com', 1)", ADMIN_PW_HASH)
    database.execute("INSERT INTO user_perms VALUES (1, 1, ?)", USER_PERM["ADMIN"])
    client.post('/login', data={'username': 'admin', 'password': 'CTFOJadmin'})


def test_scoreboard_nonexistent_contest_returns_404(client, database):
    _login_admin(client, database)
    result = client.get('/contest/idontexist/scoreboard')
    assert result.status_code == 404


def test_contest_problem_nonexistent_contest_returns_404(client, database):
    _login_admin(client, database)
    result = client.get('/contest/idontexist/problem/p01')
    assert result.status_code == 404


def _login_user(client, database, uid=2):
    database.execute(
        "INSERT INTO users (id, username, password, email, verified) "
        "VALUES (?, 'user', ?, 'u@e.com', 1)", uid, ADMIN_PW_HASH)
    client.post('/login', data={'username': 'user', 'password': 'CTFOJadmin'})


def _active_standard_contest(database, contest_id='securecontest'):
    now = datetime.now(timezone.utc)
    start = (now - timedelta(hours=1)).strftime('%Y-%m-%d %H:%M:%S')
    end = (now + timedelta(hours=1)).strftime('%Y-%m-%d %H:%M:%S')
    database.execute(
        "INSERT INTO contests (id, name, start, end, style) "
        "VALUES (?, 'Secure', ?, ?, 'standard')", contest_id, start, end)
    database.execute(
        "INSERT INTO contest_problems "
        "(contest_id, problem_id, name, flag) VALUES (?, 'p1', 'P1', '42')",
        contest_id)


def test_direct_problem_does_not_silently_join_contest(client, database):
    _login_user(client, database)
    _active_standard_contest(database)

    response = client.get('/contest/securecontest/problem/p1')
    assert response.status_code == 302
    assert response.headers['Location'].endswith('/contest/securecontest/contestpage')
    assert database.execute(
        "SELECT * FROM contest_users WHERE contest_id='securecontest' AND user_id=2") == []


def test_preview_cannot_submit_after_finalization(client, database):
    _login_user(client, database)
    _active_standard_contest(database)
    database.execute(
        "INSERT INTO contest_users (contest_id, user_id, submitted) "
        "VALUES ('securecontest', 2, 1)")

    response = client.post('/contest/securecontest/preview', data={
        'p1': '42', 'finalize': '1'})
    assert response.status_code == 302
    assert database.execute(
        "SELECT * FROM submissions WHERE contest_id='securecontest'") == []


def test_problem_defaults_never_publish_existing_drafts(client, database):
    _login_admin(client, database)
    _active_standard_contest(database)
    database.execute(
        "UPDATE contest_problems SET draft=1 WHERE contest_id='securecontest'")

    response = client.post('/contest/securecontest/problem-defaults', data={
        'score_type': 'static',
        'category': 'Algebra',
        'point_value': '10',
        'submission_limit': '0',
        # Deliberately omit the `draft` checkbox: this is the old publish path.
    })

    assert response.status_code == 302
    row = database.execute(
        "SELECT draft FROM contest_problems WHERE contest_id='securecontest'")[0]
    assert row['draft'] == 1
