from flask import session

from application import app
from helpers import USER_PERM, record_problem_submission


def _ensure_submission_columns(database):
    columns = {row["name"] for row in database.execute("SELECT name FROM pragma_table_info('submissions')")}
    if "mobile" not in columns:
        database.execute("ALTER TABLE submissions ADD COLUMN mobile boolean NOT NULL DEFAULT(0)")
    if "zen" not in columns:
        database.execute("ALTER TABLE submissions ADD COLUMN zen boolean NOT NULL DEFAULT(0)")


def _seed_user_and_problem(database):
    database.execute(
        ("INSERT INTO users (id, username, password, email, join_date, banned, verified, twofa, api, "
         "total_points, contests_completed, problems_solved, team_account) "
         "VALUES (1, 'user', 'hash', 'user@example.com', datetime('now'), 0, 1, 0, NULL, 0, 0, 0, 0)")
    )
    database.execute(
        ("INSERT INTO problems (id, name, point_value, category, flag, draft, flag_hint, instanced) "
         "VALUES ('mcq-prob', 'MCQ', 10, 'math', 'A', 0, '', 0)")
    )


def test_mcq_lock_after_two_recent_incorrect_submissions(database):
    _ensure_submission_columns(database)
    _seed_user_and_problem(database)
    database.execute(
        ("INSERT INTO submissions (date, user_id, problem_id, correct, submitted, mobile, zen) "
         "VALUES (datetime('now', '-2 hours'), 1, 'mcq-prob', 0, 'B', 0, 0)")
    )
    database.execute(
        ("INSERT INTO submissions (date, user_id, problem_id, correct, submitted, mobile, zen) "
         "VALUES (datetime('now', '-1 hours'), 1, 'mcq-prob', 0, 'C', 0, 0)")
    )

    data = database.execute("SELECT * FROM problems WHERE id='mcq-prob'")
    with app.test_request_context("/problem/mcq-prob", method="POST"):
        session["perms"] = set()
        check, returned = record_problem_submission(data, 1, "mcq-prob", "D")

    assert check is False
    assert returned["locked"] is True
    assert returned["lock_type"] == "mcq_incorrect_limit"
    assert returned["lock_until"]


def test_mcq_lock_expires_after_window(database):
    _ensure_submission_columns(database)
    _seed_user_and_problem(database)
    database.execute(
        ("INSERT INTO submissions (date, user_id, problem_id, correct, submitted, mobile, zen) "
         "VALUES (datetime('now', '-26 hours'), 1, 'mcq-prob', 0, 'B', 0, 0)")
    )
    database.execute(
        ("INSERT INTO submissions (date, user_id, problem_id, correct, submitted, mobile, zen) "
         "VALUES (datetime('now', '-25 hours'), 1, 'mcq-prob', 0, 'C', 0, 0)")
    )

    data = database.execute("SELECT * FROM problems WHERE id='mcq-prob'")
    with app.test_request_context("/problem/mcq-prob", method="POST"):
        session["perms"] = set()
        check, returned = record_problem_submission(data, 1, "mcq-prob", "D")

    assert check is False
    assert "locked" not in returned


def test_privileged_user_bypasses_mcq_lock(database):
    _ensure_submission_columns(database)
    _seed_user_and_problem(database)
    database.execute(
        ("INSERT INTO submissions (date, user_id, problem_id, correct, submitted, mobile, zen) "
         "VALUES (datetime('now', '-2 hours'), 1, 'mcq-prob', 0, 'B', 0, 0)")
    )
    database.execute(
        ("INSERT INTO submissions (date, user_id, problem_id, correct, submitted, mobile, zen) "
         "VALUES (datetime('now', '-1 hours'), 1, 'mcq-prob', 0, 'C', 0, 0)")
    )

    data = database.execute("SELECT * FROM problems WHERE id='mcq-prob'")
    with app.test_request_context("/problem/mcq-prob", method="POST"):
        session["perms"] = {USER_PERM["ADMIN"]}
        check, returned = record_problem_submission(data, 1, "mcq-prob", "D")

    assert check is False
    assert "locked" not in returned
