"""Security tests for /api/newpvprecord.

Previously unauthenticated: anyone could POST arbitrary winner/loser ids to
forge match results and merge the PvP union-find groups. Now it requires login
and that the reporter is a participant (or staff), with both ids validated.
"""

PW_HASH = ("pbkdf2:sha256:150000$XoLKRd3I$2dbdacb6a37de2168298e419c6c54e768d2"
           "42aee475aadf1fa9e6c30aa02997f")  # 'CTFOJadmin'


def _user(database, uid, username):
    database.execute(
        "INSERT INTO users (id, username, password, email, verified) "
        "VALUES (?, ?, ?, ?, 1)", uid, username, PW_HASH, f"{username}@e.com")


def _login_as_1(client, database):
    _user(database, 1, "reporter")
    client.post('/login', data={'username': 'reporter', 'password': 'CTFOJadmin'})


def _pvp_tables(database):
    database.execute("CREATE TABLE pvp_user (userid integer PRIMARY KEY, root integer)")
    database.execute(
        "CREATE TABLE pvp_record (id integer PRIMARY KEY, winner_id integer, "
        "loser_id integer, match_time datetime DEFAULT(datetime('now')))")


def test_requires_authentication(client, database):
    resp = client.post("/api/newpvprecord", data={"winner": "1", "loser": "2"})
    assert resp.status_code == 401


def test_rejects_non_participant(client, database):
    _login_as_1(client, database)          # logged in as user 1
    _user(database, 2, "p2")
    _user(database, 3, "p3")
    resp = client.post("/api/newpvprecord", data={"winner": "2", "loser": "3"})
    assert resp.status_code == 403         # user 1 wasn't in the match


def test_rejects_unknown_user(client, database):
    _login_as_1(client, database)
    resp = client.post("/api/newpvprecord", data={"winner": "1", "loser": "999"})
    assert resp.status_code == 400


def test_participant_records_match_and_merges_group(client, database):
    _pvp_tables(database)
    _login_as_1(client, database)
    _user(database, 2, "p2")
    resp = client.post("/api/newpvprecord", data={"winner": "1", "loser": "2"})
    assert resp.status_code == 200
    assert database.execute("SELECT COUNT(*) AS c FROM pvp_record")[0]["c"] == 1
    roots = {r["root"] for r in database.execute(
        "SELECT root FROM pvp_user WHERE userid IN (1, 2)")}
    assert len(roots) == 1   # union-find merged the two into one group
