import json

from helpers import USER_PERM


def test_homepage(client, database):
    """
    Test that admins can create contests and contest problems,
    and non-admins can access them.
    """
    database.execute(
        ("INSERT INTO 'users' (id, username, password, email, join_date, banned, verified, twofa, api, total_points, contests_completed, problems_solved) VALUES(1, 'admin', 'pbkdf2:sha256:150000$XoLKRd3I$"
         "2dbdacb6a37de2168298e419c6c54e768d242aee475aadf1fa9e6c30aa02997f', 'e1', "
         "datetime('now'), 0, 1, 0, '00000000-0000-0000-0000-000000000000', 0, 0, 0)"))
    database.execute("INSERT INTO user_perms VALUES(1, 1, ?)", USER_PERM["ADMIN"])
    client.post('/login', data={'username': 'admin', 'password': 'CTFOJadmin'})

    with open('metadata/homepage.html', 'w') as file:
        file.write("1\nThis is the homepage<p>HTML should render too</p>")
    with open('metadata/homepage.md', 'w') as file:
        file.write("1\nThis is the homepage")

    result = client.get('/api/homepage')
    assert json.loads(result.data)['status'] == 'success'
    assert 'This is the homepage<p>HTML should render too</p>' \
        in json.loads(result.data)['data']['data_html']

    result = client.get('/admin/previewhomepage', follow_redirects=True)
    assert result.status_code == 200
    assert b'Announcements' not in result.data

    with open('metadata/homepage.html', 'w') as file:
        file.write("2\nThis is the homepage<p>HTML should render too</p>")

    result = client.get('/api/homepage')
    assert json.loads(result.data)['status'] == 'success'
    assert 'This is the homepage<p>HTML should render too</p>' \
        in json.loads(result.data)['data']['data_html']

    result = client.get('/admin/previewhomepage', follow_redirects=True)
    assert result.status_code == 200
    assert b'Announcements' in result.data

    result = client.get('/admin/edithomepage', follow_redirects=True)
    assert result.status_code == 200
    assert b'Edit' in result.data

    result = client.post('/admin/edithomepage', follow_redirects=True)
    assert b'required fields' in result.data

    # The editor posts the rendered HTML in "html" and the markdown source in
    # "md"; saving redirects to the preview which renders successfully.
    result = client.post('/admin/edithomepage', follow_redirects=True,
                         data={"method": "1", "md": "# src",
                               "html": "<p>some content</p>"})
    assert result.status_code == 200
    # The preview loads content client-side; confirm the save took via the API.
    saved = json.loads(client.get('/api/homepage').data)['data']
    assert saved['data_html'] == "<p>some content</p>"
    assert saved['data_md'] == "# src"
