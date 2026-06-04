"""The problem page renders the engagement panel wired to the feature APIs."""

import os

PW_HASH = ("pbkdf2:sha256:150000$XoLKRd3I$2dbdacb6a37de2168298e419c6c54e768d2"
           "42aee475aadf1fa9e6c30aa02997f")  # 'CTFOJadmin'


def _problem(database):
    database.execute(
        "INSERT INTO problems (id, name, point_value, flag, draft, private) "
        "VALUES ('p1', 'P', 5, 'f', 0, 0)")
    # The problem view reads editorial.md server-side; conftest cleans
    # metadata/problems between tests.
    os.makedirs("metadata/problems/p1", exist_ok=True)
    open("metadata/problems/p1/editorial.md", "w").close()


def test_panel_present_for_anonymous(client, database):
    _problem(database)
    resp = client.get("/problem/p1")
    assert resp.status_code == 200
    body = resp.data.decode()
    assert 'id="engagement-panel"' in body
    assert 'data-problem-id="p1"' in body
    assert 'id="eng-upvote-btn"' in body
    # logged-in-only controls (rendered HTML, not the JS string refs) are hidden
    assert '<textarea id="eng-note"' not in body
    assert 'data-value="1"' not in body       # the 1-5 rating buttons
    assert 'id="eng-report-btn"' not in body


def test_panel_shows_logged_in_controls(client, database):
    database.execute(
        "INSERT INTO users (id, username, password, email, verified) "
        "VALUES (1, 'u', ?, 'u@e.com', 1)", PW_HASH)
    _problem(database)
    client.post('/login', data={'username': 'u', 'password': 'CTFOJadmin'})
    body = client.get("/problem/p1").data.decode()
    assert '<textarea id="eng-note"' in body  # private notes box
    assert 'data-value="1"' in body           # 1-5 rating buttons
    assert 'id="eng-report-btn"' in body       # report button
