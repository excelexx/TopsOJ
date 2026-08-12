def test_draft_editorial_hidden_from_non_privileged(client, database):
    """A draft problem's editorial must 404 for non-privileged users.

    Regression: the route previously read session["admin"], a key that is
    never set anywhere, so any draft problem raised KeyError -> HTTP 500.
    """
    database.execute(
        "INSERT INTO problems (id, name, point_value, category, flag, draft, flag_hint, "
        "instanced) VALUES('draftprob', 'Draft', 0, 'cat', 'FLAG{x}', 1, '', 0)")
    database.execute(
        "INSERT INTO users (id,username,password,email,verified) "
        "VALUES (2,'normaluser','unused','normaluser@example.test',1)"
    )

    with client.session_transaction() as sess:
        sess['user_id'] = 2
        sess['username'] = 'normaluser'
        sess['perms'] = set()
        sess['auth_version'] = 1

    result = client.get('/problem/draftprob/editorial')
    assert result.status_code == 404
