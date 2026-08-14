from datetime import UTC, datetime, timedelta

import pytest
import requests
from werkzeug.security import generate_password_hash

import application
import helpers


class QueryDB:
    def __init__(self, handler=lambda query, args, kwargs: []):
        self.handler = handler
        self.calls = []

    def execute(self, query, *args, **kwargs):
        self.calls.append((query, args, kwargs))
        return self.handler(query, args, kwargs)


def test_datetime_lock_messages_and_streak_schema():
    aware = datetime.now(UTC) + timedelta(hours=1)
    assert helpers._coerce_datetime(aware) is aware
    assert helpers._coerce_datetime("2026-01-01T00:00:00Z").tzinfo is not None
    assert helpers._coerce_datetime("2026-01-01 00:00:00.123") is not None
    assert helpers._coerce_datetime("not-a-date") is None
    assert helpers._coerce_datetime(4) is None
    assert "short period" in helpers.get_submission_lock_message(
        {"lock_type": helpers.NON_MCQ_LOCK_TYPE}
    )
    assert "try again after" in helpers.get_submission_lock_message(
        {"lock_until": aware.isoformat()}
    )

    db = QueryDB(lambda query, args, kwargs: [] if "pragma" in query else [])
    helpers._STREAK_COLUMNS_READY = False
    helpers.ensure_streak_columns(db)
    assert sum(query.startswith("ALTER TABLE") for query, _, _ in db.calls) == 4
    before = len(db.calls)
    helpers.ensure_streak_columns(db)
    assert len(db.calls) == before


def test_refresh_streak_null_and_existing_month():
    today = datetime(2026, 8, 8).date()
    db = QueryDB(
        lambda query, args, kwargs: (
            [{"streak_restores": None, "streak_restore_month": "2026-08"}]
            if query.startswith("SELECT streak_restores")
            else []
        )
    )
    helpers._STREAK_COLUMNS_READY = True
    assert (
        helpers.refresh_streak_restores(db, 1, today) == helpers.STREAK_RESTORES_PER_MONTH
    )


def test_problem_navigation_branches(monkeypatch):
    responses = iter([[{"cp": 1}], [{"cpn": 3}]])
    monkeypatch.setattr(application, "db", QueryDB(lambda *args: next(responses)))
    assert helpers.get_nxt_prev([], "p01") == (False, False, "", "")
    assert helpers.get_nxt_prev([{"id": "p02", "name": "Round Problem 2"}], "p02") == (
        True,
        True,
        "/problem/p03",
        "/problem/p01",
    )


def test_api_key_row_user_id_and_private_access(client, monkeypatch):
    app = client.application
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    fake = QueryDB(lambda query, args, kwargs: [{"id": 7, "apikeycreationdate": now}])
    monkeypatch.setattr(application, "db", fake)
    with app.test_request_context("/", headers={"Authorization": "Bearer key"}):
        assert helpers._valid_api_key_row()["id"] == 7
        assert helpers.get_user_id() == 7
    fake.handler = lambda query, args, kwargs: []
    with app.test_request_context("/", headers={"Authorization": "Bearer key"}):
        assert helpers._valid_api_key_row() is None
    with app.test_request_context("/"):
        assert helpers.get_user_id() is None
    fake.handler = lambda query, args, kwargs: [{"id": 7, "apikeycreationdate": "bad"}]
    with app.test_request_context("/", headers={"Authorization": "Bearer key"}):
        assert helpers._valid_api_key_row() is None

    with app.test_request_context("/"):
        assert helpers.can_view_private_entity(False, 1)
        monkeypatch.setattr(helpers, "check_perm", lambda perms: "EXTRA" in perms)
        assert helpers.can_view_private_entity(True, 1, ["EXTRA"])
        monkeypatch.setattr(helpers, "check_perm", lambda perms: False)
        assert not helpers.can_view_private_entity(True, 1)

    fake.handler = lambda query, args, kwargs: (
        [{"owner_id": 99}] if "owner_id" in query else [{"admin": 1}]
    )
    with app.test_request_context("/"):
        helpers.session["user_id"] = 7
        assert helpers.has_org_perms(1)
    fake.handler = lambda query, args, kwargs: []
    with app.test_request_context("/"):
        helpers.session["user_id"] = 7
        monkeypatch.setattr(helpers, "check_perm", lambda perms: False)
        assert not helpers.has_org_perms(999)


def test_login_decorators_all_outcomes(client, monkeypatch):
    app = client.application
    monkeypatch.setattr(helpers, "render_template", lambda *a, **k: "login-template")
    wrapped = helpers.zen_login_required(lambda: "ok")
    monkeypatch.setattr(helpers, "api_logged_in", lambda: False)
    with app.test_request_context("/api/x"):
        assert wrapped().status_code == 401
    with app.test_request_context("/zen?"):
        result = wrapped()
        assert result == ("login-template", 401)
    monkeypatch.setattr(helpers, "api_logged_in", lambda: True)
    with app.test_request_context("/zen"):
        assert wrapped() == "ok"

    org_wrapped = helpers.org_admin_required(lambda org_id=None: "ok")
    with app.test_request_context("/org/1"):
        helpers.request.view_args = {"org_id": 1}
        assert org_wrapped(org_id=1).status_code == 302
    with app.test_request_context("/org/1"):
        helpers.request.view_args = {"org_id": 1}
        helpers.session["user_id"] = 1
        monkeypatch.setattr(helpers, "has_org_perms", lambda oid: False)
        assert org_wrapped(org_id=1).status_code == 302
        monkeypatch.setattr(helpers, "has_org_perms", lambda oid: True)
        assert org_wrapped(org_id=1) == "ok"

    contest_wrapped = helpers.cadmin_perm_required(["ADMIN"])(
        lambda contest_id=None: "ok"
    )
    with app.test_request_context("/contest/c"):
        helpers.request.view_args = {"contest_id": "c"}
        assert contest_wrapped(contest_id="c").status_code == 302
    with app.test_request_context("/contest/c"):
        helpers.request.view_args = {"contest_id": "c"}
        helpers.session["user_id"] = 1
        monkeypatch.setattr(helpers, "check_perm", lambda perms: False)
        monkeypatch.setattr(helpers, "has_contest_perms", lambda cid: False)
        assert contest_wrapped(contest_id="c").status_code == 302
        monkeypatch.setattr(helpers, "has_contest_perms", lambda cid: True)
        assert contest_wrapped(contest_id="c") == "ok"


def test_email_file_org_and_captcha_paths(client, tmp_path, monkeypatch):
    app = client.application
    sent = []
    monkeypatch.setattr(application.mail, "send", lambda message: sent.append(message))
    with app.app_context():
        assert helpers.send_email("s", "from@x", ["to@x"], "body") is True
    monkeypatch.setattr(
        application.mail,
        "send",
        lambda message: (_ for _ in ()).throw(RuntimeError("smtp")),
    )
    with app.app_context():
        assert helpers.send_email("s", "from@x", ["to@x"], "body") is False

    missing = tmp_path / "missing"
    with pytest.raises(FileNotFoundError):
        helpers.read_file(missing)
    assert helpers.read_file(missing, "fallback") == "fallback"

    monkeypatch.setattr(application, "db", QueryDB(lambda *args: [{"ok": 1}]))
    assert helpers.is_org_member(1, 2)

    with app.test_request_context("/"):
        assert not helpers.check_captcha("s", "", "k")

        class Response:
            def raise_for_status(self):
                return None

            def json(self):
                return {"success": False}

        monkeypatch.setattr(helpers.requests, "post", lambda *a, **k: Response())
        assert not helpers.check_captcha("s", "r", "k")
        Response.json = lambda self: {"success": True}
        assert helpers.check_captcha("s", "r", "k")
        monkeypatch.setattr(
            helpers.requests,
            "post",
            lambda *a, **k: (_ for _ in ()).throw(requests.Timeout()),
        )
        assert not helpers.check_captcha("s", "r", "k")


def test_login_registration_rejudge_debug_and_bits(client, monkeypatch, tmp_path):
    app = client.application
    good_hash = generate_password_hash("password")
    with app.test_request_context("/", method="POST", data={"password": "password"}):
        assert helpers.api_login_chk([])[1] == 401
        assert (
            helpers.api_login_chk(
                [
                    {
                        "password": good_hash,
                        "banned": 1,
                        "id": 1,
                        "username": "u",
                        "verified": 1,
                    }
                ]
            )[1]
            == 403
        )
        assert (
            helpers.api_login_chk(
                [
                    {
                        "password": good_hash,
                        "banned": 0,
                        "id": 1,
                        "username": "u",
                        "verified": 0,
                    }
                ]
            )[1]
            == 403
        )
        assert helpers.api_login_chk(
            [
                {
                    "password": good_hash,
                    "banned": 0,
                    "id": 1,
                    "username": "u",
                    "verified": 1,
                }
            ]
        ) == ("login success", 0)
    with app.test_request_context("/"):
        assert helpers.register_chk("user", "password", "password", "") == 400
        assert helpers.register_chk("user", "password", "password", "bad@host") == 400

    # Only the contest_problems lookup yields a row: rejudge also runs a
    # SELECT DISTINCT over submissions now, and answering that with the
    # point_value row would hand it a dict with no "submitted" key.
    db = QueryDB(
        lambda query, args, kwargs: (
            [{"point_value": 5, "score_users": -1, "score_max": 10}]
            if query.startswith("SELECT * FROM contest_problems")
            else []
        )
    )
    monkeypatch.setattr(application, "db", db)
    helpers.rejudge_contest_problem("c", "p", "flag")
    assert any("points=points+:points" in query for query, _, _ in db.calls)
    target = tmp_path / "debug.txt"
    monkeypatch.setattr(
        helpers, "write_file", lambda name, value: target.write_text(value)
    )
    helpers.debug({"x": 1})
    assert "x" in target.read_text()

    bits = helpers.bit_array()
    with pytest.raises(IndexError):
        bits[-1]
    with pytest.raises(IndexError):
        bits[21] = 1
    bits[2] = 1
    assert bits[2] == 1
    bits[2] = 0
    bits.one()
    assert bits[0] == 1
    bits.zero()
    assert bits[0] == 0


def test_api_login_wrong_password_logs(client):
    row = {
        "password": generate_password_hash("right-password"),
        "banned": 0,
        "id": 1,
        "username": "u",
        "verified": 1,
    }
    with client.application.test_request_context(
        "/", method="POST", data={"password": "wrong-password"}
    ):
        assert helpers.api_login_chk([row])[1] == 401


def _seed_submission_case(database, uid, pid, *, streak=0, last_date=None, restores=2):
    month = datetime.now(UTC).strftime("%Y-%m")
    database.execute(
        "INSERT INTO users (id,username,password,email,verified,streak,streak_last_date,streak_restores,streak_restore_month) "
        "VALUES (?,?, 'x', ?,1,?,?,?,?)",
        uid,
        f"u{uid}",
        f"u{uid}@x.com",
        streak,
        last_date,
        restores,
        month,
    )
    database.execute(
        "INSERT INTO problems (id,name,point_value,flag,draft,private) VALUES (?,?,5,'right',0,0)",
        pid,
        pid,
    )
    return [
        {
            "id": pid,
            "point_value": 5,
            "flag": "right",
            "mcq": 0,
            "contest_problem": 0,
            "problem_type": "standard",
        }
    ]


def test_non_mcq_existing_expired_and_rate_locks(client, database):
    app = client.application
    helpers._STREAK_COLUMNS_READY = True
    helpers._SUBMISSION_LOCKS_READY = False
    with app.test_request_context("/"):
        data = _seed_submission_case(database, 100, "lock-active")
        helpers.ensure_submission_locks_table(database)
        database.execute(
            "INSERT INTO submission_locks (user_id,problem_id,lock_type,lock_until) VALUES (100,'lock-active',?,?)",
            helpers.NON_MCQ_LOCK_TYPE,
            (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
        )
        correct, locked, _ = helpers.record_problem_submission(
            data, 100, "lock-active", "wrong"
        )
        assert not correct and locked

        expired = _seed_submission_case(database, 101, "lock-expired")
        database.execute(
            "INSERT INTO submission_locks (user_id,problem_id,lock_type,lock_until) VALUES (101,'lock-expired',?,?)",
            helpers.NON_MCQ_LOCK_TYPE,
            (datetime.now(UTC) - timedelta(hours=1)).isoformat(),
        )
        assert (
            helpers.record_problem_submission(expired, 101, "lock-expired", "wrong")[1]
            is False
        )

        limited = _seed_submission_case(database, 102, "rate-limited")
        for _ in range(7):
            database.execute(
                "INSERT INTO submissions (date,user_id,problem_id,correct,submitted) VALUES (datetime('now'),102,'rate-limited',0,'wrong')"
            )
        result = helpers.record_problem_submission(limited, 102, "rate-limited", "wrong")
        assert result[1] and result[2]["lock_type"] == helpers.NON_MCQ_LOCK_TYPE


@pytest.mark.parametrize(
    "uid,pid,streak,days_ago,restores,expected_key",
    [
        (110, "same-day", 4, 0, 2, "new_streak"),
        (111, "next-day", 4, 1, 2, "streak_added"),
        (112, "restore", 4, 3, 2, "new_streak"),
        (113, "broken", 4, 3, 0, "streak_broken"),
    ],
)
def test_submission_streak_date_transitions(
    client, database, monkeypatch, uid, pid, streak, days_ago, restores, expected_key
):
    today = datetime.now(UTC).date()
    data = _seed_submission_case(
        database,
        uid,
        pid,
        streak=streak,
        last_date=(today - timedelta(days=days_ago)).isoformat(),
        restores=restores,
    )
    if uid == 112:
        monkeypatch.setattr(helpers, "STREAK_GRACE_END", today - timedelta(days=1))
    if uid == 113:
        monkeypatch.setattr(helpers, "STREAK_GRACE_END", today - timedelta(days=1))
    helpers._STREAK_COLUMNS_READY = True
    helpers._SUBMISSION_LOCKS_READY = False
    with client.application.test_request_context("/"):
        correct, locked, returned = helpers.record_problem_submission(
            data, uid, pid, "right"
        )
    assert correct and not locked
    assert expected_key in returned
    if uid == 111:
        assert returned["streak_added"]
    if uid == 113:
        assert returned["streak_broken"]


def test_submission_grace_and_no_date_existing_streak(client, database, monkeypatch):
    today = datetime.now(UTC).date()
    monkeypatch.setattr(helpers, "STREAK_GRACE_END", today + timedelta(days=1))
    helpers._STREAK_COLUMNS_READY = True
    helpers._SUBMISSION_LOCKS_READY = False
    with client.application.test_request_context("/"):
        grace = _seed_submission_case(
            database,
            120,
            "grace",
            streak=2,
            last_date=(today - timedelta(days=3)).isoformat(),
            restores=0,
        )
        assert helpers.record_problem_submission(grace, 120, "grace", "right")[2][
            "streak_added"
        ]
        existing = _seed_submission_case(
            database, 121, "no-date", streak=3, last_date=None
        )
        returned = helpers.record_problem_submission(existing, 121, "no-date", "right")[2]
        assert returned["new_streak"] == 3
