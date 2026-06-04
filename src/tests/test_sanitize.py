import io
import json

from helpers import USER_PERM, sanitize_html


def test_sanitize_strips_dangerous_markup_keeps_safe():
    out = sanitize_html(
        '<p>hi</p><script>alert(1)</script>'
        '<span class="katex--inline">x^2</span>'
        '<img src=x onerror=alert(1)>'
        '<a href="javascript:alert(1)">l</a>'
        '<table><tr><td>1</td></tr></table>')
    assert '<script>' not in out
    assert 'onerror' not in out
    assert 'javascript:' not in out
    # Safe Markdown + KaTeX markup is preserved.
    assert '<p>hi</p>' in out
    assert '<span class="katex--inline">x^2</span>' in out
    assert '<td>1</td>' in out


def test_sanitize_passes_through_falsy():
    assert sanitize_html('') == ''
    assert sanitize_html(None) is None


def test_problem_html_is_sanitized_on_storage(client, database):
    """Malicious HTML submitted with a problem must be stripped server-side."""
    database.execute(
        ("INSERT INTO 'users' (id, username, password, email, join_date, banned, verified, "
         "twofa, api, total_points, contests_completed, problems_solved) VALUES(1, 'admin', "
         "'pbkdf2:sha256:150000$XoLKRd3I$"
         "2dbdacb6a37de2168298e419c6c54e768d242aee475aadf1fa9e6c30aa02997f', 'e1', "
         "datetime('now'), 0, 1, 0, NULL, 0, 0, 0)"))
    database.execute("INSERT INTO user_perms VALUES(1, 1, ?)", USER_PERM["ADMIN"])
    client.post('/login', data={'username': 'admin', 'password': 'CTFOJadmin'})

    payload = ('<p>safe</p><span class="katex--inline">x^2</span>'
               '<script>alert(1)</script>')
    result = client.post('/problems/create', data={
        'id': 'xsstest',
        'name': 'xss test',
        'description_md': 'safe',
        'description_html': payload,
        'hints_md': '',
        'hints_html': '',
        'point_value': 1,
        'category': 'general',
        'answer': 'ctf{x}',
        'flag_hint': '',
        'file': (io.BytesIO(b''), ''),
    })
    assert result.status_code == 302

    client.post('/problem/xsstest/publish', follow_redirects=True)
    result = client.get('/api/publicproblem?id=xsstest')
    stored = json.loads(result.data)['data']['description_html']
    assert '<script>' not in stored
    assert '<p>safe</p>' in stored
    assert '<span class="katex--inline">x^2</span>' in stored
