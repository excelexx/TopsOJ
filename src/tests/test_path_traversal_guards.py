"""Path-traversal guard tests.

Both the zen contest route and read_problem_metadata interpolate an id into a
filesystem path. They now reject ids outside [\\w-] (e.g. ".."), which can't be
a real contest/problem id (those are verify_text-validated at creation).
"""

from helpers import read_problem_metadata

PW_HASH = ("pbkdf2:sha256:150000$XoLKRd3I$2dbdacb6a37de2168298e419c6c54e768d2"
           "42aee475aadf1fa9e6c30aa02997f")  # 'CTFOJadmin'

_META_KEYS = {"description_md", "description_html", "hints_md", "hints_html",
              "editorial_md", "editorial_html"}


def test_zen_contest_rejects_dotted_id(client, database):
    database.execute(
        "INSERT INTO users (id, username, password, email, verified) "
        "VALUES (1, 'u', ?, 'u@e.com', 1)", PW_HASH)
    client.post('/login', data={'username': 'u', 'password': 'CTFOJadmin'})
    # 'foo.bar' fails verify_text (contains '.') -> 400 before any path use.
    resp = client.get("/api/zen/foo.bar")
    assert resp.status_code == 400


def test_read_problem_metadata_rejects_traversal_id():
    result = read_problem_metadata("..")
    assert set(result) == _META_KEYS
    assert all(v == "" for v in result.values())


def test_read_problem_metadata_rejects_slashy_id():
    result = read_problem_metadata("../../etc/passwd")
    assert all(v == "" for v in result.values())


def test_announcement_delete_rejects_path_traversal(client, database):
    database.execute(
        "INSERT INTO users (id, username, password, email, verified, admin) "
        "VALUES (1, 'admin', ?, 'a@e.com', 1, 1)", PW_HASH)
    database.execute("INSERT INTO user_perms (user_id, perm_id) VALUES (1, 1)")
    client.post('/login', data={'username': 'admin', 'password': 'CTFOJadmin'})
    response = client.post('/admin/deleteannouncement', data={'aid': '../../x'})
    assert response.status_code == 400
