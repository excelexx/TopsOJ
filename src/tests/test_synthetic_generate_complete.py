import random
import sqlite3
from datetime import timedelta

import pytest

from synthetic import config, generate, schema


def test_numeric_tiers_inserter_and_names(monkeypatch):
    assert generate.sigmoid(-100) == 0
    assert generate.sigmoid(100) == 1
    assert generate.rating_tier(None) == "Unrated"
    assert generate.rating_tier(config.RATING_TIERS[0][0]) == config.RATING_TIERS[0][1]
    assert generate.rating_tier(10**9) == config.RATING_TIERS[-1][1]

    connection = sqlite3.connect(":memory:")
    connection.execute("CREATE TABLE x(v INTEGER)")
    # SchemaInserter resolves columns against the live table and takes dict rows.
    inserter = generate.SchemaInserter(connection, "x", ["v"], 2)
    inserter.add({"v": 1}); inserter.add({"v": 2})
    assert inserter.total == 2 and not inserter.buf
    assert connection.execute("SELECT COUNT(*) FROM x").fetchone()[0] == 2

    names = generate.NameFactory(random.Random(1))
    monkeypatch.setattr(names, "_candidate", lambda: "duplicate")
    names.used_names.update({"duplicate", "user1", "user3"})
    assert names.username().startswith("user")
    email = names.email("!!!", 4)
    names.used_emails.add("u55@gmail.com")
    names.domains = ["gmail.com"]
    assert email.startswith("u4")
    assert names.email("u", 55) != "u55@gmail.com"

    monkeypatch.setattr(generate, "assign_cohorts", lambda n, rng: ["casual"])
    monkeypatch.setattr(generate, "growth_join_date", lambda rng: config.NOW)
    class UserRng:
        def uniform(self, low, high): return 0
        def gauss(self, mean, sd): return mean
        def random(self): return 1
    class UserNames:
        def username(self): return "u"
        def email(self, username, uid): return "u@x"
    assert generate.build_users(1, 1, UserRng(), UserNames())[0]["last_active"] == config.NOW


def test_answers_problem_tags_contests_and_sampler(monkeypatch):
    rng = random.Random(2)
    assert generate.make_wrong_answer(rng, "not-number", False).startswith("not-number")
    connection = sqlite3.connect(":memory:")
    schema.ensure_schema(connection)
    connection.execute("INSERT INTO tags(name) VALUES (?)", (config.PROBLEM_CATEGORIES[0],))
    monkeypatch.setattr(config, "N_PRACTICE_PROBLEMS", 8)
    problems = generate.build_problems(rng)
    generate.write_problems(connection, problems, rng)
    assert connection.execute("SELECT COUNT(*) FROM problems").fetchone()[0] == 8

    monkeypatch.setattr(config, "N_CONTESTS", 1)
    contests = generate.build_contests(rng, {"round-001"})
    assert contests[0]["id"] != "round-001"
    monkeypatch.setattr(config, "LAUNCH", config.NOW - timedelta(days=1))
    assert generate.build_contests(rng) == []

    sampler = generate.ProblemSampler({"n": 1, "ratings": [1000], "pops": [1]})
    class EdgeRandom:
        def random(self): return 2.0
    assert sampler.repertoire(1000, 1, EdgeRandom()) == [0]
    class EmptySampler:
        def repertoire(self, *args): return []
    user = {"practice_budget": 1, "skill": 1000, "cohort": "casual",
            "id": 1, "solved": set(), "total_points": 0,
            "problems_solved": 0, "last_sub": None, "last_ac": None,
            "join": config.NOW - timedelta(days=2), "last_active": config.NOW}
    sink = type("Sink", (), {"add": lambda self, row: None})()
    generate.simulate_practice(user, problems, EmptySampler(), sink, sink, random.Random(1))


def test_budget_errors_reconciliation_and_caps(monkeypatch):
    users = [{"cohort": "casual"}]
    floor = config.COHORTS["casual"]["floor"]
    cap = config.COHORTS["casual"]["cap"]
    with pytest.raises(ValueError, match="below"):
        generate.allocate_budgets(users, random.Random(1), floor - 1)
    with pytest.raises(ValueError, match="above"):
        generate.allocate_budgets(users, random.Random(1), cap + 1)
    generate.allocate_budgets(users, random.Random(1), floor + 1)
    assert users[0]["budget"] == floor + 1
    trio = [{"cohort": "casual"} for _ in range(3)]
    target = 3 * floor + 2
    class EqualWeights:
        def expovariate(self, rate): return 1
    generate.allocate_budgets(trio, EqualWeights(), target)
    assert sum(user["budget"] for user in trio) == target

    connection = sqlite3.connect(":memory:")
    connection.execute("CREATE TABLE users(total_points INTEGER, problems_solved INTEGER, rating INTEGER)")
    monkeypatch.setattr(config, "CAP_LEADERBOARDS", False)
    assert generate.resolve_leaderboard_caps(connection) == (float("inf"), float("inf"), False)
    monkeypatch.setattr(config, "CAP_LEADERBOARDS", True)
    connection.execute("INSERT INTO users VALUES (100,10,1000)")
    monkeypatch.setattr(config, "RATED_BAND_MIN_FACTOR", 1.0)
    monkeypatch.setattr(config, "RATED_BAND_MAX_FACTOR", 0.1)
    lo, hi, *_ = generate.resolve_rating_band(connection)
    assert hi > lo


def test_database_targets_backup_pragmas_and_run_guards(tmp_path, monkeypatch):
    missing = tmp_path / "missing.sqlite"
    assert not generate._targets_met(str(missing))
    invalid = tmp_path / "invalid.sqlite"
    invalid.write_text("not sqlite", encoding="utf-8")
    assert not generate._targets_met(str(invalid))
    assert generate._backup_db(str(missing), lambda *a: None) is None

    source = tmp_path / "source.sqlite"
    connection = sqlite3.connect(source)
    connection.execute("CREATE TABLE x(v INTEGER)")
    connection.execute("INSERT INTO x VALUES (1)")
    connection.commit(); connection.close()
    backup = generate._backup_db(str(source), lambda *a: None)
    assert backup and sqlite3.connect(backup).execute("SELECT * FROM x").fetchone() == (1,)

    class BadCheckpoint:
        def execute(self, query):
            if "checkpoint" in query: raise RuntimeError("busy")
    generate._restore_pragmas(BadCheckpoint())

    db = tmp_path / "noop.sqlite"
    pdb = tmp_path / "noop-problems.sqlite"
    monkeypatch.setattr(config, "USER_TARGET", 1)
    monkeypatch.setattr(config, "SUBMISSION_TARGET", 100)
    stats = generate.run(str(db), str(pdb), verbose=True, backup=True)
    assert stats["users_added"] == 0

    logs = []
    sink = type("Sink", (), {"total": 5, "buf": [1, 2]})()
    generate._log_generation_progress(True, 1000, 2000, sink, logs.append)
    assert "1000/2000" in logs[0]


def test_run_requires_live_references_and_rolls_back(tmp_path, monkeypatch):
    db = tmp_path / "live.sqlite"
    pdb = tmp_path / "live-problems.sqlite"
    connection = sqlite3.connect(db)
    schema.ensure_schema(connection)
    schema.ensure_admin(connection, "x")
    connection.execute(
        "INSERT INTO users(id,username,password,email,verified,total_points,problems_solved) "
        "VALUES (2,'real','x','r@x',1,0,0)")
    connection.commit(); connection.close()
    monkeypatch.setattr(config, "USER_TARGET", 3)
    monkeypatch.setattr(config, "SUBMISSION_TARGET", 1000)
    with pytest.raises(RuntimeError, match="require_live_refs"):
        generate.run(str(db), str(pdb), require_live_refs=True, backup=False)

    monkeypatch.setattr(
        generate, "_generate",
        lambda *args, **kwargs: {"users_added": 1, "submissions_added": 1})
    assert generate.run(str(db), str(pdb), require_live_refs=False, backup=False)["users_added"] == 1

    empty = tmp_path / "rollback.sqlite"
    empty_p = tmp_path / "rollback-problems.sqlite"
    monkeypatch.setattr(config, "USER_TARGET", 100)
    monkeypatch.setattr(config, "SUBMISSION_TARGET", 10_000)
    monkeypatch.setattr(generate.schema, "ensure_schema", lambda conn: (_ for _ in ()).throw(RuntimeError("boom")))
    with pytest.raises(RuntimeError, match="boom"):
        generate.run(str(empty), str(empty_p), verbose=True, backup=False)


def test_topup_with_only_legacy_contest_problem_reseeds(tmp_path, monkeypatch):
    db = tmp_path / "legacy.sqlite"
    pdb = tmp_path / "legacy-problems.sqlite"
    connection = sqlite3.connect(db)
    schema.ensure_schema(connection)
    schema.ensure_admin(connection, "x")
    connection.execute(
        "INSERT INTO problems(id,name,point_value,flag,contest_problem) VALUES ('legacy','Legacy',5,'x',1)")
    connection.commit(); connection.close()
    monkeypatch.setattr(config, "USER_TARGET", 2)
    monkeypatch.setattr(config, "SUBMISSION_TARGET", 10)
    monkeypatch.setattr(config, "N_PRACTICE_PROBLEMS", 20)
    monkeypatch.setattr(config, "N_CONTESTS", 1)
    monkeypatch.setattr(generate, "assign_cohorts", lambda n, rng: ["casual"] * n)
    stats = generate.run(str(db), str(pdb), seed=11, verbose=False, backup=False)
    assert stats["problems"] == 20
