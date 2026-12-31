"""Behavioural coverage for ``views.api.annual_report``.

The endpoint aggregates a whole year of activity into a single JSON payload.
These tests drive it through every branch it owns: the year whitelist, the
"user has nothing to report" early return, the per-day/per-month accumulators
(including the repeat-day, repeat-month and missing-``point_value`` paths), the
earliest-non-contest-AC scan, the most-attempted-problem fallback, the rating
history block and the contest-participation block.
"""

import json

import pytest


PW_HASH = (
    "pbkdf2:sha256:150000$XoLKRd3I$2dbdacb6a37de2168298e419c6c54e768d2"
    "42aee475aadf1fa9e6c30aa02997f"
)
PASSWORD = "CTFOJadmin"


def _add_user(database, uid, username):
    database.execute(
        (
            "INSERT INTO users(id, username, password, email, join_date, banned, "
            "verified, twofa) VALUES(?, ?, ?, ?, datetime('now'), 0, 1, 0)"
        ),
        uid,
        username,
        PW_HASH,
        f"{username}@example.com",
    )


def _add_problem(database, pid, name, points):
    database.execute(
        (
            "INSERT INTO problems(id, name, point_value, category, flag) "
            "VALUES(?, ?, ?, 'general', 'flag')"
        ),
        pid,
        name,
        points,
    )


def _add_submission(database, uid, pid, date, correct=1, contest_id=None):
    database.execute(
        (
            "INSERT INTO submissions(date, user_id, problem_id, contest_id, correct) "
            "VALUES(?, ?, ?, ?, ?)"
        ),
        date,
        uid,
        pid,
        contest_id,
        correct,
    )


def _add_contest(database, cid, name, start, end):
    database.execute(
        "INSERT INTO contests(id, name, start, end) VALUES(?, ?, ?, ?)",
        cid,
        name,
        start,
        end,
    )


def _login(client, username):
    resp = client.post("/login", data={"username": username, "password": PASSWORD})
    assert resp.status_code == 302, "login should redirect on success"


def _report(client, year=2025):
    resp = client.get(f"/api/annualreport/{year}")
    return resp, json.loads(resp.data)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def rich_year(database):
    """A 2025 with three active users and a fully-populated user #1.

    User #1's 2025 (all submission timestamps below are UTC; the endpoint
    reports in America/New_York):

    * ``p1`` 2025-03-10 14:30Z -> 10:30 ET, first non-contest AC seen
    * ``p2`` 2025-03-10 20:00Z -> 16:00 ET, same day and later -> no new earliest
    * ``p3`` 2025-03-25 09:15Z -> 05:15 ET, becomes the earliest AC
    * ``p4`` 2025-07-04 16:00Z -> no row in ``problems`` so ``point_value`` is NULL
    * ``p5`` 2025-01-02 06:00Z -> 01:00 ET but inside a contest, so it is skipped
      by the earliest-AC scan even though it is the earliest time of day.
    """
    for uid, name in ((1, "alice"), (2, "bob"), (3, "carol")):
        _add_user(database, uid, name)

    _add_problem(database, "p1", "Problem One", 10)
    _add_problem(database, "p2", "Problem Two", 20)
    _add_problem(database, "p3", "Problem Three", 30)
    # p4 deliberately has no row in `problems` -> LEFT JOIN yields NULL points.
    _add_problem(database, "p5", "Problem Five", 50)

    _add_submission(database, 1, "p1", "2025-03-10 14:30:00")
    _add_submission(database, 1, "p2", "2025-03-10 20:00:00")
    _add_submission(database, 1, "p3", "2025-03-25 09:15:00")
    _add_submission(database, 1, "p4", "2025-07-04 16:00:00")
    _add_submission(database, 1, "p5", "2025-01-02 06:00:00", contest_id="c1")
    # Two wrong attempts make p1 the most-attempted non-contest problem.
    _add_submission(database, 1, "p1", "2025-03-09 12:00:00", correct=0)
    _add_submission(database, 1, "p1", "2025-03-10 13:00:00", correct=0)
    # Outside the reporting window: 2024-12-31 21:00 ET and 2026-01-01 ET.
    _add_submission(database, 1, "p2", "2024-06-01 12:00:00")
    _add_submission(database, 1, "p3", "2026-02-01 12:00:00")

    _add_submission(database, 2, "p1", "2025-05-01 12:00:00")
    _add_submission(database, 2, "p2", "2025-05-02 12:00:00")
    _add_submission(database, 3, "p1", "2025-05-03 12:00:00")

    _add_contest(
        database, "c1", "Winter Open", "2025-01-01 12:00:00", "2025-02-01 00:00:00"
    )
    _add_contest(
        database, "c2", "Spring Cup", "2025-05-01 12:00:00", "2025-06-01 00:00:00"
    )
    _add_contest(database, "c3", "Old Cup", "2024-05-01 12:00:00", "2024-06-01 00:00:00")
    _add_contest(
        database, "c4", "Secret Cup", "2025-08-01 12:00:00", "2025-09-01 00:00:00"
    )

    for cid, uid, points, hidden in (
        ("c1", 1, 50, 0),
        ("c1", 2, 80, 0),
        ("c2", 1, 100, 0),
        ("c2", 2, 30, 0),
        ("c3", 1, 10, 0),
        ("c4", 1, 999, 1),
    ):
        database.execute(
            (
                "INSERT INTO contest_users(contest_id, user_id, points, hidden) "
                "VALUES(?, ?, ?, ?)"
            ),
            cid,
            uid,
            points,
            hidden,
        )

    for rid, uid, cid, rating, date in (
        (1, 1, "c1", 1500, "2025-02-01 00:00:00"),
        (2, 1, "c2", 1800, "2025-06-01 00:00:00"),
        (3, 2, "c1", 2000, "2025-02-01 00:00:00"),
        (4, 1, "c3", 2500, "2024-06-01 00:00:00"),
    ):
        database.execute(
            (
                "INSERT INTO rating_updates(id, user_id, contest_id, rating, date) "
                "VALUES(?, ?, ?, ?, ?)"
            ),
            rid,
            uid,
            cid,
            rating,
            date,
        )
    return database


# ---------------------------------------------------------------------------
# Auth + year validation
# ---------------------------------------------------------------------------


def test_annual_report_requires_login(client, database):
    resp = client.get("/api/annualreport/2025")
    assert resp.status_code == 401
    assert json.loads(resp.data)["status"] == "fail"
    assert json.loads(resp.data)["message"] == "Unauthorized"


def test_annual_report_rejects_unsupported_years(client, database):
    _add_user(database, 1, "alice")
    _login(client, "alice")
    for year in ("2023", "2027", "abc", "20250"):
        resp, payload = _report(client, year)
        assert resp.status_code == 400, year
        assert payload["status"] == "fail"
        assert payload["message"] == "Invalid year"
        assert "data" not in payload


def test_annual_report_accepts_2024_and_scopes_to_that_year(client, database):
    """2024 is the other whitelisted year and must not see 2025 activity."""
    _add_user(database, 1, "alice")
    _add_problem(database, "p1", "Problem One", 10)
    _add_problem(database, "p2", "Problem Two", 20)
    # 2024-01-01 04:00Z is 2023-12-31 23:00 ET -> before the 2024 window.
    _add_submission(database, 1, "p1", "2024-01-01 04:00:00")
    _add_submission(database, 1, "p2", "2024-08-20 15:00:00")
    _add_submission(database, 1, "p1", "2025-08-20 15:00:00")
    _login(client, "alice")

    resp, payload = _report(client, 2024)
    assert resp.status_code == 200
    data = payload["data"]
    assert data["problem solved"] == 1
    assert data["point gained"] == 20
    assert data["most active month"] == 8
    assert data["# solved by month"] == [0, 0, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0]


def test_annual_report_accepts_2026_and_scopes_to_that_year(client, database):
    """2026 is the current wrap year and must not see 2025 activity."""
    _add_user(database, 1, "alice")
    _add_problem(database, "p1", "Problem One", 10)
    _add_problem(database, "p2", "Problem Two", 20)
    _add_submission(database, 1, "p1", "2025-11-20 15:00:00")
    # 2026-01-01 04:00Z is 2025-12-31 23:00 ET -> before the 2026 window.
    _add_submission(database, 1, "p1", "2026-01-01 04:00:00")
    _add_submission(database, 1, "p2", "2026-12-20 15:00:00")
    _login(client, "alice")

    resp, payload = _report(client, 2026)
    assert resp.status_code == 200
    data = payload["data"]
    assert data["problem solved"] == 1
    assert data["point gained"] == 20
    assert data["most active month"] == 12


def test_default_annual_report_year_is_2026():
    import default_settings

    assert default_settings.ANNUAL_REPORT_YEAR == 2026


# ---------------------------------------------------------------------------
# The "nothing to report" early return
# ---------------------------------------------------------------------------


def test_annual_report_empty_for_user_without_solves(client, database):
    """A user with no correct submissions gets the untouched default payload."""
    _add_user(database, 1, "alice")
    _add_user(database, 2, "bob")
    _add_problem(database, "p1", "Problem One", 10)
    # Someone else solved things, and alice only has a wrong submission.
    _add_submission(database, 2, "p1", "2025-04-01 12:00:00")
    _add_submission(database, 1, "p1", "2025-04-01 12:00:00", correct=0)
    _login(client, "alice")

    resp, payload = _report(client)
    assert resp.status_code == 200
    assert payload["status"] == "success"
    data = payload["data"]
    assert data["problem solved"] == 0
    assert data["problem solved %"] == 0
    assert data["point gained"] == 0
    assert data["days spent"] == 0
    assert data["most active date"] == ""
    assert data["# solved by month"] == [0] * 12
    assert data["earliest submission"] is None
    # The early return happens before any of the later sections run, so their
    # defaults survive untouched.
    assert data["highest rating"] == -1
    assert data["# of contest participated"] == 0
    assert data["most attempted problem id"] == ""


def test_annual_report_empty_when_database_has_no_submissions_at_all(client, database):
    """Zero site-wide activity must not blow up on the ranking division."""
    _add_user(database, 1, "alice")
    _login(client, "alice")

    resp, payload = _report(client)
    assert resp.status_code == 200
    assert payload["data"]["problem solved"] == 0
    assert payload["data"]["point gained %"] == 0


# ---------------------------------------------------------------------------
# The full aggregation
# ---------------------------------------------------------------------------


def test_annual_report_full_aggregation(client, rich_year):
    _login(client, "alice")
    resp, payload = _report(client)
    assert resp.status_code == 200
    assert payload["status"] == "success"
    data = payload["data"]

    # Section 1: solve/point counts and percentile ranks against 3 active users.
    assert data["problem solved"] == 5
    assert data["point gained"] == 110  # p4 contributes NULL, not 0
    assert data["problem solved %"] == pytest.approx(1 - 1 / 3)
    assert data["point gained %"] == pytest.approx(1 - 1 / 3)

    # Section 2: day/month accumulators in Eastern time.
    # 1.2, 3.10 (x2), 3.25 and 7.4 -> four distinct days.
    assert data["days spent"] == 4
    assert data["most active date"] == "3.10"
    assert data["most active date solved"] == 2
    assert data["most active date point"] == 30  # 10 + 20
    assert data["most active month"] == 3
    assert data["most active month solved"] == 3
    assert data["most active month point"] == 60  # 10 + 20 + 30
    assert data["# solved by month"] == [1, 0, 3, 0, 0, 0, 1, 0, 0, 0, 0, 0]

    # Section 2b: earliest non-contest AC of the day. p5 is earlier in the day
    # (01:00 ET) but belongs to a contest, so p3 at 05:15 ET wins.
    assert data["earliest submission"] == "5:15"
    assert data["earliest submit problem id"] == "p3"
    assert data["earliest submit problem name"] == "Problem Three"

    # Section 3: most attempted non-contest problem (1 AC + 2 rejected).
    assert data["# of attempts on most attempted problem"] == 3
    assert data["most attempted problem id"] == "p1"
    assert data["most attempted problem name"] == "Problem One"

    # Section 4: best rating of the year, and the site rank at that moment.
    # Bob sat on 2000 when alice peaked at 1800, so alice was #2.
    assert data["highest rating"] == 1800
    assert data["highest rating contest id"] == "c2"
    assert data["highest rating contest name"] == "Spring Cup"
    assert data["highest rating ranking"] == 2

    # Section 5: contests whose end falls in the window and are not hidden.
    # c3 ended in 2024 and c4 is hidden, so only c1 and c2 count.
    assert data["# of contest participated"] == 2
    assert data["highest contest ranking"] == 1  # beat bob 100-30 in c2
    assert data["highest ranking contest id"] == "c2"
    assert data["highest ranking contest name"] == "Spring Cup"

    # Untouched defaults for the statistics the endpoint cannot compute yet.
    assert data["triangulate attempts"] == []
    assert data["highest triangulate score"] == 0


def test_annual_report_is_per_user(client, rich_year):
    """Bob solved two problems and never led a contest."""
    _login(client, "bob")
    resp, payload = _report(client)
    assert resp.status_code == 200
    data = payload["data"]

    assert data["problem solved"] == 2
    assert data["point gained"] == 30
    assert data["problem solved %"] == pytest.approx(1 - 2 / 3)
    assert data["days spent"] == 2
    assert data["most active month"] == 5
    assert data["earliest submission"] == "8:00"
    assert data["highest rating"] == 2000
    assert data["highest rating contest name"] == "Winter Open"
    assert data["highest rating ranking"] == 1
    assert data["# of contest participated"] == 2
    assert data["highest contest ranking"] == 1  # beat alice 80-50 in c1
    assert data["highest ranking contest id"] == "c1"


def test_annual_report_contest_only_solver(client, database):
    """Every AC is inside a contest: no earliest AC, no most-attempted problem."""
    _add_user(database, 1, "alice")
    _add_problem(database, "p1", "Problem One", 10)
    _add_problem(database, "p2", "Problem Two", 40)
    _add_submission(database, 1, "p1", "2025-09-15 18:00:00", contest_id="c1")
    _add_submission(database, 1, "p2", "2025-09-16 18:00:00", contest_id="c1")
    _add_contest(
        database, "c1", "Autumn Cup", "2025-09-15 00:00:00", "2025-09-20 00:00:00"
    )
    # Hidden participation must not be counted.
    database.execute(
        (
            "INSERT INTO contest_users(contest_id, user_id, points, hidden) "
            "VALUES('c1', 1, 90, 1)"
        )
    )
    _login(client, "alice")

    resp, payload = _report(client)
    assert resp.status_code == 200
    data = payload["data"]

    assert data["problem solved"] == 2
    assert data["point gained"] == 50
    assert data["days spent"] == 2
    assert data["most active month"] == 9
    # The earliest-AC scan skips contest submissions entirely.
    assert data["earliest submission"] is None
    assert data["earliest submit problem id"] == ""
    # No non-contest submission at all -> the fallback nulls both fields.
    assert data["# of attempts on most attempted problem"] == 0
    assert data["most attempted problem id"] is None
    assert data["most attempted problem name"] is None
    # No rating update and only hidden contest participation.
    assert data["highest rating"] == -1
    assert data["highest rating contest id"] == ""
    assert data["# of contest participated"] == 0
    assert data["highest contest ranking"] == 0


def test_annual_report_unrated_solver_with_visible_contest(client, database):
    """Contest section runs even when the rating section is skipped."""
    _add_user(database, 1, "alice")
    _add_problem(database, "p1", "Problem One", 10)
    _add_submission(database, 1, "p1", "2025-11-05 15:00:00")
    _add_contest(
        database, "c9", "November Sprint", "2025-11-01 00:00:00", "2025-11-10 00:00:00"
    )
    database.execute(
        (
            "INSERT INTO contest_users(contest_id, user_id, points, hidden) "
            "VALUES('c9', 1, 42, 0)"
        )
    )
    _login(client, "alice")

    resp, payload = _report(client)
    assert resp.status_code == 200
    data = payload["data"]

    assert data["highest rating"] == -1
    assert data["highest rating contest name"] == ""
    assert data["# of contest participated"] == 1
    assert data["highest contest ranking"] == 1
    assert data["highest ranking contest id"] == "c9"
    assert data["highest ranking contest name"] == "November Sprint"
    assert data["earliest submission"] == "10:00"
    assert data["most active date"] == "11.5"


def test_annual_report_window_edges_are_eastern_time(client, database):
    """The report includes the full Eastern calendar year."""
    _add_user(database, 1, "alice")
    _add_user(database, 2, "bob")
    for problem_id, points, timestamp in (
        ("before", 100, "2025-01-01T04:59:59.999999Z"),
        ("first", 10, "2025-01-01T05:00Z"),
        ("previous-day", 20, "2025-12-30 17:00:00"),
        ("last", 30, "2026-01-01T04:59:59.999999Z"),
        ("next-year", 200, "2026-01-01 05:00:00"),
        ("after", 300, "2026-01-01T05:00:00.000001Z"),
    ):
        _add_problem(database, problem_id, problem_id, points)
        _add_submission(database, 1, problem_id, timestamp)
    # A later solve with a different separator must not replace the midnight AC.
    _add_submission(database, 1, "first", "2025-01-01 06:30:00")
    _add_submission(database, 1, "last", "2026-01-01 04:59:57.5", correct=0)
    _add_submission(database, 1, "last", "2026-01-01 04:59:59.5", correct=0)
    _add_submission(database, 1, "last", "2026-01-01T05:00Z", correct=0)
    _add_submission(database, 2, "next-year", "2026-01-01 05:00:00")
    _login(client, "alice")

    resp, payload = _report(client)
    assert resp.status_code == 200
    data = payload["data"]
    assert data["problem solved"] == 3
    assert data["problem solved %"] == 0
    assert data["point gained"] == 60
    assert data["days spent"] == 3
    assert data["# solved by month"] == [1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 2]
    assert data["earliest submission"] == "0:00"
    assert data["earliest submit problem id"] == "first"
    assert data["most attempted problem id"] == "last"
    assert data["# of attempts on most attempted problem"] == 3


def test_annual_report_contests_and_ratings_use_the_eastern_window(client, database):
    _add_user(database, 1, "alice")
    _add_user(database, 2, "bob")
    _add_user(database, 3, "carol")
    _add_problem(database, "practice", "Practice", 10)
    _add_submission(database, 1, "practice", "2025-07-03 12:00:00")
    for contest_id, ends, rating in (
        ("prior", "2025-01-01T04:59:59.999999Z", 2500),
        ("first", "2025-01-01T05:00Z", 1500),
        ("last", "2026-01-01T04:59:59.999999Z", 1800),
        ("next", "2026-01-01 05:00:00", 3000),
    ):
        _add_contest(database, contest_id, contest_id, "2024-12-01 12:00:00", ends)
        database.execute(
            "INSERT INTO contest_users(contest_id, user_id, points) VALUES(?, 1, 10)",
            contest_id,
        )
        database.execute(
            "INSERT INTO rating_updates(user_id, contest_id, rating, date) "
            "VALUES(1, ?, ?, ?)",
            contest_id,
            rating,
            ends,
        )
    database.execute(
        "INSERT INTO contest_users(contest_id, user_id, points) VALUES('first', 2, 20)"
    )
    # Bob's next-year update must not affect the ranking at Alice's 2025 peak.
    database.execute(
        "INSERT INTO rating_updates(user_id, contest_id, rating, date) "
        "VALUES(2, 'next', 2000, '2026-01-01 05:00:00')"
    )
    # A rating already held at the start of 2025 still counts for that snapshot.
    database.execute(
        "INSERT INTO rating_updates(user_id, contest_id, rating, date) "
        "VALUES(3, 'prior', 2000, '2025-01-01 04:59:59')"
    )
    _login(client, "alice")

    resp, payload = _report(client)
    assert resp.status_code == 200
    data = payload["data"]
    assert data["# of contest participated"] == 2
    assert data["highest ranking contest id"] == "last"
    assert data["highest rating"] == 1800
    assert data["highest rating contest id"] == "last"
    assert data["highest rating ranking"] == 2


def test_annual_report_missing_problem_metadata_scores_zero(client, database):
    """A submission whose problem row is gone contributes 0 points, not None."""
    _add_user(database, 1, "alice")
    _add_submission(database, 1, "ghost1", "2025-02-10 15:00:00")
    _add_submission(database, 1, "ghost2", "2025-02-10 16:00:00")
    _login(client, "alice")

    resp, payload = _report(client)
    assert resp.status_code == 200
    data = payload["data"]
    assert data["problem solved"] == 2
    assert data["point gained"] is None  # SUM over only-NULL points
    assert data["most active date"] == "2.10"
    assert data["most active date point"] == 0
    assert data["most active month point"] == 0
    assert data["earliest submit problem name"] is None
