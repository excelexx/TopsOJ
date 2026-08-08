import json
import os
import shutil

from datetime import datetime
from datetime import timedelta

from helpers import USER_PERM


def test_contest(client, database):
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

    result = client.post('/contests/create', data={
        'contest_id': '',
        'contest_name': 'Testing Contest',
        'start': datetime.strftime(datetime.now(), "%Y-%m-%dT%H:%M:%S.%fZ"),
        'end': datetime.strftime(datetime.now() + timedelta(600), "%Y-%m-%dT%H:%M:%S.%fZ"),  # noqa E501
        'description': 'testing contest description',
        'description_md': 'testing contest description',
        'description_html': 'testing contest description',
        'style': 'standard',
        'show_verdict': True,
        'show_verdicts': True,
        'scoreboard_visible': True
    }, follow_redirects=True)
    assert result.status_code == 400
    assert b'contest ID' in result.data

    result = client.post('/contests/create', data={
        'contest_id': 'testingcontest',
        'contest_name': 'Testing Contest',
        'start': datetime.strftime(datetime.now(), "%Y-%m-%dT%H:%M:%S.%fZ"),
        'end': datetime.strftime(datetime.now() - timedelta(600), "%Y-%m-%dT%H:%M:%S.%fZ"),  # noqa E501
        'description': 'testing contest description',
        'description_md': 'testing contest description',
        'description_html': 'testing contest description',
        'style': 'standard',
        'show_verdict': True,
        'show_verdicts': True,
        'scoreboard_visible': True
    }, follow_redirects=True)
    assert result.status_code == 400
    assert b'end before' in result.data

    result = client.post('/contests/create', data={
        'contest_id': 'testingcontest',
        'contest_name': 'Testing Contest',
        'start': datetime.strftime(datetime.now(), "%Y-%m-%dT%H:%M:%S.%fZ"),
        'end': datetime.strftime(datetime.now() + timedelta(600), "%Y-%m-%dT%H:%M:%S.%fZ"),  # noqa E501
        'description': 'testing contest description',
        'description_md': 'testing contest description',
        'description_html': 'testing contest description',
        'style': 'standard',
        'show_verdict': True,
        'show_verdicts': True,
        'scoreboard_visible': True,
        'scoreboard_key': '00000000-0000-0000-0000-000000000000'
    }, follow_redirects=True)
    assert result.status_code == 200
    assert b'Testing Contest' in result.data

    result = client.post('/contests/create', data={
        'contest_id': 'testingcontest',
        'contest_name': 'Testing Contest',
        'start': datetime.strftime(datetime.now(), "%Y-%m-%dT%H:%M:%S.%fZ"),
        'end': datetime.strftime(datetime.now() + timedelta(600), "%Y-%m-%dT%H:%M:%S.%fZ"),  # noqa E501
        'description': 'testing contest description',
        'description_md': 'testing contest description',
        'description_html': 'testing contest description',
        'style': 'standard',
        'show_verdict': True,
        'show_verdicts': True,
        'scoreboard_visible': True
    }, follow_redirects=True)
    assert result.status_code == 409
    assert b'already exists' in result.data

    result = client.post('/contest/testingcontest/edit', data={
        'name': 'Testing Contest',
        'start': datetime.strftime(datetime.now(), "%Y-%m-%dT%H:%M:%S.%fZ"),
        'end': datetime.strftime(datetime.now() + timedelta(600), "%Y-%m-%dT%H:%M:%S.%fZ"),  # noqa E501
        'description': 'testing contest description',
        'description_md': 'testing contest description',
        'description_html': 'testing contest description',
        'style': 'standard',
        'show_verdict': True,
        'show_verdicts': True,
        'scoreboard_visible': True
    }, follow_redirects=True)
    assert result.status_code == 200
    assert b'Testing Contest' in result.data

    result = client.get('/api/contests?id=testingcontest,nonexistent')
    assert json.loads(result.data)['status'] == 'success'
    assert json.loads(result.data)['data']['testingcontest_md'] == 'testing contest description'
    assert 'nonexistent_md' not in json.loads(result.data)['data']

    result = client.get('/contests')
    assert result.status_code == 200

    result = client.get('/contest/noexist/edit', follow_redirects=True)
    assert b'does not exist' in result.data

    result = client.get('/contest/noexist/delete', follow_redirects=True)
    assert b'does not exist' in result.data

    result = client.get('/contest/testingcontest/scoreboard')
    assert result.status_code == 200
    assert b'Rank' in result.data

    file = open("test_upload.txt", "w")
    file.write('ree')
    file.close()
    result = client.post('/contest/testingcontest/addproblem', data={
        'id': 'helloworldtesting',
        'name': 'hello world',
        'description_md': 'a short fun problem',
        'description_html': 'a short fun problem',
        'hints_md': 'try looking at the title',
        'hints_html': 'try looking at the title',
        'point_value': 1,
        'category': 'general',
        'answer': 'ctf{hello}',
        'flag_hint': 'ctf{...}',
        'instanced': False,
        'draft': True,
        'file': ('test_upload.txt', 'test_upload.txt')
    })
    os.remove('test_upload.txt')
    assert result.status_code == 302

    result = client.get('/contest/testingcontest/problem/helloworldtesting')
    assert result.status_code == 200
    assert b'hello world' in result.data

    result = client.post('/contest/testingcontest/problem/helloworldtesting/edit', data={
        'name': 'hello world 2',
        'description_md': 'a short fun problem 2',
        'description_html': 'a short fun problem 2',
        'hints_md': 'try looking at the title 2',
        'hints_html': 'try looking at the title 2',
        'point_value': 2,
        'category': 'web',
        'instanced': True,
    })
    assert result.status_code == 302

    # The edit form has no flag_hint field; editing must preserve the existing
    # hint rather than wipe it (regression: fhint used to be hardcoded to "").
    hint = database.execute(
        "SELECT flag_hint FROM contest_problems WHERE contest_id='testingcontest' "
        "AND problem_id='helloworldtesting'")[0]['flag_hint']
    assert hint == 'ctf{...}'

    result = client.get('/contest/testingcontest/drafts')
    assert result.status_code == 200
    assert b'Draft' in result.data

    result = client.post('/contest/testingcontest/problem/helloworldtesting/publish',
                         follow_redirects=True)
    assert result.status_code == 200
    assert b'published' in result.data

    # TODO assert that the instanced box shows up

    # Standard contests use a preview/batch flow: saving an answer stores a
    # draft, then submitting via the preview page finalizes and judges them.
    client.post('/contest/testingcontest/problem/helloworldtesting', data={
        'answer': 'ctf{hello}'
    })
    client.post('/contest/testingcontest/preview', data={
        'helloworldtesting': 'ctf{hello}', 'finalize': '1'
    }, follow_redirects=True)

    result = client.post('/contest/testingcontest/scoreboard/hide', data={
        'user_id': 1
    }, follow_redirects=True)
    assert result.status_code == 200
    assert b'Hidden' in result.data

    result = client.get('/contest/testingcontest')
    assert result.status_code == 200
    assert b'0' in result.data  # 0 non-hidden solves

    result = client.post('/contest/testingcontest/scoreboard/unhide', data={
        'user_id': 1
    }, follow_redirects=True)
    assert result.status_code == 200
    assert b'Hidden' not in result.data

    result = client.get('/contest/testingcontest')
    assert result.status_code == 200
    assert b'1' in result.data  # 1 non-hidden solves

    client.post('/contest/testingcontest/scoreboard/hide', data={
        'user_id': 1}, follow_redirects=True)

    result = client.post('/contest/testingcontest/notify', data={
        'subject': 'test subject',
        'message': 'test message'
    }, follow_redirects=True)
    assert result.status_code == 200
    assert b'successfully notified' in result.data
    client.get('/logout')

    result = client.get('/api/contests?id=testingcontest')
    assert result.status_code == 200
    assert json.loads(result.data)['status'] == 'success'

    database.execute(
        ("INSERT INTO 'users' (id, username, password, email, join_date, banned, verified, twofa, api, total_points, contests_completed, problems_solved) VALUES(2, 'normal_user', 'pbkdf2:sha256:150000$XoLKRd3I$"
         "2dbdacb6a37de2168298e419c6c54e768d242aee475aadf1fa9e6c30aa02997f', 'e2', "
         "datetime('now'), 0, 1, 0, '00000000-0000-0000-0000-000000000001', 0, 0, 0)"))
    client.post('/login', data={
        'username': 'normal_user',
        'password': 'CTFOJadmin'
    }, follow_redirects=True)
    database.execute(
        "INSERT INTO contest_users (contest_id, user_id, points, hidden) "
        "VALUES ('testingcontest', 2, 0, 0)")
    result = client.get('/contest/testingcontest/problem/helloworldtesting')
    assert result.status_code == 200

    result = client.get('/api/contests?id=testingcontest')
    assert json.loads(result.data)['status'] == 'success'
    assert json.loads(result.data)['data']['testingcontest_md'] == 'testing contest description'

    result = client.get('/api/contestpublic/problem?cid=testingcontest&pid=helloworldtesting')
    assert json.loads(result.data)['status'] == 'success'
    assert json.loads(result.data)['data']['description_md'] == 'a short fun problem 2'
    assert json.loads(result.data)['data']['hints_md'] == 'try looking at the title 2'

    result = client.get('/api/contestpublic/problem?cid=testingcontest&pid=boo')
    assert result.status_code == 404
    assert json.loads(result.data)['status'] == 'fail'

    client.post('/contest/testingcontest/problem/helloworldtesting', data={
        'answer': 'ctf{hello}'
    })
    result = client.post('/contest/testingcontest/preview', data={
        'helloworldtesting': 'ctf{hello}', 'finalize': '1'
    }, follow_redirects=True)
    assert result.status_code == 200
    assert b'All answers submitted' in result.data

    result = client.get('/contest/testingcontest/scoreboard')
    assert result.status_code == 200
    assert b'Hidden' not in result.data

    client.get('/logout')

    result = client.get('/api/contests?id=testingcontest&key=00000000-0000-0000-0000-000000000001')  # noqa
    assert json.loads(result.data)['status'] == 'success'
    assert json.loads(result.data)['data']['testingcontest_md'] == 'testing contest description'

    client.post('/login', data={'username': 'admin', 'password': 'CTFOJadmin'})
    result = client.post('/contest/testingcontest/problem/helloworldtesting/export',
                         follow_redirects=True)
    assert result.status_code == 200
    assert b'exported' in result.data

    result = client.get('/api/contestpublic/scoreboard/testingcontest')
    assert result.status_code == 401

    result = client.get('/api/contestpublic/scoreboard/testingcontest?key=00000000-0000-0000-0000-000000000001')
    assert result.status_code == 401

    result = client.get('/api/contestpublic/scoreboard/testingcontest?key=00000000-0000-0000-0000-000000000000')
    assert result.status_code == 200
    assert json.loads(result.data) == {"standings": [{"pos": 1, "team": "normal_user", "score": 2}]}

    result = client.post('/contest/testingcontest/scoreboard/hide', data={
        'user_id': 2
    }, follow_redirects=True)
    assert result.status_code == 200
    assert b'Hidden' in result.data

    result = client.get('/admin/submissions')
    assert result.status_code == 200
    assert b'testingcontest-helloworldtesting' in result.data

    result = client.get('/admin/submissions', data={
        'username': 'username1',
        'problem_id': 'problem_id',
        'contest_id': 'contest_id',
        'correct': '1'
    })
    assert result.status_code == 200

    file = open("test_upload.txt", "w")
    file.write('ree')
    file.close()
    result = client.post('/contest/testingcontest/addproblem', data={
        'id': 'dynscore',
        'name': 'dynamic',
        'description_md': 'dyntest',
        'description_html': 'dyntest',
        'hints_md': '',
        'hints_html': '',
        'score_type': 'dynamic',
        'min_point_value': 1,
        'max_point_value': 500,
        'users_point_value': 0,
        'category': 'general',
        'answer': 'ctf{hello}',
        'file': ('test_upload.txt', 'test_upload.txt')
    })
    os.remove("test_upload.txt")
    assert result.status_code == 302

    client.post('/contest/testingcontest/problem/dynscore', data={
        'answer': 'ctf{hello}'
    })
    result = client.post('/contest/testingcontest/preview', data={
        'dynscore': 'ctf{hello}', 'finalize': '1'
    }, follow_redirects=True)
    assert result.status_code == 200

    result = client.get('/contest/testingcontest/problem/dynscore')
    assert b'457' in result.data

    result = client.post('/contest/testingcontest/problem/dynscore/edit', data={
        'name': 'dynscore',
        'description_md': 'dynamic is fun',
        'description_html': 'dynamic is fun',
        'category': 'web',
        'answer': 'ctf{nobodywillguessme}'
    })
    assert result.status_code == 302

    result = client.get('/contest/testingcontest/problem/dynscore')
    assert b'457' in result.data

    result = client.post('/contest/testingcontest/problem/dynscore/edit', data={
        'name': 'dynscore',
        'description_md': 'dynamic is fun',
        'description_html': 'dynamic is fun',
        'category': 'web',
        'answer': 'ctf{nobodywillguessmeagain}',
        'rejudge': True
    })
    assert result.status_code == 302

    result = client.get('/contest/testingcontest/problem/dynscore')
    assert b'500' in result.data

    client.get('/logout')

    client.post('/login', data={
        'username': 'normal_user',
        'password': 'CTFOJadmin'
    }, follow_redirects=True)

    result = client.get('/contest/testingcontest/scoreboard')
    assert result.status_code == 200
    assert b'Hidden' in result.data
    # admin is hidden, so their scoreboard row (profile link) must be absent
    assert b'/users/admin/profile' not in result.data

    client.get('/logout')

    client.post('/login', data={
        'username': 'admin',
        'password': 'CTFOJadmin'
    }, follow_redirects=True)

    result = client.post('/contest/testingcontest/scoreboard/ban', follow_redirects=True, data={'user_id': 2})
    assert result.status_code == 200
    assert b'-999999' in result.data

    result = client.get('/contest/testingcontest/problem/dynscore/download', follow_redirects=True)
    assert result.status_code == 200

    client.post('/contest/testingcontest/delete', follow_redirects=True)
    assert result.status_code == 200

    shutil.rmtree('dl')
    os.mkdir('dl')
    shutil.rmtree('metadata/problems/testingcontest-helloworldtesting')
