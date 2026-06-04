"""toggle_contest_admin's error-path redirects dropped the '/contest' prefix,
sending admins to a 404 ('/<cid>/scoreboard') instead of the scoreboard. They
now match the success path.
"""

PW_HASH = ("pbkdf2:sha256:150000$XoLKRd3I$2dbdacb6a37de2168298e419c6c54e768d2"
           "42aee475aadf1fa9e6c30aa02997f")  # 'CTFOJadmin'


def _login_admin(client, database):
    database.execute(
        "INSERT INTO users (id, username, password, email, verified, admin) "
        "VALUES (1, 'admin', ?, 'a@e.com', 1, 1)", PW_HASH)
    database.execute("INSERT INTO user_perms (user_id, perm_id) VALUES (1, 1)")
    database.execute(
        "INSERT INTO contests (id, name, start, end, scoreboard_visible, private, "
        "use_window_timer, style) VALUES ('c1', 'C', datetime('now','-1 hour'), "
        "datetime('now','+1 hour'), 1, 0, 0, 'standard')")
    client.post('/login', data={'username': 'admin', 'password': 'CTFOJadmin'})


def test_toggle_unknown_user_redirects_to_scoreboard(client, database):
    _login_admin(client, database)
    resp = client.get("/contest/c1/toggle_admin/999")
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/contest/c1/scoreboard")


def test_toggle_self_redirects_to_scoreboard(client, database):
    _login_admin(client, database)
    database.execute(
        "INSERT INTO contest_users (contest_id, user_id, points, hidden, admin) "
        "VALUES ('c1', 1, 0, 0, 0)")
    resp = client.get("/contest/c1/toggle_admin/1")
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/contest/c1/scoreboard")
