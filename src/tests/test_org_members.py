"""Org members page: self-highlight + medals were dead; role badges added.

org_members() never passed client_username and never set the medal image/title
the template referenced, so both were inert. It now passes client_username,
populates top-3 medals, and exposes owner/org-admin so the template can badge
roles.
"""

PW_HASH = ("pbkdf2:sha256:150000$XoLKRd3I$2dbdacb6a37de2168298e419c6c54e768d2"
           "42aee475aadf1fa9e6c30aa02997f")  # 'CTFOJadmin'


def _setup(database):
    for uid, (name, pts) in enumerate(
            [("owner", 100), ("adminmem", 50), ("plainmem", 10)], start=1):
        database.execute(
            "INSERT INTO users (id, username, password, email, verified, total_points) "
            "VALUES (?, ?, ?, ?, 1, ?)", uid, name, PW_HASH, f"{name}@e.com", pts)
    database.execute(
        "INSERT INTO organizations (id, name, owner_id) VALUES (1, 'Club', 1)")
    database.execute(
        "INSERT INTO organization_members (org_id, user_id, admin) VALUES (1, 1, 1)")
    database.execute(
        "INSERT INTO organization_members (org_id, user_id, admin) VALUES (1, 2, 1)")
    database.execute(
        "INSERT INTO organization_members (org_id, user_id, admin) VALUES (1, 3, 0)")


def test_members_page_renders_with_revived_features(client, database):
    _setup(database)
    client.post('/login', data={'username': 'adminmem', 'password': 'CTFOJadmin'})
    body = client.get("/organization/1/members").data.decode()
    # self-highlight (client_username now passed)
    assert "This is you!" in body
    # medals revived (top member gets gold)
    assert "gold.png" in body
    # role badges
    assert "Owner" in body
    assert "Admin" in body


def test_members_page_anonymous_has_no_highlight(client, database):
    _setup(database)
    body = client.get("/organization/1/members").data.decode()
    assert "This is you!" not in body   # no logged-in user
    assert "Owner" in body              # roles still render
