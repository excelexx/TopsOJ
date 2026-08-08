import json
from pathlib import Path

import pytest
from werkzeug.security import generate_password_hash

from views import organization as view


PW_HASH = ("pbkdf2:sha256:150000$XoLKRd3I$2dbdacb6a37de2168298e419c6c54e768d2"
           "42aee475aadf1fa9e6c30aa02997f")


@pytest.fixture
def organization_env(database, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for uid, name, admin in ((1, "owner", 1), (2, "member", 0), (3, "outsider", 0), (4, "newowner", 0)):
        database.execute(
            "INSERT INTO users(id,username,password,email,verified,admin,total_points) VALUES (?,?,?,?,1,?,?)",
            uid, name, PW_HASH, f"{name}@x.com", admin, 100 - uid)
    database.execute("INSERT INTO user_perms(user_id,perm_id) VALUES (1,1)")
    database.execute(
        "INSERT INTO organizations(id,name,owner_id,private,join_code) VALUES (1,'Club',1,1,?)",
        generate_password_hash("join-password"))
    for uid, admin in ((1, 1), (2, 0), (4, 0)):
        database.execute(
            "INSERT INTO organization_members(org_id,user_id,admin) VALUES (1,?,?)", uid, admin)
    root = Path("metadata/organizations")
    root.mkdir(parents=True)
    (root / "1.md").write_text("Club", encoding="utf-8")
    (root / "1.html").write_text("<p>Club</p>", encoding="utf-8")
    return tmp_path


def login(client, username="owner"):
    client.post("/login", data={"username": username, "password": "CTFOJadmin"})


def test_organization_pages_and_missing_routes(client, database, organization_env):
    assert client.get("/organization/999").status_code == 404
    assert client.get("/organization/999/members").status_code == 404
    login(client)
    assert client.get("/organization/1").status_code == 200
    assert client.get("/organization/1/members").status_code == 200
    assert client.get("/organization/1/dashboard").status_code == 200
    assert client.get("/organization/1/createproblemlist").status_code == 200


def test_member_remove_admin_and_transfer_flows(client, database, organization_env):
    login(client)
    base = "/organization/1/members"
    assert client.post(base + "/remove", data={}).status_code == 302
    assert client.post(base + "/remove", data={"user_id": "3"}).status_code == 302
    assert client.post(base + "/remove", data={"user_id": "1"}).status_code == 302
    assert client.post(base + "/setadmin", data={}).status_code == 302
    assert client.post(base + "/setadmin", data={"user_id": "3"}).status_code == 302
    assert client.post(base + "/setadmin", data={"user_id": "1"}).status_code == 302
    assert client.post(base + "/setadmin", data={"user_id": "2"}).status_code == 302
    assert database.execute(
        "SELECT admin FROM organization_members WHERE org_id=1 AND user_id=2")[0]["admin"] == 1
    assert client.post(base + "/remove", data={"user_id": "2"}).status_code == 302

    assert client.post(base + "/transfer", data={}).status_code == 302
    assert client.post(base + "/transfer", data={"user_id": "3"}).status_code == 302
    assert client.post(base + "/transfer", data={"user_id": "1"}).status_code == 302
    assert client.post(base + "/transfer", data={"user_id": "4"}).status_code == 302
    assert database.execute("SELECT owner_id FROM organizations WHERE id=1")[0]["owner_id"] == 4


def test_problem_list_full_flow_and_guards(client, database, organization_env):
    login(client)
    assert client.post("/organization/1/addplist", data="", content_type="application/json").status_code == 200
    assert client.post("/organization/1/addplist", json={}).status_code == 200
    assert client.post("/organization/1/addplist", json={"name": "Set A"}).status_code == 200
    list_id = database.execute("SELECT id FROM problem_list WHERE name='Set A'")[0]["id"]
    assert client.get("/organization/addproblemtolist/999").status_code == 302
    assert client.get(f"/organization/addproblemtolist/{list_id}").status_code == 200
    database.execute(
        "INSERT INTO problems(id,name,point_value,flag,draft,private) VALUES ('p1','Problem',5,'x',0,0)")
    endpoint = f"/organization/problemtolist/{list_id}"
    assert client.post(endpoint, data="", content_type="application/json").status_code == 200
    assert client.post(endpoint, json={"id": "missing"}).status_code == 200
    assert client.post(endpoint, json={"id": "p1"}).status_code == 200
    assert client.post(endpoint, json={"id": "p1"}).status_code == 200
    assert client.get(f"/organization/problemlist/{list_id}").status_code == 200
    assert client.get(f"/organization/problemlist/{list_id}/leaderboard").status_code == 200
    assert client.get("/organization/problemlist/999").status_code == 302
    assert client.get("/organization/problemlist/999/leaderboard").status_code == 302
    assert client.get("/organization/problemlist/not-an-int").status_code == 302
    assert client.get("/organization/problemlist/not-an-int/leaderboard").status_code == 302
    assert client.get(f"/organization/problemlist/delete/999/1").status_code == 302
    assert client.get(f"/organization/problemlist/delete/{list_id}/999").status_code == 302
    assert client.get(f"/organization/problemlist/delete/{list_id}/1").status_code == 302


def test_problem_list_permissions_private_visibility_and_missing_orgs(
        client, database, organization_env, monkeypatch):
    login(client)
    for suffix in ("members/remove", "members/setadmin", "members/transfer", "dashboard", "createproblemlist"):
        method = client.post if "members/" in suffix else client.get
        assert method(f"/organization/999/{suffix}").status_code in (302, 404)
    assert client.post("/organization/999/addplist", json={"name": "x"}).status_code == 200

    database.execute("INSERT INTO problem_list(org_id,name) VALUES (1,'Private Set')")
    list_id = database.execute("SELECT id FROM problem_list WHERE name='Private Set'")[0]["id"]
    client.get("/logout")
    login(client, "outsider")
    assert client.get(f"/organization/addproblemtolist/{list_id}").status_code == 302
    assert client.get(f"/organization/problemlist/{list_id}").status_code == 302
    assert client.get(f"/organization/problemlist/{list_id}/leaderboard").status_code == 302
    assert client.post(f"/organization/problemtolist/999", json={"id": "x"}).status_code == 200

    monkeypatch.setattr(view, "db", type("BadDB", (), {"execute": lambda *a, **k: (_ for _ in ()).throw(RuntimeError("db"))})())
    assert client.post(f"/organization/problemtolist/{list_id}", json={"id": "x"}).status_code == 400


def test_add_problem_list_database_error(client, organization_env, monkeypatch):
    login(client)
    bad_db = type("BadDB", (), {
        "execute": lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("db"))
    })()
    monkeypatch.setattr(view, "db", bad_db)
    assert client.post("/organization/1/addplist", json={"name": "x"}).status_code == 400


def test_public_private_join_and_leave_paths(client, database, organization_env):
    login(client, "outsider")
    assert client.get("/organization/999/join").status_code == 404
    assert client.get("/organization/999/joinprivate").status_code == 404
    assert client.post("/organization/999/leave").status_code == 404
    assert client.get("/organization/1/join").status_code == 302
    assert client.get("/organization/1/joinprivate").status_code == 200
    assert client.post("/organization/1/joinprivate", data={}).status_code == 400
    assert client.post("/organization/1/joinprivate", data={"password": "wrong"}).status_code == 400
    assert client.post("/organization/1/joinprivate", data={"password": "join-password"}).status_code == 302
    assert client.post("/organization/1/joinprivate", data={"password": "join-password"}).status_code == 302
    assert client.post("/organization/1/leave").status_code == 302
    assert client.post("/organization/1/leave").status_code == 302

    database.execute("UPDATE organizations SET private=0 WHERE id=1")
    assert client.get("/organization/1/joinprivate").status_code == 302
    assert client.get("/organization/1/join").status_code == 302
    assert client.get("/organization/1/join").status_code == 302


def test_edit_create_problem_and_contest(client, database, organization_env, monkeypatch):
    login(client)
    assert client.get("/organization/999/edit").status_code == 302
    assert client.get("/organization/1/edit").status_code == 200
    assert client.post("/organization/1/edit", data={"name": "", "description_md": "x"}).status_code == 400
    assert client.post("/organization/1/edit", data={"name": "Club", "description_md": ""}).status_code == 400
    assert client.post("/organization/1/edit", data={
        "name": "Renamed", "description_md": "Description", "description_html": "<p>Description</p>"}).status_code == 302

    assert client.get("/organization/1/createproblem").status_code == 200
    monkeypatch.setattr(view, "add_problem_into_pdatabase", lambda pid: None)
    form = {
        "id": "p2", "name": "Org Problem", "description_md": "Statement",
        "description_html": "<p>Statement</p>", "hints_md": "Hint",
        "hints_html": "<p>Hint</p>", "point_value": "5", "answer": "42",
        "taglist[]": json.dumps(["algebra"]),
    }
    assert client.post("/organization/1/createproblem", data={}).status_code == 400
    bad_id = dict(form, id="bad id")
    assert client.post("/organization/1/createproblem", data=bad_id).status_code == 400
    bad_answer = dict(form, answer="\n")
    assert client.post("/organization/1/createproblem", data=bad_answer).status_code == 400
    no_hint = dict(form, hints_md="", hints_html="")
    assert client.post("/organization/1/createproblem", data=no_hint).status_code == 302
    form["id"] = "p3"
    form["name"] = "Org Problem 3"
    assert client.post("/organization/1/createproblem", data=form).status_code == 302
    assert database.execute("SELECT private_org FROM problems WHERE id='org-1-p3'")[0]["private_org"] == 1
    assert client.post("/organization/1/createproblem", data=form).status_code == 400

    assert client.get("/organization/1/createcontest").status_code == 200
    contest_form = {
        "contest_id": "c1", "contest_name": "Org Contest", "scoreboard_key": "k",
        "start": "2026-01-01T00:00:00.000Z", "end": "2026-01-02T00:00:00.000Z",
        "description_md": "Contest", "description_html": "<p>Contest</p>",
        "submission_limit": "5", "standard": "on", "show_verdicts": "on",
    }
    assert client.post("/organization/1/createcontest", data={}).status_code == 400
    malformed_date = dict(contest_form, contest_id="baddate", start="not-a-date")
    assert client.post("/organization/1/createcontest", data=malformed_date).status_code == 400
    backwards = dict(contest_form, contest_id="back", end="2025-01-01T00:00:00.000Z")
    assert client.post("/organization/1/createcontest", data=backwards).status_code == 400
    bad_limit = dict(contest_form, contest_id="badlimit", submission_limit="nope")
    assert client.post("/organization/1/createcontest", data=bad_limit).status_code == 400
    zero_limit = dict(contest_form, contest_id="zero", submission_limit="0")
    assert client.post("/organization/1/createcontest", data=zero_limit).status_code == 400
    no_description = dict(contest_form, contest_id="nodesc", description_md="")
    assert client.post("/organization/1/createcontest", data=no_description).status_code == 400
    guts = dict(contest_form, contest_id="guts", contest_name="Org Guts Contest",
                standard="", submission_limit="", use_window_timer="on", window_time="600")
    assert client.post("/organization/1/createcontest", data=guts).status_code == 302
    assert client.post("/organization/1/createcontest", data=contest_form).status_code == 302
    assert database.execute("SELECT private_org FROM contests WHERE id='org-1-c1'")[0]["private_org"] == 1
    assert client.post("/organization/1/createcontest", data=contest_form).status_code == 409


def test_password_reset_and_delete(client, database, organization_env, monkeypatch):
    login(client)
    assert client.get("/organization/1/changepassword").status_code == 200
    assert client.post("/organization/1/changepassword", data={"current-password": "bad"}).status_code == 400
    assert client.post("/organization/1/changepassword", data={
        "current-password": "join-password", "password": "short"}).status_code == 400
    assert client.post("/organization/1/changepassword", data={
        "current-password": "join-password", "password": "12345678"}).status_code == 400
    assert client.post("/organization/1/changepassword", data={
        "current-password": "join-password", "password": "better-password"}).status_code == 302
    monkeypatch.setattr(view, "generate_password", lambda: "random-password")
    assert client.post("/organization/1/resetpass").status_code == 302
    database.execute("INSERT INTO problem_list(org_id,name) VALUES (1,'Delete Me')")
    assert client.get("/organization/1/delete").status_code == 200
    assert client.post("/organization/1/delete").status_code == 302
    assert database.execute("SELECT * FROM organizations WHERE id=1") == []


def test_public_content_and_missing_password_delete_routes(client, database, organization_env):
    login(client)
    for path, method in (("createproblem", client.get), ("createcontest", client.get),
                         ("changepassword", client.get), ("resetpass", client.post)):
        assert method(f"/organization/999/{path}").status_code in (302, 404)
    assert client.get("/organization/999/delete").status_code == 404
    database.execute("UPDATE organizations SET private=0 WHERE id=1")
    assert client.get("/organization/1/createproblem").status_code == 302
    assert client.get("/organization/1/createcontest").status_code == 302
    assert client.get("/organization/1/changepassword").status_code == 302
    assert client.post("/organization/1/resetpass").status_code == 302


def test_keyword_index_wrapper(monkeypatch):
    calls = []
    monkeypatch.setattr(view, "index_problem_keywords", lambda db, pid: calls.append((db, pid)))
    view.add_problem_into_pdatabase("p")
    assert calls[0][1] == "p"
