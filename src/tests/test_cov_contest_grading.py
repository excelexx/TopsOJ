"""Behavioural coverage for the manual-grading and answer-submission routes.

Covers ``views.contest.gradepage``, ``grading``, ``viewsub`` and
``contest_submit``: the full-solution grading workflow (permission gates,
window checks, on-disk submission files, point validation and score
bookkeeping), a participant viewing their own graded submission, and the
AMC/AIME bulk answer submission endpoint.
"""

import os

from datetime import datetime, timedelta, timezone

from helpers import USER_PERM


CONTEST = "gradingcontest"
PROBLEM = "gradingproblem"


# ---------------------------------------------------------------------------
# Fixtures/helpers
# ---------------------------------------------------------------------------


def _user(database, uid, username):
    database.execute(
        (
            "INSERT INTO users (id, username, password, email, join_date, verified) "
            "VALUES (?, ?, 'pw', ?, datetime('now'), 1)"
        ),
        uid,
        username,
        f"{username}@example.test",
    )


def _session(client, uid=1, username="grader", perms=(USER_PERM["ADMIN"],)):
    with client.session_transaction() as session:
        session["user_id"] = uid
        session["username"] = username
        session["perms"] = set(perms)


def _flashes(client):
    with client.session_transaction() as session:
        return [message for _, message in session.get("_flashes", [])]


def _contest(
    database,
    cid=CONTEST,
    *,
    style="full_solution",
    private=0,
    private_org=None,
    scoreboard_visible=1,
):
    database.execute(
        (
            "INSERT INTO contests (id, name, start, end, style, private, private_org, "
            "scoreboard_visible) VALUES (?, ?, datetime('now', '-1 day'), "
            "datetime('now', '+1 day'), ?, ?, ?, ?)"
        ),
        cid,
        f"Contest {cid}",
        style,
        private,
        private_org,
        scoreboard_visible,
    )


def _contest_problem(
    database, cid=CONTEST, pid=PROBLEM, *, point_value=10, flag="answer", draft=0
):
    database.execute(
        (
            "INSERT INTO contest_problems (contest_id, problem_id, name, point_value, "
            "category, flag, draft) VALUES (?, ?, ?, ?, 'general', ?, ?)"
        ),
        cid,
        pid,
        f"Problem {pid}",
        point_value,
        flag,
        draft,
    )


def _participant(database, cid, uid, *, end_time=None, points=0, submitted=0):
    database.execute(
        (
            "INSERT INTO contest_users (contest_id, user_id, end_time, points, submitted) "
            "VALUES (?, ?, ?, ?, ?)"
        ),
        cid,
        uid,
        end_time,
        points,
        submitted,
    )


def _submission(
    database,
    uid,
    *,
    cid=CONTEST,
    pid=PROBLEM,
    correct=0,
    graded=0,
    point_gained=0,
    date=None,
):
    database.execute(
        (
            "INSERT INTO submissions (date, user_id, problem_id, contest_id, correct, "
            "submitted, graded, point_gained) VALUES (?, ?, ?, ?, ?, 'file', ?, ?)"
        ),
        date or datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"),
        uid,
        pid,
        cid,
        correct,
        graded,
        point_gained,
    )


def _submission_dir(cid, uid, pid, filenames=("solution.pdf",)):
    """Create dl/<cid>/<uid>/<pid>/ with the given files and return the path."""
    path = os.path.join("dl", str(cid), str(uid), str(pid))
    os.makedirs(path, exist_ok=True)
    for name in filenames:
        with open(os.path.join(path, name), "wb") as handle:
            handle.write(b"%PDF-1.4 fake submission")
    return path


def _past(minutes=5):
    return (datetime.now(timezone.utc) - timedelta(minutes=minutes)).strftime(
        "%Y-%m-%d %H:%M:%S"
    )


def _future(minutes=60):
    return (datetime.now(timezone.utc) + timedelta(minutes=minutes)).strftime(
        "%Y-%m-%d %H:%M:%S"
    )


# ---------------------------------------------------------------------------
# gradepage()
# ---------------------------------------------------------------------------


def test_gradepage_rejects_missing_contest_wrong_style_and_missing_problem(
    client, database
):
    _user(database, 1, "grader")
    _session(client)

    missing = client.get(f"/contest/nosuchcontest/gradepage/{PROBLEM}")
    assert missing.status_code == 404
    assert b"Nonexistent Contest" in missing.data

    _contest(database, style="standard")
    wrong_style = client.get(f"/contest/{CONTEST}/gradepage/{PROBLEM}")
    assert wrong_style.status_code == 302
    assert wrong_style.headers["Location"].endswith("/contests")
    assert "You can only grade a Full Solution style contest" in _flashes(client)

    database.execute("UPDATE contests SET style='euclid' WHERE id=?", CONTEST)
    no_problem = client.get(f"/contest/{CONTEST}/gradepage/{PROBLEM}")
    assert no_problem.status_code == 302
    assert no_problem.headers["Location"].endswith("/contests")
    assert "Problem no exists" in _flashes(client)


def test_gradepage_lists_graded_and_ungraded_submissions(client, database):
    _user(database, 1, "grader")
    _user(database, 2, "alice")
    _user(database, 3, "bob")
    _contest(database)
    _contest_problem(database, point_value=7)
    _submission(database, 2, graded=0, date="2024-03-01 12:00:00")
    _submission(database, 3, graded=1, point_gained=5, date="2024-03-02 13:30:00")
    _session(client)

    response = client.get(f"/contest/{CONTEST}/gradepage/{PROBLEM}")
    assert response.status_code == 200
    body = response.data.decode()
    # Both submitters are listed under their respective sections, joined by username.
    assert "alice (2)" in body
    assert "bob (3)" in body
    # Graded submissions show points out of the problem total.
    assert "5/7" in body
    # UTC timestamps are rendered in US/Eastern (2024-03-01 12:00 UTC -> 07:00 EST).
    assert "2024-03-01 07:00:00-05:00" in body


def test_gradepage_denied_to_user_without_contest_or_site_perms(client, database):
    _user(database, 2, "nobody")
    _contest(database)
    _contest_problem(database)
    _participant(database, CONTEST, 2)
    _session(client, uid=2, username="nobody", perms=())

    response = client.get(f"/contest/{CONTEST}/gradepage/{PROBLEM}")
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/")


# ---------------------------------------------------------------------------
# grading() -- guard clauses
# ---------------------------------------------------------------------------


def test_grading_missing_contest_returns_404(client, database):
    _user(database, 1, "grader")
    _session(client)

    response = client.get(f"/contest/nosuchcontest/grade/{PROBLEM}/2")
    assert response.status_code == 404
    assert b"Nonexistent Contest" in response.data


def test_grading_rejects_non_participant_and_unfinished_window(client, database):
    _user(database, 1, "grader")
    _user(database, 2, "alice")
    _contest(database)
    _contest_problem(database)
    _session(client)

    not_a_participant = client.get(f"/contest/{CONTEST}/grade/{PROBLEM}/2")
    assert not_a_participant.status_code == 302
    assert not_a_participant.headers["Location"].endswith(
        f"/contest/{CONTEST}/gradepage/{PROBLEM}"
    )
    assert "That user is not a participant in this contest." in _flashes(client)

    _participant(database, CONTEST, 2, end_time=_future())
    open_window = client.get(f"/contest/{CONTEST}/grade/{PROBLEM}/2")
    assert open_window.status_code == 302
    assert open_window.headers["Location"].endswith(
        f"/contest/{CONTEST}/gradepage/{PROBLEM}"
    )
    assert "You can only grade this user if their window has ended." in _flashes(client)


def test_grading_rejects_wrong_style_missing_problem_and_self_grading(client, database):
    _user(database, 1, "grader")
    _user(database, 2, "alice")
    _contest(database, style="standard")
    _participant(database, CONTEST, 2, end_time=_past())
    _participant(database, CONTEST, 1, end_time=None)
    _session(client)

    wrong_style = client.get(f"/contest/{CONTEST}/grade/{PROBLEM}/2")
    assert wrong_style.status_code == 302
    assert wrong_style.headers["Location"].endswith("/contests")
    assert "You can only grade a Full Solution style contest" in _flashes(client)

    # 'euclid' is the legacy alias of full_solution and must be accepted.
    database.execute("UPDATE contests SET style='euclid' WHERE id=?", CONTEST)
    no_problem = client.get(f"/contest/{CONTEST}/grade/{PROBLEM}/2")
    assert no_problem.status_code == 302
    assert no_problem.headers["Location"].endswith(f"/contest/{CONTEST}")
    assert "Problem does not exist." in _flashes(client)

    _contest_problem(database)
    # user_id None end_time counts as "window over", so the self-grading guard
    # is what rejects this request.
    own = client.get(f"/contest/{CONTEST}/grade/{PROBLEM}/1")
    assert own.status_code == 302
    assert own.headers["Location"].endswith(f"/contest/{CONTEST}/gradepage/{PROBLEM}")
    assert "You cannot grade your own submission" in _flashes(client)


def test_grading_rejects_user_without_submission(client, database):
    _user(database, 1, "grader")
    _user(database, 2, "alice")
    _contest(database)
    _contest_problem(database)
    _participant(database, CONTEST, 2, end_time=_past())
    _session(client)

    response = client.get(f"/contest/{CONTEST}/grade/{PROBLEM}/2")
    assert response.status_code == 302
    assert response.headers["Location"].endswith(f"/contest/{CONTEST}")
    assert "This submission doesn't exist" in _flashes(client)


# ---------------------------------------------------------------------------
# grading() -- GET
# ---------------------------------------------------------------------------


def test_grading_get_without_file_on_disk_redirects(client, database):
    _user(database, 1, "grader")
    _user(database, 2, "alice")
    _contest(database)
    _contest_problem(database)
    _participant(database, CONTEST, 2, end_time=_past())
    _submission(database, 2)
    _session(client)

    # No dl/ directory at all.
    missing_dir = client.get(f"/contest/{CONTEST}/grade/{PROBLEM}/2")
    assert missing_dir.status_code == 302
    assert missing_dir.headers["Location"].endswith(
        f"/contest/{CONTEST}/gradepage/{PROBLEM}"
    )
    assert any("no file attached" in message for message in _flashes(client))

    # Directory present but empty -> same "abnormal" outcome via the else branch.
    _submission_dir(CONTEST, 2, PROBLEM, filenames=())
    empty_dir = client.get(f"/contest/{CONTEST}/grade/{PROBLEM}/2")
    assert empty_dir.status_code == 302
    assert empty_dir.headers["Location"].endswith(
        f"/contest/{CONTEST}/gradepage/{PROBLEM}"
    )
    assert any("no file attached" in message for message in _flashes(client))


def test_grading_get_renders_ungraded_submission(client, database):
    _user(database, 1, "grader")
    _user(database, 2, "alice")
    _contest(database)
    _contest_problem(database, point_value=12)
    _participant(database, CONTEST, 2, end_time=_past())
    _submission(database, 2)
    _submission_dir(CONTEST, 2, PROBLEM, filenames=("page1.pdf", "page2.pdf"))
    _session(client)

    response = client.get(f"/contest/{CONTEST}/grade/{PROBLEM}/2")
    assert response.status_code == 200
    body = response.data.decode()
    assert "alice" in body
    # .pdf extension selects the iframe preview pointing at the subfile route.
    assert f'src="/subfile/{CONTEST}/{PROBLEM}/2"' in body
    assert "<iframe" in body
    assert "<b>0</b> to <b>12</b>" in body
    # curr_points == -1 for an ungraded submission, so no value is pre-filled.
    assert 'value="-1"' not in body


def test_grading_get_prefills_points_and_feedback_when_already_graded(client, database):
    _user(database, 1, "grader")
    _user(database, 2, "alice")
    _contest(database)
    _contest_problem(database, point_value=12)
    _participant(database, CONTEST, 2, end_time=_past())
    _submission(database, 2, graded=1, point_gained=9)
    _submission_dir(CONTEST, 2, PROBLEM, filenames=("scan.png",))
    with open(os.path.join("dl", CONTEST, "2", f"{PROBLEM}feedback.txt"), "w") as handle:
        handle.write("Nice write-up, minor algebra slip.")
    _session(client)

    response = client.get(f"/contest/{CONTEST}/grade/{PROBLEM}/2")
    assert response.status_code == 200
    body = response.data.decode()
    assert 'value="9"' in body
    assert "Nice write-up, minor algebra slip." in body
    # A .png submission renders as an image rather than a PDF iframe.
    assert "<img" in body


# ---------------------------------------------------------------------------
# grading() -- POST
# ---------------------------------------------------------------------------


def test_grading_post_rejects_path_traversal_out_of_dl(client, database):
    """A contest id of '..' would put the submission folder outside dl/."""
    _user(database, 1, "grader")
    _user(database, 2, "alice")
    _contest(database, cid="..")
    _contest_problem(database, cid="..")
    _participant(database, "..", 2, end_time=_past())
    _submission(database, 2, cid="..")
    _session(client)

    response = client.post(
        f"/contest/../grade/{PROBLEM}/2", data={"point": "5", "feedback": "hi"}
    )
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/")
    assert "Bad file location" in _flashes(client)
    # Nothing was written outside dl/.
    assert not os.path.exists(os.path.join("2", PROBLEM))


def test_grading_post_without_submission_directory_redirects_home(client, database):
    _user(database, 1, "grader")
    _user(database, 2, "alice")
    _contest(database)
    _contest_problem(database)
    _participant(database, CONTEST, 2, end_time=_past())
    _submission(database, 2)
    _session(client)

    response = client.post(
        f"/contest/{CONTEST}/grade/{PROBLEM}/2", data={"point": "5", "feedback": "hi"}
    )
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/")
    assert any("no file attached" in message for message in _flashes(client))


def test_grading_post_rejects_non_numeric_and_out_of_range_points(client, database):
    _user(database, 1, "grader")
    _user(database, 2, "alice")
    _contest(database)
    _contest_problem(database, point_value=10)
    _participant(database, CONTEST, 2, end_time=_past())
    _submission(database, 2)
    _submission_dir(CONTEST, 2, PROBLEM)
    _session(client)

    grade_url = f"/contest/{CONTEST}/grade/{PROBLEM}/2"

    non_numeric = client.post(grade_url, data={"point": "abc", "feedback": "kept"})
    assert non_numeric.status_code == 302
    assert non_numeric.headers["Location"].endswith(grade_url)
    assert "Bad point value" in _flashes(client)

    too_large = client.post(grade_url, data={"point": "11", "feedback": "kept"})
    assert too_large.status_code == 302
    assert too_large.headers["Location"].endswith(grade_url)

    # Feedback is persisted even when the point value is rejected.
    feedback_path = os.path.join("dl", CONTEST, "2", f"{PROBLEM}feedback.txt")
    with open(feedback_path) as handle:
        assert handle.read() == "kept"

    # The submission stays ungraded and the participant keeps zero points.
    assert (
        database.execute("SELECT graded FROM submissions WHERE user_id=2")[0]["graded"]
        == 0
    )
    assert (
        database.execute("SELECT points FROM contest_users WHERE user_id=2")[0]["points"]
        == 0
    )


def test_grading_post_awards_points_and_records_feedback(client, database):
    _user(database, 1, "grader")
    _user(database, 2, "alice")
    _contest(database)
    _contest_problem(database, point_value=10)
    _participant(database, CONTEST, 2, end_time=_past(), points=3)
    _submission(database, 2, date="2024-05-06 09:00:00")
    _submission_dir(CONTEST, 2, PROBLEM)
    _session(client)

    response = client.post(
        f"/contest/{CONTEST}/grade/{PROBLEM}/2",
        data={"point": "8", "feedback": "Well argued."},
    )
    assert response.status_code == 302
    assert response.headers["Location"].endswith(
        f"/contest/{CONTEST}/gradepage/{PROBLEM}"
    )
    assert "Successfully graded this submission." in _flashes(client)

    submission = database.execute("SELECT * FROM submissions WHERE user_id=2")[0]
    assert submission["graded"] == 1
    assert submission["point_gained"] == 8

    participant = database.execute("SELECT * FROM contest_users WHERE user_id=2")[0]
    # Points accumulate on top of whatever the participant already had.
    assert participant["points"] == 11
    assert participant["lastAC"] == "2024-05-06 09:00:00"

    with open(os.path.join("dl", CONTEST, "2", f"{PROBLEM}feedback.txt")) as handle:
        assert handle.read() == "Well argued."


def test_grading_post_regrade_replaces_previous_points(client, database):
    _user(database, 1, "grader")
    _user(database, 2, "alice")
    _contest(database)
    _contest_problem(database, point_value=10)
    # Participant already carries the 4 points from the first grading pass.
    _participant(database, CONTEST, 2, end_time=_past(), points=4)
    _submission(database, 2, graded=1, point_gained=4)
    _submission_dir(CONTEST, 2, PROBLEM)
    _session(client)

    response = client.post(
        f"/contest/{CONTEST}/grade/{PROBLEM}/2",
        data={"point": "0", "feedback": "Revised downward."},
    )
    assert response.status_code == 302

    # The old award is subtracted before the new one is added, so a regrade to
    # zero leaves the participant on zero rather than double-counting.
    assert (
        database.execute("SELECT points FROM contest_users WHERE user_id=2")[0]["points"]
        == 0
    )
    assert (
        database.execute("SELECT point_gained FROM submissions WHERE user_id=2")[0][
            "point_gained"
        ]
        == 0
    )


def test_grading_allowed_for_contest_admin_without_site_perms(client, database):
    _user(database, 5, "contestadmin")
    _user(database, 2, "alice")
    _contest(database)
    _contest_problem(database)
    _participant(database, CONTEST, 2, end_time=_past())
    _participant(database, CONTEST, 5)
    database.execute(
        "UPDATE contest_users SET admin=1 WHERE contest_id=? AND user_id=5", CONTEST
    )
    _submission(database, 2)
    _submission_dir(CONTEST, 2, PROBLEM)
    _session(client, uid=5, username="contestadmin", perms=())

    response = client.get(f"/contest/{CONTEST}/grade/{PROBLEM}/2")
    assert response.status_code == 200
    assert b"alice" in response.data


# ---------------------------------------------------------------------------
# viewsub()
# ---------------------------------------------------------------------------


def test_viewsub_requires_login_and_existing_contest(client, database):
    anonymous = client.get(f"/contest/{CONTEST}/viewsub/{PROBLEM}")
    assert anonymous.status_code == 302
    assert "/login-required" in anonymous.headers["Location"]

    _user(database, 2, "alice")
    _session(client, uid=2, username="alice", perms=())
    missing = client.get(f"/contest/nosuchcontest/viewsub/{PROBLEM}")
    assert missing.status_code == 404
    assert b"Nonexistent Contest" in missing.data


def test_viewsub_hides_private_contest_and_draft_problem(client, database):
    _user(database, 2, "alice")
    database.execute(
        (
            "INSERT INTO organizations (id, name, owner_id, private) "
            "VALUES (4, 'Org', 9, 1)"
        )
    )
    _contest(database, private=1, private_org=4)
    _contest_problem(database, draft=1)
    _session(client, uid=2, username="alice", perms=())

    outsider = client.get(f"/contest/{CONTEST}/viewsub/{PROBLEM}")
    assert outsider.status_code == 302
    assert outsider.headers["Location"].endswith("/contests")

    # Joining the owning org gets past the privacy gate, but the problem is a
    # draft so a plain member still sees the problem-not-found page.
    database.execute("INSERT INTO organization_members (org_id, user_id) VALUES (4, 2)")
    draft = client.get(f"/contest/{CONTEST}/viewsub/{PROBLEM}")
    assert draft.status_code == 404
    assert b"Nonexistent problem" in draft.data

    missing_problem = client.get(f"/contest/{CONTEST}/viewsub/nosuchproblem")
    assert missing_problem.status_code == 404


def test_viewsub_without_uploaded_file_redirects_to_problem(client, database):
    _user(database, 2, "alice")
    _contest(database)
    _contest_problem(database)
    _session(client, uid=2, username="alice", perms=())

    no_dir = client.get(f"/contest/{CONTEST}/viewsub/{PROBLEM}")
    assert no_dir.status_code == 302
    assert no_dir.headers["Location"].endswith(f"/contest/{CONTEST}/problem/{PROBLEM}")
    assert "You haven't submitted to this problem yet." in _flashes(client)

    _submission_dir(CONTEST, 2, PROBLEM, filenames=())
    empty_dir = client.get(f"/contest/{CONTEST}/viewsub/{PROBLEM}")
    assert empty_dir.status_code == 302
    assert empty_dir.headers["Location"].endswith(f"/contest/{CONTEST}")
    assert "You haven't submitted yet" in _flashes(client)


def test_viewsub_seeds_placeholder_feedback_then_shows_real_feedback(client, database):
    _user(database, 2, "alice")
    _contest(database)
    _contest_problem(database, point_value=10)
    _submission(database, 2, graded=1, point_gained=6)
    _submission_dir(CONTEST, 2, PROBLEM, filenames=("a.pdf", "b.pdf"))
    _session(client, uid=2, username="alice", perms=())

    feedback_path = os.path.join("dl", CONTEST, "2", f"{PROBLEM}feedback.txt")
    assert not os.path.exists(feedback_path)

    first = client.get(f"/contest/{CONTEST}/viewsub/{PROBLEM}")
    assert first.status_code == 200
    assert b"NO FEEDBACK GIVEN" in first.data
    assert b"6/10" in first.data
    # The placeholder file is created on first view.
    assert os.path.exists(feedback_path)

    with open(feedback_path, "w") as handle:
        handle.write("Great solution.")
    second = client.get(f"/contest/{CONTEST}/viewsub/{PROBLEM}")
    assert b"Great solution." in second.data
    assert f'src="/subfile/{CONTEST}/{PROBLEM}/2"'.encode() in second.data


def test_viewsub_shows_pending_state_for_ungraded_submission(client, database):
    _user(database, 2, "alice")
    _contest(database)
    _contest_problem(database)
    _submission(database, 2, graded=0)
    _submission_dir(CONTEST, 2, PROBLEM, filenames=("scan.jpg",))
    _session(client, uid=2, username="alice", perms=())

    response = client.get(f"/contest/{CONTEST}/viewsub/{PROBLEM}")
    assert response.status_code == 200
    assert b"Not Graded Yet" in response.data
    # Non-PDF submissions render through an <img> tag.
    assert b"Submission Image" in response.data


# ---------------------------------------------------------------------------
# contest_submit()
# ---------------------------------------------------------------------------


def test_contest_submit_rejects_missing_contest_private_and_wrong_style(client, database):
    _user(database, 2, "alice")
    _session(client, uid=2, username="alice", perms=())

    missing = client.post("/contest/nosuchcontest/submit", data={})
    assert missing.status_code == 404
    assert b"Nonexistent Contest" in missing.data

    database.execute(
        (
            "INSERT INTO organizations (id, name, owner_id, private) "
            "VALUES (4, 'Org', 9, 1)"
        )
    )
    _contest(database, cid="privatecontest", style="amc", private=1, private_org=4)
    private = client.post("/contest/privatecontest/submit", data={})
    assert private.status_code == 302
    assert private.headers["Location"].endswith("/contests")

    _contest(database, style="standard")
    wrong_style = client.post(f"/contest/{CONTEST}/submit", data={})
    assert wrong_style.status_code == 302
    assert wrong_style.headers["Location"].endswith(f"/contest/{CONTEST}")
    assert "This contest does not support submitting answers." in _flashes(client)


def test_contest_submit_refuses_second_submission(client, database):
    _user(database, 2, "alice")
    _contest(database, style="amc")
    _contest_problem(database, pid="p01", flag="A")
    _participant(database, CONTEST, 2, submitted=1)
    _session(client, uid=2, username="alice", perms=())

    response = client.post(f"/contest/{CONTEST}/submit", data={"p1": "A"})
    assert response.status_code == 302
    assert response.headers["Location"].endswith(f"/contest/{CONTEST}")
    assert "You have already submitted your answers." in _flashes(client)
    # Nothing was recorded.
    assert database.execute("SELECT COUNT(*) AS c FROM submissions")[0]["c"] == 0


def test_contest_submit_scores_answer_sheet(client, database):
    _user(database, 2, "alice")
    _contest(database, style="amc")
    for index, flag in enumerate(("A", "B", "C"), start=1):
        _contest_problem(database, pid=f"p{str(index).zfill(2)}", flag=flag)
    _participant(database, CONTEST, 2)
    _session(client, uid=2, username="alice", perms=())

    # p1 correct (6), p2 wrong (0), p3 omitted -> blank (1.5).
    response = client.post(f"/contest/{CONTEST}/submit", data={"p1": "A", "p2": "Z"})
    assert response.status_code == 302
    assert response.headers["Location"].endswith(f"/contest/{CONTEST}")
    assert any("view the scoreboard" in message for message in _flashes(client))

    participant = database.execute("SELECT * FROM contest_users WHERE user_id=2")[0]
    assert participant["points"] == 7.5
    assert participant["submitted"] == 1
    assert participant["lastAC"] is not None

    submissions = database.execute(
        "SELECT * FROM submissions WHERE user_id=2 ORDER BY problem_id"
    )
    assert [row["problem_id"] for row in submissions] == ["p01", "p02", "p03"]
    assert [row["submitted"] for row in submissions] == ["A", "Z", "blank"]
    assert [row["correct"] for row in submissions] == [1, 0, 0]

    solved = database.execute("SELECT problem_id FROM contest_solved WHERE user_id=2")
    assert [row["problem_id"] for row in solved] == ["p01"]


def test_contest_submit_omits_scoreboard_hint_when_hidden(client, database):
    _user(database, 2, "alice")
    _contest(database, style="aime", scoreboard_visible=0)
    _contest_problem(database, pid="p01", flag="042")
    _participant(database, CONTEST, 2)
    _session(client, uid=2, username="alice", perms=())

    response = client.post(f"/contest/{CONTEST}/submit", data={"p1": "042"})
    assert response.status_code == 302
    messages = _flashes(client)
    assert "Your answers have been submitted into our database." in messages
    assert not any("view the scoreboard" in message for message in messages)
    assert (
        database.execute("SELECT points FROM contest_users WHERE user_id=2")[0]["points"]
        == 6
    )
