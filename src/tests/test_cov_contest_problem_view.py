"""Behavioural coverage for :func:`views.contest.contest_problem`.

Every test drives the real ``/contest/<cid>/problem/<pid>`` route through the
Flask test client and asserts on observable behaviour: status codes, redirect
targets, rendered page content, flash text, and rows written to the database.

The handler is a single very large view that fans out into access control,
per-style navigation, window timers, draft saving, file uploads and the scored
submit path, so the tests below are grouped by those concerns.
"""

import io
import os
import re

from werkzeug.security import generate_password_hash

from services.scoring import dynamic_score

PASSWORD = "Coverage!123"

# helpers.USER_PERM ids.
SUPERADMIN, ADMIN, PROBLEM_MANAGER, CONTENT_MANAGER, SITE_TESTER = 0, 1, 2, 3, 4


# ---------------------------------------------------------------------------
# Seeding helpers
# ---------------------------------------------------------------------------


def _user(database, uid=1, username="stu", perms=()):
    database.execute(
        "INSERT INTO users (id, username, password, email, join_date, verified) "
        "VALUES (?, ?, ?, ?, datetime('now'), 1)",
        uid,
        username,
        generate_password_hash(PASSWORD),
        username + "@example.com",
    )
    for perm in perms:
        database.execute(
            "INSERT INTO user_perms (user_id, perm_id) VALUES (?, ?)", uid, perm
        )


def _login(client, username="stu"):
    resp = client.post("/login", data={"username": username, "password": PASSWORD})
    assert resp.status_code == 302, "login failed: " + resp.data.decode()[:200]
    return resp


def _contest(
    database,
    cid="c1",
    style="standard",
    start="-1 hour",
    end="+1 hour",
    private=0,
    private_org=None,
    use_window_timer=0,
    window_time_seconds=-1,
    default_submission_limit=-1,
    show_verdict=1,
):
    database.execute(
        "INSERT INTO contests (id, name, start, end, scoreboard_visible, private, "
        "private_org, use_window_timer, window_time_seconds, style, "
        "default_submission_limit, show_verdict) VALUES "
        "(?, 'Contest', datetime('now', ?), datetime('now', ?), 1, ?, ?, ?, ?, ?, ?, ?)",
        cid,
        start,
        end,
        private,
        private_org,
        use_window_timer,
        window_time_seconds,
        style,
        default_submission_limit,
        show_verdict,
    )


def _problem(
    database,
    cid="c1",
    pid="p01",
    name=None,
    point_value=10,
    flag="answer",
    category="General",
    submission_limit=-1,
    file_submit=0,
    draft=0,
    score_users=-1,
    score_min=0,
    score_max=0,
):
    database.execute(
        "INSERT INTO contest_problems (contest_id, problem_id, name, point_value, "
        "category, flag, draft, score_min, score_max, score_users, "
        "submission_limit, file_submit) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        cid,
        pid,
        name or ("Problem " + pid),
        point_value,
        category,
        flag,
        draft,
        score_min,
        score_max,
        score_users,
        submission_limit,
        file_submit,
    )


def _join(database, cid="c1", uid=1, points=0, end_time=None, admin=0):
    database.execute(
        "INSERT INTO contest_users (contest_id, user_id, points, end_time, admin) "
        "VALUES (?, ?, ?, ?, ?)",
        cid,
        uid,
        points,
        end_time,
        admin,
    )


def _basic_setup(database, style="standard", perms=(), join=True, **contest_kwargs):
    """Seed one user, one contest and one problem ``p01``; return nothing."""
    _user(database, perms=perms)
    _contest(database, style=style, **contest_kwargs)
    _problem(database)
    if join:
        _join(database)


def _timer_value(resp):
    """The HH:MM:SS the contest layout seeds its countdown widget with."""
    match = re.search(r"timerElement\.textContent = '([^']*)'", resp.data.decode())
    assert match, "the page rendered no window-timer countdown"
    return match.group(1)


def _flashes(client):
    with client.session_transaction() as sess:
        return [msg for _, msg in sess.get("_flashes", [])]


# ---------------------------------------------------------------------------
# Existence and visibility gates
# ---------------------------------------------------------------------------


def test_unknown_contest_renders_404_page(client, database):
    _user(database)
    _login(client)
    resp = client.get("/contest/nope/problem/p01")
    assert resp.status_code == 404
    assert "does not exist" in resp.data.decode().lower()


def test_private_contest_hides_problem_from_non_member(client, database):
    _user(database)
    database.execute(
        "INSERT INTO organizations (id, name, private, owner_id) "
        "VALUES (7, 'Secret Org', 1, 99)"
    )
    _contest(database, private=1, private_org=7)
    _problem(database)
    _join(database)
    _login(client)

    resp = client.get("/contest/c1/problem/p01")
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/contests")


def test_private_contest_visible_to_org_member(client, database):
    _user(database)
    database.execute(
        "INSERT INTO organizations (id, name, private, owner_id) "
        "VALUES (7, 'Secret Org', 1, 99)"
    )
    database.execute("INSERT INTO organization_members (org_id, user_id) VALUES (7, 1)")
    _contest(database, private=1, private_org=7)
    _problem(database)
    _join(database)
    _login(client)

    body = client.get("/contest/c1/problem/p01").data.decode()
    # The private badge links to the owning organization and names it.
    assert "/organization/7" in body
    assert "Secret Org" in body


def test_deep_link_without_joining_redirects_to_contest_page(client, database):
    _basic_setup(database, join=False)
    _login(client)

    resp = client.get("/contest/c1/problem/p01")
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/contest/c1/contestpage")
    assert "Join the contest before opening its problems." in _flashes(client)
    # No silent enrollment happened.
    assert (
        database.execute(
            "SELECT * FROM contest_users WHERE contest_id='c1' AND user_id=1"
        )
        == []
    )


def test_post_to_ended_contest_is_rejected(client, database):
    _basic_setup(database, start="-3 hours", end="-1 hour", join=False)
    _login(client)

    resp = client.post("/contest/c1/problem/p01", data={"answer": "answer"})
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/contest/c1")
    assert "This contest has ended; submissions are closed." in _flashes(client)
    assert database.execute("SELECT * FROM submissions") == []


def test_amc_style_problem_redirects_to_contest(client, database):
    _basic_setup(database, style="amc")
    _login(client)

    resp = client.get("/contest/c1/problem/p01")
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/contest/c1")


def test_aime_style_problem_redirects_to_contest(client, database):
    _basic_setup(database, style="aime")
    _login(client)

    resp = client.get("/contest/c1/problem/p01")
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/contest/c1")


def test_contest_not_started_blocks_regular_user(client, database):
    _basic_setup(database, start="+1 hour", end="+2 hours")
    _login(client)

    resp = client.get("/contest/c1/problem/p01")
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/contests")
    assert "The contest has not started yet!" in _flashes(client)


def test_contest_not_started_still_visible_to_admin(client, database):
    _basic_setup(database, start="+1 hour", end="+2 hours", perms=(ADMIN,))
    _login(client)

    resp = client.get("/contest/c1/problem/p01")
    assert resp.status_code == 200
    assert "Problem p01" in resp.data.decode()


def test_missing_contest_problem_renders_404_page(client, database):
    _basic_setup(database)
    _login(client)

    resp = client.get("/contest/c1/problem/zzz")
    assert resp.status_code == 404
    assert "does not exist" in resp.data.decode().lower()


def test_draft_problem_hidden_from_regular_user(client, database):
    _user(database)
    _contest(database)
    _problem(database, draft=1)
    _join(database)
    _login(client)

    assert client.get("/contest/c1/problem/p01").status_code == 404


def test_draft_problem_visible_to_content_manager(client, database):
    _user(database, perms=(CONTENT_MANAGER,))
    _contest(database)
    _problem(database, draft=1)
    _join(database)
    _login(client)

    resp = client.get("/contest/c1/problem/p01")
    assert resp.status_code == 200
    assert "Publish problem" in resp.data.decode()


def test_disqualified_user_sees_notice_instead_of_problem(client, database):
    _user(database)
    _contest(database)
    _problem(database)
    _join(database, points=-999999)
    _login(client)

    resp = client.get("/contest/c1/problem/p01")
    assert resp.status_code == 200
    assert "You are disqualified from this contest" in resp.data.decode()


# ---------------------------------------------------------------------------
# Guts unlock requirements
# ---------------------------------------------------------------------------


def _guts_setup(database, perms=()):
    _user(database, perms=perms)
    _contest(database, style="guts")
    _problem(database, pid="s1p1", category="Set 1")
    _problem(database, pid="s1p2", category="Set 1")
    _join(database)
    database.execute(
        "INSERT INTO contest_lock (contest_id, problem_id, required_id) "
        "VALUES ('c1', 's1p2', 's1p1')"
    )


def test_guts_locked_problem_is_refused(client, database):
    _guts_setup(database)
    _login(client)

    resp = client.get("/contest/c1/problem/s1p2")
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/contest/c1")
    assert "You have not solved the required problems to view this question!" in _flashes(
        client
    )


def test_guts_problem_unlocks_after_required_submission(client, database):
    _guts_setup(database)
    _login(client)
    database.execute(
        "INSERT INTO submissions (user_id, problem_id, contest_id, correct, submitted) "
        "VALUES (1, 's1p1', 'c1', 0, 'x')"
    )

    resp = client.get("/contest/c1/problem/s1p2")
    assert resp.status_code == 200
    assert "Problem s1p2" in resp.data.decode()


def test_guts_lock_bypassed_by_admin(client, database):
    _guts_setup(database, perms=(ADMIN,))
    _login(client)

    resp = client.get("/contest/c1/problem/s1p2")
    assert resp.status_code == 200
    assert "Problem s1p2" in resp.data.decode()


# ---------------------------------------------------------------------------
# Submission-limit counter
# ---------------------------------------------------------------------------


def test_zero_problem_limit_falls_back_to_contest_default(client, database):
    _user(database)
    _contest(database, default_submission_limit=4)
    _problem(database, submission_limit=0)
    _join(database)
    _login(client)
    database.execute(
        "INSERT INTO submissions (user_id, problem_id, contest_id, correct, submitted, "
        "date) VALUES (1, 'p01', 'c1', 0, 'x', datetime('now'))"
    )

    body = client.get("/contest/c1/problem/p01").data.decode()
    assert "<b>Submission Limit:</b> 4" in body
    assert "<b>3</b> submissions left" in body


def test_single_remaining_submission_is_singular(client, database):
    _user(database)
    _contest(database)
    _problem(database, submission_limit=2)
    _join(database)
    _login(client)
    database.execute(
        "INSERT INTO submissions (user_id, problem_id, contest_id, correct, submitted, "
        "date) VALUES (1, 'p01', 'c1', 0, 'x', datetime('now'))"
    )

    body = client.get("/contest/c1/problem/p01").data.decode()
    assert "<b>1</b> submission left" in body


def test_content_manager_has_no_submission_counter(client, database):
    _user(database, perms=(CONTENT_MANAGER,))
    _contest(database)
    _problem(database, submission_limit=2)
    _join(database)
    _login(client)

    body = client.get("/contest/c1/problem/p01").data.decode()
    assert "submissions left" not in body


# ---------------------------------------------------------------------------
# Navigation: standard style
# ---------------------------------------------------------------------------


def test_basic_problem_links_to_first_numbered_problem(client, database):
    _user(database)
    _contest(database)
    _problem(database, pid="basic")
    _problem(database, pid="p01")
    _join(database)
    _login(client)

    body = client.get("/contest/c1/problem/basic").data.decode()
    assert 'href="/contest/c1/problem/p01">Go to next contest problem' in body
    assert "Go to previous contest problem" not in body


def test_middle_problem_links_both_ways(client, database):
    _user(database)
    _contest(database)
    for pid in ("p01", "p02", "p03"):
        _problem(database, pid=pid)
    _join(database)
    _login(client)

    body = client.get("/contest/c1/problem/p02").data.decode()
    assert 'href="/contest/c1/problem/p03">Go to next contest problem' in body
    assert 'href="/contest/c1/problem/p01">Go to previous contest problem' in body


def test_last_problem_has_no_next_link(client, database):
    _user(database)
    _contest(database)
    for pid in ("p01", "p02"):
        _problem(database, pid=pid)
    _join(database)
    _login(client)

    body = client.get("/contest/c1/problem/p02").data.decode()
    assert "Go to next contest problem" not in body
    assert 'href="/contest/c1/problem/p01">Go to previous contest problem' in body


def test_non_numeric_problem_id_gets_no_navigation(client, database):
    _user(database)
    _contest(database)
    _problem(database, pid="pAA")
    _problem(database, pid="p01")
    _join(database)
    _login(client)

    resp = client.get("/contest/c1/problem/pAA")
    assert resp.status_code == 200
    body = resp.data.decode()
    assert "Go to next contest problem" not in body
    assert "Go to previous contest problem" not in body


# ---------------------------------------------------------------------------
# Navigation: full_solution / euclid style
# ---------------------------------------------------------------------------


def test_full_solution_navigation_sorts_numeric_before_text(client, database):
    _user(database)
    # 'euclid' is a legacy alias normalised to full_solution.
    _contest(database, style="euclid")
    for pid in ("1", "2", "10", "bonus"):
        _problem(database, pid=pid)
    _join(database)
    _login(client)

    body = client.get("/contest/c1/problem/2").data.decode()
    # Numeric ids sort numerically (10 after 2), non-numeric ids sort last.
    assert 'href="/contest/c1/problem/10">Go to next contest problem' in body
    assert 'href="/contest/c1/problem/1">Go to previous contest problem' in body

    body = client.get("/contest/c1/problem/bonus").data.decode()
    assert "Go to next contest problem" not in body
    assert 'href="/contest/c1/problem/10">Go to previous contest problem' in body


def test_full_solution_first_problem_has_no_previous(client, database):
    _user(database)
    _contest(database, style="full_solution")
    for pid in ("1", "2"):
        _problem(database, pid=pid)
    _join(database)
    _login(client)

    body = client.get("/contest/c1/problem/1").data.decode()
    assert 'href="/contest/c1/problem/2">Go to next contest problem' in body
    assert "Go to previous contest problem" not in body


# ---------------------------------------------------------------------------
# Navigation: guts style
# ---------------------------------------------------------------------------


def _guts_sets(database, perms=()):
    _user(database, perms=perms)
    _contest(database, style="guts")
    for set_no in (1, 2, 3):
        for prob_no in (1, 2, 3):
            _problem(database, pid=f"s{set_no}p{prob_no}", category=f"Set {set_no}")
    _join(database)


def test_guts_middle_problem_links_within_its_set(client, database):
    _guts_sets(database)
    _login(client)

    body = client.get("/contest/c1/problem/s2p2").data.decode()
    assert 'href="/contest/c1/problem/s2p3">Go to next contest problem' in body
    assert 'href="/contest/c1/problem/s2p1">Go to previous contest problem' in body


def test_guts_basic_problem_has_no_in_set_navigation(client, database):
    _guts_sets(database)
    _problem(database, pid="basic", category="Set 1")
    _login(client)

    resp = client.get("/contest/c1/problem/basic")
    assert resp.status_code == 200
    body = resp.data.decode()
    assert "Go to next contest problem" not in body
    assert "Go to previous contest problem" not in body


def test_guts_set_bonus_problem_has_no_navigation(client, database):
    _guts_sets(database)
    _problem(database, pid="set_bonus", category="Bonus")
    _login(client)

    resp = client.get("/contest/c1/problem/set_bonus")
    assert resp.status_code == 200
    body = resp.data.decode()
    assert "Go to next contest problem" not in body
    assert "Go to previous contest problem" not in body


def test_guts_bad_problem_id_warns_managers_only(client, database):
    _guts_sets(database, perms=(PROBLEM_MANAGER,))
    _problem(database, pid="weird", category="Set 1")
    _login(client)

    resp = client.get("/contest/c1/problem/weird")
    assert resp.status_code == 200
    assert "Guts contest problem IDs should follow the format s1p1." in resp.data.decode()


def test_guts_bad_problem_id_is_silent_for_regular_user(client, database):
    _guts_sets(database)
    _problem(database, pid="weird", category="Set 1")
    _login(client)

    resp = client.get("/contest/c1/problem/weird")
    assert resp.status_code == 200
    assert (
        "Guts contest problem IDs should follow the format s1p1."
        not in resp.data.decode()
    )


# ---------------------------------------------------------------------------
# Window timer
# ---------------------------------------------------------------------------


def test_expired_window_blocks_access(client, database):
    _user(database)
    _contest(database, use_window_timer=1, window_time_seconds=60)
    _problem(database)
    # The user's window started well over 60 seconds ago.
    _join(database, end_time="2000-01-01 00:00:00")
    _login(client)

    resp = client.get("/contest/c1/problem/p01")
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/contests")
    assert any(
        "timed window for this contest has expired" in msg for msg in _flashes(client)
    )


def test_expired_window_does_not_block_admin(client, database):
    _user(database, perms=(ADMIN,))
    _contest(database, use_window_timer=1, window_time_seconds=60)
    _problem(database)
    _join(database, end_time="2000-01-01 00:00:00")
    _login(client)

    resp = client.get("/contest/c1/problem/p01")
    assert resp.status_code == 200
    # Remaining time is deeply negative, so the countdown is floored at zero.
    assert _timer_value(resp) == "00:00:00"


def test_active_window_shows_remaining_time(client, database):
    _user(database)
    _contest(database, use_window_timer=1, window_time_seconds=7200)
    _problem(database)
    _login(client)
    # end_time an hour from now -> roughly one hour remaining.
    database.execute(
        "INSERT INTO contest_users (contest_id, user_id, points, end_time) "
        "VALUES ('c1', 1, 0, datetime('now', '+1 hour'))"
    )

    resp = client.get("/contest/c1/problem/p01")
    assert resp.status_code == 200
    # A live countdown just under one hour, not the floored-at-zero value.
    assert re.fullmatch(r"(00:5\d:\d\d|01:00:00)", _timer_value(resp))


def test_elapsed_window_blocks_the_problem_page(client, database):
    """A closed window closes immediately, not after a second window's grace.

    This previously asserted a 200: the expiry test was
    ``(now - end_time) > window_time_seconds``, which only fires once a *second*
    full window has passed, so a contestant kept reading for twice their
    allotted time. The check is now ``now >= end_time``.
    """
    _user(database)
    _contest(database, use_window_timer=1, window_time_seconds=7200)
    _problem(database)
    _login(client)
    # The window closed ten seconds ago.
    database.execute(
        "INSERT INTO contest_users (contest_id, user_id, points, end_time) "
        "VALUES ('c1', 1, 0, datetime('now', '-10 seconds'))"
    )

    resp = client.get("/contest/c1/problem/p01")
    assert resp.status_code == 302


def test_ended_contest_shows_no_timer(client, database):
    _basic_setup(
        database,
        start="-3 hours",
        end="-1 hour",
        use_window_timer=1,
        window_time_seconds=60,
    )
    _login(client)

    resp = client.get("/contest/c1/problem/p01")
    assert resp.status_code == 200
    body = resp.data.decode()
    assert "This contest has ended" in body
    assert "Submission Limit" not in body


# ---------------------------------------------------------------------------
# Standard style: answers are saved as drafts, not submitted
# ---------------------------------------------------------------------------


def test_standard_answer_is_saved_as_draft(client, database):
    _basic_setup(database)
    _login(client)

    resp = client.post("/contest/c1/problem/p01", data={"answer": "42"})
    assert resp.status_code == 200
    body = resp.data.decode()
    assert "Answer saved for preview." in body
    # The saved value is echoed back into the answer box.
    assert 'value="42"' in body
    with client.session_transaction() as sess:
        assert sess["drafts"]["c1"]["p01"] == "42"
    # Saving a draft must not create a submission.
    assert database.execute("SELECT * FROM submissions") == []


def test_saved_draft_is_restored_on_later_get(client, database):
    _basic_setup(database)
    _login(client)
    client.post("/contest/c1/problem/p01", data={"answer": "my draft"})

    body = client.get("/contest/c1/problem/p01").data.decode()
    assert 'value="my draft"' in body


def test_standard_rejects_non_printable_answer(client, database):
    _basic_setup(database)
    _login(client)

    resp = client.post("/contest/c1/problem/p01", data={"answer": "café"})
    assert resp.status_code == 200
    assert "Invalid answer" in resp.data.decode()
    with client.session_transaction() as sess:
        assert "drafts" not in sess or not sess["drafts"]


def test_standard_rejects_empty_answer(client, database):
    _basic_setup(database)
    _login(client)

    resp = client.post("/contest/c1/problem/p01", data={"answer": ""})
    assert resp.status_code == 200
    assert "Invalid answer" in resp.data.decode()
    assert database.execute("SELECT * FROM submissions") == []


# ---------------------------------------------------------------------------
# File-submit problems
# ---------------------------------------------------------------------------


def _file_setup(database):
    _user(database)
    _contest(database)
    _problem(database, file_submit=1)
    _join(database)


def test_file_problem_get_renders_upload_form(client, database):
    _file_setup(database)
    _login(client)

    body = client.get("/contest/c1/problem/p01").data.decode()
    assert 'type="file"' in body
    assert "View Your Most Recent Submission" in body


def test_file_submit_without_file_flashes_error(client, database):
    _file_setup(database)
    _login(client)

    resp = client.post("/contest/c1/problem/p01", data={})
    assert resp.status_code == 200
    assert "No file selected" in resp.data.decode()
    assert database.execute("SELECT * FROM submissions") == []


def test_file_submit_with_blank_filename_flashes_error(client, database):
    _file_setup(database)
    _login(client)

    resp = client.post(
        "/contest/c1/problem/p01",
        data={"file": (io.BytesIO(b"data"), "")},
        content_type="multipart/form-data",
    )
    assert resp.status_code == 200
    assert "No file selected" in resp.data.decode()


def test_file_submit_rejects_disallowed_extension(client, database):
    _file_setup(database)
    _login(client)

    resp = client.post(
        "/contest/c1/problem/p01",
        data={"file": (io.BytesIO(b"#!/bin/sh\n"), "exploit.sh")},
        content_type="multipart/form-data",
    )
    assert resp.status_code == 200
    assert "Invalid file type" in resp.data.decode()
    assert database.execute("SELECT * FROM submissions") == []
    assert not os.path.isdir(os.path.join("dl", "c1"))


def test_file_submit_rejects_oversized_file(client, database):
    _file_setup(database)
    _login(client)

    oversized = io.BytesIO(b"\0" * (10 * 1024 * 1024 + 1))
    resp = client.post(
        "/contest/c1/problem/p01",
        data={"file": (oversized, "solution.pdf")},
        content_type="multipart/form-data",
    )
    assert resp.status_code == 200
    assert "File is too large" in resp.data.decode()
    assert "Maximum size for PDF files is 10 MB" in resp.data.decode()
    assert database.execute("SELECT * FROM submissions") == []


def test_file_submit_stores_upload_and_records_submission(client, database):
    _file_setup(database)
    _login(client)

    resp = client.post(
        "/contest/c1/problem/p01",
        data={"file": (io.BytesIO(b"%PDF-1.4 fake"), "my solution.pdf")},
        content_type="multipart/form-data",
    )
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/contest/c1/problem/p01")
    assert "File uploaded successfully" in _flashes(client)

    stored = os.listdir(os.path.join("dl", "c1", "1", "p01"))
    assert len(stored) == 1 and stored[0].endswith(".pdf")

    rows = database.execute(
        "SELECT * FROM submissions WHERE contest_id='c1' AND problem_id='p01'"
    )
    assert len(rows) == 1
    assert rows[0]["correct"] == 1 and rows[0]["graded"] == 0


def test_repeat_file_submit_keeps_one_submission_row(client, database):
    _file_setup(database)
    _login(client)
    for name in ("first.png", "second.jpg"):
        resp = client.post(
            "/contest/c1/problem/p01",
            data={"file": (io.BytesIO(b"binary"), name)},
            content_type="multipart/form-data",
        )
        assert resp.status_code == 302

    rows = database.execute(
        "SELECT * FROM submissions WHERE contest_id='c1' AND problem_id='p01'"
    )
    assert len(rows) == 1
    # Both uploads are kept on disk; only the submission row is reused.
    stored = os.listdir(os.path.join("dl", "c1", "1", "p01"))
    assert sorted(os.path.splitext(f)[1] for f in stored) == [".jpg", ".png"]


def test_file_submit_marks_existing_submission_ungraded(client, database):
    _file_setup(database)
    _login(client)
    database.execute(
        "INSERT INTO submissions (user_id, problem_id, contest_id, correct, graded, "
        "point_gained) VALUES (1, 'p01', 'c1', 1, 1, 8)"
    )

    resp = client.post(
        "/contest/c1/problem/p01",
        data={"file": (io.BytesIO(b"jpegdata"), "resubmit.jpeg")},
        content_type="multipart/form-data",
    )
    assert resp.status_code == 302
    row = database.execute(
        "SELECT * FROM submissions WHERE contest_id='c1' AND problem_id='p01'"
    )[0]
    assert row["graded"] == 0


# ---------------------------------------------------------------------------
# Scored submit path (non-standard styles)
# ---------------------------------------------------------------------------


def _scored_setup(
    database,
    perms=(),
    flag="answer",
    submission_limit=-1,
    show_verdict=1,
    score_users=-1,
    score_min=0,
    score_max=0,
    point_value=10,
    start="-1 hour",
    end="+1 hour",
    join=True,
):
    _user(database, perms=perms)
    _contest(
        database, style="full_solution", show_verdict=show_verdict, start=start, end=end
    )
    _problem(
        database,
        pid="p01",
        flag=flag,
        submission_limit=submission_limit,
        score_users=score_users,
        score_min=score_min,
        score_max=score_max,
        point_value=point_value,
    )
    if join:
        _join(database)


def test_scored_submit_rejects_invalid_answer_with_400(client, database):
    _scored_setup(database)
    _login(client)

    resp = client.post("/contest/c1/problem/p01", data={"answer": "é"})
    assert resp.status_code == 400
    assert "Invalid answer" in resp.data.decode()
    assert database.execute("SELECT * FROM submissions") == []


def test_scored_submit_records_incorrect_answer_with_verdict(client, database):
    _scored_setup(database, submission_limit=3)
    _login(client)

    resp = client.post("/contest/c1/problem/p01", data={"answer": "wrong"})
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/contest/c1/problem/p01")
    assert "Your answer is incorrect. You have 2 submission(s) left." in _flashes(client)
    rows = database.execute("SELECT * FROM submissions")
    assert len(rows) == 1
    assert rows[0]["correct"] == 0 and rows[0]["submitted"] == "wrong"


def test_scored_submit_hides_verdict_when_disabled(client, database):
    _scored_setup(database, submission_limit=3, show_verdict=0)
    _login(client)

    client.post("/contest/c1/problem/p01", data={"answer": "wrong"})
    assert (
        "Your submission has been successfully recorded into our database. "
        "You have 2 submission(s) left." in _flashes(client)
    )


def test_unlimited_submissions_reported_as_infinity(client, database):
    _scored_setup(database, submission_limit=-1)
    _login(client)

    client.post("/contest/c1/problem/p01", data={"answer": "wrong"})
    assert any("∞ submission(s) left" in msg for msg in _flashes(client))


def test_submission_limit_blocks_further_answers(client, database):
    _scored_setup(database, submission_limit=1)
    _login(client)
    database.execute(
        "INSERT INTO submissions (user_id, problem_id, contest_id, correct, submitted, "
        "date) VALUES (1, 'p01', 'c1', 0, 'x', datetime('now'))"
    )

    resp = client.post("/contest/c1/problem/p01", data={"answer": "answer"})
    assert resp.status_code == 200
    assert (
        "You have reached your submission limit of 1 for this question."
        in resp.data.decode()
    )
    # The blocked attempt was not stored, and no solve was credited.
    assert len(database.execute("SELECT * FROM submissions")) == 1
    assert database.execute("SELECT * FROM contest_solved") == []


def test_correct_answer_awards_static_points(client, database):
    _scored_setup(database, submission_limit=5, point_value=25)
    _login(client)

    resp = client.post("/contest/c1/problem/p01", data={"answer": "  answer  "})
    assert resp.status_code == 302
    assert any(
        "Congratulations! You have solved this problem!" in msg
        for msg in _flashes(client)
    )
    assert database.execute(
        "SELECT * FROM contest_solved WHERE contest_id='c1' AND user_id=1 "
        "AND problem_id='p01'"
    )
    assert (
        database.execute(
            "SELECT points FROM contest_users WHERE contest_id='c1' AND user_id=1"
        )[0]["points"]
        == 25
    )
    assert database.execute("SELECT * FROM submissions")[0]["correct"] == 1


def test_correct_answer_without_verdict_reports_recorded_only(client, database):
    _scored_setup(database, submission_limit=5, show_verdict=0)
    _login(client)

    client.post("/contest/c1/problem/p01", data={"answer": "answer"})
    messages = _flashes(client)
    assert any("successfully recorded into our database" in msg for msg in messages)
    assert not any("Congratulations" in msg for msg in messages)


def test_second_correct_answer_does_not_double_score(client, database):
    _scored_setup(database, point_value=25)
    _login(client)
    client.post("/contest/c1/problem/p01", data={"answer": "answer"})
    client.post("/contest/c1/problem/p01", data={"answer": "answer"})

    assert len(database.execute("SELECT * FROM contest_solved")) == 1
    assert (
        database.execute(
            "SELECT points FROM contest_users WHERE contest_id='c1' AND user_id=1"
        )[0]["points"]
        == 25
    )


def test_correct_answer_applies_dynamic_scoring(client, database):
    _scored_setup(
        database, point_value=500, score_users=-40, score_min=100, score_max=500
    )
    _login(client)

    resp = client.post("/contest/c1/problem/p01", data={"answer": "answer"})
    assert resp.status_code == 302
    # The solver is credited the pre-solve value and then absorbs the decay
    # applied to every solver, so they end up on the post-solve value.
    value_before = dynamic_score(100, 500, -40, 0)
    expected_new_value = dynamic_score(100, 500, -40, 1)
    assert expected_new_value < value_before  # the curve actually decayed
    assert expected_new_value < 500  # ...and below the configured maximum
    assert (
        database.execute(
            "SELECT points FROM contest_users WHERE contest_id='c1' AND user_id=1"
        )[0]["points"]
        == expected_new_value
    )
    assert database.execute("SELECT * FROM contest_solved WHERE user_id=1")
    assert (
        database.execute(
            "SELECT point_value FROM contest_problems WHERE contest_id='c1' "
            "AND problem_id='p01'"
        )[0]["point_value"]
        == expected_new_value
    )


def test_ended_contest_wrong_answer_gives_no_credit(client, database):
    _scored_setup(database, perms=(SITE_TESTER,), start="-3 hours", end="-1 hour")
    _login(client)

    resp = client.post("/contest/c1/problem/p01", data={"answer": "wrong"})
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/contest/c1/problem/p01")
    assert "Your answer is incorrect" in _flashes(client)
    assert database.execute("SELECT * FROM contest_solved") == []
    # Practice submissions after the contest are not recorded.
    assert database.execute("SELECT * FROM submissions") == []


def test_ended_contest_correct_answer_marks_solved_without_points(client, database):
    _scored_setup(
        database, perms=(SITE_TESTER,), start="-3 hours", end="-1 hour", point_value=25
    )
    _login(client)

    resp = client.post("/contest/c1/problem/p01", data={"answer": "answer"})
    assert resp.status_code == 302
    assert "Congratulations! You have solved this problem!" in _flashes(client)
    assert (
        len(
            database.execute(
                "SELECT * FROM contest_solved WHERE user_id=1 AND problem_id='p01'"
            )
        )
        == 1
    )
    assert (
        database.execute(
            "SELECT points FROM contest_users WHERE contest_id='c1' AND user_id=1"
        )[0]["points"]
        == 0
    )


def test_ended_contest_correct_answer_is_idempotent(client, database):
    _scored_setup(database, perms=(SITE_TESTER,), start="-3 hours", end="-1 hour")
    _login(client)
    client.post("/contest/c1/problem/p01", data={"answer": "answer"})
    client.post("/contest/c1/problem/p01", data={"answer": "answer"})

    assert len(database.execute("SELECT * FROM contest_solved")) == 1


def test_admin_bypasses_submission_limit(client, database):
    _scored_setup(database, perms=(ADMIN,), submission_limit=1)
    _login(client)
    database.execute(
        "INSERT INTO submissions (user_id, problem_id, contest_id, correct, submitted, "
        "date) VALUES (1, 'p01', 'c1', 0, 'x', datetime('now'))"
    )

    resp = client.post("/contest/c1/problem/p01", data={"answer": "wrong"})
    assert resp.status_code == 302
    assert any("∞ submission(s) left" in msg for msg in _flashes(client))
    assert len(database.execute("SELECT * FROM submissions")) == 2
