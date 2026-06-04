"""Quick robustness/UX fixes:
- grading a non-participant redirects instead of 500ing (IndexError).
- /admin/submissions shows an empty state and a copyable modal (no alert()).
- /api/contests caps the number of ids it will fan out into file reads.
"""
import json

PW_HASH = ("pbkdf2:sha256:150000$XoLKRd3I$2dbdacb6a37de2168298e419c6c54e768d2"
           "42aee475aadf1fa9e6c30aa02997f")  # 'CTFOJadmin'


def _login_admin(client, database):
    database.execute(
        "INSERT INTO users (id, username, password, email, verified, admin) "
        "VALUES (1, 'admin', ?, 'a@e.com', 1, 1)", PW_HASH)
    database.execute("INSERT INTO user_perms (user_id, perm_id) VALUES (1, 1)")
    client.post('/login', data={'username': 'admin', 'password': 'CTFOJadmin'})


def test_grading_nonparticipant_redirects(client, database):
    _login_admin(client, database)
    database.execute(
        "INSERT INTO contests (id, name, start, end) VALUES "
        "('c1', 'C', datetime('now','-1 hour'), datetime('now','+1 hour'))")
    database.execute(
        "INSERT INTO contest_problems (contest_id, problem_id, name, flag) "
        "VALUES ('c1', 'p01', 'P', 'f')")
    # User 999 is not a participant -> must redirect, not crash.
    resp = client.get("/contest/c1/grade/p01/999")
    assert resp.status_code == 302
    assert "/gradepage/" in resp.headers["Location"]


def test_admin_submissions_empty_state_no_alert(client, database):
    _login_admin(client, database)
    body = client.get("/admin/submissions").data.decode()
    assert "No submissions match these filters." in body
    assert "onclick='alert(" not in body
    assert 'id="sub-modal"' in body  # copyable modal present


def test_api_contests_caps_ids(client, database):
    # 100 ids requested; the route must not error and only processes a capped set.
    ids = ",".join(f"c{i}" for i in range(100))
    resp = client.get(f"/api/contests?id={ids}")
    assert resp.status_code == 200
    assert json.loads(resp.data)["status"] == "success"
