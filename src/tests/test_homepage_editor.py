"""Admin homepage editor was completely broken: the handler read a "content"
field, but the editor form posts "md" + "html". Every save failed validation
with a 400. These tests lock in the corrected round-trip and the layout-digit
prefix stripping done by /api/homepage.
"""
import os

PW_HASH = ("pbkdf2:sha256:150000$XoLKRd3I$2dbdacb6a37de2168298e419c6c54e768d2"
           "42aee475aadf1fa9e6c30aa02997f")  # 'CTFOJadmin'


def _login_admin(client, database):
    database.execute(
        "INSERT INTO users (id, username, password, email, verified, admin) "
        "VALUES (1, 'admin', ?, 'a@e.com', 1, 1)", PW_HASH)
    # Perms are sourced from the user_perms table at login (ADMIN == perm_id 1).
    database.execute(
        "INSERT INTO user_perms (user_id, perm_id) VALUES (1, 1)")
    client.post('/login', data={'username': 'admin', 'password': 'CTFOJadmin'})


def test_save_writes_both_files_with_layout_prefix(client, database, tmp_path):
    _login_admin(client, database)
    html_path = client.application.config['HOMEPAGE_FILE']
    md_path = "metadata/homepage.md"
    os.makedirs(os.path.dirname(html_path), exist_ok=True)

    resp = client.post('/admin/edithomepage', data={
        'method': '2',
        'md': '# Hello\nWorld',
        'html': '<h1>Hello</h1><p>World</p>',
    })
    # Redirects to the preview on success (was a 400 before the fix).
    assert resp.status_code == 302
    assert '/admin/previewhomepage' in resp.headers['Location']

    with open(html_path) as f:
        html_file = f.read()
    with open(md_path) as f:
        md_file = f.read()
    # Layout digit stored as the first line of each file.
    assert html_file.startswith('2\n')
    assert md_file.startswith('2\n')
    assert '<h1>Hello</h1>' in html_file
    assert '# Hello' in md_file


def test_missing_html_is_rejected(client, database):
    _login_admin(client, database)
    resp = client.post('/admin/edithomepage', data={'method': '1', 'md': 'x'})
    assert resp.status_code == 400


def test_api_homepage_strips_layout_prefix(client, database):
    _login_admin(client, database)
    html_path = client.application.config['HOMEPAGE_FILE']
    os.makedirs(os.path.dirname(html_path), exist_ok=True)
    client.post('/admin/edithomepage', data={
        'method': '1',
        'md': 'raw markdown',
        'html': '<p>clean html</p>',
    })
    import json
    body = json.loads(client.get('/api/homepage').data.decode())
    assert body['status'] == 'success'
    # The leading "1\n" layout prefix must not leak into displayed content.
    assert body['data']['data_html'] == '<p>clean html</p>'
    assert body['data']['data_md'] == 'raw markdown'


def test_homepage_sanitizes_new_and_legacy_html(client, database):
    _login_admin(client, database)
    html_path = client.application.config['HOMEPAGE_FILE']
    os.makedirs(os.path.dirname(html_path), exist_ok=True)
    payload = '<img src=x onerror="alert(1)"><script>alert(2)</script>'

    response = client.post('/admin/edithomepage', data={
        'method': '1', 'md': 'safe', 'html': payload,
    })
    assert response.status_code == 302
    with open(html_path, encoding='utf-8') as handle:
        assert 'onerror' not in handle.read()

    # Files saved before write-time sanitization are cleaned by the API too.
    with open(html_path, 'w', encoding='utf-8') as handle:
        handle.write('1\n' + payload)
    data = client.get('/api/homepage').get_json()['data']['data_html']
    assert 'onerror' not in data
    assert '<script>alert(2)</script>' not in data
