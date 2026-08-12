import sqlite3

import migrate


def legacy_database(path):
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE users (
          id INTEGER PRIMARY KEY,
          username TEXT NOT NULL UNIQUE,
          email TEXT UNIQUE,
          api TEXT,
          team_account INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE submissions (
          id INTEGER PRIMARY KEY,
          user_id INTEGER NOT NULL,
          problem_id TEXT NOT NULL
        );
        CREATE TABLE api_keys (
          apikey TEXT NOT NULL,
          apikeycreationdate TEXT NOT NULL,
          id INTEGER NOT NULL,
          platform TEXT NOT NULL
        );
        INSERT INTO users VALUES
          (7,'Old Team','old-team@example.test','legacy-api',1),
          (8,'ordinary','ordinary@example.test',NULL,0);
        INSERT INTO submissions VALUES (1,7,'aime-1'),(2,7,'aime-2');
        INSERT INTO api_keys VALUES ('digest','2026-01-01 00:00:00',7,'Mobile');
        """
    )
    conn.commit()
    conn.close()


def test_legacy_team_migration_disables_login_and_preserves_history(tmp_path):
    path = tmp_path / "database.db"
    legacy_database(path)
    conn = migrate.connect(path)
    first = migrate.plan_and_apply(conn, dry_run=False)
    conn.commit()

    user = conn.execute("SELECT * FROM users WHERE id=7").fetchone()
    snapshot = conn.execute(
        "SELECT * FROM legacy_team_accounts WHERE legacy_user_id=7"
    ).fetchone()
    assert user["account_status"] == "disabled"
    assert user["username"] == "__legacy_team_7"
    assert user["email"] == "legacy-team-7@disabled.invalid"
    assert user["api"] is None
    assert user["auth_version"] == 2
    assert snapshot["original_username"] == "Old Team"
    assert snapshot["original_email"] == "old-team@example.test"
    assert conn.execute(
        "SELECT COUNT(*) FROM submissions WHERE user_id=7"
    ).fetchone()[0] == 2
    assert conn.execute("SELECT COUNT(*) FROM api_keys WHERE id=7").fetchone()[0] == 0
    assert any("DISABLE LEGACY TEAM USER 7" in change for change in first)

    second = migrate.plan_and_apply(conn, dry_run=False)
    conn.commit()
    assert second == []
    assert conn.execute(
        "SELECT COUNT(*) FROM legacy_team_accounts WHERE legacy_user_id=7"
    ).fetchone()[0] == 1
    assert conn.execute("SELECT auth_version FROM users WHERE id=7").fetchone()[0] == 2
    conn.close()


def test_legacy_dry_run_reports_without_mutating(tmp_path):
    path = tmp_path / "database.db"
    legacy_database(path)
    conn = migrate.connect(path)
    changes = migrate.plan_and_apply(conn, dry_run=True)
    assert any("DISABLE LEGACY TEAM USER 7" in change for change in changes)
    user = conn.execute("SELECT username,email FROM users WHERE id=7").fetchone()
    assert tuple(user) == ("Old Team", "old-team@example.test")
    assert not migrate.table_exists(conn, "legacy_team_accounts")
    conn.close()


def test_legacy_migration_aborts_on_reserved_identity_collision(tmp_path):
    path = tmp_path / "database.db"
    legacy_database(path)
    conn = sqlite3.connect(path)
    conn.execute(
        "INSERT INTO users VALUES (9,'__legacy_team_7','collision@example.test',NULL,0)"
    )
    conn.commit()
    conn.close()

    migrated = migrate.connect(path)
    try:
        migrate.plan_and_apply(migrated, dry_run=False)
        assert False, "reserved identity collisions must stop the migration"
    except migrate.LegacyTeamMigrationError as error:
        assert "collision" in str(error).lower()
    finally:
        migrated.rollback()
        migrated.close()
