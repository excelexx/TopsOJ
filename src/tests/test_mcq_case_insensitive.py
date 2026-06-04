"""End-to-end: a single-letter (A-E) answer is matched case-insensitively.

'a' should solve a problem whose answer is 'A'; free-text answers stay
case-sensitive (covered in test_answers).
"""


def _seed_user_and_problem(database, flag):
    database.execute(
        "INSERT INTO users (id, username, password, email, verified) "
        "VALUES (1, 'u', 'x', 'e@e.com', 1)")
    database.execute(
        "INSERT INTO problems (id, name, flag, point_value) "
        "VALUES ('mcq1', 'MCQ', ?, 5)", flag)
    return database.execute("SELECT * FROM problems WHERE id='mcq1'")


def _submit(data, answer):
    from application import app
    from helpers import record_problem_submission
    with app.test_request_context():
        from flask import session
        session['user_id'] = 1
        session['username'] = 'u'
        return record_problem_submission(data, 1, 'mcq1', answer)


def test_lowercase_letter_matches_uppercase_choice(client, database):
    data = _seed_user_and_problem(database, "A")
    check, _ = _submit(data, "a")
    assert check is True


def test_wrong_letter_choice_is_incorrect(client, database):
    data = _seed_user_and_problem(database, "A")
    check, _ = _submit(data, "b")
    assert check is False
