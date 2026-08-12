"""Behavioural coverage for the contest rating, scoreboard and export routes.

Targets ``views.contest.rate_contest`` (the Elo-style rating pass and its
nested ``prob``/``getrankrating`` helpers), ``contest_scoreboard`` (permission
denials, private contests, the window-timer standings rewrite and the personal
countdown) and ``export_contest_problem``.
"""

import os

from datetime import datetime, timedelta, timezone

from helpers import USER_PERM


# 'CTFOJadmin'
PW_HASH = (
    "pbkdf2:sha256:150000$XoLKRd3I$2dbdacb6a37de2168298e419c6c54e768d2"
    "42aee475aadf1fa9e6c30aa02997f"
)

FMT = "%Y-%m-%d %H:%M:%S"


def _ts(**delta):
    """UTC timestamp offset from now, in the format the app stores/parses."""
    return (datetime.now(timezone.utc) + timedelta(**delta)).strftime(FMT)


def _add_user(database, uid, username, rating=None, perm=None):
    database.execute(
        (
            "INSERT INTO users (id, username, password, email, verified, rating) "
            "VALUES (?, ?, ?, ?, 1, ?)"
        ),
        uid,
        username,
        PW_HASH,
        f"{username}@example.com",
        rating,
    )
    if perm is not None:
        database.execute(
            "INSERT INTO user_perms (user_id, perm_id) VALUES (?, ?)",
            uid,
            USER_PERM[perm],
        )


def _login(client, username):
    result = client.post('/login', data={'username': username, 'password': 'CTFOJadmin'})
    assert result.status_code == 302
    return result


def _add_contest(database, cid, **overrides):
    fields = {
        "name": "Rated Cup",
        "start": _ts(hours=-3),
        "end": _ts(hours=-1),
        "scoreboard_visible": 1,
        "private": 0,
        "private_org": None,
        "use_window_timer": 0,
        "window_time_seconds": -1,
        "style": "standard",
        "rated": 0,
        "weight": 0,
        "freeze_seconds": 0,
        "export_category": None,
    }
    fields.update(overrides)
    columns = ", ".join(fields)
    placeholders = ", ".join("?" for _ in fields)
    database.execute(
        f"INSERT INTO contests (id, {columns}) VALUES (?, {placeholders})",
        cid,
        *fields.values(),
    )


def _join(database, cid, uid, points=0, lastAC=None, rating=1, hidden=0, end_time=None):
    database.execute(
        (
            "INSERT INTO contest_users (contest_id, user_id, points, lastAC, "
            "rating, hidden, end_time) VALUES (?, ?, ?, ?, ?, ?, ?)"
        ),
        cid,
        uid,
        points,
        lastAC,
        rating,
        hidden,
        end_time,
    )


# ---------------------------------------------------------------------------
# rate_contest
# ---------------------------------------------------------------------------


def test_rate_contest_requires_admin(client, database):
    _add_user(database, 1, "plain")
    _add_contest(database, "c1", rated=1)
    _login(client, "plain")

    result = client.post('/contest/c1/rate')
    assert result.status_code == 302
    assert result.headers["Location"] == "/"


def test_rate_contest_missing_contest_is_404(client, database):
    _add_user(database, 1, "boss", perm="ADMIN")
    _login(client, "boss")

    result = client.post('/contest/ghost/rate')
    assert result.status_code == 404
    assert b"Nonexistent Contest" in result.data


def test_rate_contest_rejects_contest_still_running(client, database):
    _add_user(database, 1, "boss", perm="ADMIN")
    _add_contest(database, "live", start=_ts(hours=-1), end=_ts(hours=+2), rated=1)
    _add_user(database, 2, "alice", rating=1500)
    _join(database, "live", 2, points=10, lastAC=_ts(minutes=-30))
    _login(client, "boss")

    result = client.post('/contest/live/rate')
    assert result.status_code == 302
    assert result.headers["Location"] == "/contest/live"
    # Nothing was rated.
    assert database.execute("SELECT * FROM rating_updates") == []
    assert database.execute("SELECT rating FROM users WHERE id=2")[0]["rating"] == 1500

    body = client.get('/contests', follow_redirects=True).data
    assert b"has not yet ended" in body


def test_rate_contest_rejects_unrated_contest(client, database):
    _add_user(database, 1, "boss", perm="ADMIN")
    _add_contest(database, "unrated", rated=0)
    _login(client, "boss")

    result = client.post('/contest/unrated/rate')
    assert result.status_code == 302
    assert result.headers["Location"] == "/contest/unrated"
    assert database.execute("SELECT * FROM rating_updates") == []

    assert b"not rated" in client.get('/contests', follow_redirects=True).data


def test_rate_contest_refuses_to_rate_twice(client, database):
    _add_user(database, 1, "boss", perm="ADMIN")
    _add_user(database, 2, "alice", rating=1500)
    _add_contest(database, "done", rated=1)
    _join(database, "done", 2, points=10, lastAC=_ts(hours=-2))
    database.execute(
        (
            "INSERT INTO rating_updates (user_id, contest_id, rating, date) "
            "VALUES (2, 'done', 1600, '2024-01-01 00:00:00')"
        )
    )
    _login(client, "boss")

    result = client.post('/contest/done/rate')
    assert result.status_code == 302
    assert result.headers["Location"] == "/contest/done"
    # The existing update is the only one, and alice keeps her stored rating.
    assert len(database.execute("SELECT * FROM rating_updates")) == 1
    assert database.execute("SELECT rating FROM users WHERE id=2")[0]["rating"] == 1500

    assert b"already been rated" in client.get('/contests', follow_redirects=True).data


def test_rate_contest_applies_elo_updates(client, database):
    """Full rating pass: the underdog winner gains, the top seed who placed
    last loses, an unseeded competitor is treated as 1000, and hidden
    competitors are excluded entirely."""
    start = "2024-01-01 00:00:00"
    end = "2024-01-01 03:00:00"
    _add_contest(
        database, "cup", start=start, end=end, rated=1, weight=1.0, name="Winter Cup"
    )
    _add_user(database, 100, "boss", rating=1400, perm="ADMIN")
    _add_user(database, 1, "alice", rating=1200)
    _add_user(database, 2, "bob", rating=1500)
    _add_user(database, 3, "carol", rating=1800)
    _add_user(database, 4, "dave", rating=2100)
    _add_user(database, 5, "erin", rating=None)
    _add_user(database, 6, "ghost", rating=1700)

    _join(database, "cup", 1, points=100, lastAC="2024-01-01 01:00:00")
    _join(database, "cup", 2, points=80, lastAC="2024-01-01 01:30:00")
    _join(database, "cup", 3, points=60, lastAC="2024-01-01 02:00:00")
    _join(database, "cup", 4, points=40, lastAC="2024-01-01 02:30:00")
    # erin has no seeded rating in contest_users -> defaults to 1000, and no
    # lastAC -> time_taken of 0.
    _join(database, "cup", 5, points=0, lastAC=None, rating=None)
    # ghost is hidden and must not be rated.
    _join(database, "cup", 6, points=95, lastAC="2024-01-01 01:05:00", hidden=1)

    _login(client, "boss")
    result = client.post('/contest/cup/rate')
    assert result.status_code == 302
    assert result.headers["Location"] == "/contest/cup"

    updates = database.execute(
        "SELECT user_id, rating, date FROM rating_updates ORDER BY user_id"
    )
    assert [u["user_id"] for u in updates] == [1, 2, 3, 4, 5]
    assert {u["date"] for u in updates} == {end}

    ratings = {
        r["username"]: r["rating"]
        for r in database.execute("SELECT username, rating FROM users")
    }
    # The 1200-rated winner gains, the 2100-rated last place loses.
    assert ratings["alice"] > 1200
    assert ratings["dave"] < 2100
    # erin started unrated; she is seeded at 1000 and persisted near it.
    assert ratings["erin"] is not None
    assert 800 < ratings["erin"] < 1000
    # Hidden and non-participating users are untouched.
    assert ratings["ghost"] == 1700
    assert ratings["boss"] == 1400
    # Every stored rating matches the rating_updates row written for it.
    by_user = {u["user_id"]: u["rating"] for u in updates}
    assert by_user[1] == ratings["alice"]
    assert by_user[4] == ratings["dave"]

    assert b"successfully rated" in client.get('/contests', follow_redirects=True).data


def test_rate_contest_uses_window_timer_times(client, database):
    """With a window timer, time taken is measured from each competitor's own
    window end rather than from the contest start."""
    _add_contest(
        database,
        "win",
        start="2024-01-01 00:00:00",
        end="2024-01-02 00:00:00",
        rated=1,
        weight=0.5,
        use_window_timer=1,
        window_time_seconds=3600,
    )
    _add_user(database, 100, "boss", rating=1400, perm="ADMIN")
    _add_user(database, 1, "alice", rating=1000)
    _add_user(database, 2, "bob", rating=1900)
    _add_user(database, 3, "carol", rating=1500)

    # alice used 20 minutes of her hour; bob used the full hour.
    _join(
        database,
        "win",
        1,
        points=100,
        lastAC="2024-01-01 00:20:00",
        end_time="2024-01-01 01:00:00",
    )
    _join(
        database,
        "win",
        2,
        points=100,
        lastAC="2024-01-01 05:59:00",
        end_time="2024-01-01 06:00:00",
    )
    # carol never solved anything -> time_taken falls back to [0, "00:00:00"].
    _join(database, "win", 3, points=0, lastAC=None, end_time="2024-01-01 09:00:00")

    _login(client, "boss")
    result = client.post('/contest/win/rate')
    assert result.status_code == 302
    assert result.headers["Location"] == "/contest/win"

    updates = database.execute("SELECT user_id FROM rating_updates ORDER BY user_id")
    assert [u["user_id"] for u in updates] == [1, 2, 3]

    ratings = {
        r["username"]: r["rating"]
        for r in database.execute("SELECT username, rating FROM users")
    }
    # alice (1000) tied bob on points but finished her window with 40 minutes
    # to spare, so she ranks first and gains against the 1900-rated bob.
    assert ratings["alice"] > 1000
    assert ratings["bob"] < 1900
    assert ratings["carol"] < 1500


# ---------------------------------------------------------------------------
# contest_scoreboard
# ---------------------------------------------------------------------------


def test_scoreboard_hidden_scoreboard_bounces_outsider(client, database):
    _add_contest(
        database, "sb", scoreboard_visible=0, start=_ts(hours=-2), end=_ts(hours=+2)
    )
    _add_user(database, 1, "alice")
    _login(client, "alice")

    result = client.get('/contest/sb/scoreboard', headers={"Referer": "/contest/sb"})
    assert result.status_code == 302
    assert result.headers["Location"] == "/contest/sb"
    assert (
        b"not allowed to view the scoreboard"
        in client.get('/contests', follow_redirects=True).data
    )


def test_scoreboard_hidden_scoreboard_visible_to_contest_admin(client, database):
    _add_contest(
        database, "sb", scoreboard_visible=0, start=_ts(hours=-2), end=_ts(hours=+2)
    )
    _add_user(database, 1, "alice")
    _join(database, "sb", 1, points=3, lastAC=_ts(minutes=-5))
    database.execute("UPDATE contest_users SET admin=1 WHERE user_id=1")
    _login(client, "alice")

    result = client.get('/contest/sb/scoreboard')
    assert result.status_code == 200
    assert b"alice" in result.data


def test_scoreboard_private_contest_redirects_non_member(client, database):
    database.execute(
        "INSERT INTO organizations (id, name, owner_id) VALUES (7, 'Org', 99)"
    )
    _add_contest(
        database, "priv", private=1, private_org=7, start=_ts(hours=-2), end=_ts(hours=+2)
    )
    _add_user(database, 1, "alice")
    _login(client, "alice")

    result = client.get('/contest/priv/scoreboard')
    assert result.status_code == 302
    assert result.headers["Location"] == "/contests"


def test_scoreboard_missing_contest_is_404(client, database):
    _add_user(database, 1, "alice")
    _login(client, "alice")

    result = client.get('/contest/ghost/scoreboard')
    assert result.status_code == 404
    assert b"Nonexistent Contest" in result.data


def _seed_window_contest(database):
    _add_contest(
        database,
        "w",
        name="Window Cup",
        start=_ts(hours=-3),
        end=_ts(hours=+3),
        use_window_timer=1,
        window_time_seconds=3600,
    )
    _add_user(database, 1, "alice", rating=1200)
    _add_user(database, 2, "bob", rating=1300)
    _add_user(database, 3, "carol", rating=1400)
    # Equal points. alice's lastAC is earlier (so SQL orders her first) but she
    # burned 30 minutes of her window; bob finished the instant his window
    # closed, so custom_sort must move bob ahead of her.
    _join(database, "w", 1, points=5, lastAC=_ts(minutes=-90), end_time=_ts(minutes=-60))
    _join(database, "w", 2, points=5, lastAC=_ts(minutes=-30), end_time=_ts(minutes=+30))
    # carol has an open window and no solves.
    _join(database, "w", 3, points=5, lastAC=None, end_time=_ts(minutes=+45))


def test_scoreboard_window_timer_orders_by_time_taken(client, database):
    _seed_window_contest(database)
    _login(client, "bob")

    body = client.get('/contest/w/scoreboard').data.decode()
    assert "(1800 seconds)" in body  # alice: 3600 - 1800 used
    assert "(0 seconds)" in body  # bob and carol
    # custom_sort put the faster finishers ahead of alice.
    assert body.index(">bob<") < body.index(">alice<")
    assert body.index(">carol<") < body.index(">alice<")
    # bob's window is still open, so his personal countdown renders.
    assert "00:29:" in body or "00:30:" in body


def test_scoreboard_window_timer_clamps_expired_countdown(client, database):
    _seed_window_contest(database)
    _login(client, "alice")

    body = client.get('/contest/w/scoreboard').data.decode()
    # alice's window closed an hour ago: the negative remainder is clamped.
    assert "timerElement.textContent = '00:00:00'" in body


def test_scoreboard_standard_contest_has_no_countdown(client, database):
    _add_contest(database, "std", start=_ts(hours=-1), end=_ts(hours=+1))
    _add_user(database, 1, "alice", rating=1200)
    _join(database, "std", 1, points=7, lastAC=_ts(minutes=-10))
    _login(client, "alice")

    body = client.get('/contest/std/scoreboard').data.decode()
    assert "alice" in body
    # No window timer -> time_left stays 0 and the floating widget is absent.
    assert 'id="floatingWidget"' not in body


def test_scoreboard_hidden_rows_only_visible_to_admin(client, database):
    _add_contest(database, "h", start=_ts(hours=-3), end=_ts(hours=-1))
    _add_user(database, 1, "alice")
    _add_user(database, 2, "boss", perm="ADMIN")
    _add_user(database, 3, "sneaky")
    _join(database, "h", 1, points=4, lastAC=_ts(hours=-2))
    _join(database, "h", 3, points=9, lastAC=_ts(hours=-2), hidden=1)

    _login(client, "alice")
    body = client.get('/contest/h/scoreboard').data.decode()
    assert "sneaky" not in body

    client.get('/logout')
    _login(client, "boss")
    body = client.get('/contest/h/scoreboard').data.decode()
    assert "sneaky" in body


# ---------------------------------------------------------------------------
# export_contest_problem
# ---------------------------------------------------------------------------


def _write_problem_metadata(cid, pid):
    base = os.path.join("metadata", "contests", cid, pid)
    os.makedirs(base, exist_ok=True)
    for name, text in (
        ("description.md", "desc md"),
        ("description.html", "<p>desc</p>"),
        ("hints.md", "hint md"),
        ("hints.html", "<p>hint</p>"),
    ):
        with open(os.path.join(base, name), "w") as handle:
            handle.write(text)


def _add_contest_problem(
    database, cid, pid, name="Problem One", points=10, category="algo", flag="topsoj{f}"
):
    database.execute(
        (
            "INSERT INTO contest_problems (contest_id, problem_id, name, "
            "point_value, category, flag) VALUES (?, ?, ?, ?, ?, ?)"
        ),
        cid,
        pid,
        name,
        points,
        category,
        flag,
    )


def test_export_missing_contest_is_404(client, database):
    _add_user(database, 1, "boss", perm="ADMIN")
    _login(client, "boss")

    result = client.get('/contest/ghost/problem/p1/export')
    assert result.status_code == 404
    assert b"Nonexistent Contest" in result.data


def test_export_private_contest_redirects(client, database):
    _add_user(database, 1, "boss", perm="ADMIN")
    _add_contest(database, "priv", private=1, private_org=7)
    _add_contest_problem(database, "priv", "p1")
    _login(client, "boss")

    result = client.get('/contest/priv/problem/p1/export')
    assert result.status_code == 302
    assert result.headers["Location"] == "/contest/priv"
    assert database.execute("SELECT * FROM problems") == []


def test_export_missing_problem_is_404(client, database):
    _add_user(database, 1, "boss", perm="ADMIN")
    _add_contest(database, "c1")
    _login(client, "boss")

    result = client.get('/contest/c1/problem/nope/export')
    assert result.status_code == 404
    assert b"Nonexistent problem" in result.data


def test_export_get_warns_when_contest_still_running(client, database):
    _add_user(database, 1, "boss", perm="ADMIN")
    _add_contest(database, "live", start=_ts(hours=-1), end=_ts(hours=+1))
    _add_contest_problem(database, "live", "p1", name="Sum Game")
    _login(client, "boss")

    result = client.get('/contest/live/problem/p1/export')
    assert result.status_code == 200
    assert b"Sum Game" in result.data
    assert b"hasn&#39;t ended yet" in result.data or b"hasn't ended yet" in result.data
    # Still just a confirmation page; nothing exported.
    assert database.execute("SELECT * FROM problems") == []


def test_export_get_on_finished_contest_has_no_warning(client, database):
    _add_user(database, 1, "boss", perm="ADMIN")
    _add_contest(database, "old", start=_ts(hours=-3), end=_ts(hours=-1))
    _add_contest_problem(database, "old", "p1", name="Sum Game")
    _login(client, "boss")

    result = client.get('/contest/old/problem/p1/export')
    assert result.status_code == 200
    assert b"Sum Game" in result.data
    assert b"ended yet" not in result.data


def test_export_rejects_duplicate(client, database):
    _add_user(database, 1, "boss", perm="ADMIN")
    _add_contest(database, "old", start=_ts(hours=-3), end=_ts(hours=-1))
    _add_contest_problem(database, "old", "p1")
    database.execute(
        (
            "INSERT INTO problems (id, name, point_value, category, flag) "
            "VALUES ('old-p1', 'Existing', 5, 'algo', 'x')"
        )
    )
    _login(client, "boss")

    result = client.post('/contest/old/problem/p1/export', data={"point_value": "50"})
    assert result.status_code == 200
    assert b"already been exported" in result.data
    rows = database.execute("SELECT * FROM problems")
    assert len(rows) == 1
    assert rows[0]["name"] == "Existing"


def test_export_creates_problem_with_overridden_points(client, database):
    _add_user(database, 1, "boss", perm="ADMIN")
    _add_user(database, 2, "alice")
    _add_contest(database, "old", name="Old Cup", start=_ts(hours=-3), end=_ts(hours=-1))
    _add_contest_problem(database, "old", "p1", name="Sum Game", points=10)
    _write_problem_metadata("old", "p1")
    database.execute(
        "INSERT INTO contest_solved (contest_id, user_id, problem_id) "
        "VALUES ('old', 2, 'p1')"
    )
    database.execute(
        (
            "INSERT INTO submissions (user_id, problem_id, contest_id, correct, "
            "submitted, date) VALUES (2, 'p1', 'old', 1, 'topsoj{f}', "
            "'2024-01-01 00:00:00')"
        )
    )
    _login(client, "boss")

    result = client.post('/contest/old/problem/p1/export', data={"point_value": "250"})
    assert result.status_code == 302
    assert result.headers["Location"] == "/problem/old-p1"

    rows = database.execute("SELECT * FROM problems WHERE id='old-p1'")
    assert len(rows) == 1
    assert rows[0]["name"] == "Old Cup - Sum Game"
    assert rows[0]["point_value"] == 250
    assert rows[0]["category"] == "algo"
    assert rows[0]["flag"] == "topsoj{f}"

    assert (
        len(
            database.execute(
                "SELECT * FROM problem_solved WHERE problem_id='old-p1' AND user_id=2"
            )
        )
        == 1
    )
    assert (
        len(
            database.execute(
                "SELECT * FROM submissions WHERE problem_id='old-p1' "
                "AND contest_id IS NULL"
            )
        )
        == 1
    )
    assert database.execute("SELECT total_points, problems_solved FROM users WHERE id=2")[
        0
    ] == {"total_points": 250, "problems_solved": 1}
    assert os.path.exists(os.path.join("metadata", "problems", "old-p1", "editorial.md"))


def test_export_guts_contest_uses_export_category(client, database):
    _add_user(database, 1, "boss", perm="ADMIN")
    _add_contest(
        database,
        "guts",
        name="Guts Round",
        style="guts",
        export_category="guts-archive",
        start=_ts(hours=-3),
        end=_ts(hours=-1),
    )
    _add_contest_problem(database, "guts", "p1", name="Round 1", category="ignored")
    _write_problem_metadata("guts", "p1")
    _login(client, "boss")

    result = client.post('/contest/guts/problem/p1/export', data={})
    assert result.status_code == 302

    row = database.execute("SELECT * FROM problems WHERE id='guts-p1'")[0]
    assert row["category"] == "guts-archive"
    # No override supplied -> the contest problem's own point value is kept.
    assert row["point_value"] == 10
