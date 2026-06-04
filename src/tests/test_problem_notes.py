"""Feature: private per-user problem notes."""

import json

from services.problem_feedback import (
    validate_note, ensure_problem_notes_table, NOTE_MAX_LEN)

PW_HASH = ("pbkdf2:sha256:150000$XoLKRd3I$2dbdacb6a37de2168298e419c6c54e768d2"
           "42aee475aadf1fa9e6c30aa02997f")  # 'CTFOJadmin'


def test_validate_note():
    assert validate_note("hello") == "hello"
    assert validate_note(None) == ""
    assert validate_note("  keep  internal ") == "  keep  internal "  # not stripped
    assert validate_note("x" * NOTE_MAX_LEN) == "x" * NOTE_MAX_LEN
    assert validate_note("x" * (NOTE_MAX_LEN + 1)) is None


def _setup(client, database, login_as="u"):
    for uid, name in ((1, "u"), (2, "other")):
        database.execute(
            "INSERT INTO users (id, username, password, email, verified) "
            "VALUES (?, ?, ?, ?, 1)", uid, name, PW_HASH, f"{name}@e.com")
    database.execute(
        "INSERT INTO problems (id, name, point_value, flag) VALUES ('p1','P',5,'f')")
    ensure_problem_notes_table(database)
    client.post('/login', data={'username': login_as, 'password': 'CTFOJadmin'})


def test_note_requires_login(client, database):
    database.execute(
        "INSERT INTO problems (id, name, point_value, flag) VALUES ('p1','P',5,'f')")
    ensure_problem_notes_table(database)
    assert client.get("/problem/p1/note").status_code in (401, 302)
    assert client.post("/problem/p1/note", json={"content": "x"}).status_code in (401, 302)


def test_note_save_get_update_clear(client, database):
    _setup(client, database)
    # empty initially
    assert json.loads(client.get("/problem/p1/note").data)["data"]["content"] == ""
    # save
    saved = json.loads(client.post("/problem/p1/note",
                                   json={"content": "use AM-GM"}).data)["data"]
    assert saved == {"content": "use AM-GM", "saved": True}
    assert json.loads(client.get("/problem/p1/note").data)["data"]["content"] == "use AM-GM"
    # update (UNIQUE ON CONFLICT REPLACE -> single row)
    json.loads(client.post("/problem/p1/note", json={"content": "try induction"}).data)
    assert json.loads(client.get("/problem/p1/note").data)["data"]["content"] == "try induction"
    assert database.execute("SELECT COUNT(*) AS c FROM problem_notes")[0]["c"] == 1
    # clear with blank
    cleared = json.loads(client.post("/problem/p1/note",
                                     json={"content": "   "}).data)["data"]
    assert cleared["saved"] is False
    assert database.execute("SELECT COUNT(*) AS c FROM problem_notes")[0]["c"] == 0


def test_note_unknown_problem_404(client, database):
    _setup(client, database)
    assert client.post("/problem/ghost/note",
                       json={"content": "x"}).status_code == 404


def test_note_too_long_400(client, database):
    _setup(client, database)
    assert client.post("/problem/p1/note",
                       json={"content": "x" * (NOTE_MAX_LEN + 1)}).status_code == 400


def test_notes_are_private_per_user(client, database):
    _setup(client, database, login_as="u")
    client.post("/problem/p1/note", json={"content": "secret note by u"})
    # other user sees their own (empty) note, not u's
    client.post('/login', data={'username': 'other', 'password': 'CTFOJadmin'})
    assert json.loads(client.get("/problem/p1/note").data)["data"]["content"] == ""
