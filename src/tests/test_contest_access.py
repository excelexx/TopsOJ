"""Regression tests for contest-view existence handling.

The scoreboard route used to compute contest_ended() from a fresh query
*before* the existence check, so contest_ended([]) raised an IndexError (500)
for a nonexistent contest instead of returning a 404.
"""

from helpers import USER_PERM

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
