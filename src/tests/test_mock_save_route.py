"""Integration tests for saving a mock via POST /mathgym/mockgenerator.

Exercises the batched reads + atomic, O(1)-statement writes end-to-end:
problem_solved rows, submissions (correct store the flag, wrong store the user's
answer, blanks are skipped), and the summed points/solve-count update -- plus
idempotency and robustness to a stale problem id.
"""

PW_HASH = ("pbkdf2:sha256:150000$XoLKRd3I$2dbdacb6a37de2168298e419c6c54e768d2"
           "42aee475aadf1fa9e6c30aa02997f")  # 'CTFOJadmin'

URL = "/mathgym/mockgenerator?contest-type=amc10&mock-type=unique&year-type=2023"


def _login(client, database):
    database.execute(
        "INSERT INTO users (id, username, password, email, verified, "
        "total_points, problems_solved) VALUES (1, 'u', ?, 'u@e.com', 1, 0, 0)",
        PW_HASH)
    for pid, flag, pv in [("p1", "A", 6), ("p2", "42", 6), ("p3", "C", 6),
                          ("p4", "D", 6)]:
        database.execute(
            "INSERT INTO problems (id, name, flag, point_value) VALUES (?, ?, ?, ?)",
            pid, pid, flag, pv)
    client.post('/login', data={'username': 'u', 'password': 'CTFOJadmin'})


def _save(client, **form):
    return client.post(URL, data=form, follow_redirects=True)


def test_save_records_solves_submissions_and_points(client, database):
    _login(client, database)
    # p1,p2 correct; p3 wrong (answered "B"); p4 blank ("no-answer").
    resp = _save(client,
                 **{"correct[]": "p1,p2", "wrong[]": "p3,p4",
                    "user_answers[]": "A,42,B,no-answer",
                    "pid_list[]": "p1,p2,p3,p4"})
    assert resp.status_code == 200

    solved = {r["problem_id"] for r in database.execute(
        "SELECT problem_id FROM problem_solved WHERE user_id=1")}
    assert solved == {"p1", "p2"}

    subs = database.execute(
        "SELECT problem_id, correct, submitted FROM submissions WHERE user_id=1 "
        "ORDER BY problem_id")
    assert [(s["problem_id"], s["correct"], s["submitted"]) for s in subs] == [
        ("p1", 1, "A"), ("p2", 1, "42"), ("p3", 0, "B")]  # p4 blank skipped

    user = database.execute(
        "SELECT total_points, problems_solved FROM users WHERE id=1")[0]
    assert user["total_points"] == 12   # 6 + 6
    assert user["problems_solved"] == 2


def test_save_is_idempotent_for_points(client, database):
    _login(client, database)
    form = {"correct[]": "p1,p2", "wrong[]": "", "user_answers[]": "A,42",
            "pid_list[]": "p1,p2"}
    _save(client, **form)
    _save(client, **form)  # solve the same problems again

    user = database.execute(
        "SELECT total_points, problems_solved FROM users WHERE id=1")[0]
    assert user["total_points"] == 12   # not doubled
    assert user["problems_solved"] == 2
    # but every attempt is still recorded as a submission
    count = database.execute(
        "SELECT COUNT(*) AS c FROM submissions WHERE user_id=1")[0]["c"]
    assert count == 4


def test_save_skips_stale_pid_without_crashing(client, database):
    _login(client, database)
    # 'pX' doesn't exist; the save must record the others, not 500.
    resp = _save(client,
                 **{"correct[]": "p1,pX", "wrong[]": "",
                    "user_answers[]": "A,A", "pid_list[]": "p1,pX"})
    assert resp.status_code == 200
    solved = {r["problem_id"] for r in database.execute(
        "SELECT problem_id FROM problem_solved WHERE user_id=1")}
    assert solved == {"p1"}
    user = database.execute("SELECT total_points FROM users WHERE id=1")[0]
    assert user["total_points"] == 6


def test_save_with_nothing_answered_is_noop(client, database):
    _login(client, database)
    resp = _save(client, **{"correct[]": "", "wrong[]": "",
                            "user_answers[]": "", "pid_list[]": ""})
    assert resp.status_code == 200
    assert database.execute(
        "SELECT COUNT(*) AS c FROM submissions WHERE user_id=1")[0]["c"] == 0
    assert database.execute(
        "SELECT total_points FROM users WHERE id=1")[0]["total_points"] == 0
