"""leave_org now operates on the logged-in user and compares owner ids as
strings, so an owner can no longer accidentally leave their own org (the check
previously compared a form string to an int and never matched).
"""

PW_HASH = ("pbkdf2:sha256:150000$XoLKRd3I$2dbdacb6a37de2168298e419c6c54e768d2"
           "42aee475aadf1fa9e6c30aa02997f")  # 'CTFOJadmin'


def _setup(database):
    for uid, name in ((1, "owner"), (2, "member")):
        database.execute(
            "INSERT INTO users (id, username, password, email, verified) "
            "VALUES (?, ?, ?, ?, 1)", uid, name, PW_HASH, f"{name}@e.com")
    database.execute(
        "INSERT INTO organizations (id, name, owner_id) VALUES (1, 'Club', 1)")
    database.execute("INSERT INTO organization_members (org_id, user_id, admin) VALUES (1, 1, 1)")
    database.execute("INSERT INTO organization_members (org_id, user_id, admin) VALUES (1, 2, 0)")


def test_owner_cannot_leave(client, database):
    _setup(database)
    client.post('/login', data={'username': 'owner', 'password': 'CTFOJadmin'})
    client.post("/organization/1/leave", data={"user_id": "1"})
    # Owner is still a member (the guard now fires).
    assert database.execute(
        "SELECT COUNT(*) AS c FROM organization_members WHERE org_id=1 AND user_id=1")[0]["c"] == 1


def test_member_can_leave_self(client, database):
    _setup(database)
    client.post('/login', data={'username': 'member', 'password': 'CTFOJadmin'})
    client.post("/organization/1/leave", data={"user_id": "2"})
    assert database.execute(
        "SELECT COUNT(*) AS c FROM organization_members WHERE org_id=1 AND user_id=2")[0]["c"] == 0
