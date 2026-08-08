import json

from helpers import USER_PERM, sha256sum


def test_problem_answer_requires_admin_key(client, database):
    database.execute(("INSERT INTO 'users' (id, username, password, email, join_date, banned, verified, twofa, api, total_points, contests_completed, problems_solved) VALUES(1, 'admin', 'pbkdf2:sha256:150000$XoLKRd3I$"
                      "2dbdacb6a37de2168298e419c6c54e768d242aee475aadf1fa9e6c30aa02997f', 'e1', "
                      "datetime('now'), 0, 1, 0, '00000000-0000-0000-0000-000000000000', 0, 0, 0)"))
    database.execute("INSERT INTO user_perms VALUES(1, 1, ?)", USER_PERM['ADMIN'])
    database.execute(("INSERT INTO 'users' (id, username, password, email, join_date, banned, verified, twofa, api, total_points, contests_completed, problems_solved) VALUES(2, 'user', 'pbkdf2:sha256:150000$XoLKRd3I$"
                      "2dbdacb6a37de2168298e419c6c54e768d242aee475aadf1fa9e6c30aa02997f', 'e2', "
                      "datetime('now'), 0, 1, 0, '00000000-0000-0000-0000-000000000001', 0, 0, 0)"))
    database.execute(
        "INSERT INTO api_keys VALUES(?, datetime('now'), ?, 'Extension')",
        sha256sum('00000000-0000-0000-0000-000000000000'), 1)
    database.execute(
        "INSERT INTO api_keys VALUES(?, datetime('now'), ?, 'Extension')",
        sha256sum('00000000-0000-0000-0000-000000000001'), 2)
    database.execute(("INSERT INTO problems (id, name, point_value, category, flag, draft, "
                      "flag_hint, instanced) VALUES('prob', 'Test', 0, 'cat', 'FLAG{ANS}', 0, '', 0)"))

    result = client.get('/api/problemanswer?id=prob')
    assert result.status_code == 401

    result = client.get('/api/problemanswer?id=prob&key=00000000-0000-0000-0000-000000000001')
    assert result.status_code == 401

    result = client.get('/api/problemanswer?id=prob', headers={'Authorization': 'Bearer 00000000-0000-0000-0000-000000000000'})
    assert result.status_code == 200
    assert json.loads(result.data)['data']['answer'] == 'FLAG{ANS}'


def test_problem_answer_rejects_expired_admin_key(client, database):
    database.execute(
        "INSERT INTO users (id, username, password, email, verified) "
        "VALUES (1, 'admin', 'pw', 'a@x.test', 1)")
    database.execute(
        "INSERT INTO user_perms (user_id, perm_id) VALUES (1, ?)",
        USER_PERM['ADMIN'])
    database.execute(
        "INSERT INTO api_keys VALUES (?, datetime('now', '-15 days'), 1, 'Extension')",
        sha256sum('expired-admin-key'))
    database.execute(
        "INSERT INTO problems (id, name, flag) VALUES ('prob', 'Test', 'SECRET')")

    result = client.get(
        '/api/problemanswer?id=prob',
        headers={'Authorization': 'Bearer expired-admin-key'})

    assert result.status_code == 401
    assert b'SECRET' not in result.data
