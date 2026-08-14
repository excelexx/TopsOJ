"""Schema for team contest entries (plan 2026-08-14-tournament-team-entries).

Task 1 is deliberately inert: it adds columns, a roster table and constraints
that nothing reads yet, so it can ship well ahead of the submission-path change.
These tests pin the shape and the two constraints that protect it.
"""

import sqlite3

import pytest

import migrate


def _columns(database, table):
    return {row["name"] for row in database.execute(
        "SELECT name FROM pragma_table_info(?)", table)}


def test_contest_users_has_a_nullable_team_entry_key(database):
    assert "team_id" in _columns(database, "contest_users")
    # Individual rows must remain insertable without naming a team.
    database.execute(
        "INSERT INTO contest_users (contest_id, user_id, points) VALUES ('c', 1, 3)")
    row = database.execute("SELECT team_id FROM contest_users WHERE user_id=1")[0]
    assert row["team_id"] is None


def test_one_entry_per_team_per_contest(database):
    database.execute(
        "INSERT INTO contest_users (contest_id, user_id, team_id) VALUES ('c', 1, 7)")
    with pytest.raises(Exception):
        database.execute(
            "INSERT INTO contest_users (contest_id, user_id, team_id) VALUES ('c', 2, 7)")


def test_the_unique_entry_index_is_partial(database):
    """Individual rows leave team_id NULL and must not collide with each other."""
    database.execute(
        "INSERT INTO contest_users (contest_id, user_id) VALUES ('c', 1)")
    database.execute(
        "INSERT INTO contest_users (contest_id, user_id) VALUES ('c', 2)")
    count = database.execute(
        "SELECT COUNT(*) AS n FROM contest_users WHERE contest_id='c'")[0]["n"]
    assert count == 2


def test_roster_snapshot_table_exists_and_is_keyed(database):
    assert _columns(database, "contest_team_roster") == {
        "contest_id", "team_id", "user_id", "locked_at"}
    database.execute(
        "INSERT INTO contest_team_roster (contest_id, team_id, user_id) "
        "VALUES ('c', 7, 1)")
    with pytest.raises(Exception):
        database.execute(
            "INSERT INTO contest_team_roster (contest_id, team_id, user_id) "
            "VALUES ('c', 7, 1)")


def test_tournament_row_names_exactly_one_identity(database):
    database.execute(
        "INSERT INTO tournament_teams (team_user_id, tournament_id) VALUES (100, 1)")
    database.execute(
        "INSERT INTO tournament_teams (team_id, tournament_id) VALUES (7, 1)")
    with pytest.raises(Exception):
        database.execute(
            "INSERT INTO tournament_teams (team_user_id, team_id, tournament_id) "
            "VALUES (100, 7, 1)")
    with pytest.raises(Exception):
        database.execute(
            "INSERT INTO tournament_teams (tournament_id) VALUES (1)")


def test_tournament_contest_columns_are_declared_in_migrate_not_at_runtime():
    """They were ALTERed in on every public /tournament/<id> request."""
    assert migrate.COLUMN_MIGRATIONS["tournament_contests"] == {
        "category": "varchar(16)",
        "is_bonus": "integer",
    }


def test_migration_is_idempotent_on_a_fresh_database(tmp_path):
    path = tmp_path / "fresh.db"
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("CREATE TABLE contest_users (contest_id varchar(32), user_id integer)")
    conn.execute("CREATE TABLE tournament_teams (id integer PRIMARY KEY, "
                 "team_user_id integer, tournament_id integer)")
    conn.execute("CREATE TABLE tournament_contests (id integer PRIMARY KEY, "
                 "contest_id varchar(32), tournament_id integer)")
    conn.commit()

    first = migrate.plan_and_apply(conn, dry_run=False)
    second = migrate.plan_and_apply(conn, dry_run=False)

    assert any("contest_team_roster" in step for step in first)
    assert second == []
    conn.close()


def test_trigger_is_skipped_when_its_table_is_absent(tmp_path):
    """A partial database must not abort the whole migration.

    The trigger loop had no target-table guard; it only ever targeted a table
    migrate.py creates itself, so the gap stayed hidden until a trigger named
    tournament_teams, which core bootstrap owns.
    """
    path = tmp_path / "partial.db"
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("CREATE TABLE users (id integer PRIMARY KEY, username text)")
    conn.commit()

    changes = migrate.plan_and_apply(conn, dry_run=False)

    assert not any("trg_tournament_team_one_identity" in c for c in changes)
    # The column fixes above it still landed.
    assert any(c.startswith("ADD COLUMN users.") for c in changes)
    conn.close()


def test_dry_run_forecasts_indexes_on_tables_it_will_create(tmp_path):
    """Dry run planned against the pre-migration schema and under-reported.

    contest_team_roster does not exist yet while planning, so its index was
    silently dropped from the forecast and the apply did more than the dry run
    promised. The rollout runbook gates on that forecast being accurate.
    """
    path = tmp_path / "forecast.db"
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("CREATE TABLE contest_users (contest_id varchar(32), user_id integer)")
    conn.commit()

    forecast = migrate.plan_and_apply(conn, dry_run=True)
    applied = migrate.plan_and_apply(conn, dry_run=False)

    assert forecast == applied
    assert "CREATE INDEX idx_contest_team_roster_user" in forecast
    conn.close()
