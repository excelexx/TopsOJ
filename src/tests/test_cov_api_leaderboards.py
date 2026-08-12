"""Behavioural coverage for the leaderboard / profile endpoints of views.api.

Covers /api/weeklylb, /api/pvpleaderboard, /api/newpvprecord error paths,
/api/rating, /api/profile, /api/organizations, /api/announcements and the
/api/homepage helpers (``_strip_layout_prefix`` / ``_read_homepage_part``).

The PvP leaderboard delegates its ranking to ``math_pvp_leaderboard_sorter``,
a compiled pybind11 extension (see src/cpp) that is not built in CI, so these
tests install a recording stand-in in ``sys.modules``. That stand-in is what
lets the tests assert on the *interesting* part of the handler: how raw match
rows are aggregated into head-to-head edges and how the solver's index-based
answer is mapped back onto user ids and usernames.
"""

import json
import sys
import types

from werkzeug.security import generate_password_hash

import views.api as api_view

PASSWORD = "CorrectHorse1!"


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _make_user(database, uid, username, rating=None, banned=0):
    database.execute(
        "INSERT INTO users (id, username, password, email, join_date, verified, "
        "banned, rating) VALUES (?, ?, ?, ?, datetime('now'), 1, ?, ?)",
        uid,
        username,
        generate_password_hash(PASSWORD),
        f"{username}@example.com",
        banned,
        rating,
    )


def _login(client, username):
    resp = client.post("/login", data={"username": username, "password": PASSWORD})
    assert resp.status_code in (200, 302), resp.status_code
    return resp


def _payload(resp):
    return json.loads(resp.data)


def _create_pvp_tables(database):
    database.execute("CREATE TABLE pvp_user (userid integer PRIMARY KEY, root integer)")
    database.execute(
        "CREATE TABLE pvp_record (id integer PRIMARY KEY, winner_id integer, "
        "loser_id integer, match_time datetime DEFAULT(datetime('now')))"
    )


def _record(database, winner, loser, match_time):
    database.execute(
        "INSERT INTO pvp_record (winner_id, loser_id, match_time) VALUES (?, ?, ?)",
        winner,
        loser,
        match_time,
    )


class _RecordingSolver:
    """Stand-in for the compiled MathPvpRanking solver."""

    def __init__(self, result_fn):
        self.result_fn = result_fn
        self.calls = []

    def mathPvpRanking(self, n, m, edges):
        self.calls.append({"n": n, "m": m, "edges": [tuple(e) for e in edges]})
        return self.result_fn(n, m, edges)


def _install_fake_solver(monkeypatch, result_fn):
    solver = _RecordingSolver(result_fn)
    module = types.ModuleType("math_pvp_leaderboard_sorter")
    module.MathPvpRanking = lambda: solver
    monkeypatch.setitem(sys.modules, "math_pvp_leaderboard_sorter", module)
    return solver


class _FakeFiles:
    """Replacement for helpers.read_file that records the paths asked for."""

    def __init__(self, contents):
        self.contents = contents
        self.requested = []

    def __call__(self, filename, default=None):
        self.requested.append(filename)
        if filename in self.contents:
            return self.contents[filename]
        if default is None:
            raise FileNotFoundError(filename)
        return default


# ---------------------------------------------------------------------------
# /api/weeklylb
# ---------------------------------------------------------------------------


def _seed_weekly(database):
    """Four scorers (10/5/3/1 points this week) plus a banned high scorer."""
    for uid, name in ((1, "alice"), (2, "bob"), (3, "carol"), (4, "dave")):
        _make_user(database, uid, name)
    _make_user(database, 5, "eve", banned=1)
    for pid, value in (("p1", 10), ("p2", 5), ("p3", 3), ("p4", 1)):
        database.execute(
            "INSERT INTO problems (id, name, point_value, flag) VALUES (?, ?, ?, 'f')",
            pid,
            pid.upper(),
            value,
        )

    def solve(user_id, problem_id, when="datetime('now')"):
        database.execute(
            f"INSERT INTO submissions (date, user_id, problem_id, correct) "
            f"VALUES ({when}, ?, ?, 1)",
            user_id,
            problem_id,
        )

    solve(1, "p1")
    solve(2, "p2")
    solve(3, "p3")
    solve(4, "p4")
    # Duplicate solve of the same problem must not double-count (DISTINCT).
    solve(4, "p4")
    # Outside the seven day window: must not count towards dave's total.
    solve(4, "p1", when="datetime('now', '-30 days')")
    # Banned users are excluded even with the highest score of the week.
    solve(5, "p1")


def test_weekly_leaderboard_anonymous_returns_top_three(client, database):
    _seed_weekly(database)

    resp = client.get("/api/weeklylb")

    assert resp.status_code == 200
    board = _payload(resp)["data"]["leaderboard"]
    assert [row["username"] for row in board] == ["alice", "bob", "carol"]
    assert [row["rank"] for row in board] == [1, 2, 3]
    assert [row["total_points"] for row in board] == [10, 5, 3]


def test_weekly_leaderboard_logged_in_appends_own_row(client, database):
    _seed_weekly(database)
    _login(client, "dave")

    resp = client.get("/api/weeklylb")

    assert resp.status_code == 200
    board = _payload(resp)["data"]["leaderboard"]
    # Top three plus the requesting user, who sits outside the top three.
    assert [row["username"] for row in board] == ["alice", "bob", "carol", "dave"]
    assert board[-1]["rank"] == 4
    # Only the in-window solve of p4 counts; the 30-day-old p1 solve does not,
    # and the duplicate p4 submission is de-duplicated.
    assert board[-1]["total_points"] == 1
    assert "eve" not in [row["username"] for row in board]


def test_weekly_leaderboard_logged_in_user_already_in_top_three(client, database):
    _seed_weekly(database)
    _login(client, "alice")

    board = _payload(client.get("/api/weeklylb"))["data"]["leaderboard"]

    # alice is rank 1, so no extra row is appended even though the limit is 4.
    assert len(board) == 3
    assert board[0]["username"] == "alice"


def test_weekly_leaderboard_without_submissions_returns_null_totals(client, database):
    _make_user(database, 1, "alice")
    _make_user(database, 2, "bob")

    board = _payload(client.get("/api/weeklylb"))["data"]["leaderboard"]

    # Nobody scored, so the LEFT JOIN yields NULL sums and everyone ties at
    # rank 1 -- the endpoint must still answer instead of erroring.
    assert len(board) == 2
    assert all(row["total_points"] is None for row in board)
    assert all(row["rank"] == 1 for row in board)


# ---------------------------------------------------------------------------
# /api/pvpleaderboard
# ---------------------------------------------------------------------------


def test_pvp_leaderboard_requires_login(client, database):
    resp = client.get("/api/pvpleaderboard")

    assert resp.status_code == 401
    assert _payload(resp)["status"] == "fail"


def test_pvp_leaderboard_returns_empty_for_user_without_component(client, database):
    _create_pvp_tables(database)
    _make_user(database, 1, "alice")
    _login(client, "alice")

    resp = client.get("/api/pvpleaderboard")

    assert resp.status_code == 200
    assert _payload(resp)["data"] == {"users": []}


def test_pvp_leaderboard_aggregates_head_to_head_records(client, database, monkeypatch):
    _create_pvp_tables(database)
    for uid, name in ((1, "alice"), (2, "bob"), (3, "carol"), (4, "dave")):
        _make_user(database, uid, name)
        database.execute("INSERT INTO pvp_user (userid, root) VALUES (?, 1)", uid)
    # alice leads bob 2-1 -> one edge alice->bob
    _record(database, 1, 2, "2026-06-01 00:00:00")
    _record(database, 1, 2, "2026-06-02 00:00:00")
    _record(database, 2, 1, "2026-06-03 00:00:00")
    # bob and carol are level 1-1 -> a mutual pair of edges
    _record(database, 2, 3, "2026-06-04 00:00:00")
    _record(database, 3, 2, "2026-06-05 00:00:00")
    # dave sweeps carol 2-0; the winner here is the *second* member of the
    # sorted (carol, dave) pair, the mirror image of the alice/bob series.
    _record(database, 4, 3, "2026-06-06 00:00:00")
    _record(database, 4, 3, "2026-06-07 00:00:00")
    # Predates EARLIEST_DATE, so alice/carol must produce no edge at all.
    _record(database, 1, 3, "2020-01-01 00:00:00")

    solver = _install_fake_solver(
        monkeypatch, lambda n, m, edges: [[i] for i in range(n)]
    )
    _login(client, "alice")

    resp = client.get("/api/pvpleaderboard")

    assert resp.status_code == 200
    groups = _payload(resp)["data"]["users"]
    # The stub ranks every player into their own group, in solver-index order,
    # which is exactly the order the handler used when building the edges.
    order = [group[0]["id"] for group in groups]
    assert sorted(order) == [1, 2, 3, 4]
    assert {group[0]["id"]: group[0]["username"] for group in groups} == {
        1: "alice",
        2: "bob",
        3: "carol",
        4: "dave",
    }

    index = {uid: i for i, uid in enumerate(order)}
    call = solver.calls[0]
    assert call["n"] == 4
    assert call["m"] == 4
    assert set(call["edges"]) == {
        (index[1], index[2]),  # alice won the alice/bob series
        (index[2], index[3]),  # bob/carol tie -> both directions
        (index[3], index[2]),
        (index[4], index[3]),  # dave swept carol
    }


def test_pvp_leaderboard_preserves_tied_groups(client, database, monkeypatch):
    _create_pvp_tables(database)
    for uid, name in ((7, "gina"), (8, "hank")):
        _make_user(database, uid, name)
        database.execute("INSERT INTO pvp_user (userid, root) VALUES (?, 7)", uid)
    _record(database, 7, 8, "2026-07-01 00:00:00")
    _record(database, 8, 7, "2026-07-02 00:00:00")

    solver = _install_fake_solver(monkeypatch, lambda n, m, edges: [list(range(n))])
    _login(client, "gina")

    groups = _payload(client.get("/api/pvpleaderboard"))["data"]["users"]

    assert len(groups) == 1
    assert {member["username"] for member in groups[0]} == {"gina", "hank"}
    assert {member["id"] for member in groups[0]} == {7, 8}
    # A 1-1 series is recorded as mutual wins.
    assert len(solver.calls[0]["edges"]) == 2


def test_pvp_leaderboard_reports_server_error_when_tables_missing(client, database):
    _make_user(database, 1, "alice")
    _login(client, "alice")

    # pvp_record / pvp_user were never created, so the first query blows up.
    resp = client.get("/api/pvpleaderboard")

    assert resp.status_code == 500
    body = _payload(resp)
    assert body["status"] == "fail"
    assert body["message"] == "Failed to generate leaderboard"


# ---------------------------------------------------------------------------
# /api/newpvprecord error paths
# ---------------------------------------------------------------------------


def test_new_pvp_record_rejects_non_numeric_ids(client, database):
    _make_user(database, 1, "alice")
    _login(client, "alice")

    resp = client.post("/api/newpvprecord", data={"winner": "alice", "loser": "2"})

    assert resp.status_code == 400
    assert _payload(resp)["message"] == "Must provide valid winner and loser ID"


def test_new_pvp_record_rejects_missing_ids(client, database):
    _make_user(database, 1, "alice")
    _login(client, "alice")

    resp = client.post("/api/newpvprecord", data={})

    assert resp.status_code == 400
    assert _payload(resp)["message"] == "Must provide valid winner and loser ID"


def test_new_pvp_record_rejects_self_match(client, database):
    _make_user(database, 1, "alice")
    _login(client, "alice")

    resp = client.post("/api/newpvprecord", data={"winner": "1", "loser": "1"})

    assert resp.status_code == 400
    assert _payload(resp)["message"] == "Winner and loser cannot be the same person"


def test_new_pvp_record_rolls_back_on_database_error(client, database, monkeypatch):
    """A failure part-way through must undo the already-inserted match row."""
    _create_pvp_tables(database)
    _make_user(database, 1, "alice")
    _make_user(database, 2, "bob")
    _login(client, "alice")

    real_execute = api_view.db.execute

    def flaky_execute(statement, *args, **kwargs):
        # Let the match row insert, then fail while seeding the union-find
        # table, so the rollback has something to undo.
        if statement.startswith("INSERT OR IGNORE INTO pvp_user"):
            raise RuntimeError("connection lost mid-transaction")
        return real_execute(statement, *args, **kwargs)

    monkeypatch.setattr(api_view.db, "execute", flaky_execute)

    resp = client.post("/api/newpvprecord", data={"winner": "1", "loser": "2"})

    assert resp.status_code == 500
    assert _payload(resp)["message"] == "Server database error"
    # The match row was inserted before the failure; the ROLLBACK removed it.
    # Checked on the request's own connection (which owned the transaction) as
    # well as on the independent fixture connection.
    assert real_execute("SELECT COUNT(*) AS c FROM pvp_record")[0]["c"] == 0
    assert database.execute("SELECT COUNT(*) AS c FROM pvp_record")[0]["c"] == 0


# ---------------------------------------------------------------------------
# /api/rating
# ---------------------------------------------------------------------------


def test_rating_requires_an_identifier(client, database):
    resp = client.get("/api/rating")

    assert resp.status_code == 400
    assert _payload(resp)["message"] == "Must provide user ID or username"


def test_rating_by_username(client, database):
    _make_user(database, 1, "alice", rating=1543)

    resp = client.get("/api/rating?username=alice")

    assert resp.status_code == 200
    assert _payload(resp)["data"] == {"rating": 1543}


def test_rating_by_id(client, database):
    _make_user(database, 1, "alice", rating=1200)

    resp = client.get("/api/rating?id=1")

    assert resp.status_code == 200
    assert _payload(resp)["data"]["rating"] == 1200


def test_rating_unknown_username_is_404(client, database):
    _make_user(database, 1, "alice", rating=1200)

    resp = client.get("/api/rating?username=ghost")

    assert resp.status_code == 404
    assert _payload(resp)["message"] == "User not found"


def test_rating_unknown_id_is_404(client, database):
    resp = client.get("/api/rating?id=999")

    assert resp.status_code == 404
    assert _payload(resp)["message"] == "User not found"


def test_rating_null_rating_is_returned_as_none(client, database):
    _make_user(database, 1, "alice")

    assert _payload(client.get("/api/rating?id=1"))["data"]["rating"] is None


# ---------------------------------------------------------------------------
# /api/profile
# ---------------------------------------------------------------------------


def test_profile_requires_an_identifier(client, database):
    resp = client.get("/api/profile")

    assert resp.status_code == 400
    assert _payload(resp)["message"] == "Must provide user ID or username"


def test_profile_unknown_username_is_404(client, database):
    resp = client.get("/api/profile?username=ghost")

    assert resp.status_code == 404
    assert _payload(resp)["message"] == "User not found"


def test_profile_unknown_id_is_404(client, database):
    _make_user(database, 1, "alice")

    resp = client.get("/api/profile?id=999")

    assert resp.status_code == 404


def test_profile_missing_files_return_empty_strings(client, database, monkeypatch):
    _make_user(database, 1, "alice")
    # A user who never saved a profile has no metadata files; the handler must
    # fall back to empty strings rather than raising FileNotFoundError.
    files = _FakeFiles({})
    monkeypatch.setattr(api_view, "read_file", files)

    resp = client.get("/api/profile?id=1")

    assert resp.status_code == 200
    assert _payload(resp)["data"] == {"profile_md": "", "profile_html": ""}
    assert files.requested == [
        "metadata/users/1/profile.md",
        "metadata/users/1/profile.html",
    ]


def test_profile_by_username_reads_that_users_files(client, database, monkeypatch):
    _make_user(database, 1, "alice")
    _make_user(database, 2, "bob")
    files = _FakeFiles(
        {
            "metadata/users/2/profile.md": "# bob",
            "metadata/users/2/profile.html": "<h1>bob</h1>",
        }
    )
    monkeypatch.setattr(api_view, "read_file", files)

    resp = client.get("/api/profile?username=bob")

    assert resp.status_code == 200
    assert _payload(resp)["data"] == {
        "profile_md": "# bob",
        "profile_html": "<h1>bob</h1>",
    }
    assert files.requested == [
        "metadata/users/2/profile.md",
        "metadata/users/2/profile.html",
    ]


# ---------------------------------------------------------------------------
# /api/organizations and /api/announcements
# ---------------------------------------------------------------------------


def _make_org(database, oid, name, owner_id=1):
    database.execute(
        "INSERT INTO organizations (id, name, owner_id) VALUES (?, ?, ?)",
        oid,
        name,
        owner_id,
    )


def test_organization_missing_files_return_empty_strings(client, database, monkeypatch):
    _make_user(database, 1, "alice")
    _make_org(database, 3, "Team Three")
    # An organization with no description saved yet must not 500.
    files = _FakeFiles({})
    monkeypatch.setattr(api_view, "read_file", files)

    resp = client.get("/api/organizations?id=3")

    assert resp.status_code == 200
    assert _payload(resp)["data"] == {"description_md": "", "description_html": ""}
    assert files.requested == [
        "metadata/organizations/3.md",
        "metadata/organizations/3.html",
    ]


def test_organization_returns_description_files(client, database, monkeypatch):
    _make_user(database, 1, "alice")
    _make_org(database, 3, "Team Three")
    files = _FakeFiles(
        {
            "metadata/organizations/3.md": "## about us",
            "metadata/organizations/3.html": "<h2>about us</h2>",
        }
    )
    monkeypatch.setattr(api_view, "read_file", files)

    resp = client.get("/api/organizations?id=3")

    assert resp.status_code == 200
    assert _payload(resp)["data"] == {
        "description_md": "## about us",
        "description_html": "<h2>about us</h2>",
    }
    assert files.requested == [
        "metadata/organizations/3.md",
        "metadata/organizations/3.html",
    ]


def test_announcements_without_ids_is_400(client, database):
    resp = client.get("/api/announcements")

    assert resp.status_code == 400
    assert _payload(resp)["message"] == "Must specify ids"


# ---------------------------------------------------------------------------
# /api/homepage and its helpers
# ---------------------------------------------------------------------------


def test_strip_layout_prefix_removes_only_a_layout_digit():
    assert api_view._strip_layout_prefix("1\nbody") == "body"
    assert api_view._strip_layout_prefix("2\nbody") == "body"
    # Anything else is content, not metadata, and must survive untouched.
    assert api_view._strip_layout_prefix("3\nbody") == "3\nbody"
    assert api_view._strip_layout_prefix("1 body") == "1 body"
    assert api_view._strip_layout_prefix("plain body") == "plain body"
    assert api_view._strip_layout_prefix("") == ""


def test_read_homepage_part_missing_file_returns_empty_string(tmp_path):
    assert api_view._read_homepage_part(str(tmp_path / "nope.md")) == ""


def test_read_homepage_part_strips_prefix_and_sanitizes(tmp_path):
    md = tmp_path / "homepage.md"
    md.write_text("1\n# hello", encoding="utf-8")
    html = tmp_path / "homepage.html"
    html.write_text("2\n<p>hi</p><script>alert(1)</script>", encoding="utf-8")

    assert api_view._read_homepage_part(str(md)) == "# hello"
    sanitized = api_view._read_homepage_part(str(html))
    assert "<p>hi</p>" in sanitized
    assert "<script>" not in sanitized


def test_homepage_enabled_returns_stripped_content(client, database, monkeypatch):
    monkeypatch.setitem(client.application.config, "USE_HOMEPAGE", True)
    files = _FakeFiles(
        {
            "metadata/homepage.md": "1\n# welcome",
            "metadata/homepage.html": "2\n<p>welcome</p>",
        }
    )
    monkeypatch.setattr(api_view, "read_file", files)

    resp = client.get("/api/homepage")

    assert resp.status_code == 200
    data = _payload(resp)["data"]
    assert data["data_md"] == "# welcome"
    assert data["data_html"] == "<p>welcome</p>"


def test_homepage_enabled_with_no_files(client, database, monkeypatch):
    monkeypatch.setitem(client.application.config, "USE_HOMEPAGE", True)
    monkeypatch.setattr(api_view, "read_file", _FakeFiles({}))

    resp = client.get("/api/homepage")

    assert resp.status_code == 200
    assert _payload(resp)["data"] == {"data_md": "", "data_html": ""}


def test_homepage_disabled_requires_admin(client, database, monkeypatch):
    monkeypatch.setitem(client.application.config, "USE_HOMEPAGE", False)

    resp = client.get("/api/homepage")

    assert resp.status_code == 401
    assert _payload(resp)["message"] == "Unauthorized"
