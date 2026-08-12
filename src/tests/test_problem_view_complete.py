import json
import os
import zipfile
from io import BytesIO

from helpers import USER_PERM
import views.problem as problem_views


def _user(database, uid=1, username="user", *, team=0):
    problem_views.ensure_problem_notes_table(database)
    database.execute(
        "INSERT INTO users (id, username, password, email, verified, team_account) "
        "VALUES (?, ?, 'pw', ?, 1, ?)", uid, username, f"{username}@x.test", team)


def _session(client, uid=1, username="user", perms=()):
    with client.session_transaction() as session:
        session["user_id"] = uid
        session["username"] = username
        session["perms"] = set(perms)


def _problem(database, pid="p1", *, draft=0, private=0, private_org=0,
             flag="42", points=5):
    database.execute(
        "INSERT INTO problems (id, name, point_value, category, flag, draft, private, private_org) "
        "VALUES (?, ?, ?, 'Test', ?, ?, ?, ?)",
        pid, pid.upper(), points, flag, draft, private, private_org)
    directory = os.path.join("metadata", "problems", pid)
    os.makedirs(directory, exist_ok=True)
    for filename in ("description.md", "description.html", "hints.md", "hints.html",
                     "editorial.md", "editorial.html"):
        with open(os.path.join(directory, filename), "w", encoding="utf-8") as handle:
            handle.write("content")


def _admin_session(client):
    _session(client, perms=(USER_PERM["ADMIN"],))


def test_problem_list_navigation_and_visibility(client, database):
    _user(database)
    for pid in ("a", "b", "c"):
        _problem(database, pid)
    database.execute(
        "INSERT INTO organizations (id, name, owner_id, private) VALUES (7, 'Private', 99, 1)")
    database.execute("INSERT INTO problem_list (id, name, org_id) VALUES (8, 'List', 7)")
    for pid in ("a", "b", "c"):
        database.execute("INSERT INTO problem_in_list (pid, list_id) VALUES (?, 8)", pid)
    _session(client)

    # An outsider may view the public problem, but the private list context is discarded.
    assert client.get("/problem/b?plist=8").status_code == 200
    database.execute("INSERT INTO organization_members (org_id, user_id) VALUES (7, 1)")
    response = client.get("/problem/b?plist=8")
    assert response.status_code == 200
    assert b"A" in response.data and b"C" in response.data

    assert client.get("/problem/b?plist=999").status_code == 200
    database.execute("DELETE FROM problem_in_list WHERE pid='b'")
    assert client.get("/problem/b?plist=8").status_code == 200


def test_problem_submission_rejection_and_result_branches(client, database, monkeypatch):
    _problem(database)
    assert client.post("/problem/p1", data={"answer": "42"}).status_code == 400

    _user(database, team=1)
    _session(client)
    assert client.post("/problem/p1", data={"answer": "42"}).status_code == 400
    database.execute("UPDATE users SET team_account=0 WHERE id=1")
    _session(client)
    assert client.post("/problem/p1", data={}).status_code == 400
    assert client.post("/problem/p1", data={"answer": "bad\x01answer"}).status_code == 400

    monkeypatch.setattr(
        problem_views, "record_problem_submission",
        lambda *args: (False, True, {"lock_type": "daily", "locked_until": "later"}))
    assert client.post("/problem/p1", data={"answer": "41"}).status_code == 200
    monkeypatch.setattr(
        problem_views, "record_problem_submission",
        lambda *args: (True, False, {"points_awarded": 5}))
    assert client.post("/problem/p1", data={"answer": "42"}).status_code == 200


def test_problem_publish_bookmark_feedback_and_editorial_denials(client, database):
    _user(database)
    _admin_session(client)
    assert client.post("/problem/missing/publish").status_code == 404
    assert client.get("/problem/missing/editorial").status_code == 404
    assert client.get("/problem/missing/edit").status_code == 404
    assert client.post("/problem/missing/editeditorial").status_code == 404
    assert client.post("/problem/missing/delete").status_code == 404
    assert client.get("/problem/missing/download").status_code == 404

    _problem(database, "secret", private=1, private_org=7)
    # Remove site permission while retaining a logged-in session.
    _session(client, perms=())
    assert client.get("/problem/secret").status_code == 302
    assert client.get("/problem/secret/editorial").status_code == 302
    _admin_session(client)
    assert client.post("/problem/secret/publish").status_code == 302

    _session(client, perms=())
    assert client.post("/problem/nope/bookmark").status_code == 302
    assert client.get("/problem/nope/difficulty").status_code == 404
    assert client.get("/problem/nope/upvotes").status_code == 404
    assert client.get("/problem/nope/stats").status_code == 404
    _problem(database, "draft", draft=1)
    assert client.get("/problem/draft/difficulty").status_code == 404
    assert client.get("/problem/draft/upvote").status_code == 404

    database.execute(
        "INSERT INTO problem_notes (problem_id, user_id, content) "
        "VALUES ('secret', 1, ?)", "x" * 250)
    notes = client.get("/problem/notes/mine")
    assert notes.status_code == 200
    assert notes.get_json()["data"]["notes"] == []


def test_problem_edit_validation_rejudge_and_tag_changes(client, database):
    _user(database)
    _problem(database)
    database.execute("INSERT INTO tags (id, name) VALUES (1, 'old'), (2, 'keep')")
    database.execute("INSERT INTO problem_tags (tag_id, problem_id) VALUES (1, 'p1'), (2, 'p1')")
    database.execute(
        "INSERT INTO submissions (id, user_id, problem_id, submitted, correct) "
        "VALUES (1, 1, 'p1', '99', 1)")
    database.execute("INSERT INTO problem_solved (user_id, problem_id) VALUES (1, 'p1')")
    _admin_session(client)

    base = {
        "name": "Edited", "description_md": "description",
        "description_html": "<p>description</p>", "hints_md": "",
        "hints_html": "", "category": "Test", "point_value": "7",
    }
    assert client.post("/problem/p1/edit", data={**base, "name": ""}).status_code == 400
    assert client.post(
        "/problem/p1/edit", data={**base, "answer": "bad\x01answer"}).status_code == 400
    response = client.post("/problem/p1/edit", data={
        **base, "answer": "99", "rejudge": "1",
        "taglist[]": json.dumps(["keep", "new"]),
    })
    assert response.status_code == 302
    assert database.execute(
        "SELECT name FROM tags WHERE name='new'")
    assert database.execute(
        "SELECT * FROM problem_tags WHERE problem_id='p1' AND tag_id=1") == []
    assert client.get("/problem/p1/edit").status_code == 200
    # Omitting an answer preserves the existing flag.
    assert client.post(
        "/problem/p1/edit", data={**base, "taglist[]": json.dumps(["keep"])})
    assert database.execute("SELECT flag FROM problems WHERE id='p1'")[0]["flag"] == "99"


def test_problem_editorial_delete_and_download_private_guards(client, database):
    _user(database)
    _problem(database, "p1")
    _admin_session(client)
    assert client.get("/problem/p1/editeditorial").status_code == 200
    assert client.post(
        "/problem/p1/editeditorial",
        data={"editorial_md": "", "editorial_html": ""}).status_code == 400
    assert client.post(
        "/problem/p1/editeditorial",
        data={"editorial_md": "md", "editorial_html": "<p>html</p>"}).status_code == 302

    response = client.get("/problem/p1/download")
    assert response.status_code == 200
    archive = zipfile.ZipFile(BytesIO(response.data))
    assert "description.md" in archive.namelist()

    _problem(database, "blocked", private=1, private_org=9)
    _session(client, perms=())
    assert client.get("/problem/blocked/download").status_code in (302, 403)
    assert client.post("/problem/blocked/delete").status_code in (302, 403)

    _admin_session(client)
    assert client.post("/problem/p1/delete").status_code == 302
    assert database.execute("SELECT id FROM problems WHERE id='p1'") == []


def test_problem_manager_reaches_private_route_guards(client, database):
    _user(database)
    _problem(database, "private", private=1, private_org=77)
    _session(client, perms=(USER_PERM["PROBLEM_MANAGER"],))

    assert client.post("/problem/private/publish").status_code == 302
    assert client.get("/problem/private/edit").status_code == 302
    assert client.get("/problem/private/editeditorial").status_code == 302
    assert client.post("/problem/private/delete").status_code == 302
    assert client.get("/problem/private/download").status_code == 404
