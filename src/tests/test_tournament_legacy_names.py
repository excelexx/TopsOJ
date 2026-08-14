"""Tournament scoreboards must survive the self-service team migration.

That migration tombstones the old shared-login team identities: it rewrites
``users.username`` to ``__legacy_team_<id>`` and disables the account. Tournament
rows still point at those user ids, so a scoreboard that reads ``users.username``
directly renders internal placeholders in place of the names teams competed
under. The real name lives in ``legacy_team_accounts.original_username``.
"""

PW_HASH = (
    "pbkdf2:sha256:150000$XoLKRd3I$2dbdacb6a37de2168298e419c6c54e768d2"
    "42aee475aadf1fa9e6c30aa02997f"
)  # 'CTFOJadmin'


def _login_admin(client, database):
    database.execute(
        "INSERT INTO users (id, username, password, email, verified, admin) "
        "VALUES (1, 'admin', ?, 'a@e.com', 1, 1)",
        PW_HASH,
    )
    database.execute("INSERT INTO user_perms (user_id, perm_id) VALUES (1, 1)")
    client.post('/login', data={'username': 'admin', 'password': 'CTFOJadmin'})


def _seed_tombstoned_team(database):
    database.execute(
        "INSERT INTO tournaments (id, name, status) VALUES (1, 'Holiday', 1)"
    )
    # Post-migration shape: username rewritten, account disabled, real name
    # preserved only in the snapshot table.
    database.execute(
        "INSERT INTO users (id, username, password, email, team_account, account_status) "
        "VALUES (100, '__legacy_team_100', 'x', 'legacy-team-100@disabled.invalid', 1, 'disabled')"
    )
    database.execute(
        "INSERT INTO legacy_team_accounts (legacy_user_id, original_username, "
        "original_email, disabled_at, disabled_reason) "
        "VALUES (100, '[TEAM]-Coefficient', 'coefficient@e.com', "
        "'2026-08-14 00:00:00', 'self-service team migration')"
    )
    database.execute(
        "INSERT INTO tournament_teams (team_user_id, tournament_id) VALUES (100, 1)"
    )
    database.execute(
        "INSERT INTO tournament_contests (contest_id, tournament_id, score_multiplier) "
        "VALUES ('team_round', 1, 1.0)"
    )
    database.execute(
        "INSERT INTO contest_users (contest_id, user_id, points) "
        "VALUES ('team_round', 100, 42)"
    )


def test_scoreboard_shows_original_name_not_tombstone(client, database):
    _seed_tombstoned_team(database)

    body = client.get("/tournament/1").data.decode()

    assert "[TEAM]-Coefficient" in body
    assert "__legacy_team_100" not in body


def test_scoreboard_still_scores_a_tombstoned_team(client, database):
    """Renaming the identity must not detach its historical points."""
    _seed_tombstoned_team(database)

    body = client.get("/tournament/1").data.decode()

    assert "42" in body


def test_live_team_names_are_unaffected(client, database):
    """A team that was never tombstoned keeps reading from users.username."""
    database.execute("INSERT INTO tournaments (id, name, status) VALUES (2, 'Summer', 1)")
    database.execute(
        "INSERT INTO users (id, username, password, email, team_account) "
        "VALUES (200, '[TEAM]-Bitmath', 'x', 'bitmath@e.com', 1)"
    )
    database.execute(
        "INSERT INTO tournament_teams (team_user_id, tournament_id) VALUES (200, 2)"
    )

    body = client.get("/tournament/2").data.decode()

    assert "[TEAM]-Bitmath" in body


def test_team_row_pointing_at_a_deleted_user_still_renders(client, database):
    """A dangling tournament_teams row must not blank or 500 the scoreboard.

    ``tournament_teams`` has no foreign key, so a purged user leaves the row
    behind. The scoreboard falls back to a synthetic "Team <id>" label.
    """
    database.execute("INSERT INTO tournaments (id, name, status) VALUES (3, 'Winter', 1)")
    database.execute(
        "INSERT INTO tournament_teams (team_user_id, tournament_id) VALUES (999, 3)"
    )

    resp = client.get("/tournament/3")

    assert resp.status_code == 200
    assert "Team 999" in resp.data.decode()


def test_admin_team_user_editor_shows_original_name(client, database):
    """The admin roster editor labels each card with the team name too."""
    _login_admin(client, database)
    database.execute("INSERT INTO tournaments (id, name, status) VALUES (4, 'Active', 0)")
    database.execute(
        "INSERT INTO users (id, username, password, email, team_account, account_status) "
        "VALUES (400, '__legacy_team_400', 'x', 'l400@disabled.invalid', 1, 'disabled')"
    )
    database.execute(
        "INSERT INTO legacy_team_accounts (legacy_user_id, original_username, "
        "disabled_at, disabled_reason) "
        "VALUES (400, '[TEAM]-Bruce', '2026-08-14 00:00:00', 'migration')"
    )
    database.execute(
        "INSERT INTO tournament_teams (team_user_id, tournament_id) VALUES (400, 4)"
    )

    body = client.get("/tournament/edit/teamusers").data.decode()

    assert "[TEAM]-Bruce" in body
    assert "__legacy_team_400" not in body


def test_admin_can_link_a_migrated_team_by_its_real_name(client, database):
    """Linking by name broke once the migration released the username.

    ``build_user_lookup`` indexed only the live ``__legacy_team_<id>``
    placeholder, so an admin typing the name they know got "Teams not found"
    and could only link by numeric id.
    """
    _login_admin(client, database)
    database.execute(
        "INSERT INTO tournaments (id, name, status) VALUES (5, 'Upcoming', 2)")
    database.execute(
        "INSERT INTO users (id, username, password, email, team_account, account_status) "
        "VALUES (500, '__legacy_team_500', 'x', 'l500@disabled.invalid', 1, 'disabled')")
    database.execute(
        "INSERT INTO legacy_team_accounts (legacy_user_id, original_username, "
        "disabled_at, disabled_reason) "
        "VALUES (500, '[TEAM]-Coefficient', '2026-08-14 00:00:00', 'migration')")

    resp = client.post("/tournament/edit", data={
        "name": "Upcoming",
        "status": "2",
        "cidlist[]": "[]",
        "tidlist[]": '["[TEAM]-Coefficient"]',
    }, follow_redirects=True)

    assert resp.status_code == 200
    linked = database.execute(
        "SELECT team_user_id FROM tournament_teams WHERE tournament_id=5")
    assert [row["team_user_id"] for row in linked] == [500]
