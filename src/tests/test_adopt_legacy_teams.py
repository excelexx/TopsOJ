"""Adopting a tournament's legacy teams onto the self-service system (task 6)."""

import sqlite3

import pytest

from tools.tournament_team_migration.adopt_legacy_teams import (
    apply_plan,
    display_name,
    main,
    normalize_name,
    plan,
)


@pytest.fixture
def conn(tmp_path):
    import migrate

    path = tmp_path / "t.db"
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    connection.execute(
        "CREATE TABLE users (id integer PRIMARY KEY, username text, "
        "account_status text DEFAULT 'active', banned integer DEFAULT 0)")
    connection.execute(
        "CREATE TABLE tournament_teams (id integer PRIMARY KEY, "
        "team_user_id integer, tournament_id integer)")
    connection.execute(
        "CREATE TABLE tournament_team_users (id integer PRIMARY KEY, "
        "team_user_id integer, user_id integer, tournament_id integer)")
    connection.commit()
    migrate.plan_and_apply(connection, dry_run=False)
    connection.commit()
    return connection


def _legacy_team(conn, legacy_id, name, members, tournament_id=3):
    conn.execute("INSERT INTO users (id, username) VALUES (?, ?)", (legacy_id, name))
    conn.execute(
        "INSERT INTO legacy_team_accounts (legacy_user_id, original_username, "
        "disabled_at, disabled_reason) VALUES (?, ?, '2026-08-14', 'migration')",
        (legacy_id, name))
    conn.execute(
        "INSERT INTO tournament_teams (team_user_id, tournament_id) VALUES (?, ?)",
        (legacy_id, tournament_id))
    for user_id, username in members:
        conn.execute(
            "INSERT OR IGNORE INTO users (id, username) VALUES (?, ?)",
            (user_id, username))
        conn.execute(
            "INSERT INTO tournament_team_users (team_user_id, user_id, tournament_id) "
            "VALUES (?, ?, ?)", (legacy_id, user_id, tournament_id))
    conn.commit()


def test_display_name_strips_the_legacy_prefix():
    assert display_name("[TEAM]-Coefficient", 1) == "Coefficient"
    assert display_name("[TEAM]-Fair_And_Square", 1) == "Fair And Square"
    assert display_name("", 42) == "Legacy team 42"
    assert normalize_name("Fair And Square") == "fairandsquare"


def test_plan_adopts_a_clean_legacy_team(conn):
    _legacy_team(conn, 303, "[TEAM]-Coefficient", [(11, "ann"), (12, "bob")])

    result = plan(conn, 3)

    assert [e["name"] for e in result["adopt"]] == ["Coefficient"]
    assert result["skip"] == []


def test_apply_creates_the_team_and_repoints_the_row(conn):
    _legacy_team(conn, 303, "[TEAM]-Coefficient", [(11, "ann"), (12, "bob")])
    result = plan(conn, 3)

    apply_plan(conn, 3, result["adopt"], actor_id=1)
    conn.commit()

    team = conn.execute("SELECT * FROM teams").fetchone()
    assert team["name"] == "Coefficient"
    roles = conn.execute(
        "SELECT user_id, role FROM team_memberships ORDER BY id").fetchall()
    assert [(r["user_id"], r["role"]) for r in roles] == [(11, "captain"), (12, "member")]
    row = conn.execute("SELECT team_user_id, team_id FROM tournament_teams").fetchone()
    assert (row["team_user_id"], row["team_id"]) == (None, team["id"])


def test_apply_links_the_legacy_history(conn):
    _legacy_team(conn, 303, "[TEAM]-Coefficient", [(11, "ann")])
    result = plan(conn, 3)

    apply_plan(conn, 3, result["adopt"], actor_id=99)
    conn.commit()

    linked = conn.execute(
        "SELECT linked_team_id, linked_by_user_id, linked_at "
        "FROM legacy_team_accounts WHERE legacy_user_id=303").fetchone()
    assert linked["linked_team_id"] == result["adopt"][0]["team_id"]
    assert linked["linked_by_user_id"] == 99
    assert linked["linked_at"]


def test_a_team_with_no_roster_is_skipped(conn):
    _legacy_team(conn, 303, "[TEAM]-Ghost", [])

    result = plan(conn, 3)

    assert result["adopt"] == []
    assert "no roster" in result["skip"][0]["reason"]


def test_a_member_already_on_a_team_blocks_adoption(conn):
    """uq_active_team_per_user allows exactly one active membership."""
    _legacy_team(conn, 303, "[TEAM]-Coefficient", [(11, "ann")])
    conn.execute(
        "INSERT INTO teams (id, name, normalized_name, captain_user_id, "
        "created_by_user_id) VALUES (50, 'Existing', 'existing', 11, 11)")
    conn.execute(
        "INSERT INTO team_memberships (team_id, user_id, role, added_by_user_id) "
        "VALUES (50, 11, 'captain', 11)")
    conn.commit()

    result = plan(conn, 3)

    assert result["adopt"] == []
    assert "already on another team: ann" in result["skip"][0]["reason"]


def test_a_name_clash_is_skipped(conn):
    _legacy_team(conn, 303, "[TEAM]-Coefficient", [(11, "ann")])
    conn.execute(
        "INSERT INTO teams (id, name, normalized_name, captain_user_id, "
        "created_by_user_id) VALUES (50, 'Coefficient', 'coefficient', 99, 99)")
    conn.commit()

    result = plan(conn, 3)

    assert "already called" in result["skip"][0]["reason"]


def test_an_oversized_roster_is_skipped(conn):
    _legacy_team(conn, 303, "[TEAM]-Big",
                 [(i, f"u{i}") for i in range(11, 17)])

    result = plan(conn, 3)

    assert "exceeds the limit" in result["skip"][0]["reason"]


def test_two_legacy_teams_cannot_claim_the_same_person(conn):
    """The second team must be skipped, not silently steal the member."""
    _legacy_team(conn, 303, "[TEAM]-First", [(11, "ann")])
    _legacy_team(conn, 304, "[TEAM]-Second", [(11, "ann")])

    result = plan(conn, 3)

    assert [e["name"] for e in result["adopt"]] == ["First"]
    assert "already on another team: ann" in result["skip"][0]["reason"]


def test_disabled_and_banned_members_are_not_adopted(conn):
    _legacy_team(conn, 303, "[TEAM]-Coefficient", [(11, "ann"), (12, "bob")])
    conn.execute("UPDATE users SET account_status='disabled' WHERE id=12")
    conn.commit()

    result = plan(conn, 3)

    assert [m["user_id"] for m in result["adopt"][0]["members"]] == [11]


def test_dry_run_writes_nothing(conn, tmp_path, capsys):
    _legacy_team(conn, 303, "[TEAM]-Coefficient", [(11, "ann")])
    conn.close()

    code = main(["--database", str(tmp_path / "t.db"), "--tournament", "3", "--dry-run"])

    assert code == 0
    assert "nothing written" in capsys.readouterr().out
    check = sqlite3.connect(tmp_path / "t.db")
    assert check.execute("SELECT COUNT(*) FROM teams").fetchone()[0] == 0


def test_cli_requires_exactly_one_mode(tmp_path):
    with pytest.raises(SystemExit):
        main(["--database", str(tmp_path / "x.db"), "--tournament", "3"])
