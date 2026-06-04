"""Settings toggles (tag visibility, timed mode) are now POST, not state-
changing GET routes (which were CSRF-able)."""

PW_HASH = ("pbkdf2:sha256:150000$XoLKRd3I$2dbdacb6a37de2168298e419c6c54e768d2"
           "42aee475aadf1fa9e6c30aa02997f")  # 'CTFOJadmin'


def _login(client, database):
    database.execute(
        "INSERT INTO users (id, username, password, email, verified, show_global_tags, "
        "timed_mode) VALUES (1, 'u', ?, 'u@e.com', 1, 1, 0)", PW_HASH)
    client.post('/login', data={'username': 'u', 'password': 'CTFOJadmin'})


def test_toggle_tags_get_blocked(client, database):
    _login(client, database)
    assert client.get("/settings/toggletags").status_code == 405


def test_toggle_tags_post_flips(client, database):
    _login(client, database)
    client.post("/settings/toggletags")
    assert database.execute(
        "SELECT show_global_tags AS v FROM users WHERE id=1")[0]["v"] in (0, False)


def test_toggle_timed_post_flips(client, database):
    _login(client, database)
    client.post("/settings/toggletimed")
    assert database.execute(
        "SELECT timed_mode AS v FROM users WHERE id=1")[0]["v"] in (1, True)
