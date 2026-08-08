"""Zen session token contract.

Zen mode was non-functional: /api/zen/next|submit require a session token, but
the client never set one (getToken() returned '' and nothing called setToken),
so every request 400'd. zen_session.js now mints+persists a token on first
access. This test pins the server contract that fix relies on: no token -> 400,
a token -> past the token gate.
"""

PW_HASH = ("pbkdf2:sha256:150000$XoLKRd3I$2dbdacb6a37de2168298e419c6c54e768d2"
           "42aee475aadf1fa9e6c30aa02997f")  # 'CTFOJadmin'


def _login(client, database):
    database.execute(
        "INSERT INTO users (id, username, password, email, verified) "
        "VALUES (1, 'u', ?, 'u@e.com', 1)", PW_HASH)
    client.post('/login', data={'username': 'u', 'password': 'CTFOJadmin'})


def test_zen_next_unauthenticated_is_401(client, database):
    assert client.get("/api/zen/next").status_code == 401


def test_zen_next_without_token_is_400(client, database):
    _login(client, database)
    resp = client.get("/api/zen/next")
    assert resp.status_code == 400  # "Missing zen token"


def test_zen_next_with_token_passes_the_token_gate(client, database):
    _login(client, database)
    # A client-minted token (as zen_session.js now sends) gets past the token
    # check; with no zen pool seeded it then reports 'No problems available'
    # (404) rather than the 400 token error -- i.e. the gate is satisfied.
    resp = client.get("/api/zen/next",
                      headers={"X-Zen-Session-Token": "client-minted-uuid"})
    assert resp.status_code != 400


def test_zen_submit_rejects_contest_problems(client, database):
    _login(client, database)
    database.execute(
        "INSERT INTO problems "
        "(id, name, point_value, flag, contest_problem) "
        "VALUES ('contest-only', 'Hidden contest problem', 5, '42', 1)")
    response = client.post(
        "/api/zen/submit",
        json={"problem_id": "contest-only", "answer": "42"},
        headers={"X-Zen-Session-Token": "client-minted-uuid"})
    assert response.status_code == 404
    assert database.execute(
        "SELECT * FROM submissions WHERE problem_id='contest-only'") == []
