"""Single-letter free-text answers must not be inferred to be MCQs."""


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


def test_lowercase_letter_does_not_match_uppercase_free_text(client, database):
    data = _seed_user_and_problem(database, "A")
    check, _, _ = _submit(data, "a")
    assert check is False


def test_wrong_letter_choice_is_incorrect(client, database):
    data = _seed_user_and_problem(database, "A")
    check, _, _ = _submit(data, "b")
    assert check is False
