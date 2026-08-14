"""Admin management of tournament teams (plan 2026-08-14, tasks 4-5).

The editor used to accept only ``[TEAM]-*`` usernames and render linked teams as
bare numeric ids, so an admin reviewing a tournament saw "303, 315, 616" with no
way to tell which teams those were. It now links self-service teams by name and
shows what each row actually is.
"""

from test_tournament_entries import seed_team, seed_team_contest, seed_user

PW_HASH = ("pbkdf2:sha256:150000$XoLKRd3I$2dbdacb6a37de2168298e419c6c54e768d2"
           "42aee475aadf1fa9e6c30aa02997f")  # 'CTFOJadmin'
DISABLED_AT = "2026-08-14 00:00:00"


def _login_admin(client, database):
    database.execute(
        "INSERT INTO users (id, username, password, email, verified, admin) "
        "VALUES (99, 'admin', ?, 'a@e.com', 1, 1)", PW_HASH)
    database.execute("INSERT INTO user_perms (user_id, perm_id) VALUES (99, 1)")
    client.post('/login', data={'username': 'admin', 'password': 'CTFOJadmin'})


def _tournament(database, status=2):
    database.execute(
        "INSERT INTO tournaments (id, name, status) VALUES (1, 'Holiday', ?)", status)


def _post_teams(client, values, name="Holiday"):
    import json
    return client.post("/tournament/edit", data={
        "name": name, "status": "2", "cidlist[]": "[]",
        "tidlist[]": json.dumps(values)}, follow_redirects=True)


def test_linking_a_self_service_team_by_name(client, database):
    _login_admin(client, database)
    seed_user(database, 1, "cap")
    seed_team(database, 7, "Coefficient", 1)
    _tournament(database)

    _post_teams(client, ["Coefficient"])

    rows = database.execute("SELECT team_user_id, team_id FROM tournament_teams")
    assert len(rows) == 1
    assert (rows[0]["team_user_id"], rows[0]["team_id"]) == (None, 7)


def test_team_names_are_matched_case_and_space_insensitively(client, database):
    _login_admin(client, database)
    seed_user(database, 1, "cap")
    seed_team(database, 7, "Fair And Square", 1)
    _tournament(database)

    _post_teams(client, ["  fairandsquare "])

    assert database.execute(
        "SELECT team_id FROM tournament_teams")[0]["team_id"] == 7


def test_a_legacy_team_still_links_by_its_original_name(client, database):
    _login_admin(client, database)
    database.execute(
        "INSERT INTO users (id, username, password, email, team_account, account_status) "
        "VALUES (303, '__legacy_team_303', 'x', 'l@d.invalid', 1, 'disabled')")
    database.execute(
        "INSERT INTO legacy_team_accounts (legacy_user_id, original_username, "
        "disabled_at, disabled_reason) VALUES (303, '[TEAM]-Bitmath', ?, 'migration')",
        DISABLED_AT)
    _tournament(database)

    _post_teams(client, ["[TEAM]-Bitmath"])

    rows = database.execute("SELECT team_user_id, team_id FROM tournament_teams")
    assert (rows[0]["team_user_id"], rows[0]["team_id"]) == (303, None)


def test_both_kinds_coexist_and_unlink_independently(client, database):
    _login_admin(client, database)
    seed_user(database, 1, "cap")
    seed_team(database, 7, "Coefficient", 1)
    database.execute(
        "INSERT INTO users (id, username, password, email, team_account) "
        "VALUES (303, '[TEAM]-Bitmath', 'x', 'b@e.com', 1)")
    _tournament(database)
    _post_teams(client, ["Coefficient", "[TEAM]-Bitmath"])
    assert len(database.execute("SELECT id FROM tournament_teams")) == 2

    _post_teams(client, ["Coefficient"])

    rows = database.execute("SELECT team_user_id, team_id FROM tournament_teams")
    assert len(rows) == 1
    assert rows[0]["team_id"] == 7


def test_an_unknown_name_is_reported_not_silently_dropped(client, database):
    _login_admin(client, database)
    _tournament(database)

    response = _post_teams(client, ["Nonexistent Team"])

    assert b"Teams not found" in response.data
    assert database.execute("SELECT id FROM tournament_teams") == []


def test_the_editor_shows_names_kinds_and_roster_sizes(client, database):
    _login_admin(client, database)
    seed_user(database, 1, "cap")
    seed_user(database, 2, "mate")
    seed_team(database, 7, "Coefficient", 1, members=[2])
    database.execute(
        "INSERT INTO users (id, username, password, email, team_account) "
        "VALUES (303, '[TEAM]-Bitmath', 'x', 'b@e.com', 1)")
    _tournament(database)
    database.execute(
        "INSERT INTO tournament_teams (team_id, tournament_id) VALUES (7, 1)")
    database.execute(
        "INSERT INTO tournament_teams (team_user_id, tournament_id) VALUES (303, 1)")

    body = client.get("/tournament/edit").data.decode()

    assert "Coefficient" in body
    assert "[TEAM]-Bitmath" in body
    assert "Self-service" in body and "Legacy" in body
    assert "2 members" in body
    # The row still submits the bare name, not the badge text.
    assert 'data-value="Coefficient"' in body


def test_the_editor_explains_an_empty_tournament(client, database):
    _login_admin(client, database)
    _tournament(database)

    body = client.get("/tournament/edit").data.decode()

    assert "No teams linked yet" in body


def test_captain_managed_rosters_are_shown_read_only(client, database):
    _login_admin(client, database)
    seed_user(database, 1, "cap")
    seed_user(database, 2, "mate")
    seed_team(database, 7, "Coefficient", 1, members=[2])
    _tournament(database, status=0)
    database.execute(
        "INSERT INTO tournament_teams (team_id, tournament_id) VALUES (7, 1)")

    body = client.get("/tournament/edit/teamusers").data.decode()

    assert "Captain-managed teams" in body
    assert "Read-only" in body
    assert "cap" in body and "mate" in body
    # No editable input is offered for a captain-managed roster.
    assert 'id="userinput-7"' not in body


def test_scoreboard_mixes_legacy_and_self_service_rows(client, database):
    """A tournament may hold both kinds at once without their ids colliding."""
    seed_user(database, 1, "cap")
    seed_team(database, 7, "Coefficient", 1)
    seed_team_contest(database, contest_id="team_round", team_id=7)
    database.execute("UPDATE tournaments SET status=1 WHERE id=1")
    # A legacy identity whose user id equals the self-service team id.
    database.execute(
        "INSERT INTO users (id, username, password, email, team_account) "
        "VALUES (7, '[TEAM]-Bitmath', 'x', 'b@e.com', 1)")
    database.execute(
        "INSERT INTO tournament_teams (team_user_id, tournament_id) VALUES (7, 1)")
    database.execute(
        "INSERT INTO contest_users (contest_id, user_id, team_id, points) "
        "VALUES ('team_round', 1, 7, 30)")
    database.execute(
        "INSERT INTO contest_users (contest_id, user_id, points) "
        "VALUES ('team_round', 7, 12)")

    body = client.get("/tournament/1").data.decode()

    assert "Coefficient" in body
    assert "[TEAM]-Bitmath" in body
    assert "30" in body and "12" in body
