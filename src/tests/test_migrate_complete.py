import sqlite3
import runpy
import sys

import pytest

import migrate


def test_backup_database_missing_empty_and_populated(tmp_path):
    missing = tmp_path / "missing.db"
    assert migrate.backup_database(missing) is None
    missing.touch()
    assert migrate.backup_database(missing) is None
    conn = sqlite3.connect(missing)
    conn.execute("CREATE TABLE sample (id INTEGER)")
    conn.commit()
    conn.close()
    backup = migrate.backup_database(missing)
    assert backup and backup.exists()
    assert backup.parent == tmp_path / "backups" / "migrations"


def test_migration_introspection_and_statement_parsers(tmp_path):
    path = tmp_path / "db.sqlite"
    conn = migrate.connect(path)
    conn.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT)")
    conn.execute("CREATE INDEX idx_users_name ON users(name)")
    assert migrate.table_exists(conn, "users")
    assert not migrate.table_exists(conn, "missing")
    assert migrate.table_columns(conn, "users") == ["id", "name"]
    assert migrate.index_exists(conn, "idx_users_name")
    assert migrate._created_table_name("CREATE TABLE IF NOT EXISTS thing (id int)") == "thing"
    assert migrate._created_table_name("SELECT 1") == ""
    assert migrate._created_index_name("CREATE INDEX IF NOT EXISTS idx_x ON users(id)") == "idx_x"
    assert migrate._created_index_name("SELECT 1") == ""
    assert migrate._index_target_table("CREATE INDEX idx_x ON users(id)") == "users"
    assert migrate._index_target_table("SELECT 1") == ""
    conn.close()


def test_plan_apply_is_idempotent_and_dry_run_is_non_mutating(tmp_path):
    path = tmp_path / "db.sqlite"
    conn = migrate.connect(path)
    changes = migrate.plan_and_apply(conn, dry_run=False)
    conn.commit()
    assert changes
    assert migrate.table_exists(conn, "pvp_user")
    assert migrate.plan_and_apply(conn, dry_run=False) == []
    conn.close()

    dry = migrate.connect(tmp_path / "dry.sqlite")
    planned = migrate.plan_and_apply(dry, dry_run=True)
    assert planned
    assert not migrate.table_exists(dry, "pvp_user")
    dry.close()


def test_plan_apply_adds_columns_to_partial_core_tables(tmp_path):
    conn = migrate.connect(tmp_path / "partial.sqlite")
    for table in migrate.COLUMN_MIGRATIONS:
        conn.execute(f"CREATE TABLE {table} (id INTEGER)")
    changes = migrate.plan_and_apply(conn, dry_run=False)
    assert any(change.startswith("ADD COLUMN submissions.zen") for change in changes)
    assert "zen" in migrate.table_columns(conn, "submissions")
    migrate.plan_and_apply(conn, dry_run=False)
    conn.close()


def test_migration_main_missing_abort_dry_run_and_apply(tmp_path, monkeypatch, capsys):
    with pytest.raises(SystemExit, match="Database not found"):
        migrate.main(["--database", str(tmp_path / "missing.db"), "--yes"])

    database = tmp_path / "database.db"
    sqlite3.connect(database).close()
    monkeypatch.setattr("builtins.input", lambda _: "n")
    assert migrate.main(["--database", str(database), "--no-backup"]) == 0
    assert "Aborting" in capsys.readouterr().out

    assert migrate.main(["--database", str(database), "--dry-run"]) == 0
    assert "Would apply" in capsys.readouterr().out
    assert migrate.main(["--database", str(database), "--yes", "--no-backup"]) == 0
    assert "Applied" in capsys.readouterr().out
    assert migrate.main(["--database", str(database), "--yes", "--no-backup"]) == 0
    assert "already up to date" in capsys.readouterr().out


def test_migration_main_creates_backup(tmp_path, capsys):
    database = tmp_path / "database.db"
    conn = sqlite3.connect(database)
    conn.execute("CREATE TABLE seed (id INTEGER)")
    conn.commit()
    conn.close()
    assert migrate.main(["--database", str(database), "--yes"]) == 0
    assert "Backup created" in capsys.readouterr().out

    empty = tmp_path / "empty.db"
    empty.touch()
    assert migrate.main(["--database", str(empty), "--yes"]) == 0
    assert "No backup created" in capsys.readouterr().out


def test_migration_main_rolls_back_on_failure(tmp_path, monkeypatch):
    database = tmp_path / "database.db"
    database.touch()

    class Connection:
        rolled_back = False
        closed = False

        def rollback(self):
            self.rolled_back = True

        def close(self):
            self.closed = True

    connection = Connection()
    monkeypatch.setattr(migrate, "connect", lambda _: connection)
    monkeypatch.setattr(migrate, "plan_and_apply", lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("boom")))
    with pytest.raises(RuntimeError, match="boom"):
        migrate.main(["--database", str(database), "--yes", "--no-backup"])
    assert connection.rolled_back and connection.closed


def test_migration_script_entrypoint(tmp_path, monkeypatch):
    missing = tmp_path / "missing.db"
    monkeypatch.setattr(sys, "argv", [migrate.__file__, "--database", str(missing), "--yes"])
    with pytest.raises(SystemExit):
        runpy.run_path(migrate.__file__, run_name="__main__")
