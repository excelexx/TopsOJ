"""Bookmarking is now a POST (was a state-changing GET -> CSRF risk), and the
problem page no longer re-queries the private-org name in every render branch.
"""

PW_HASH = ("pbkdf2:sha256:150000$XoLKRd3I$2dbdacb6a37de2168298e419c6c54e768d2"
           "42aee475aadf1fa9e6c30aa02997f")  # 'CTFOJadmin'


def _login(client, database):
    database.execute(
        "INSERT INTO users (id, username, password, email, verified) "
        "VALUES (1, 'u', ?, 'u@e.com', 1)", PW_HASH)
    database.execute(
        "INSERT INTO problems (id, name, point_value, flag, draft, private) "
        "VALUES ('p1', 'P1', 5, 'f', 0, 0)")
    client.post('/login', data={'username': 'u', 'password': 'CTFOJadmin'})


def test_bookmark_get_not_allowed(client, database):
    _login(client, database)
    # GET must no longer mutate state.
    assert client.get("/problem/p1/bookmark").status_code == 405


def test_bookmark_toggle_via_post(client, database):
    _login(client, database)
    client.post("/problem/p1/bookmark")
    assert database.execute(
        "SELECT COUNT(*) AS c FROM bookmarks WHERE uid=1 AND pid='p1'")[0]["c"] == 1
    # Posting again unbookmarks.
    client.post("/problem/p1/bookmark")
    assert database.execute(
        "SELECT COUNT(*) AS c FROM bookmarks WHERE uid=1 AND pid='p1'")[0]["c"] == 0
