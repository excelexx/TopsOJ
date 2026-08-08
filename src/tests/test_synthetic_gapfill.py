import random
import sqlite3
from datetime import timedelta

import pytest

from synthetic import config, gapfill, generate


def test_gapfill_parsers_cohorts_and_contest_builder(monkeypatch):
    assert [gapfill._cohort_for_skill(x) for x in (2400, 2100, 1700, 1300, 900)] == [
        "legendary", "competitive", "active", "regular", "casual"]
    assert gapfill._parse_dt(None) is None
    assert gapfill._parse_dt("0") is None
    assert gapfill._parse_dt("2026-01-02") is not None
    assert gapfill._parse_dt("2026-01-02 03:04:05.123") is not None
    assert gapfill._parse_dt("bad") is None
    monkeypatch.setattr(config, "GAPFILL_CONTESTS", 0)
    assert gapfill.build_gap_contests(random.Random(1), config.NOW, config.NOW, set()) == []
    monkeypatch.setattr(config, "GAPFILL_CONTESTS", 2)
    contests = gapfill.build_gap_contests(
        random.Random(2), config.NOW - timedelta(days=10), config.NOW,
        {"gap-round-001"})
    assert len(contests) == 2
    assert contests[0]["id"] != "gap-round-001"
    assert all(contest["problems"] for contest in contests)
    assert gapfill.allocate_existing_budgets([], {}, 10, random.Random(1)) == 0
    class LateRng:
        def uniform(self, low, high): return high
        def choice(self, values): return 2
    monkeypatch.setattr(config, "GAPFILL_CONTESTS", 1)
    assert gapfill.build_gap_contests(
        LateRng(), config.NOW - timedelta(hours=1), config.NOW, set()) == []


def test_gapfill_small_end_to_end_and_repeat_guard(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "USER_TARGET", 100)
    monkeypatch.setattr(config, "SUBMISSION_TARGET", 10_000)
    monkeypatch.setattr(config, "N_PRACTICE_PROBLEMS", 100)
    monkeypatch.setattr(config, "N_CONTESTS", 5)
    database = tmp_path / "database.db"
    problem_database = tmp_path / "problemdatabase.db"
    generate.run(str(database), str(problem_database), seed=3, verbose=False, backup=False)

    monkeypatch.setattr(config, "GAPFILL_START", config.NOW - timedelta(days=3))
    monkeypatch.setattr(config, "GAPFILL_CONTESTS", 1)
    monkeypatch.setattr(config, "GAPFILL_MAX_SUBMISSIONS", 300)
    monkeypatch.setattr(config, "GAPFILL_MAX_NEW_USERS", 3)
    monkeypatch.setattr(gapfill, "_derive_rates", lambda conn, start, log: (100.0, 1.0))
    with pytest.raises(RuntimeError, match="forge activity"):
        gapfill.run_gapfill(
            str(database), str(problem_database), seed=4, verbose=False,
            backup=False, allow_existing_users=False)

    backed_up = []
    monkeypatch.setattr(generate, "_backup_db", lambda path, log: backed_up.append(path))
    stats = gapfill.run_gapfill(
        str(database), str(problem_database), seed=4, verbose=True,
        backup=True, allow_existing_users=True)
    assert backed_up == [str(database), str(problem_database)]
    assert stats["submissions_added"] == stats["target_submissions"] == 300
    assert stats["gap_contests"] == 1
    assert stats["new_users"] == 3

    skipped = gapfill.run_gapfill(
        str(database), str(problem_database), seed=4, verbose=False,
        backup=False, allow_existing_users=True)
    assert skipped["skipped"] is True


def test_gapfill_empty_window_and_rollback(tmp_path, monkeypatch):
    database = tmp_path / "db.sqlite"
    problem_database = tmp_path / "problems.sqlite"
    monkeypatch.setattr(config, "GAPFILL_START", config.NOW)
    stats = gapfill.run_gapfill(
        str(database), str(problem_database), verbose=True, backup=False)
    assert stats["submissions_added"] == 0

    monkeypatch.setattr(config, "GAPFILL_START", config.NOW - timedelta(days=1))
    monkeypatch.setattr(gapfill.schema, "ensure_schema", lambda conn: (_ for _ in ()).throw(RuntimeError("boom")))
    with pytest.raises(RuntimeError, match="boom"):
        gapfill.run_gapfill(
            str(database), str(problem_database), verbose=True, backup=False)


def test_gapfill_fresh_empty_database_seeds_catalogue(tmp_path, monkeypatch):
    database = tmp_path / "fresh.sqlite"
    problem_database = tmp_path / "fresh-problems.sqlite"
    monkeypatch.setattr(config, "GAPFILL_START", config.NOW - timedelta(days=1))
    monkeypatch.setattr(config, "GAPFILL_CONTESTS", 0)
    monkeypatch.setattr(gapfill, "_derive_rates", lambda conn, start, log: (0.0, 0.0))
    stats = gapfill.run_gapfill(
        str(database), str(problem_database), seed=8, verbose=False,
        backup=False, allow_existing_users=True)
    assert stats["submissions_added"] == 0
    connection = sqlite3.connect(database)
    assert connection.execute("SELECT COUNT(*) FROM problems").fetchone()[0] > 0
    connection.close()


def test_gapfill_derive_rates_and_already_ran(tmp_path):
    connection = sqlite3.connect(tmp_path / "rates.sqlite")
    connection.executescript("""
        CREATE TABLE submissions(date TEXT, user_id INTEGER);
        CREATE TABLE users(id INTEGER, join_date TEXT);
        CREATE TABLE contests(id TEXT);
        INSERT INTO submissions VALUES ('2026-01-01 00:00:00',1),('2026-01-02 00:00:00',1);
        INSERT INTO users VALUES (1,'2026-01-01 00:00:00'),(2,'2026-01-02 00:00:00');
    """)
    rates = gapfill._derive_rates(connection, config.NOW - timedelta(days=1), lambda *a: None)
    assert rates[0] >= 0 and rates[1] >= 0
    assert not gapfill._already_ran(connection)
    connection.execute("INSERT INTO contests VALUES ('gap-round-001')")
    assert gapfill._already_ran(connection)
    connection.close()


def test_build_existing_user_skip_paths_and_persistence(tmp_path):
    connection = sqlite3.connect(tmp_path / "users.sqlite")
    connection.executescript("""
        CREATE TABLE users(id INTEGER, rating INTEGER, problems_solved INTEGER,
          total_points INTEGER, join_date TEXT, banned INTEGER DEFAULT 0,
          contests_completed INTEGER DEFAULT 0, streak_last_date TEXT, streak INTEGER,
          username TEXT, email TEXT);
        CREATE TABLE problem_solved(user_id INTEGER, problem_id TEXT);
        INSERT INTO users(id,join_date) VALUES (2,'2020-01-01'),(3,'2099-01-01');
    """)
    users = gapfill.build_existing_users(
        connection, config.NOW - timedelta(days=2), config.NOW, {3: 1})
    assert users == []

    base = {"id": 2, "total_points": 0, "_old_points": 0,
            "problems_solved": 0, "_old_solved": 0, "contests": [],
            "last_ac": None, "last_sub": None}
    assert not gapfill._update_existing_user(connection, base, False, {})
    changed = dict(base, contests=["c"])
    assert gapfill._update_existing_user(connection, changed, True, {2: 1400})
    assert connection.execute("SELECT rating FROM users WHERE id=2").fetchone()[0] == 1400
    connection.close()


def test_gapfill_reseeds_when_existing_catalogue_is_unusable(tmp_path, monkeypatch):
    database = tmp_path / "existing.sqlite"
    problem_database = tmp_path / "existing-problems.sqlite"
    monkeypatch.setattr(config, "USER_TARGET", 100)
    monkeypatch.setattr(config, "SUBMISSION_TARGET", 10_000)
    monkeypatch.setattr(config, "N_PRACTICE_PROBLEMS", 100)
    monkeypatch.setattr(config, "N_CONTESTS", 1)
    generate.run(str(database), str(problem_database), seed=9, verbose=False, backup=False)
    connection = sqlite3.connect(database)
    connection.execute("DELETE FROM submissions")
    connection.execute("DELETE FROM problem_solved")
    connection.execute("DELETE FROM problems")
    connection.execute(
        "INSERT INTO problems (id,name,point_value,flag,contest_problem) "
        "VALUES ('legacy-contest','Legacy',5,'x',1)")
    connection.commit()
    connection.close()
    monkeypatch.setattr(config, "GAPFILL_START", config.NOW - timedelta(days=1))
    monkeypatch.setattr(config, "GAPFILL_CONTESTS", 0)
    monkeypatch.setattr(gapfill, "_derive_rates", lambda conn, start, log: (0.0, 0.0))
    stats = gapfill.run_gapfill(
        str(database), str(problem_database), seed=10, verbose=False,
        backup=False, allow_existing_users=True)
    assert stats["submissions_added"] == 0
