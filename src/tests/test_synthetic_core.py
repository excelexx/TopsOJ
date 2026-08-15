import sqlite3
import runpy
import sys

import pytest

from synthetic import config, run, schema, scoring


def test_synthetic_configuration_is_internally_consistent():
    assert config.USER_TARGET > 0
    # SUBMISSION_TARGET is None when the volume is derived from the live
    # database's real submissions-per-user density; an int pins an absolute total.
    assert (config.SUBMISSION_TARGET is None
            or config.SUBMISSION_TARGET > config.USER_TARGET)
    assert config.DEFAULT_SUBMISSION_DENSITY > 0
    assert sum(group["fraction"] for group in config.COHORTS.values()) == 1.0
    assert config.COHORT_ORDER == list(config.COHORTS)
    assert len(config.PROBLEM_CATEGORIES) == len(config.CATEGORY_WEIGHTS)
    assert abs(sum(config.CATEGORY_WEIGHTS) - 1.0) < 1e-9
    assert config.LAUNCH < config.GAPFILL_START < config.NOW


def test_synthetic_schema_bootstraps_idempotently_and_adds_admin():
    conn = sqlite3.connect(":memory:")
    schema.ensure_schema(conn)
    schema.ensure_schema(conn)
    columns = {row[1] for row in conn.execute("PRAGMA table_info(submissions)")}
    assert "zen" in columns
    schema.ensure_admin(conn, "unique-password-hash")
    schema.ensure_admin(conn, "ignored-second-hash")
    assert conn.execute("SELECT username, password FROM users WHERE id=1").fetchone() == (
        "admin", "unique-password-hash"
    )
    assert conn.execute("SELECT perm_id FROM user_perms WHERE user_id=1").fetchone() == (0,)


def test_synthetic_problem_database_schema_is_idempotent():
    conn = sqlite3.connect(":memory:")
    schema.ensure_problem_db(conn)
    schema.ensure_problem_db(conn)
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert tables


def test_synthetic_schema_upgrades_old_submissions_table():
    conn = sqlite3.connect(":memory:")
    conn.execute(
        "CREATE TABLE submissions (id INTEGER PRIMARY KEY, date DATETIME, user_id INTEGER, "
        "problem_id TEXT, contest_id TEXT, correct BOOLEAN, submitted TEXT, "
        "point_gained INTEGER, graded BOOLEAN, mobile BOOLEAN)"
    )
    schema.ensure_schema(conn)
    columns = {row[1] for row in conn.execute("PRAGMA table_info(submissions)")}
    assert "zen" in columns


def test_synthetic_cli_full_generation_and_validation(monkeypatch, tmp_path, capsys):
    calls = {}

    def generate(**kwargs):
        calls["generate"] = kwargs
        return {"users": 4, "first_synthetic_id": 2}

    monkeypatch.setattr(run.generate, "run", generate)
    monkeypatch.setattr(
        run.validate_mod, "validate", lambda path, synthetic_min_id: calls.update(
            validate=(path, synthetic_min_id)
        ) or [],
    )
    result = run.main([
        "--db", str(tmp_path / "db.sqlite"), "--problem-db", str(tmp_path / "problems.sqlite"),
        "--users", "4", "--submissions", "20", "--seed", "9", "--no-backup",
        "--require-live-refs", "--quiet",
    ])
    assert result == 0
    assert calls["generate"]["seed"] == 9
    assert calls["generate"]["backup"] is False
    assert calls["generate"]["require_live_refs"] is True
    assert calls["validate"][1] == 2
    assert "Generation finished" in capsys.readouterr().out


def test_synthetic_cli_gapfill_and_validation_failure(monkeypatch, tmp_path):
    calls = {}

    def gapfill(**kwargs):
        calls.update(kwargs)
        return {"submissions": 3}

    monkeypatch.setattr(run.gapfill, "run_gapfill", gapfill)
    monkeypatch.setattr(run.validate_mod, "validate", lambda *args, **kwargs: ["bad"])
    result = run.main([
        "--db", str(tmp_path / "db.sqlite"), "--gapfill", "--force",
        "--allow-existing-user-mutation",
    ])
    assert result == 1
    assert calls["force"] is True and calls["allow_existing_users"] is True


def test_synthetic_cli_can_skip_validation(monkeypatch):
    monkeypatch.setattr(run.generate, "run", lambda **kwargs: {})
    assert run.main(["--no-validate"]) == 0


def test_synthetic_cli_script_entrypoint(monkeypatch):
    monkeypatch.setattr(run.generate, "run", lambda **kwargs: {})
    monkeypatch.setattr(sys, "argv", [run.__file__, "--no-validate"])
    with pytest.raises(SystemExit) as exc:
        runpy.run_path(run.__file__, run_name="__main__")
    assert exc.value.code == 0


def test_synthetic_scoring_curve():
    assert scoring.dynamic_score(100, 100, 10, 2) == 100
    assert scoring.dynamic_score(100, 1000, 50, 0) == 1000
    assert 100 <= scoring.dynamic_score(100, 1000, 50, 500) <= 1000
