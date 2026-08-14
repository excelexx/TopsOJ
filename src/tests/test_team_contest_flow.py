"""A team plays a contest end to end through one shared entry.

The gate this replaces tested users.team_account, which the self-service
migration disabled everywhere -- leaving team contests unenterable by anyone.
Authorization is now: an administrator approved your team for this contest's
tournament, and you are on the roster frozen when the team entered.
"""

from test_tournament_entries import (
    seed_team,
    seed_team_contest,
    seed_user,
)

CONTEST = "team_round"


def _seed_problem(database, point_value=10):
    database.execute(
        "INSERT INTO contest_problems (contest_id, problem_id, name, point_value, flag) "
        "VALUES (?, 'p1', 'Problem One', ?, '42')", CONTEST, point_value)


def _login(client, username):
    return client.post(
        "/login", data={"username": username, "password": "CTFOJadmin"})


def _seed_approved_team(database, members=(2,)):
    seed_user(database, 1, "cap")
    for uid in members:
        seed_user(database, uid, f"u{uid}")
    seed_team(database, 7, "Coefficient", 1, members=list(members))
    seed_team_contest(database, contest_id=CONTEST, team_id=7)
    _seed_problem(database)


def _submit(client, contest_id, problem_id, answer):
    """Standard contests score on the preview page; the problem page only
    saves a draft. Both steps are needed to actually submit."""
    client.post(f"/contest/{contest_id}/problem/{problem_id}", data={"answer": answer})
    return client.post(
        f"/contest/{contest_id}/preview",
        data={problem_id: answer, "finalize": "1"})


def _entry(database):
    return database.execute(
        "SELECT * FROM contest_users WHERE contest_id=?", CONTEST)


def test_an_outsider_cannot_open_a_team_contest(client, database):
    _seed_approved_team(database)
    seed_user(database, 9, "outsider")
    _login(client, "outsider")

    response = client.get(f"/contest/{CONTEST}", follow_redirects=True)

    assert "team contest" in response.data.decode().lower()
    assert _entry(database) == []


def test_a_member_of_an_approved_team_can_enter(client, database):
    _seed_approved_team(database)
    _login(client, "cap")

    client.get(f"/contest/{CONTEST}?fcp=1")

    rows = _entry(database)
    assert len(rows) == 1
    assert rows[0]["team_id"] == 7


def test_both_members_share_one_entry(client, database):
    """The second member must join the team's row, not acquire their own."""
    _seed_approved_team(database)
    _login(client, "cap")
    client.get(f"/contest/{CONTEST}?fcp=1")
    client.get("/logout")
    _login(client, "u2")
    client.get(f"/contest/{CONTEST}?fcp=1")

    rows = _entry(database)
    assert len(rows) == 1
    assert (rows[0]["user_id"], rows[0]["team_id"]) == (1, 7)


def test_entering_freezes_the_roster(client, database):
    _seed_approved_team(database)
    _login(client, "cap")

    client.get(f"/contest/{CONTEST}?fcp=1")

    locked = database.execute(
        "SELECT user_id FROM contest_team_roster WHERE contest_id=? AND team_id=7 "
        "ORDER BY user_id", CONTEST)
    assert [row["user_id"] for row in locked] == [1, 2]


def test_a_members_solve_scores_to_the_team(client, database):
    _seed_approved_team(database)
    _login(client, "cap")
    client.get(f"/contest/{CONTEST}?fcp=1")
    client.get("/logout")

    # The non-captain submits; the points must land on the team's entry.
    _login(client, "u2")
    client.get(f"/contest/{CONTEST}?fcp=1")
    _submit(client, CONTEST, "p1", "42")

    rows = _entry(database)
    assert len(rows) == 1
    assert rows[0]["points"] == 10
    assert rows[0]["team_id"] == 7


def test_the_human_who_submitted_is_recorded(client, database):
    """user_id is the team's scoring principal, so attribution needs its own column."""
    _seed_approved_team(database)
    _login(client, "cap")
    client.get(f"/contest/{CONTEST}?fcp=1")
    client.get("/logout")
    _login(client, "u2")
    client.get(f"/contest/{CONTEST}?fcp=1")
    _submit(client, CONTEST, "p1", "42")

    subs = database.execute(
        "SELECT user_id, submitted_by FROM submissions WHERE contest_id=?", CONTEST)
    assert len(subs) == 1
    assert subs[0]["user_id"] == 1
    assert subs[0]["submitted_by"] == 2


def test_a_problem_solved_by_one_member_is_solved_for_the_team(client, database):
    _seed_approved_team(database)
    _login(client, "cap")
    client.get(f"/contest/{CONTEST}?fcp=1")
    _submit(client, CONTEST, "p1", "42")
    client.get("/logout")

    _login(client, "u2")
    client.get(f"/contest/{CONTEST}?fcp=1")
    _submit(client, CONTEST, "p1", "42")

    rows = _entry(database)
    assert rows[0]["points"] == 10  # not 20
    solved = database.execute(
        "SELECT COUNT(*) AS n FROM contest_solved WHERE contest_id=?", CONTEST)
    assert solved[0]["n"] == 1


def test_scoreboard_shows_the_team_name_not_the_captain(client, database):
    _seed_approved_team(database)
    _login(client, "cap")
    client.get(f"/contest/{CONTEST}?fcp=1")
    _submit(client, CONTEST, "p1", "42")

    body = client.get(f"/contest/{CONTEST}/scoreboard").data.decode()

    assert "Coefficient" in body


def test_an_ordinary_contest_is_completely_unaffected(client, database):
    """team_id stays NULL and each user keeps their own entry."""
    seed_user(database, 1, "solo")
    seed_user(database, 2, "other")
    database.execute(
        "INSERT INTO contests (id, name, start, end, scoreboard_visible, team_contest) "
        "VALUES ('indiv', 'Indiv', '2020-01-01 00:00:00', '2099-01-01 00:00:00', 1, 0)")
    database.execute(
        "INSERT INTO contest_problems (contest_id, problem_id, name, point_value, flag) "
        "VALUES ('indiv', 'p1', 'P', 5, '42')")

    for name in ("solo", "other"):
        _login(client, name)
        client.get("/contest/indiv?fcp=1")
        _submit(client, "indiv", "p1", "42")
        client.get("/logout")

    rows = database.execute(
        "SELECT user_id, team_id, points FROM contest_users WHERE contest_id='indiv' "
        "ORDER BY user_id")
    assert len(rows) == 2
    assert all(row["team_id"] is None and row["points"] == 5 for row in rows)
