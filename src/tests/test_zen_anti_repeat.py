"""Zen anti-repeat: the client persists served problems under 'recent_ids',
but the server only read 'seen_ids' (which nothing ever populated), so the
client's history was ignored and problems could repeat across reloads. The
server now honours 'recent_ids'. This test pins that contract end-to-end.
"""
import json
import os

import pytest

PW_HASH = ("pbkdf2:sha256:150000$XoLKRd3I$2dbdacb6a37de2168298e419c6c54e768d2"
           "42aee475aadf1fa9e6c30aa02997f")  # 'CTFOJadmin'

POOL_PATH = os.path.join("metadata", "zen_pool.json")


@pytest.fixture
def zen_pool():
    os.makedirs("metadata", exist_ok=True)
    existed = os.path.exists(POOL_PATH)
    backup = None
    if existed:
        with open(POOL_PATH) as f:
            backup = f.read()
    with open(POOL_PATH, "w") as f:
        json.dump([
            {"problem_id": "p1", "point_value": 5, "tags": [], "eligible": True},
            {"problem_id": "p2", "point_value": 5, "tags": [], "eligible": True},
        ], f)
    yield
    if backup is not None:
        with open(POOL_PATH, "w") as f:
            f.write(backup)
    elif os.path.exists(POOL_PATH):
        os.remove(POOL_PATH)


def _login(client, database):
    database.execute(
        "INSERT INTO users (id, username, password, email, verified) "
        "VALUES (1, 'u', ?, 'u@e.com', 1)", PW_HASH)
    for pid in ("p1", "p2"):
        database.execute(
            "INSERT INTO problems (id, name, point_value, flag, draft, private) "
            "VALUES (?, ?, 5, 'f', 0, 0)", pid, pid.upper())
    client.post('/login', data={'username': 'u', 'password': 'CTFOJadmin'})


def test_recent_ids_excludes_served_problem(client, database, zen_pool):
    _login(client, database)
    # recent_ids=["p1"] -> the only remaining candidate is p2.
    resp = client.post(
        "/api/zen/next",
        headers={"X-Zen-Session-Token": "tok-1"},
        json={"session_state": {"recent_ids": ["p1"]}},
    )
    assert resp.status_code == 200
    assert json.loads(resp.data)["data"]["problem_id"] == "p2"
