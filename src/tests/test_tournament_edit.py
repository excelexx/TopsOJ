"""Tournament edit handler fixes.

- status arrived as a form string, so the int comparisons that drive the
  start/end/unstart flash messages never fired, and a non-numeric value would
  be stored verbatim. It is now coerced to a validated int.
- edit / edit/teamusers indexed data[0] unconditionally, 500ing when no active
  tournament exists; they now redirect with a flash instead.
"""

PW_HASH = ("pbkdf2:sha256:150000$XoLKRd3I$2dbdacb6a37de2168298e419c6c54e768d2"
           "42aee475aadf1fa9e6c30aa02997f")  # 'CTFOJadmin'


def _login_admin(client, database):
    database.execute(
        "INSERT INTO users (id, username, password, email, verified, admin) "
        "VALUES (1, 'admin', ?, 'a@e.com', 1, 1)", PW_HASH)
    database.execute("INSERT INTO user_perms (user_id, perm_id) VALUES (1, 1)")
    client.post('/login', data={'username': 'admin', 'password': 'CTFOJadmin'})


def test_edit_with_no_active_tournament_redirects(client, database):
    _login_admin(client, database)
    resp = client.get("/tournament/edit")
    assert resp.status_code == 302
    assert "/admin/console" in resp.headers["Location"]


def test_edit_teamusers_with_no_active_tournament_redirects(client, database):
    _login_admin(client, database)
    resp = client.get("/tournament/edit/teamusers")
    assert resp.status_code == 302
    assert "/admin/console" in resp.headers["Location"]


def test_status_coerced_to_int_and_persisted(client, database):
    _login_admin(client, database)
    database.execute(
        "INSERT INTO tournaments (id, name, status) VALUES (1, 'T', 2)")
    resp = client.post("/tournament/edit", data={
        "name": "Renamed", "status": "1"})
    assert resp.status_code == 302
    row = database.execute("SELECT name, status FROM tournaments WHERE id=1")[0]
    assert row["name"] == "Renamed"
    # Stored as the integer 1 (ended), not the string "1".
    assert row["status"] == 1


def test_edit_multipliers_with_no_active_tournament_redirects(client, database):
    """The third editor route indexed data[0] unguarded and 500ed."""
    _login_admin(client, database)
    resp = client.get("/tournament/edit/multipliers")
    assert resp.status_code == 302
    assert "/admin/console" in resp.headers["Location"]
