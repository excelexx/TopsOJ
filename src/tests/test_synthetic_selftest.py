import runpy

from synthetic import config, generate, selftest, validate


def test_synthetic_selftest_exercises_generation_invariants(capsys):
    original = (config.N_PRACTICE_PROBLEMS, config.N_CONTESTS)
    stats = selftest.run(
        n_users=1000,
        sub_target=150_000,
        n_problems=500,
        n_contests=20,
        seed=1,
        verbose=True,
    )
    assert stats["users"] == 1000
    assert stats["submissions"] == 150_000
    assert stats["max_solved/max_points"] == (150, 1200)
    assert (config.N_PRACTICE_PROBLEMS, config.N_CONTESTS) == original
    assert "SELFTEST OK" in capsys.readouterr().out


def test_selftest_helpers_and_cli(monkeypatch):
    sink = selftest._Sink()
    sink.flush()
    monkeypatch.setattr(selftest, "run", lambda: "ok")
    assert selftest.main() == "ok"

    # Loading the file outside package context exercises its direct-script imports
    # without invoking the expensive default self-test.
    namespace = runpy.run_path(selftest.__file__, run_name="synthetic_selftest_loaded")
    assert namespace["config"] is config


def test_small_end_to_end_synthetic_database_generation(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "USER_TARGET", 100)
    monkeypatch.setattr(config, "SUBMISSION_TARGET", 10_000)
    monkeypatch.setattr(config, "N_PRACTICE_PROBLEMS", 100)
    monkeypatch.setattr(config, "N_CONTESTS", 5)
    database = tmp_path / "database.db"
    problem_database = tmp_path / "problemdatabase.db"
    stats = generate.run(
        str(database), str(problem_database), seed=1, verbose=False, backup=False
    )
    assert stats["users_added"] == 99
    assert stats["submissions_added"] == 10_000
    assert stats["problems"] == 100
    assert database.exists() and problem_database.exists()
    assert validate.validate(str(database), synthetic_min_id=2) == []

    # Exercise the fresh-build reference-band path and utility edge cases.
    assert validate.validate(str(database)) == []
    assert validate._percentiles([], [50, 90]) == {50: 0, 90: 0}
    assert validate._gini([]) == 0.0
    assert validate._gini([0, 0]) == 0.0

    # Force one integrity query to report a violation and ensure it is surfaced.
    real_scalar = validate._scalar
    monkeypatch.setattr(
        validate,
        "_scalar",
        lambda conn, sql, params=(): 1
        if "LEFT JOIN users u" in sql
        else real_scalar(conn, sql, params),
    )
    failures = validate.validate(str(database), synthetic_min_id=2)
    assert "submissions with unknown user" in failures
    monkeypatch.setattr(validate, "_scalar", real_scalar)

    monkeypatch.setattr(validate, "validate", lambda db, minimum: [] if db == "ok.db" else ["bad"])
    assert validate.main(["ok.db", "--synthetic-min-id", "2"]) == 0
    assert validate.main(["bad.db"]) == 1

    # A second invocation detects that the requested targets are already met.
    again = generate.run(
        str(database), str(problem_database), seed=1, verbose=True, backup=True
    )
    assert again["users_added"] == 0 and again["submissions_added"] == 0
