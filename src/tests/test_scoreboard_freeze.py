"""Scoreboard freeze: in the final freeze window, non-privileged viewers see
standings as of the freeze time; admins keep seeing the live board.
"""

PW_HASH = ("pbkdf2:sha256:150000$XoLKRd3I$2dbdacb6a37de2168298e419c6c54e768d2"
           "42aee475aadf1fa9e6c30aa02997f")  # 'CTFOJadmin'


def _seed(database):
    for uid, name in ((1, "alice"), (2, "boss")):
        database.execute(
            "INSERT INTO users (id, username, password, email, verified) "
            "VALUES (?, ?, ?, ?, 1)", uid, name, PW_HASH, f"{name}@e.com")
    database.execute("INSERT INTO user_perms (user_id, perm_id) VALUES (2, 1)")  # boss = ADMIN
    # Contest ends in 1 minute; freeze 10 minutes before end => frozen now.
    database.execute(
        "INSERT INTO contests (id, name, start, end, scoreboard_visible, private, "
        "use_window_timer, style, freeze_seconds) VALUES "
        "('c1', 'C', datetime('now','-2 hours'), datetime('now','+1 minute'), 1, 0, 0, "
        "'standard', 600)")
    database.execute(
        "INSERT INTO contest_problems (contest_id, problem_id, name, point_value, flag) "
        "VALUES ('c1', 'p01', 'P1', 5, 'f')")
    database.execute(
        "INSERT INTO contest_problems (contest_id, problem_id, name, point_value, flag) "
        "VALUES ('c1', 'p02', 'P2', 10, 'f')")
    # alice's live score is 15 (both solved), but p02 was solved AFTER the freeze.
    database.execute(
        "INSERT INTO contest_users (contest_id, user_id, points, hidden) "
        "VALUES ('c1', 1, 15, 0)")
    database.execute(
        "INSERT INTO submissions (user_id, problem_id, contest_id, correct, submitted, date) "
        "VALUES (1, 'p01', 'c1', 1, 'f', datetime('now','-30 minutes'))")  # before freeze
    database.execute(
        "INSERT INTO submissions (user_id, problem_id, contest_id, correct, submitted, date) "
        "VALUES (1, 'p02', 'c1', 1, 'f', datetime('now'))")  # after freeze


def test_non_admin_sees_frozen_board(client, database):
    _seed(database)
    database.execute("INSERT INTO contest_users (contest_id, user_id, points, hidden) VALUES ('c1', 2, 0, 0)")
    client.post('/login', data={'username': 'alice', 'password': 'CTFOJadmin'})
    body = client.get("/contest/c1/scoreboard").data.decode()
    assert "Scoreboard frozen" in body
    # Frozen points reflect only the pre-freeze solve (5), not the live 15.
    assert '<td class="lb-num">5</td>' in body
    assert '<td class="lb-num">15</td>' not in body


def test_admin_sees_live_board(client, database):
    _seed(database)
    client.post('/login', data={'username': 'boss', 'password': 'CTFOJadmin'})
    body = client.get("/contest/c1/scoreboard").data.decode()
    assert "Scoreboard frozen" not in body
    # Admin sees alice's live 15 (stored as REAL -> 15.0).
    assert '<td class="lb-num">15.0</td>' in body
