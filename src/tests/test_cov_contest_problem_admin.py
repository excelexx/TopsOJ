"""Behavioural tests for the contest problem-administration routes.

Covers ``/contest/<id>/problem-defaults`` and ``/contest/<id>/addproblem``
(``views.contest.contest_problem_defaults`` / ``contest_add_problem``) plus the
two lazy schema-migration helpers those routes depend on
(``ensure_contest_freeze_column`` / ``ensure_contest_problem_defaults_table``).

Every case asserts on observable behaviour: the HTTP status, the redirect
target, the flashed message rendered into the response, and/or the rows the
request wrote to ``contest_problem_defaults`` / ``contest_problems`` /
``contest_lock``.
"""

import io
import os

from datetime import datetime, timedelta, timezone

from werkzeug.security import generate_password_hash

from helpers import USER_PERM
from views.contest import (
    ensure_contest_freeze_column,
    ensure_contest_problem_defaults_table,
)


PASSWORD = "CoverageP4ss!"

# The exact set of columns conftest's contest_problem_defaults table predates.
LEGACY_DEFAULTS_DDL = (
    "CREATE TABLE 'contest_problem_defaults' ("
    "'contest_id' varchar(32) NOT NULL PRIMARY KEY, "
    "'score_type' varchar(16) NOT NULL DEFAULT('static'), "
    "'point_value' integer, 'score_min' integer, 'score_max' integer, "
    "'score_users' integer, 'category' varchar(64), "
    "'submission_limit' integer, 'draft' boolean NOT NULL DEFAULT(0), "
    "'file_submit' boolean NOT NULL DEFAULT(0))"
)

CONTESTS_DDL_NO_FREEZE = (
    "CREATE TABLE 'contests' ('id' varchar(32) NOT NULL UNIQUE, "
    "'name' varchar(256) NOT NULL, 'start' datetime NOT NULL, "
    "'end' datetime NOT NULL, 'scoreboard_visible' boolean NOT NULL DEFAULT (1), "
    "'style' varchar(64) NOT NULL DEFAULT('standard'), "
    "'private' boolean NOT NULL DEFAULT(0), 'private_org' integer)"
)


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _columns(database, table):
    return {
        row["name"]
        for row in database.execute("SELECT name FROM pragma_table_info(:t)", t=table)
    }


def _make_user(database, uid, username, perms=()):
    database.execute(
        (
            "INSERT INTO users (id, username, password, email, verified) "
            "VALUES (:id, :u, :p, :e, 1)"
        ),
        id=uid,
        u=username,
        p=generate_password_hash(PASSWORD),
        e=f"{username}@example.com",
    )
    for perm in perms:
        database.execute(
            "INSERT INTO user_perms (user_id, perm_id) VALUES (:u, :p)",
            u=uid,
            p=USER_PERM[perm],
        )
    return uid


def _login(client, username):
    response = client.post("/login", data={"username": username, "password": PASSWORD})
    assert response.status_code == 302, "login fixture user failed to sign in"


def _admin(client, database, uid=1, username="siteadmin"):
    _make_user(database, uid, username, perms=("ADMIN",))
    _login(client, username)
    return uid


def _contest(
    database,
    contest_id="cov",
    style="standard",
    private=0,
    private_org=None,
    hours_ago=1,
    hours_left=5,
    default_submission_limit=-1,
):
    now = datetime.now(timezone.utc)
    database.execute(
        (
            "INSERT INTO contests (id, name, start, end, style, private, "
            "private_org, default_submission_limit) "
            "VALUES (:id, :name, :start, :end, :style, :priv, :org, :lim)"
        ),
        id=contest_id,
        name=f"Contest {contest_id}",
        start=(now - timedelta(hours=hours_ago)).strftime("%Y-%m-%d %H:%M:%S"),
        end=(now + timedelta(hours=hours_left)).strftime("%Y-%m-%d %H:%M:%S"),
        style=style,
        priv=private,
        org=private_org,
        lim=default_submission_limit,
    )
    return contest_id


def _seed_defaults(database, contest_id, **overrides):
    """Insert a contest_problem_defaults row, creating the modern columns first."""
    ensure_contest_problem_defaults_table()
    values = {
        "score_type": "static",
        "point_value": 5,
        "score_min": 0,
        "score_max": 0,
        "score_users": -1,
        "category": "General",
        "submission_limit": 0,
        "total_problems": None,
        "total_sets": None,
        "problems_per_set": None,
        "guts_enforce_naming": 1,
        "guts_problem_id_regex": None,
        "guts_category_regex": None,
        "draft": 0,
        "file_submit": 0,
    }
    values.update(overrides)
    columns = ", ".join(["contest_id"] + list(values))
    placeholders = ", ".join([":contest_id"] + [f":{k}" for k in values])
    database.execute(
        f"INSERT INTO contest_problem_defaults ({columns}) VALUES ({placeholders})",
        contest_id=contest_id,
        **values,
    )


def _defaults_row(database, contest_id):
    rows = database.execute(
        "SELECT * FROM contest_problem_defaults WHERE contest_id=:c", c=contest_id
    )
    return rows[0] if rows else None


def _empty_file():
    """A file part whose filename is empty, i.e. 'no upload chosen'."""
    return (io.BytesIO(b""), "")


def _problem_form(**overrides):
    form = {
        "id": "prob1",
        "name": "Problem One",
        "description_md": "statement",
        "description_html": "<p>statement</p>",
        "hints_md": "hint",
        "hints_html": "<p>hint</p>",
        "category": "General",
        "answer": "42",
        "score_type": "static",
        "point_value": "7",
        "file": _empty_file(),
    }
    form.update(overrides)
    return form


# ---------------------------------------------------------------------------
# ensure_contest_freeze_column
# ---------------------------------------------------------------------------


def test_ensure_contest_freeze_column_adds_and_is_idempotent(database):
    database.execute("DROP TABLE contests")
    database.execute(CONTESTS_DDL_NO_FREEZE)
    assert "freeze_seconds" not in _columns(database, "contests")

    ensure_contest_freeze_column()

    assert "freeze_seconds" in _columns(database, "contests")
    database.execute(
        "INSERT INTO contests (id, name, start, end) "
        "VALUES ('c1', 'C', '2020-01-01 00:00:00', '2030-01-01 00:00:00')"
    )
    assert (
        database.execute("SELECT freeze_seconds AS f FROM contests WHERE id='c1'")[0]["f"]
        == 0
    )

    # Second call must be a no-op rather than an ALTER TABLE duplicate-column error.
    ensure_contest_freeze_column()
    assert len([c for c in _columns(database, "contests") if c == "freeze_seconds"]) == 1


# ---------------------------------------------------------------------------
# ensure_contest_problem_defaults_table
# ---------------------------------------------------------------------------


def test_ensure_defaults_table_backfills_every_legacy_column(database):
    database.execute("DROP TABLE contest_problem_defaults")
    database.execute(LEGACY_DEFAULTS_DDL)
    legacy = _columns(database, "contest_problem_defaults")
    added = {
        "total_problems",
        "total_sets",
        "problems_per_set",
        "guts_enforce_naming",
        "guts_problem_id_regex",
        "guts_category_regex",
    }
    assert legacy & added == set()

    ensure_contest_problem_defaults_table()

    assert added <= _columns(database, "contest_problem_defaults")
    # The backfilled columns are usable and guts_enforce_naming defaults to on.
    database.execute(
        (
            "INSERT INTO contest_problem_defaults "
            "(contest_id, category, total_problems, total_sets, problems_per_set) "
            "VALUES ('c1', 'General', 25, 8, 3)"
        )
    )
    row = _defaults_row(database, "c1")
    assert (row["total_problems"], row["total_sets"], row["problems_per_set"]) == (
        25,
        8,
        3,
    )
    assert row["guts_enforce_naming"] == 1

    # Re-running against the already-migrated table must not raise.
    ensure_contest_problem_defaults_table()
    assert added <= _columns(database, "contest_problem_defaults")


def test_ensure_defaults_table_creates_table_from_nothing(database):
    database.execute("DROP TABLE contest_problem_defaults")

    ensure_contest_problem_defaults_table()

    assert "contest_id" in _columns(database, "contest_problem_defaults")
    assert _defaults_row(database, "anything") is None


# ---------------------------------------------------------------------------
# /contest/<id>/problem-defaults - access control
# ---------------------------------------------------------------------------


def test_problem_defaults_nonexistent_contest_404(client, database):
    _admin(client, database)
    response = client.get("/contest/ghost/problem-defaults")
    assert response.status_code == 404
    assert b"does not exist" in response.data


def test_problem_defaults_public_contest_rejects_plain_user(client, database):
    _make_user(database, 5, "plain")
    _login(client, "plain")
    _contest(database, "pub")

    response = client.post(
        "/contest/pub/problem-defaults",
        data={"score_type": "static", "category": "X", "point_value": "9"},
    )
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/contest/pub")
    assert _defaults_row(database, "pub") is None


def test_problem_defaults_private_contest_rejects_non_member(client, database):
    _make_user(database, 5, "outsider")
    _login(client, "outsider")
    database.execute(
        "INSERT INTO organizations (id, name, owner_id) VALUES (7, 'Org', 99)"
    )
    _contest(database, "priv", private=1, private_org=7)

    response = client.get("/contest/priv/problem-defaults", follow_redirects=True)
    assert b"do not have permission to edit problem defaults" in response.data


def test_problem_defaults_private_contest_allows_org_admin(client, database):
    _make_user(database, 5, "orgadmin")
    _login(client, "orgadmin")
    database.execute(
        "INSERT INTO organizations (id, name, owner_id) VALUES (7, 'Org', 99)"
    )
    database.execute(
        "INSERT INTO organization_members (org_id, user_id, admin) VALUES (7, 5, 1)"
    )
    _contest(database, "priv", private=1, private_org=7)

    response = client.get("/contest/priv/problem-defaults")
    assert response.status_code == 200
    assert b"Problem Defaults" in response.data


def test_problem_defaults_public_contest_allows_contest_admin(client, database):
    _make_user(database, 5, "coach")
    _login(client, "coach")
    _contest(database, "pub")
    database.execute(
        "INSERT INTO contest_users (contest_id, user_id, admin) VALUES ('pub', 5, 1)"
    )

    response = client.get("/contest/pub/problem-defaults")
    assert response.status_code == 200
    assert b"Problem Defaults" in response.data


def test_problem_defaults_rejected_after_contest_ends(client, database):
    _admin(client, database)
    _contest(database, "over", hours_ago=10, hours_left=-5)

    response = client.get("/contest/over/problem-defaults")
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/contest/over")


# ---------------------------------------------------------------------------
# /contest/<id>/problem-defaults - GET
# ---------------------------------------------------------------------------


def test_problem_defaults_get_prefills_saved_values(client, database):
    _admin(client, database)
    _contest(database, "euc", style="euclid")
    _seed_defaults(database, "euc", category="Geometry", point_value=13, file_submit=1)

    response = client.get("/contest/euc/problem-defaults")
    assert response.status_code == 200
    assert b'value="Geometry"' in response.data
    assert b'value="13"' in response.data
    # 'euclid' normalises to full_solution, which is the only style offering
    # the file-submission toggle.
    assert b'name="filesubmission"' in response.data


def test_problem_defaults_get_without_saved_row_renders_blank_form(client, database):
    _admin(client, database)
    _contest(database, "fresh")

    response = client.get("/contest/fresh/problem-defaults")
    assert response.status_code == 200
    assert b"Problem Defaults" in response.data
    assert _defaults_row(database, "fresh") is None


# ---------------------------------------------------------------------------
# /contest/<id>/problem-defaults - guts set validation
# ---------------------------------------------------------------------------


def _guts_form(**overrides):
    form = {
        "score_type": "static",
        "category": "Set 1",
        "point_value": "10",
        "submission_limit": "",
    }
    form.update(overrides)
    return form


def test_guts_defaults_requires_sets_and_per_set_together(client, database):
    _admin(client, database)
    _contest(database, "guts", style="guts")

    response = client.post(
        "/contest/guts/problem-defaults", data=_guts_form(total_sets="8")
    )
    assert response.status_code == 400
    assert b"must be provided together" in response.data
    assert _defaults_row(database, "guts") is None


def test_guts_defaults_rejects_non_integer_set_counts(client, database):
    _admin(client, database)
    _contest(database, "guts", style="guts")

    response = client.post(
        "/contest/guts/problem-defaults",
        data=_guts_form(total_sets="eight", problems_per_set="3"),
    )
    assert response.status_code == 400
    assert b"must be positive integers" in response.data
    assert _defaults_row(database, "guts") is None


def test_guts_defaults_rejects_zero_set_counts(client, database):
    _admin(client, database)
    _contest(database, "guts", style="guts")

    response = client.post(
        "/contest/guts/problem-defaults",
        data=_guts_form(total_sets="0", problems_per_set="3"),
    )
    assert response.status_code == 400
    assert b"must be positive integers" in response.data


def test_guts_defaults_saves_set_counts_and_ignores_total_problems(client, database):
    _admin(client, database)
    _contest(database, "guts", style="guts")

    response = client.post(
        "/contest/guts/problem-defaults",
        data=_guts_form(
            total_sets="8",
            problems_per_set="3",
            total_problems="99",
            guts_enforce_naming="on",
            guts_problem_id_regex=r"^s\d+p\d+$",
            guts_category_regex=r"^Set \d+$",
        ),
    )
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/contest/guts")
    row = _defaults_row(database, "guts")
    assert (row["total_sets"], row["problems_per_set"]) == (8, 3)
    assert row["total_problems"] is None
    assert row["guts_enforce_naming"] == 1
    assert row["guts_problem_id_regex"] == r"^s\d+p\d+$"


def test_guts_defaults_without_set_counts_clears_them(client, database):
    _admin(client, database)
    _contest(database, "guts", style="guts")
    _seed_defaults(database, "guts", total_sets=4, problems_per_set=2)

    response = client.post("/contest/guts/problem-defaults", data=_guts_form())
    assert response.status_code == 302
    row = _defaults_row(database, "guts")
    assert row["total_sets"] is None
    assert row["problems_per_set"] is None
    # The checkbox was absent from the form, so naming enforcement is turned off.
    assert row["guts_enforce_naming"] == 0


def test_guts_defaults_rejects_unsafe_problem_id_regex(client, database):
    _admin(client, database)
    _contest(database, "guts", style="guts")

    response = client.post(
        "/contest/guts/problem-defaults",
        data=_guts_form(guts_problem_id_regex="(?=evil)x"),
    )
    assert response.status_code == 400
    assert b"Problem ID regex for guts contests is invalid" in response.data
    assert _defaults_row(database, "guts") is None


def test_guts_defaults_rejects_unsafe_category_regex(client, database):
    _admin(client, database)
    _contest(database, "guts", style="guts")

    response = client.post(
        "/contest/guts/problem-defaults",
        data=_guts_form(guts_problem_id_regex=r"^s\d+p\d+$", guts_category_regex="(a+)+"),
    )
    assert response.status_code == 400
    assert b"Category regex for guts contests is invalid" in response.data
    assert _defaults_row(database, "guts") is None


# ---------------------------------------------------------------------------
# /contest/<id>/problem-defaults - non-guts validation and persistence
# ---------------------------------------------------------------------------


def test_defaults_rejects_non_integer_total_problems(client, database):
    _admin(client, database)
    _contest(database, "std")

    response = client.post(
        "/contest/std/problem-defaults",
        data={
            "score_type": "static",
            "category": "General",
            "point_value": "10",
            "total_problems": "lots",
        },
    )
    assert response.status_code == 400
    assert b"Total problems must be a positive integer" in response.data


def test_defaults_rejects_zero_total_problems(client, database):
    _admin(client, database)
    _contest(database, "std")

    response = client.post(
        "/contest/std/problem-defaults",
        data={
            "score_type": "static",
            "category": "General",
            "point_value": "10",
            "total_problems": "0",
        },
    )
    assert response.status_code == 400
    assert b"Total problems must be a positive integer" in response.data


def test_defaults_rejects_submission_limit_below_minus_one(client, database):
    _admin(client, database)
    _contest(database, "std")

    response = client.post(
        "/contest/std/problem-defaults",
        data={
            "score_type": "static",
            "category": "General",
            "point_value": "10",
            "submission_limit": "-5",
        },
    )
    assert response.status_code == 400
    assert b"Submission limit must be -1, 0, or a positive integer" in response.data


def test_defaults_rejects_unknown_score_type(client, database):
    _admin(client, database)
    _contest(database, "std")

    response = client.post(
        "/contest/std/problem-defaults",
        data={"score_type": "quadratic", "category": "General", "point_value": "10"},
    )
    assert response.status_code == 400
    assert b"Invalid scoring type selected" in response.data


def test_defaults_requires_category(client, database):
    _admin(client, database)
    _contest(database, "std")

    response = client.post(
        "/contest/std/problem-defaults",
        data={"score_type": "static", "category": "", "point_value": "10"},
    )
    assert response.status_code == 400
    assert b"You have not entered all required fields" in response.data


def test_defaults_dynamic_requires_all_three_score_fields(client, database):
    _admin(client, database)
    _contest(database, "std")

    response = client.post(
        "/contest/std/problem-defaults",
        data={
            "score_type": "dynamic",
            "category": "General",
            "min_point_value": "10",
            "max_point_value": "100",
        },
    )
    assert response.status_code == 400
    assert b"You have not entered all required fields" in response.data
    assert _defaults_row(database, "std") is None


def test_defaults_static_requires_point_value(client, database):
    _admin(client, database)
    _contest(database, "std")

    response = client.post(
        "/contest/std/problem-defaults",
        data={"score_type": "static", "category": "General", "point_value": ""},
    )
    assert response.status_code == 400
    assert b"You have not entered all required fields" in response.data
    assert _defaults_row(database, "std") is None


def test_defaults_dynamic_saves_and_rewrites_existing_problems(client, database):
    _admin(client, database)
    _contest(database, "std")
    database.execute(
        (
            "INSERT INTO contest_problems (contest_id, problem_id, name, "
            "point_value, category, flag, draft, submission_limit) "
            "VALUES ('std', 'p1', 'P1', 1, 'Old', '42', 1, 3)"
        )
    )

    response = client.post(
        "/contest/std/problem-defaults",
        data={
            "score_type": "dynamic",
            "category": "Algebra",
            "min_point_value": "10",
            "max_point_value": "100",
            "users_point_value": "4",
            "submission_limit": "6",
            "total_problems": "25",
        },
    )
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/contest/std")

    row = _defaults_row(database, "std")
    assert row["score_type"] == "dynamic"
    assert (
        row["point_value"],
        row["score_min"],
        row["score_max"],
        row["score_users"],
    ) == (100, 10, 100, 4)
    assert row["total_problems"] == 25
    assert row["submission_limit"] == 6

    problem = database.execute(
        "SELECT * FROM contest_problems WHERE contest_id='std' AND problem_id='p1'"
    )[0]
    assert (
        problem["score_min"],
        problem["score_max"],
        problem["score_users"],
        problem["point_value"],
    ) == (10, 100, 4, 100)
    assert problem["category"] == "Algebra"
    assert problem["submission_limit"] == 6
    # Draft status is a publication decision and must survive a defaults save.
    assert problem["draft"] == 1


def test_defaults_static_resets_dynamic_scoring_on_existing_problems(client, database):
    _admin(client, database)
    _contest(database, "std")
    database.execute(
        (
            "INSERT INTO contest_problems (contest_id, problem_id, name, "
            "point_value, category, flag, score_min, score_max, score_users) "
            "VALUES ('std', 'p1', 'P1', 100, 'Old', '42', 10, 100, 4)"
        )
    )

    response = client.post(
        "/contest/std/problem-defaults",
        data={
            "score_type": "static",
            "category": "Counting",
            "point_value": "20",
            "submission_limit": "",
        },
    )
    assert response.status_code == 302

    row = _defaults_row(database, "std")
    assert (
        row["score_type"],
        row["point_value"],
        row["score_min"],
        row["score_max"],
        row["score_users"],
    ) == ("static", 20, 0, 0, -1)
    # A blank submission limit is stored as 0 (unlimited-by-contest-default).
    assert row["submission_limit"] == 0

    problem = database.execute("SELECT * FROM contest_problems WHERE contest_id='std'")[0]
    assert (
        problem["score_min"],
        problem["score_max"],
        problem["score_users"],
        problem["point_value"],
    ) == (0, 0, -1, 20)


def test_defaults_second_save_updates_the_same_row(client, database):
    _admin(client, database)
    _contest(database, "std")
    form = {"score_type": "static", "category": "First", "point_value": "5"}
    assert client.post("/contest/std/problem-defaults", data=form).status_code == 302

    form["category"] = "Second"
    form["point_value"] = "9"
    assert client.post("/contest/std/problem-defaults", data=form).status_code == 302

    rows = database.execute(
        "SELECT * FROM contest_problem_defaults WHERE contest_id='std'"
    )
    assert len(rows) == 1
    assert rows[0]["category"] == "Second"
    assert rows[0]["point_value"] == 9


def test_defaults_file_submit_only_persists_for_full_solution(client, database):
    _admin(client, database)
    _contest(database, "fs", style="full_solution")
    _contest(database, "std")
    form = {
        "score_type": "static",
        "category": "General",
        "point_value": "5",
        "filesubmission": "on",
        "draft": "on",
    }

    assert client.post("/contest/fs/problem-defaults", data=form).status_code == 302
    assert client.post("/contest/std/problem-defaults", data=form).status_code == 302

    assert _defaults_row(database, "fs")["file_submit"] == 1
    assert _defaults_row(database, "std")["file_submit"] == 0
    assert _defaults_row(database, "std")["draft"] == 1


# ---------------------------------------------------------------------------
# /contest/<id>/addproblem - access control
# ---------------------------------------------------------------------------


def test_add_problem_nonexistent_contest_404(client, database):
    _admin(client, database)
    response = client.get("/contest/ghost/addproblem")
    assert response.status_code == 404
    assert b"does not exist" in response.data


def test_add_problem_public_contest_rejects_plain_user(client, database):
    _make_user(database, 5, "plain")
    _login(client, "plain")
    _contest(database, "pub")

    response = client.post("/contest/pub/addproblem", data=_problem_form())
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/contest/pub")
    assert database.execute("SELECT * FROM contest_problems") == []


def test_add_problem_private_contest_rejects_non_member(client, database):
    _make_user(database, 5, "outsider")
    _login(client, "outsider")
    database.execute(
        "INSERT INTO organizations (id, name, owner_id) VALUES (7, 'Org', 99)"
    )
    _contest(database, "priv", private=1, private_org=7)

    response = client.get("/contest/priv/addproblem", follow_redirects=True)
    assert b"do not have permission to add problem" in response.data


def test_add_problem_private_contest_allows_org_owner(client, database):
    _make_user(database, 5, "owner")
    _login(client, "owner")
    database.execute(
        "INSERT INTO organizations (id, name, owner_id) VALUES (7, 'Org', 5)"
    )
    _contest(database, "priv", private=1, private_org=7)

    response = client.get("/contest/priv/addproblem")
    assert response.status_code == 200
    assert b"Create Problem" in response.data


def test_add_problem_rejected_after_contest_ends(client, database):
    _admin(client, database)
    _contest(database, "over", hours_ago=10, hours_left=-5)

    response = client.get("/contest/over/addproblem")
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/contest/over")


# ---------------------------------------------------------------------------
# /contest/<id>/addproblem - GET form
# ---------------------------------------------------------------------------


def test_add_problem_get_numbers_the_next_standard_problem(client, database):
    _admin(client, database)
    _contest(database, "std")
    for index in (1, 2):
        database.execute(
            (
                "INSERT INTO contest_problems (contest_id, problem_id, name, flag) "
                "VALUES ('std', :pid, :name, '42')"
            ),
            pid=f"p{index}",
            name=f"Problem {index}",
        )

    response = client.get("/contest/std/addproblem")
    assert response.status_code == 200
    assert b"const nextProblemNumber = 3;" in response.data
    # The existing-problem picker is a guts-only feature.
    assert b"Problem 1 (p1)" not in response.data


def test_add_problem_get_counts_guts_problems_matching_configured_regex(client, database):
    _admin(client, database)
    _contest(database, "guts", style="guts")
    _seed_defaults(
        database,
        "guts",
        guts_problem_id_regex=r"^round\d+$",
        guts_category_regex=r"^Set \d+$",
    )
    for pid in ("round1", "round2", "s1p1", "warmup"):
        database.execute(
            (
                "INSERT INTO contest_problems (contest_id, problem_id, name, flag) "
                "VALUES ('guts', :pid, :pid, '42')"
            ),
            pid=pid,
        )

    response = client.get("/contest/guts/addproblem")
    assert response.status_code == 200
    # round1, round2 (configured regex) plus s1p1 (built-in fallback) = 3.
    assert b"const nextProblemNumber = 4;" in response.data
    # Guts forms offer the existing problems as unlock prerequisites.
    assert b"warmup (warmup)" in response.data


def test_add_problem_get_survives_unsafe_stored_guts_regex(client, database):
    _admin(client, database)
    _contest(database, "guts", style="guts")
    _seed_defaults(database, "guts", guts_problem_id_regex="(?=nope)x")
    for pid in ("s1p1", "s1p2", "basic"):
        database.execute(
            (
                "INSERT INTO contest_problems (contest_id, problem_id, name, flag) "
                "VALUES ('guts', :pid, :pid, '42')"
            ),
            pid=pid,
        )

    response = client.get("/contest/guts/addproblem")
    assert response.status_code == 200
    # The unsafe pattern is discarded, so only the built-in s<N>p<N> form counts.
    assert b"const nextProblemNumber = 3;" in response.data


def test_add_problem_get_skips_counting_when_naming_not_enforced(client, database):
    _admin(client, database)
    _contest(database, "guts", style="guts")
    _seed_defaults(
        database, "guts", guts_enforce_naming=0, guts_problem_id_regex=r"^round\d+$"
    )
    for pid in ("round1", "round2"):
        database.execute(
            (
                "INSERT INTO contest_problems (contest_id, problem_id, name, flag) "
                "VALUES ('guts', :pid, :pid, '42')"
            ),
            pid=pid,
        )

    response = client.get("/contest/guts/addproblem")
    assert response.status_code == 200
    # No configured pattern is applied and neither id matches s<N>p<N>.
    assert b"const nextProblemNumber = 1;" in response.data


# ---------------------------------------------------------------------------
# /contest/<id>/addproblem - POST validation
# ---------------------------------------------------------------------------


def test_add_problem_requires_all_fields(client, database):
    _admin(client, database)
    _contest(database, "std")

    response = client.post("/contest/std/addproblem", data=_problem_form(name=""))
    assert response.status_code == 400
    assert b"You have not entered all required fields" in response.data
    assert database.execute("SELECT * FROM contest_problems") == []


def test_add_problem_rejects_invalid_problem_id(client, database):
    _admin(client, database)
    _contest(database, "std")

    response = client.post("/contest/std/addproblem", data=_problem_form(id="bad id!"))
    assert response.status_code == 400
    assert b"Invalid problem ID" in response.data


def test_add_problem_rejects_unprintable_answer(client, database):
    _admin(client, database)
    _contest(database, "std")

    response = client.post(
        "/contest/std/addproblem", data=_problem_form(answer="line1\nline2")
    )
    assert response.status_code == 400
    assert b"Invalid answer" in response.data


def test_add_problem_rejects_submission_limit_below_minus_one(client, database):
    _admin(client, database)
    _contest(database, "std")

    response = client.post(
        "/contest/std/addproblem", data=_problem_form(submission_limit="-4")
    )
    assert response.status_code == 400
    assert b"Submission limit must be -1, 0, or a positive integer" in response.data


def test_add_problem_inherits_contest_default_submission_limit(client, database):
    _admin(client, database)
    _contest(database, "std", default_submission_limit=5)

    response = client.post(
        "/contest/std/addproblem", data=_problem_form(submission_limit="")
    )
    assert response.status_code == 302
    row = database.execute("SELECT * FROM contest_problems WHERE problem_id='prob1'")[0]
    assert row["submission_limit"] == 5


def test_add_problem_rejects_duplicate_name_or_id(client, database):
    _admin(client, database)
    _contest(database, "std")
    database.execute(
        (
            "INSERT INTO contest_problems (contest_id, problem_id, name, flag) "
            "VALUES ('std', 'prob1', 'Problem One', '42')"
        )
    )

    response = client.post("/contest/std/addproblem", data=_problem_form(id="other"))
    assert response.status_code == 409
    assert b"already exists" in response.data
    assert len(database.execute("SELECT * FROM contest_problems")) == 1


def test_add_problem_dynamic_requires_all_score_fields(client, database):
    _admin(client, database)
    _contest(database, "std")

    response = client.post(
        "/contest/std/addproblem",
        data=_problem_form(
            score_type="dynamic", min_point_value="10", max_point_value="100"
        ),
    )
    assert response.status_code == 400
    assert b"You have not entered all required fields" in response.data
    assert database.execute("SELECT * FROM contest_problems") == []


def test_add_problem_static_requires_point_value(client, database):
    _admin(client, database)
    _contest(database, "std")

    response = client.post("/contest/std/addproblem", data=_problem_form(point_value=""))
    assert response.status_code == 400
    assert b"You have not entered all required fields" in response.data
    assert database.execute("SELECT * FROM contest_problems") == []


# ---------------------------------------------------------------------------
# /contest/<id>/addproblem - POST success paths
# ---------------------------------------------------------------------------


def test_add_problem_static_creates_row_and_metadata(client, database):
    _admin(client, database)
    _contest(database, "std")

    response = client.post(
        "/contest/std/addproblem",
        data=_problem_form(
            draft="on", instanced="on", flag_hint="two digits", submission_limit="3"
        ),
    )
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/contest/std/problem/prob1")

    row = database.execute("SELECT * FROM contest_problems WHERE contest_id='std'")[0]
    assert row["name"] == "Problem One"
    assert row["point_value"] == 7
    assert row["draft"] == 1
    assert row["instanced"] == 1
    assert row["flag_hint"] == "two digits"
    assert row["submission_limit"] == 3
    assert row["score_users"] == -1
    assert os.path.exists("metadata/contests/std/prob1/description.md")


def test_add_problem_dynamic_creates_row_with_decay_bounds(client, database):
    _admin(client, database)
    _contest(database, "std")

    response = client.post(
        "/contest/std/addproblem",
        data=_problem_form(
            score_type="dynamic",
            min_point_value="10",
            max_point_value="100",
            users_point_value="4",
        ),
    )
    assert response.status_code == 302
    row = database.execute("SELECT * FROM contest_problems WHERE contest_id='std'")[0]
    assert (
        row["point_value"],
        row["score_min"],
        row["score_max"],
        row["score_users"],
    ) == (100, 10, 100, 4)
    assert row["flag_hint"] == ""


def test_add_problem_full_solution_defaults_file_submit_off(client, database):
    _admin(client, database)
    _contest(database, "fs", style="full_solution")

    assert client.post("/contest/fs/addproblem", data=_problem_form()).status_code == 302
    assert (
        client.post(
            "/contest/fs/addproblem",
            data=_problem_form(id="prob2", name="Problem Two", filesubmission="on"),
        ).status_code
        == 302
    )

    rows = {
        row["problem_id"]: row
        for row in database.execute(
            "SELECT * FROM contest_problems WHERE contest_id='fs'"
        )
    }
    assert rows["prob1"]["file_submit"] == 0
    # The checkbox value is persisted verbatim rather than coerced to 0/1; it
    # is truthy either way, which is what the submission form keys off.
    assert rows["prob2"]["file_submit"] == "on"


def test_add_problem_uploaded_file_is_linked_in_description(client, database):
    _admin(client, database)
    _contest(database, "std")

    response = client.post(
        "/contest/std/addproblem",
        data=_problem_form(file=(io.BytesIO(b"zipbytes"), "attach.zip")),
    )
    assert response.status_code == 302
    assert os.path.exists("dl/std/prob1.zip")
    with open("metadata/contests/std/prob1/description.md") as handle:
        assert "[prob1.zip](/dl/std/prob1.zip)" in handle.read()


# ---------------------------------------------------------------------------
# /contest/<id>/addproblem - guts naming enforcement
# ---------------------------------------------------------------------------


def _guts_problem_form(**overrides):
    form = _problem_form(id="s1p1", name="Set 1 Problem 1", category="Set 1")
    form.update(overrides)
    return form


def test_add_guts_problem_rejects_non_conforming_id(client, database):
    _admin(client, database)
    _contest(database, "guts", style="guts")

    response = client.post(
        "/contest/guts/addproblem", data=_guts_problem_form(id="warmup")
    )
    assert response.status_code == 400
    assert b"problem IDs must match the configured pattern" in response.data
    assert database.execute("SELECT * FROM contest_problems") == []


def test_add_guts_problem_reports_unsafe_stored_id_pattern(client, database):
    _admin(client, database)
    _contest(database, "guts", style="guts")
    _seed_defaults(database, "guts", guts_problem_id_regex="(?=nope)x")

    response = client.post("/contest/guts/addproblem", data=_guts_problem_form())
    assert response.status_code == 400
    assert b"problem ID pattern is invalid" in response.data


def test_add_guts_problem_rejects_non_conforming_category(client, database):
    _admin(client, database)
    _contest(database, "guts", style="guts")

    response = client.post(
        "/contest/guts/addproblem", data=_guts_problem_form(category="Algebra")
    )
    assert response.status_code == 400
    assert b"categories must match the configured pattern" in response.data


def test_add_guts_problem_reports_unsafe_stored_category_pattern(client, database):
    _admin(client, database)
    _contest(database, "guts", style="guts")
    _seed_defaults(database, "guts", guts_category_regex="(a+)+")

    response = client.post("/contest/guts/addproblem", data=_guts_problem_form())
    assert response.status_code == 400
    assert b"category pattern is invalid" in response.data


def test_add_guts_problem_records_unlock_requirements(client, database):
    _admin(client, database)
    _contest(database, "guts", style="guts")
    database.execute(
        (
            "INSERT INTO contest_problems (contest_id, problem_id, name, flag) "
            "VALUES ('guts', 'basic', 'Basic', '42')"
        )
    )

    response = client.post(
        "/contest/guts/addproblem",
        data=_guts_problem_form(**{"selected_problems[]": ["basic", ""]}),
    )
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/contest/guts/problem/s1p1")

    locks = database.execute("SELECT * FROM contest_lock WHERE contest_id='guts'")
    assert len(locks) == 1
    assert (locks[0]["problem_id"], locks[0]["required_id"]) == ("s1p1", "basic")


def test_add_guts_problem_accepts_any_id_when_naming_not_enforced(client, database):
    _admin(client, database)
    _contest(database, "guts", style="guts")
    _seed_defaults(database, "guts", guts_enforce_naming=0)

    response = client.post(
        "/contest/guts/addproblem",
        data=_guts_problem_form(id="warmup", name="Warmup", category="Anything"),
    )
    assert response.status_code == 302
    assert (
        database.execute("SELECT * FROM contest_problems WHERE problem_id='warmup'")[0][
            "category"
        ]
        == "Anything"
    )
