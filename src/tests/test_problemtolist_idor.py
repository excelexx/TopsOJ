"""IDOR test for POST /organization/problemtolist/<list_id>.

Adding a problem to an org's list must require org staff (owner/org-admin/site
admin), like the GET form does. Previously the mutating POST was ungated, so any
logged-in user could inject problems into any organization's list.
"""

import json

PW_HASH = ("pbkdf2:sha256:150000$XoLKRd3I$2dbdacb6a37de2168298e419c6c54e768d2"
           "42aee475aadf1fa9e6c30aa02997f")  # 'CTFOJadmin'


def _user(database, uid, username):
    database.execute(
        "INSERT INTO users (id, username, password, email, verified) "
        "VALUES (?, ?, ?, ?, 1)", uid, username, PW_HASH, f"{username}@e.com")
    client_login = (username, "CTFOJadmin")
    return client_login


def _setup_org_and_list(database, owner_id):
    database.execute(
        "INSERT INTO organizations (id, name, owner_id) VALUES (1, 'Org', ?)",
        owner_id)
    database.execute(
        "INSERT INTO problem_list (id, org_id, name) VALUES (1, 1, 'List')")
    database.execute(
        "INSERT INTO problems (id, name, point_value, flag) VALUES ('p1', 'P', 5, 'f')")


def _post(client, list_id=1, pid="p1"):
    return client.post(f"/organization/problemtolist/{list_id}",
                       data=json.dumps({"id": pid}),
                       content_type="application/json")


def test_non_staff_cannot_add_to_list(client, database):
    _user(database, 1, "owner")
    _user(database, 2, "outsider")
    _setup_org_and_list(database, owner_id=1)
    client.post('/login', data={'username': 'outsider', 'password': 'CTFOJadmin'})

    resp = _post(client)
    assert resp.status_code == 403
    assert database.execute(
        "SELECT COUNT(*) AS c FROM problem_in_list")[0]["c"] == 0


def test_owner_can_add_to_list(client, database):
    _user(database, 1, "owner")
    _setup_org_and_list(database, owner_id=1)
    client.post('/login', data={'username': 'owner', 'password': 'CTFOJadmin'})

    resp = _post(client)
    assert resp.status_code == 200
    rows = database.execute("SELECT pid, list_id FROM problem_in_list")
    assert [(r["pid"], int(r["list_id"])) for r in rows] == [("p1", 1)]
