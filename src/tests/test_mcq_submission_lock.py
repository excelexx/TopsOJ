from flask import session

from application import app
from helpers import (MCQ_LOCK_TYPE, USER_PERM, ensure_submission_locks_table,
                     record_problem_submission)

USER_ID = 1
PROBLEM_ID = "mcq-prob"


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
         "VALUES (:uid, 'user', 'hash', 'user@example.com', datetime('now'), 0, 1, 0, NULL, 0, 0, 0, 0)"),
        uid=USER_ID,
    )
    database.execute(
        ("INSERT INTO problems (id, name, point_value, category, flag, draft, flag_hint, "
         "instanced, contest_problem) "
         "VALUES (:pid, 'MCQ', 10, 'math', 'A', 0, '', 0, 1)"),
        pid=PROBLEM_ID,
    )


def test_mcq_lock_after_two_recent_incorrect_submissions(database):
    _ensure_submission_columns(database)
    _seed_user_and_problem(database)
    database.execute(
        ("INSERT INTO submissions (date, user_id, problem_id, correct, submitted, mobile, zen) "
         "VALUES (datetime('now', '-2 hours'), :uid, :pid, 0, 'B', 0, 0)"),
        uid=USER_ID,
        pid=PROBLEM_ID,
    )
    database.execute(
        ("INSERT INTO submissions (date, user_id, problem_id, correct, submitted, mobile, zen) "
         "VALUES (datetime('now', '-1 hours'), :uid, :pid, 0, 'C', 0, 0)"),
        uid=USER_ID,
        pid=PROBLEM_ID,
    )

    data = database.execute("SELECT * FROM problems WHERE id=:pid", pid=PROBLEM_ID)
    with app.test_request_context(f"/problem/{PROBLEM_ID}", method="POST"):
        session["perms"] = set()
        check, locked, returned = record_problem_submission(data, USER_ID, PROBLEM_ID, "D")

    assert check is False
    assert locked is True
    assert returned["lock_type"] == MCQ_LOCK_TYPE
    assert returned["lock_until"]


def test_spacing_guesses_outside_window_does_not_bypass_lock(database):
    _ensure_submission_columns(database)
    _seed_user_and_problem(database)
    database.execute(
        ("INSERT INTO submissions (date, user_id, problem_id, correct, submitted, mobile, zen) "
         "VALUES (datetime('now', '-26 hours'), :uid, :pid, 0, 'B', 0, 0)"),
        uid=USER_ID,
        pid=PROBLEM_ID,
    )
    database.execute(
        ("INSERT INTO submissions (date, user_id, problem_id, correct, submitted, mobile, zen) "
         "VALUES (datetime('now', '-25 hours'), :uid, :pid, 0, 'C', 0, 0)"),
        uid=USER_ID,
        pid=PROBLEM_ID,
    )

    data = database.execute("SELECT * FROM problems WHERE id=:pid", pid=PROBLEM_ID)
    with app.test_request_context(f"/problem/{PROBLEM_ID}", method="POST"):
        session["perms"] = set()
        check, locked, returned = record_problem_submission(data, USER_ID, PROBLEM_ID, "D")

    assert check is False
    assert locked is True


def test_privileged_user_bypasses_mcq_lock(database):
    _ensure_submission_columns(database)
    _seed_user_and_problem(database)
    database.execute(
        ("INSERT INTO submissions (date, user_id, problem_id, correct, submitted, mobile, zen) "
         "VALUES (datetime('now', '-2 hours'), :uid, :pid, 0, 'B', 0, 0)"),
        uid=USER_ID,
        pid=PROBLEM_ID,
    )
    database.execute(
        ("INSERT INTO submissions (date, user_id, problem_id, correct, submitted, mobile, zen) "
         "VALUES (datetime('now', '-1 hours'), :uid, :pid, 0, 'C', 0, 0)"),
        uid=USER_ID,
        pid=PROBLEM_ID,
    )

    data = database.execute("SELECT * FROM problems WHERE id=:pid", pid=PROBLEM_ID)
    with app.test_request_context(f"/problem/{PROBLEM_ID}", method="POST"):
        session["perms"] = {USER_PERM["ADMIN"]}
        check, locked, returned = record_problem_submission(data, USER_ID, PROBLEM_ID, "D")

    assert check is False


def test_correct_answer_during_lock_does_not_create_solve(database):
    _ensure_submission_columns(database)
    _seed_user_and_problem(database)
    ensure_submission_locks_table(database)
    database.execute(
        "INSERT INTO submission_locks "
        "(user_id, problem_id, lock_type, lock_until) "
        "VALUES (?, ?, ?, datetime('now', '+1 hour'))",
        USER_ID, PROBLEM_ID, MCQ_LOCK_TYPE)
    data = database.execute("SELECT * FROM problems WHERE id=?", PROBLEM_ID)
    with app.test_request_context(f"/problem/{PROBLEM_ID}", method="POST"):
        session["perms"] = set()
        correct, locked, _ = record_problem_submission(
            data, USER_ID, PROBLEM_ID, "A")

    assert correct is True and locked is True
    assert database.execute(
        "SELECT * FROM problem_solved WHERE user_id=? AND problem_id=?",
        USER_ID, PROBLEM_ID) == []
    user = database.execute(
        "SELECT total_points, problems_solved FROM users WHERE id=?", USER_ID)[0]
    assert user["total_points"] == 0 and user["problems_solved"] == 0
