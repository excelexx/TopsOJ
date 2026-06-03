"""Feature: problem issue reports (user submit + admin triage)."""

import json

from helpers import USER_PERM
from services.problem_feedback import (
    validate_report_message, ensure_issue_reports_table)

PW_HASH = ("pbkdf2:sha256:150000$XoLKRd3I$2dbdacb6a37de2168298e419c6c54e768d2"
           "42aee475aadf1fa9e6c30aa02997f")  # 'CTFOJadmin'


def _user(database, uid, name, admin=False):
    database.execute(
        "INSERT INTO users (id, username, password, email, verified) "
        "VALUES (?, ?, ?, ?, 1)", uid, name, PW_HASH, f"{name}@e.com")
    if admin:
        database.execute(
            "INSERT INTO user_perms (id, user_id, perm_id) VALUES (?, ?, ?)",
            uid, uid, USER_PERM["ADMIN"])


def _problem(database):
    database.execute(
        "INSERT INTO problems (id, name, point_value, flag) VALUES ('p1','P',5,'f')")
    ensure_issue_reports_table(database)


# --- pure helper -------------------------------------------------------------

def test_validate_report_message():
    assert validate_report_message("  the answer is wrong ") == "the answer is wrong"
    assert validate_report_message("") is None
    assert validate_report_message("   ") is None
    assert validate_report_message(None) is None
    assert validate_report_message("a" * 2001) is None
    assert validate_report_message("a" * 2000) == "a" * 2000


# --- user submission ---------------------------------------------------------

def test_report_requires_login(client, database):
    _user(database, 1, "u")
    _problem(database)
    resp = client.post("/problem/p1/report", json={"message": "wrong"})
    assert resp.status_code in (401, 302)


def test_report_unknown_problem_404(client, database):
    _user(database, 1, "u")
    _problem(database)
    client.post('/login', data={'username': 'u', 'password': 'CTFOJadmin'})
    assert client.post("/problem/ghost/report",
                       json={"message": "x"}).status_code == 404


def test_report_empty_message_400(client, database):
    _user(database, 1, "u")
    _problem(database)
    client.post('/login', data={'username': 'u', 'password': 'CTFOJadmin'})
    assert client.post("/problem/p1/report",
                       json={"message": "   "}).status_code == 400


def test_report_success_then_deduped(client, database):
    _user(database, 1, "u")
    _problem(database)
    client.post('/login', data={'username': 'u', 'password': 'CTFOJadmin'})
    first = json.loads(client.post("/problem/p1/report",
                                   json={"message": "answer is wrong"}).data)
    assert first["data"]["status"] == "reported"
    second = json.loads(client.post("/problem/p1/report",
                                    json={"message": "still wrong"}).data)
    assert second["data"]["status"] == "already_reported"
    assert database.execute(
        "SELECT COUNT(*) AS c FROM problem_issue_reports")[0]["c"] == 1


# --- admin triage ------------------------------------------------------------

def test_admin_list_requires_perm(client, database):
    _user(database, 2, "regular")            # no admin perm
    _problem(database)
    client.post('/login', data={'username': 'regular', 'password': 'CTFOJadmin'})
    assert client.get("/admin/problemreports").status_code in (403, 302)


def test_admin_list_and_resolve(client, database):
    _user(database, 1, "admin", admin=True)
    _problem(database)
    database.execute(
        "INSERT INTO problem_issue_reports (problem_id, user_id, message) "
        "VALUES ('p1', 1, 'broken image')")
    client.post('/login', data={'username': 'admin', 'password': 'CTFOJadmin'})

    listing = json.loads(client.get("/admin/problemreports").data)["data"]
    assert listing["status"] == "open"
    assert len(listing["reports"]) == 1
    report_id = listing["reports"][0]["id"]

    resp = client.post(f"/admin/problemreports/{report_id}/resolved")
    assert resp.status_code == 200
    assert database.execute(
        "SELECT status FROM problem_issue_reports WHERE id=?",
        report_id)[0]["status"] == "resolved"
    # No longer in the open queue.
    assert len(json.loads(
        client.get("/admin/problemreports").data)["data"]["reports"]) == 0


def test_admin_resolve_invalid_status_and_missing(client, database):
    _user(database, 1, "admin", admin=True)
    _problem(database)
    client.post('/login', data={'username': 'admin', 'password': 'CTFOJadmin'})
    assert client.post("/admin/problemreports/1/bogus").status_code == 400
    assert client.post("/admin/problemreports/999/resolved").status_code == 404
