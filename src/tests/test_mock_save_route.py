"""Integration tests for saving a mock via POST /mathgym/mockgenerator.

Exercises the batched reads + atomic, O(1)-statement writes end-to-end:
problem_solved rows, submissions (correct store the flag, wrong store the user's
answer, blanks are skipped), and the summed points/solve-count update -- plus
idempotency and robustness to a stale problem id.

The route grades on the server. ``correct[]``/``wrong[]`` are posted by the page
but deliberately ignored, and only problem ids recorded in ``mock_pending_pids``
when the mock was generated can score, so these tests seed that session key the
way the GET branch does.
"""

PW_HASH = (
    "pbkdf2:sha256:150000$XoLKRd3I$2dbdacb6a37de2168298e419c6c54e768d2"
    "42aee475aadf1fa9e6c30aa02997f"
)  # 'CTFOJadmin'

URL = "/mathgym/mockgenerator?contest-type=amc10&mock-type=unique&year-type=2023"

ALL_PIDS = ["p1", "p2", "p3", "p4"]


def _login(client, database):
    database.execute(
        "INSERT INTO users (id, username, password, email, verified, "
        "total_points, problems_solved) VALUES (1, 'u', ?, 'u@e.com', 1, 0, 0)",
        PW_HASH,
    )
    for pid, flag, pv in [
        ("p1", "A", 6),
        ("p2", "42", 6),
        ("p3", "C", 6),
        ("p4", "D", 6),
    ]:
        database.execute(
            "INSERT INTO problems (id, name, flag, point_value) VALUES (?, ?, ?, ?)",
            pid,
            pid,
            flag,
            pv,
        )
    client.post('/login', data={'username': 'u', 'password': 'CTFOJadmin'})


def _issue(client, pids=ALL_PIDS):
    """Mark ``pids`` as generated for this session, as the GET branch does."""
    with client.session_transaction() as sess:
        sess["mock_pending_pids"] = list(pids)


def _save(client, **form):
    return client.post(URL, data=form, follow_redirects=True)


def test_save_records_solves_submissions_and_points(client, database):
    _login(client, database)
    _issue(client)
    # p1,p2 answered correctly; p3 answered "B" (wrong); p4 left blank.
    resp = _save(
        client, **{"user_answers[]": "A,42,B,no-answer", "pid_list[]": "p1,p2,p3,p4"}
    )
    assert resp.status_code == 200

    solved = {
        r["problem_id"]
        for r in database.execute("SELECT problem_id FROM problem_solved WHERE user_id=1")
    }
    assert solved == {"p1", "p2"}

    subs = database.execute(
        "SELECT problem_id, correct, submitted FROM submissions WHERE user_id=1 "
        "ORDER BY problem_id"
    )
    assert [(s["problem_id"], s["correct"], s["submitted"]) for s in subs] == [
        ("p1", 1, "A"),
        ("p2", 1, "42"),
        ("p3", 0, "B"),
    ]  # p4 blank skipped

    user = database.execute("SELECT total_points, problems_solved FROM users WHERE id=1")[
        0
    ]
    assert user["total_points"] == 12  # 6 + 6
    assert user["problems_solved"] == 2


def test_save_is_idempotent_for_points(client, database):
    _login(client, database)
    form = {"user_answers[]": "A,42", "pid_list[]": "p1,p2"}
    _issue(client, ["p1", "p2"])
    _save(client, **form)
    _issue(client, ["p1", "p2"])
    _save(client, **form)  # solve the same problems again

    user = database.execute("SELECT total_points, problems_solved FROM users WHERE id=1")[
        0
    ]
    assert user["total_points"] == 12  # not doubled
    assert user["problems_solved"] == 2
    # but every attempt is still recorded as a submission
    count = database.execute("SELECT COUNT(*) AS c FROM submissions WHERE user_id=1")[0][
        "c"
    ]
    assert count == 4


def test_save_skips_stale_pid_without_crashing(client, database):
    _login(client, database)
    _issue(client, ["p1", "pX"])
    # 'pX' was issued but no longer exists; the save must record the others.
    resp = _save(client, **{"user_answers[]": "A,A", "pid_list[]": "p1,pX"})
    assert resp.status_code == 200
    solved = {
        r["problem_id"]
        for r in database.execute("SELECT problem_id FROM problem_solved WHERE user_id=1")
    }
    assert solved == {"p1"}
    user = database.execute("SELECT total_points FROM users WHERE id=1")[0]
    assert user["total_points"] == 6


def test_save_with_nothing_answered_is_noop(client, database):
    _login(client, database)
    _issue(client)
    resp = _save(client, **{"user_answers[]": "", "pid_list[]": ""})
    assert resp.status_code == 200
    assert (
        database.execute("SELECT COUNT(*) AS c FROM submissions WHERE user_id=1")[0]["c"]
        == 0
    )
    assert (
        database.execute("SELECT total_points FROM users WHERE id=1")[0]["total_points"]
        == 0
    )


# --- the verdict is the server's, not the client's -------------------------


def test_claiming_a_wrong_answer_is_correct_awards_nothing(client, database):
    """The page posts its own verdict; the server must ignore it.

    p3's answer is "C". Submitting "B" while claiming it correct must score 0.
    """
    _login(client, database)
    _issue(client)
    resp = _save(
        client,
        **{"correct[]": "p3", "wrong[]": "", "user_answers[]": "B", "pid_list[]": "p3"},
    )
    assert resp.status_code == 200

    assert (
        database.execute("SELECT COUNT(*) AS c FROM problem_solved WHERE user_id=1")[0][
            "c"
        ]
        == 0
    )
    assert (
        database.execute("SELECT total_points FROM users WHERE id=1")[0]["total_points"]
        == 0
    )
    sub = database.execute("SELECT correct, submitted FROM submissions WHERE user_id=1")[
        0
    ]
    assert (sub["correct"], sub["submitted"]) == (0, "B")


def test_problems_never_issued_cannot_score(client, database):
    """Only ids from the mock this session generated may be graded.

    Without this, a user could POST every problem id on the site and collect
    the point value of each.
    """
    _login(client, database)
    _issue(client, ["p1"])  # only p1 was in the generated mock
    resp = _save(client, **{"user_answers[]": "A,42,C,D", "pid_list[]": "p1,p2,p3,p4"})
    assert resp.status_code == 200

    solved = {
        r["problem_id"]
        for r in database.execute("SELECT problem_id FROM problem_solved WHERE user_id=1")
    }
    assert solved == {"p1"}  # p2/p3/p4 correct but never issued
    user = database.execute("SELECT total_points FROM users WHERE id=1")[0]
    assert user["total_points"] == 6


def test_save_without_a_generated_mock_is_rejected(client, database):
    """A POST with no pending mock records nothing at all."""
    _login(client, database)
    resp = _save(client, **{"user_answers[]": "A,42", "pid_list[]": "p1,p2"})
    assert resp.status_code == 200
    assert (
        database.execute("SELECT COUNT(*) AS c FROM submissions WHERE user_id=1")[0]["c"]
        == 0
    )
    assert (
        database.execute("SELECT total_points FROM users WHERE id=1")[0]["total_points"]
        == 0
    )


def test_a_mock_cannot_be_submitted_twice(client, database):
    """Replaying the same POST must not award the points again."""
    _login(client, database)
    _issue(client, ["p1"])
    form = {"user_answers[]": "A", "pid_list[]": "p1"}
    _save(client, **form)
    _save(client, **form)  # replay, with no fresh mock issued

    user = database.execute("SELECT total_points, problems_solved FROM users WHERE id=1")[
        0
    ]
    assert user["total_points"] == 6
    assert user["problems_solved"] == 1
    assert (
        database.execute("SELECT COUNT(*) AS c FROM submissions WHERE user_id=1")[0]["c"]
        == 1
    )
