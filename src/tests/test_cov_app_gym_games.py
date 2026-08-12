"""Behavioural coverage for the math-gym game routes and the problem-todo
add/delete endpoints in application.py.

Covered routes:
  * POST /add            (add_t)
  * POST /done           (del_t)
  * POST /submit-time    (submit_time)
  * GET  /mathgym/mentalmath          (mental_math)
  * GET/POST /mathgym/triangulate     (triangulate)
  * GET  /mathgym/triangulate/leaderboard (triangulate_leaderboard)
"""

from datetime import datetime, timedelta, timezone

from helpers import USER_PERM

UTC = timezone.utc


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------


def _user(database, uid=1, username="gamer", rating=1500, admin=0):
    database.execute(
        "INSERT INTO users (id, username, password, email, verified, rating, admin) "
        "VALUES (?, ?, 'pw', ?, 1, ?, ?)",
        uid,
        username,
        f"{username}@x.test",
        rating,
        admin,
    )


def _session(client, uid=1, username="gamer", perms=()):
    with client.session_transaction() as session:
        session["user_id"] = uid
        session["username"] = username
        session["perms"] = set(perms)


def _hours_ago(hours):
    """A UTC timestamp string in the format the game tables store."""
    return (datetime.now(UTC) - timedelta(hours=hours)).strftime("%Y-%m-%d %H:%M:%S")


def _play_time(database, uid, game_type, hours):
    database.execute(
        "INSERT INTO game_times (user_id, game_type, last_play_time) VALUES (?, ?, ?)",
        uid,
        game_type,
        _hours_ago(hours),
    )


def _score_row(database, uid, game_type, score):
    database.execute(
        "INSERT INTO game_leaderboard (user_id, game_type, score) VALUES (?, ?, ?)",
        uid,
        game_type,
        score,
    )


def _todo_ids(database):
    return sorted(row["id"] for row in database.execute("SELECT id FROM problem_todo"))


# --------------------------------------------------------------------------
# /add  (add_t)
# --------------------------------------------------------------------------


def test_add_todo_requires_login_and_permission(client, database):
    _user(database)

    anonymous = client.post(
        "/add", json={"contest": "AMC", "start": 1, "end": 1, "cnt": 1}
    )
    assert anonymous.status_code == 302
    assert "/login-required" in anonymous.headers["Location"]

    _session(client)  # logged in, but no management permission
    denied = client.post("/add", json={"contest": "AMC", "start": 1, "end": 1, "cnt": 1})
    assert denied.status_code == 302
    assert denied.headers["Location"].endswith("/")
    assert _todo_ids(database) == []


def test_add_todo_creates_ids_across_range_and_skips_duplicates(client, database):
    _user(database)
    _session(client, perms=(USER_PERM["PROBLEM_MANAGER"],))

    response = client.post(
        "/add", json={"contest": "AMC10", "start": 2023, "end": 2024, "cnt": 2}
    )
    assert response.status_code == 200
    assert _todo_ids(database) == [
        "2023_AMC10_1",
        "2023_AMC10_2",
        "2024_AMC10_1",
        "2024_AMC10_2",
    ]
    names = {
        row["id"]: row["name"] for row in database.execute("SELECT * FROM problem_todo")
    }
    assert names["2023_AMC10_1"] == "2023 AMC10 1"

    # Re-posting an overlapping range only inserts the genuinely new rows.
    assert (
        client.post(
            "/add", json={"contest": "AMC10", "start": 2024, "end": 2025, "cnt": 2}
        ).status_code
        == 200
    )
    assert _todo_ids(database) == [
        "2023_AMC10_1",
        "2023_AMC10_2",
        "2024_AMC10_1",
        "2024_AMC10_2",
        "2025_AMC10_1",
        "2025_AMC10_2",
    ]


def test_add_todo_rejects_non_integer_bounds_and_missing_body(client, database):
    _user(database)
    _session(client, perms=(USER_PERM["CONTENT_MANAGER"],))

    bad_start = client.post(
        "/add", json={"contest": "AMC", "start": "2023", "end": 2023, "cnt": 1}
    )
    assert bad_start.status_code == 400

    missing_cnt = client.post("/add", json={"contest": "AMC", "start": 1, "end": 2})
    assert missing_cnt.status_code == 400

    # A body that isn't JSON at all blows up inside the try and is reported as 400.
    not_json = client.post(
        "/add", data="contest=AMC", content_type="application/x-www-form-urlencoded"
    )
    assert not_json.status_code == 400

    assert _todo_ids(database) == []


# --------------------------------------------------------------------------
# /done  (del_t)
# --------------------------------------------------------------------------


def test_done_deletes_single_todo_and_decodes_escaped_spaces(client, database):
    _user(database)
    _session(client, perms=(USER_PERM["ADMIN"],))
    database.execute("INSERT INTO problem_todo (id, name) VALUES ('2023 AMC10 1', 'a')")
    database.execute("INSERT INTO problem_todo (id, name) VALUES ('2023_AMC10_2', 'b')")

    response = client.post("/done", json={"pid": "2023%20AMC10%201"})
    assert response.status_code == 200
    assert _todo_ids(database) == ["2023_AMC10_2"]

    # Deleting an id that no longer exists is a no-op, not an error.
    assert client.post("/done", json={"pid": "2023%20AMC10%201"}).status_code == 200
    assert _todo_ids(database) == ["2023_AMC10_2"]


def test_done_all_deletes_only_keyword_matches(client, database):
    _user(database)
    _session(client, perms=(USER_PERM["SUPERADMIN"],))
    database.execute("INSERT INTO problem_todo (id, name) VALUES ('2023_AMC10_1', 'x')")
    database.execute("INSERT INTO problem_todo (id, name) VALUES ('2023_AMC12_1', 'y')")
    database.execute(
        "INSERT INTO problem_todo (id, name) VALUES ('keep_me', 'AMC10 nope')"
    )

    response = client.post("/done", json={"pid": "all", "keywords": "amc10"})
    assert response.status_code == 200
    # Matches on either id or name are removed; the unrelated row survives.
    assert _todo_ids(database) == ["2023_AMC12_1"]


def test_done_requires_permission_and_rejects_non_json(client, database):
    _user(database)
    database.execute("INSERT INTO problem_todo (id, name) VALUES ('p', 'n')")

    anonymous = client.post("/done", json={"pid": "p"})
    assert anonymous.status_code == 302
    assert "/login-required" in anonymous.headers["Location"]

    _session(client, perms=(USER_PERM["SITE_TESTER"],))
    denied = client.post("/done", json={"pid": "p"})
    assert denied.status_code == 302
    assert denied.headers["Location"].endswith("/")

    _session(client, perms=(USER_PERM["ADMIN"],))
    assert (
        client.post(
            "/done", data="pid=p", content_type="application/x-www-form-urlencoded"
        ).status_code
        == 400
    )
    assert _todo_ids(database) == ["p"]


# --------------------------------------------------------------------------
# /submit-time  (submit_time)
# --------------------------------------------------------------------------


def test_submit_time_requires_login(client, database):
    response = client.post("/submit-time", json={"timeTaken": 12.5})
    assert response.status_code == 401
    assert b"Unauthorized" in response.data


def test_submit_time_first_play_seeds_leaderboard_and_play_time(client, database):
    _user(database)
    _session(client)

    response = client.post("/submit-time", json={"timeTaken": 12.5})
    assert response.status_code == 200
    assert b'"status": "success"' in response.data

    scores = database.execute(
        "SELECT score FROM game_leaderboard WHERE user_id=1 AND game_type='mentalmath'"
    )
    assert len(scores) == 1 and scores[0]["score"] == 12500
    assert (
        len(
            database.execute(
                "SELECT * FROM game_times WHERE user_id=1 AND game_type='mentalmath'"
            )
        )
        == 1
    )


def test_submit_time_after_cooldown_averages_into_existing_score(client, database):
    _user(database)
    _session(client)
    _score_row(database, 1, "mentalmath", 30000)
    _play_time(database, 1, "mentalmath", hours=5)

    assert client.post("/submit-time", json={"timeTaken": 12.0}).status_code == 200

    # score = int((12000 + 30000 * 2) / 3) = 24000
    scores = database.execute(
        "SELECT score FROM game_leaderboard WHERE user_id=1 AND game_type='mentalmath'"
    )
    assert len(scores) == 1 and scores[0]["score"] == 24000
    refreshed = database.execute(
        "SELECT last_play_time FROM game_times WHERE user_id=1 AND game_type='mentalmath'"
    )
    assert refreshed[0]["last_play_time"] > _hours_ago(1)


def test_submit_time_inside_cooldown_leaves_score_untouched(client, database):
    _user(database)
    _session(client)
    _score_row(database, 1, "mentalmath", 30000)
    _play_time(database, 1, "mentalmath", hours=1)
    stamp = database.execute("SELECT last_play_time FROM game_times WHERE user_id=1")[0]

    assert client.post("/submit-time", json={"timeTaken": 1.0}).status_code == 200

    unchanged = database.execute(
        "SELECT score FROM game_leaderboard WHERE user_id=1 AND game_type='mentalmath'"
    )
    assert unchanged[0]["score"] == 30000
    assert (
        database.execute("SELECT last_play_time FROM game_times WHERE user_id=1")[0]
        == stamp
    )


def test_submit_time_rejects_out_of_range_and_non_numeric_values(client, database):
    _user(database)
    _session(client)

    for payload in (
        {"timeTaken": 0},
        {"timeTaken": -3.0},
        {"timeTaken": 3601},
        {"timeTaken": True},
        {"timeTaken": "12.5"},
        {"timeTaken": None},
        {},
    ):
        response = client.post("/submit-time", json=payload)
        assert response.status_code == 400, payload

    # A completely absent JSON body is tolerated by get_json(silent=True) and
    # then rejected for the missing value.
    assert (
        client.post("/submit-time", data="", content_type="text/plain").status_code == 400
    )
    assert database.execute("SELECT * FROM game_leaderboard") == []
    assert database.execute("SELECT * FROM game_times") == []


# --------------------------------------------------------------------------
# /mathgym/mentalmath  (mental_math)
# --------------------------------------------------------------------------


def test_mental_math_requires_login(client, database):
    response = client.get("/mathgym/mentalmath")
    assert response.status_code == 302
    assert "/login-required" in response.headers["Location"]


def test_mental_math_is_ranked_when_never_played_or_cooldown_elapsed(client, database):
    _user(database)
    _session(client)

    fresh = client.get("/mathgym/mentalmath")
    assert fresh.status_code == 200
    assert b"Play Ranked Game" in fresh.data

    _play_time(database, 1, "mentalmath", hours=5)
    again = client.get("/mathgym/mentalmath")
    assert again.status_code == 200
    assert b"Play Ranked Game" in again.data


def test_mental_math_shows_remaining_cooldown_minutes(client, database):
    _user(database)
    _session(client)
    _play_time(database, 1, "mentalmath", hours=1)

    response = client.get("/mathgym/mentalmath")
    assert response.status_code == 200
    assert b"Play Ranked Game in" in response.data
    # 4h cooldown minus the hour already elapsed, rounded down to whole minutes.
    assert b"179 Minutes" in response.data or b"180 Minutes" in response.data


# --------------------------------------------------------------------------
# /mathgym/triangulate  (triangulate)
# --------------------------------------------------------------------------


def test_triangulate_get_without_account_is_unrated(client, database):
    response = client.get("/mathgym/triangulate")
    assert response.status_code == 200
    assert b"Play Unrated Game" in response.data
    assert b"Next rated game in" not in response.data


def test_triangulate_get_rated_for_new_player_shows_no_best_score(client, database):
    _user(database)
    _session(client)

    response = client.get("/mathgym/triangulate")
    assert response.status_code == 200
    assert b"Play <b>Rated</b> Game" in response.data
    assert b"N/A" in response.data
    assert b"Next rated game in" not in response.data


def test_triangulate_get_inside_cooldown_renders_countdown(client, database):
    _user(database)
    _session(client)
    _play_time(database, 1, "triangulate", hours=1)
    _score_row(database, 1, "triangulate", 42)

    response = client.get("/mathgym/triangulate")
    assert response.status_code == 200
    assert b"Next rated game in" in response.data
    assert b"Play Unrated Game" in response.data
    assert b"1:59:" in response.data  # ~2 hours left of the 3-hour window
    assert b"Your best score (lower is better): 42" in response.data


def test_triangulate_get_after_cooldown_is_rated_again(client, database):
    _user(database)
    _session(client)
    _play_time(database, 1, "triangulate", hours=4)
    _score_row(database, 1, "triangulate", 7)

    response = client.get("/mathgym/triangulate")
    assert response.status_code == 200
    assert b"Play <b>Rated</b> Game" in response.data
    assert b"Next rated game in" not in response.data
    assert b"Your best score (lower is better): 7" in response.data


def test_triangulate_post_without_account_records_nothing(client, database):
    response = client.post("/mathgym/triangulate", data={"score": "1.5"})
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/mathgym/triangulate")
    assert database.execute("SELECT * FROM game_leaderboard") == []
    assert database.execute("SELECT * FROM game_times") == []


def test_triangulate_post_first_game_seeds_time_and_score(client, database):
    _user(database)
    _session(client)

    response = client.post("/mathgym/triangulate", data={"score": "3.25"})
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/mathgym/triangulate")

    times = database.execute(
        "SELECT * FROM game_times WHERE user_id=1 AND game_type='triangulate'"
    )
    assert len(times) == 1
    scores = database.execute(
        "SELECT score FROM game_leaderboard WHERE user_id=1 AND game_type='triangulate'"
    )
    assert len(scores) == 1 and scores[0]["score"] == 3.25


def test_triangulate_post_inside_cooldown_is_ignored(client, database):
    _user(database)
    _session(client)
    _play_time(database, 1, "triangulate", hours=2)
    _score_row(database, 1, "triangulate", 50)
    stamp = database.execute("SELECT last_play_time FROM game_times WHERE user_id=1")[0]

    assert client.post("/mathgym/triangulate", data={"score": "1.0"}).status_code == 302

    assert (
        database.execute("SELECT score FROM game_leaderboard WHERE user_id=1")[0]["score"]
        == 50
    )
    assert (
        database.execute("SELECT last_play_time FROM game_times WHERE user_id=1")[0]
        == stamp
    )


def test_triangulate_post_after_cooldown_keeps_the_best_score(client, database):
    _user(database)
    _session(client)
    _play_time(database, 1, "triangulate", hours=5)
    _score_row(database, 1, "triangulate", 50)

    # A worse (higher) score does not replace the record, but the timer resets.
    assert client.post("/mathgym/triangulate", data={"score": "80"}).status_code == 302
    assert (
        database.execute("SELECT score FROM game_leaderboard WHERE user_id=1")[0]["score"]
        == 50
    )
    assert database.execute("SELECT last_play_time FROM game_times WHERE user_id=1")[0][
        "last_play_time"
    ] > _hours_ago(1)

    # An improvement recorded after another cooldown does replace it.
    database.execute(
        "UPDATE game_times SET last_play_time=? WHERE user_id=1", _hours_ago(5)
    )
    assert client.post("/mathgym/triangulate", data={"score": "12"}).status_code == 302
    assert (
        database.execute("SELECT score FROM game_leaderboard WHERE user_id=1")[0]["score"]
        == 12
    )


def test_triangulate_post_after_cooldown_creates_missing_leaderboard_row(
    client, database
):
    _user(database)
    _session(client)
    _play_time(database, 1, "triangulate", hours=5)

    assert client.post("/mathgym/triangulate", data={"score": "9"}).status_code == 302

    scores = database.execute(
        "SELECT score FROM game_leaderboard WHERE user_id=1 AND game_type='triangulate'"
    )
    assert len(scores) == 1 and scores[0]["score"] == 9


# --------------------------------------------------------------------------
# /mathgym/triangulate/leaderboard  (triangulate_leaderboard)
# --------------------------------------------------------------------------


def test_triangulate_leaderboard_orders_by_score_and_ignores_other_games(
    client, database
):
    _user(database, uid=1, username="alice", rating=1700)
    _user(database, uid=2, username="bob", rating=1200)
    _score_row(database, 1, "triangulate", 90)
    _score_row(database, 2, "triangulate", 10)
    _score_row(database, 1, "mentalmath", 1)

    response = client.get("/mathgym/triangulate/leaderboard")
    assert response.status_code == 200
    body = response.data.decode()
    assert "alice" in body and "bob" in body
    assert body.index("bob") < body.index("alice")
