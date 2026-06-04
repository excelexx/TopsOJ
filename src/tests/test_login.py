from helpers import USER_PERM


def test_login(client, database):
    '''Test the login interface with pre-added account.'''
    result = client.get('/login')
    assert result.status_code == 200
    assert b'Log In' in result.data

    database.execute(
        ("INSERT INTO 'users' (id, username, password, email, join_date, banned, verified, twofa, api, total_points, contests_completed, problems_solved) VALUES(1, 'admin', 'pbkdf2:sha256:150000$XoLKRd3I$"
         "2dbdacb6a37de2168298e419c6c54e768d242aee475aadf1fa9e6c30aa02997f', 'e1', "
         "datetime('now'), 0, 1, 0, NULL, 0, 0, 0)"))
    database.execute("INSERT INTO user_perms VALUES(1, 1, ?)", USER_PERM["ADMIN"])
    result = client.post('/login', data={
        'username': 'admin',
        'password': 'CTFOJadmin'
    }, follow_redirects=True)
    assert result.status_code == 200
    assert b'Welcome' in result.data

    result = client.get('/logout', follow_redirects=True)
    assert result.status_code == 200
    assert b'Log In' in result.data

    '''Test the next parameter.'''
    result = client.post('/login', data={
        'username': 'admin',
        'password': 'CTFOJadmin',
        'next': '/admin/submissions'
    }, follow_redirects=True)
    assert result.status_code == 200
    assert b'Submissions' in result.data

    result = client.post('/login', data={
        'username': 'admin',
        'password': 'CTFOJadmin',
        'next': 'https:google.com'
    }, follow_redirects=True)
    assert b'Welcome back' in result.data

    result = client.post('/login', data={
        'username': 'admin',
        'password': 'CTFOJadmin',
        'next': '//google.com'
    }, follow_redirects=True)
    assert b'Welcome back' in result.data

    '''Test login errors.'''
    result = client.post('/login', data={
        'username': 'noexist',
        'password': 'CTFOJadmin'
    }, follow_redirects=True)
    assert result.status_code == 401
    assert b'Incorrect username/password' in result.data

    result = client.post('/login', data={
        'username': 'admin',
        'password': 'nopasswd'
    }, follow_redirects=True)
    assert result.status_code == 401
    assert b'Incorrect username/password' in result.data

    database.execute(
        ("INSERT INTO 'users' (id, username, password, email, join_date, banned, verified, twofa, api, total_points, contests_completed, problems_solved) VALUES(2, 'user', 'pbkdf2:sha256:150000$XoLKRd3I$"
         "2dbdacb6a37de2168298e419c6c54e768d242aee475aadf1fa9e6c30aa02997f', 'e2', "
         "datetime('now'), 1, 1, 0, NULL, 0, 0, 0)"))
    result = client.post('/login', data={
        'username': 'user',
        'password': 'CTFOJadmin'
    }, follow_redirects=True)
    assert result.status_code == 403
    assert b'banned' in result.data

    database.execute(
        ("INSERT INTO 'users' (id, username, password, email, join_date, banned, verified, twofa, api, total_points, contests_completed, problems_solved) VALUES(3, 'user2', 'pbkdf2:sha256:150000$XoLKRd3I$"
         "2dbdacb6a37de2168298e419c6c54e768d242aee475aadf1fa9e6c30aa02997f', 'e3', "
         "datetime('now'), 0, 0, 0, NULL, 0, 0, 0)"))
    result = client.post('/login', data={
        'username': 'user2',
        'password': 'CTFOJadmin'
    }, follow_redirects=True)
    assert result.status_code == 403
    assert b'not confirmed' in result.data

    # A protected page should bounce an unconfirmed user to /login-required
    result = client.get('/problems/draft', follow_redirects=True)
    assert result.status_code == 200
    assert result.request.path == '/login-required'


def test_login_required_redirect(client, database):
    '''Test that protected routes redirect to /login-required with next parameter.'''
    # Test redirect to login-required page
    result = client.get('/year-in-review', follow_redirects=False)
    assert result.status_code == 302
    assert '/login-required?next=' in result.location
    assert 'year-in-review' in result.location

    # Follow redirect and verify we're on login-required page
    result = client.get('/year-in-review', follow_redirects=True)
    assert result.status_code == 200
    assert result.request.path == '/login-required'
    assert b'Log In' in result.data
    assert b'Create Account' in result.data


def test_login_required_sanitization(client, database):
    '''Test that /login-required sanitizes the next parameter.'''
    # Test valid next parameter
    result = client.get('/login-required?next=/problems')
    assert result.status_code == 200
    assert b'/problems' in result.data

    # Test malicious next parameters are sanitized to /
    result = client.get('/login-required?next=//evil.com')
    assert result.status_code == 200
    assert b'//evil.com' not in result.data

    result = client.get('/login-required?next=https://evil.com')
    assert result.status_code == 200
    assert b'https://evil.com' not in result.data

    result = client.get('/login-required?next=javascript:alert(1)')
    assert result.status_code == 200
    assert b'javascript:' not in result.data
