"""Robustness fixes from the security re-audit (uncaught 500s -> clean 4xx).

- /api/rating, /api/profile, /api/contestpublic/user/endtime did `[0]['id']` on
  an unknown-username lookup -> IndexError/500. Now 404.
- /api/instancer/query referenced has_perm (only set in the contest branch) from
  the non-contest branch -> NameError/500. Now defined before the branch.
"""

PW_HASH = ("pbkdf2:sha256:150000$XoLKRd3I$2dbdacb6a37de2168298e419c6c54e768d2"
           "42aee475aadf1fa9e6c30aa02997f")  # 'CTFOJadmin'


def test_rating_unknown_username_is_404(client, database):
    resp = client.get("/api/rating?username=ghost")
    assert resp.status_code == 404


def test_profile_unknown_username_is_404(client, database):
    resp = client.get("/api/profile?username=ghost")
    assert resp.status_code == 404


def test_public_contest_user_unknown_username_is_404(client, database):
    resp = client.get("/api/contestpublic/user/endtime?cid=c1&username=ghost")
    assert resp.status_code == 404


def test_instancer_query_nonexistent_problem_no_crash(client, database):
    database.execute(
        "INSERT INTO users (id, username, password, email, verified) "
        "VALUES (1, 'u', ?, 'u@e.com', 1)", PW_HASH)
    client.post('/login', data={'username': 'u', 'password': 'CTFOJadmin'})
    # Non-contest id (no '/') exercises the else-branch that used has_perm.
    resp = client.get("/api/instancer/query?id=nonexistentproblem")
    assert resp.status_code == 404   # not a 500 NameError
