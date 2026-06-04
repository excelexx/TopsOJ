import json

from helpers import sha256sum


def test_api(client, database):
    '''Test to ensure api functions.'''
    database.execute(
        ("INSERT INTO 'users' (id, username, password, email, join_date, banned, verified, twofa, api, total_points, contests_completed, problems_solved) VALUES(1, 'user', 'pbkdf2:sha256:150000$XoLKRd3I$"
         "2dbdacb6a37de2168298e419c6c54e768d242aee475aadf1fa9e6c30aa02997f', 'e1', "
         "datetime('now'), 0, 1, 0, NULL, 0, 0, 0)"))
    client.post('/login', data={'username': 'user', 'password': 'CTFOJadmin'})
    # API keys are issued via /api/login and stored hashed in api_keys.
    result = client.post('/api/login', data={
        'username': 'user', 'password': 'CTFOJadmin', 'platform': 'Extension'})
    assert result.status_code == 200
    key = json.loads(result.data)['data']['key']
    assert len(database.execute(
        "SELECT * FROM api_keys WHERE apikey=?", sha256sum(key))) == 1

    result = client.get('/api')
    assert result.status_code == 308

    result = client.get('/api/publicproblem')
    assert result.status_code == 400
    assert json.loads(result.data)['status'] == 'fail'
    assert 'data' not in json.loads(result.data)
    assert 'message' in json.loads(result.data)

    result = client.get('/api/contests')
    assert result.status_code == 400
    assert json.loads(result.data)['status'] == 'fail'
    assert 'data' not in json.loads(result.data)
    assert 'message' in json.loads(result.data)

    result = client.get('/api/publicproblem?id=noexist')
    assert result.status_code == 404
    assert json.loads(result.data)['status'] == 'fail'
    assert 'data' not in json.loads(result.data)
    assert 'message' in json.loads(result.data)

    client.get('/logout')

    result = client.get('/api/privateproblem?id=anything')
    assert result.status_code == 401
    assert json.loads(result.data)['status'] == 'fail'
    assert 'data' not in json.loads(result.data)
    assert 'message' in json.loads(result.data)

    database.execute("UPDATE users SET api='00000000-0000-0000-0000-000000000000'")
    result = client.get('/api/contests?id=successful&key=00000000-0000-0000-0000-000000000000')
    assert result.status_code == 200
    assert json.loads(result.data)['status'] == 'success'
    assert 'data' in json.loads(result.data)
    assert 'message' not in json.loads(result.data)

    result = client.get('/api/nonexistent')
    assert result.status_code == 404
    assert json.loads(result.data)['status'] == 'fail'
    assert 'data' not in json.loads(result.data)
    assert 'message' in json.loads(result.data)
