def test_2fa(client, database):
    """The incomplete email-2FA system was removed without breaking login."""
    database.execute(
        ("INSERT INTO 'users' (id, username, password, email, join_date, banned, verified, twofa, api, total_points, contests_completed, problems_solved) VALUES(1, 'user', 'pbkdf2:sha256:150000$XoLKRd3I$"
         "2dbdacb6a37de2168298e419c6c54e768d242aee475aadf1fa9e6c30aa02997f', 'e@ex.com', "
         "datetime('now'), 0, 1, 0, NULL, 0, 0, 0)"))

    client.post('/login', data={'username': 'user', 'password': 'CTFOJadmin'})
    with client.session_transaction() as state:
        assert state["user_id"] == 1
    assert client.get('/confirmlogin/badtoken').status_code == 404
    assert client.get('/settings/toggle2fa').status_code == 404
