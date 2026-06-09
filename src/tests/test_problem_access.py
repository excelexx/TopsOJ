"""Regression tests for problem-view access/existence handling.

Covers the editproblem ordering fix: a privileged user hitting the edit (or
other admin) route for a nonexistent problem must get a clean 404, not a 500
from indexing an empty result set before the existence check.
"""

from helpers import USER_PERM

ADMIN_PW_HASH = ("pbkdf2:sha256:150000$XoLKRd3I$2dbdacb6a37de2168298e419c6c54e7"
                 "68d242aee475aadf1fa9e6c30aa02997f")  # 'CTFOJadmin'


def _login_admin(client, database):
    database.execute(
        "INSERT INTO users (id, username, password, email, verified) "
        "VALUES (1, 'admin', ?, 'a@e.com', 1)", ADMIN_PW_HASH)
    database.execute("INSERT INTO user_perms VALUES (1, 1, ?)", USER_PERM["ADMIN"])
    client.post('/login', data={'username': 'admin', 'password': 'CTFOJadmin'})


def test_edit_nonexistent_problem_get_returns_404(client, database):
    _login_admin(client, database)
    result = client.get('/problem/idontexist/edit')
    assert result.status_code == 404
    assert b'does not exist' in result.data


def test_edit_nonexistent_problem_post_returns_404(client, database):
    _login_admin(client, database)
    # POST used to reach the org-permission check (which indexes data[0])
    # before the len(data) == 0 guard -> IndexError/500.
    result = client.post('/problem/idontexist/edit', data={
        'name': 'x', 'description_md': 'x', 'description_html': 'x',
        'category': 'general', 'point_value': 1, 'answer': 'ctf{x}'})
    assert result.status_code == 404
    assert b'does not exist' in result.data


def test_download_nonexistent_problem_returns_404(client, database):
    _login_admin(client, database)
    result = client.get('/problem/idontexist/download')
    assert result.status_code == 404


def test_editeditorial_nonexistent_problem_returns_404(client, database):
    _login_admin(client, database)
    result = client.get('/problem/idontexist/editeditorial')
    assert result.status_code == 404


def test_edit_problem_missing_point_value_is_400_not_500(client, database):
    """A missing/blank point value used to raise int(None)/int('') -> 500.

    It should now fall through to the required-fields validation (400).
    """
    _login_admin(client, database)
    database.execute(
        "INSERT INTO problems (id, name, point_value, category, flag) "
        "VALUES ('p_pv', 'P', 10, 'general', 'ctf{x}')")
    result = client.post('/problem/p_pv/edit', data={
        'name': 'P', 'description_md': 'd', 'description_html': 'd',
        'category': 'general', 'answer': 'ctf{x}'})  # no point_value
    assert result.status_code == 400
    assert b'required' in result.data
