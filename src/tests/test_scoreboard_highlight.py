"""Contest scoreboard now highlights the viewer's own row + a jump button."""

PW_HASH = ("pbkdf2:sha256:150000$XoLKRd3I$2dbdacb6a37de2168298e419c6c54e768d2"
           "42aee475aadf1fa9e6c30aa02997f")  # 'CTFOJadmin'


def _seed(database):
    for uid, name, pts in [(1, "me", 30), (2, "rival", 50)]:
        database.execute(
            "INSERT INTO users (id, username, password, email, verified) "
            "VALUES (?, ?, ?, ?, 1)", uid, name, PW_HASH, f"{name}@e.com")
    database.execute(
        "INSERT INTO contests (id, name, start, end, scoreboard_visible, private, "
        "use_window_timer, style) VALUES ('c1', 'C', datetime('now','-1 hour'), "
        "datetime('now','+1 hour'), 1, 0, 0, 'standard')")
    for uid, pts in [(1, 30), (2, 50)]:
        database.execute(
            "INSERT INTO contest_users (contest_id, user_id, points, hidden) "
            "VALUES ('c1', ?, ?, 0)", uid, pts)


def test_my_row_highlighted_and_jump_button(client, database):
    _seed(database)
    client.post('/login', data={'username': 'me', 'password': 'CTFOJadmin'})
    body = client.get("/contest/c1/scoreboard").data.decode()
    assert 'id="my-rank-row"' in body
    assert 'id="jump-to-me"' in body
    # Live contest exposes the auto-refresh control.
    assert 'id="auto-refresh-toggle"' in body


def test_no_highlight_for_non_participant(client, database):
    _seed(database)
    database.execute(
        "INSERT INTO users (id, username, password, email, verified) "
        "VALUES (3, 'spectator', ?, 's@e.com', 1)", PW_HASH)
    client.post('/login', data={'username': 'spectator', 'password': 'CTFOJadmin'})
    body = client.get("/contest/c1/scoreboard").data.decode()
    assert 'id="my-rank-row"' not in body  # spectator isn't on the board
