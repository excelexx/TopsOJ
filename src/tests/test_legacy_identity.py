"""Historical records must keep showing the names teams competed under.

The self-service team migration releases a legacy shared-login team's username
for re-registration and leaves a ``__legacy_team_<id>`` placeholder on the user
row. services.legacy_identity is the single place that maps those ids back to
the snapshotted original name for display.
"""

from services.legacy_identity import apply_legacy_names, legacy_display_names

DISABLED_AT = "2026-08-14 00:00:00"


def _tombstone(database, user_id, original):
    database.execute(
        "INSERT INTO users (id, username, password, email, team_account, account_status) "
        "VALUES (?, ?, 'x', ?, 1, 'disabled')",
        user_id,
        f"__legacy_team_{user_id}",
        f"legacy-team-{user_id}@disabled.invalid",
    )
    database.execute(
        "INSERT INTO legacy_team_accounts (legacy_user_id, original_username, "
        "disabled_at, disabled_reason) VALUES (?, ?, ?, 'migration')",
        user_id,
        original,
        DISABLED_AT,
    )


def test_maps_tombstoned_ids_to_original_names(database):
    _tombstone(database, 100, "[TEAM]-Coefficient")
    _tombstone(database, 101, "[TEAM]-Bitmath")

    assert legacy_display_names(database, [100, 101]) == {
        100: "[TEAM]-Coefficient",
        101: "[TEAM]-Bitmath",
    }


def test_untombstoned_ids_are_absent(database):
    """Callers overlay the result, so ordinary users must not appear at all."""
    _tombstone(database, 100, "[TEAM]-Coefficient")
    database.execute(
        "INSERT INTO users (id, username, password, email) "
        "VALUES (200, 'realperson', 'x', 'r@e.com')"
    )

    assert legacy_display_names(database, [100, 200]) == {100: "[TEAM]-Coefficient"}


def test_empty_and_none_ids_do_not_query(database):
    assert legacy_display_names(database, []) == {}
    assert legacy_display_names(database, [None]) == {}


def test_duplicate_ids_are_deduped(database):
    _tombstone(database, 100, "[TEAM]-Coefficient")

    assert legacy_display_names(database, [100, 100, 100]) == {100: "[TEAM]-Coefficient"}


def test_apply_overlays_rows_in_place(database):
    _tombstone(database, 100, "[TEAM]-Coefficient")
    rows = [
        {"user_id": 100, "username": "__legacy_team_100", "points": 12},
        {"user_id": 200, "username": "realperson", "points": 5},
    ]

    returned = apply_legacy_names(database, rows)

    assert returned is rows
    assert rows[0]["username"] == "[TEAM]-Coefficient"
    assert rows[1]["username"] == "realperson"
    assert rows[0]["points"] == 12


def test_apply_handles_no_tombstones_without_touching_rows(database):
    rows = [{"user_id": 200, "username": "realperson"}]

    apply_legacy_names(database, rows)

    assert rows[0]["username"] == "realperson"


def test_apply_supports_custom_keys(database):
    _tombstone(database, 100, "[TEAM]-Coefficient")
    rows = [{"id": 100, "name": "__legacy_team_100"}]

    apply_legacy_names(database, rows, id_key="id", name_key="name")

    assert rows[0]["name"] == "[TEAM]-Coefficient"


PW_HASH = (
    "pbkdf2:sha256:150000$XoLKRd3I$2dbdacb6a37de2168298e419c6c54e768d2"
    "42aee475aadf1fa9e6c30aa02997f"
)  # 'CTFOJadmin'


def test_contest_scoreboard_shows_original_team_name(client, database):
    """The 12 public team-contest scoreboards were showing placeholders."""
    database.execute(
        "INSERT INTO users (id, username, password, email, verified) "
        "VALUES (1, 'viewer', ?, 'v@e.com', 1)",
        PW_HASH,
    )
    client.post('/login', data={'username': 'viewer', 'password': 'CTFOJadmin'})
    _tombstone(database, 100, "[TEAM]-Coefficient")
    database.execute(
        "INSERT INTO contests (id, name, start, end, scoreboard_visible, team_contest) "
        "VALUES ('christmas1_team', 'Christmas Team', '2020-01-01 00:00:00', "
        "'2020-01-02 00:00:00', 1, 1)"
    )
    database.execute(
        "INSERT INTO contest_users (contest_id, user_id, points) "
        "VALUES ('christmas1_team', 100, 37)"
    )

    body = client.get("/contest/christmas1_team/scoreboard").data.decode()

    assert "[TEAM]-Coefficient" in body
    assert "__legacy_team_100" not in body
