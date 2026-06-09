"""Integration tests for the tournament scoreboard view.

Exercises the explicit category/is_bonus columns end to end: the view lazily
adds the columns, reads them back, and routes each contest's score into the
right column regardless of the contest id.
"""


def _seed(database):
    # An ended tournament (status 1) is viewable by anyone.
    database.execute(
        "INSERT INTO tournaments (id, name, status) VALUES (1, 'Spring', 1)")
    # Team account row (the scoreboard row) plus two individual members.
    database.execute(
        "INSERT INTO users (id, username, password, email, team_account) "
        "VALUES (100, '[team]-red', 'x', 'red@e.com', 1)")
    for uid in (101, 102):
        database.execute(
            "INSERT INTO users (id, username, password, email) "
            "VALUES (?, ?, 'x', ?)", uid, f"u{uid}", f"u{uid}@e.com")
    database.execute(
        "INSERT INTO tournament_teams (team_user_id, tournament_id) VALUES (100, 1)")
    database.execute(
        "INSERT INTO tournament_team_users (team_user_id, user_id, tournament_id) "
        "VALUES (100, 101, 1)")
    database.execute(
        "INSERT INTO tournament_team_users (team_user_id, user_id, tournament_id) "
        "VALUES (100, 102, 1)")


def test_lazy_columns_added_and_default_inference(client, database):
    _seed(database)
    # A contest whose id implies "team"; no explicit columns set yet.
    database.execute(
        "INSERT INTO tournament_contests (contest_id, tournament_id, score_multiplier) "
        "VALUES ('team_round', 1, 1.0)")
    database.execute(
        "INSERT INTO contest_users (contest_id, user_id, points) VALUES ('team_round', 100, 42)")

    body = client.get("/tournament/1").data.decode()
    assert "Spring" in body
    assert "42" in body  # team score rendered
    # The lazy migration added the columns.
    cols = {c["name"] for c in database.execute(
        "SELECT name FROM pragma_table_info('tournament_contests')")}
    assert {"category", "is_bonus"} <= cols


def test_explicit_category_overrides_id_inference(client, database):
    _seed(database)
    # Id says "team" but admin pinned it to the individual category, which
    # averages the members' points (60 and 80 -> 70).
    database.execute(
        "INSERT INTO tournament_contests "
        "(contest_id, tournament_id, score_multiplier, category, is_bonus) "
        "VALUES ('team_round', 1, 1.0, 'indiv', 0)")
    database.execute(
        "INSERT INTO contest_users (contest_id, user_id, points) VALUES ('team_round', 101, 60)")
    database.execute(
        "INSERT INTO contest_users (contest_id, user_id, points) VALUES ('team_round', 102, 80)")

    body = client.get("/tournament/1").data.decode()
    # 70 lands in the Avg Individuals column and as the final score.
    assert "70" in body
