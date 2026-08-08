PW_HASH = ("pbkdf2:sha256:150000$XoLKRd3I$2dbdacb6a37de2168298e419c6c54e768d2"
           "42aee475aadf1fa9e6c30aa02997f")


def test_owner_cannot_be_deleted_while_private_organization_still_exists(client, database):
    database.execute(
        "INSERT INTO users (id, username, password, email, verified) VALUES "
        "(1, 'admin', ?, 'a@x.test', 1), (2, 'owner', ?, 'o@x.test', 1)",
        PW_HASH, PW_HASH)
    database.execute("INSERT INTO user_perms (user_id, perm_id) VALUES (1, 1)")
    database.execute(
        "INSERT INTO organizations (id, name, owner_id, private) "
        "VALUES (7, 'Private org', 2, 1)")
    database.execute(
        "INSERT INTO problems (id, name, flag, private, private_org) "
        "VALUES ('secret', 'Secret', '42', 1, 7)")
    client.post('/login', data={'username': 'admin', 'password': 'CTFOJadmin'})

    response = client.post('/admin/deleteuser', data={'user_id': '2'},
                           follow_redirects=True)

    assert response.status_code == 200
    assert database.execute("SELECT id FROM users WHERE id=2")
    assert database.execute("SELECT id FROM organizations WHERE id=7")
    problem = database.execute(
        "SELECT private, private_org FROM problems WHERE id='secret'")[0]
    assert problem == {'private': 1, 'private_org': 7}
    assert b'transfer or delete' in response.data.lower()
