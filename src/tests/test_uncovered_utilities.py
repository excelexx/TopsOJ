import sqlite3
import runpy
import sys
import types
import warnings

import numpy
import pytest

import database_structure_indicator as structure
import middlewares
import problem_recommend
import quicksort


def test_proxy_fix_selects_trusted_forwarded_address_and_preserves_short_headers():
    seen = []

    def app(environ, start_response):
        seen.append(dict(environ))
        return [b"ok"]

    proxy = middlewares.ProxyFix(app, num_proxies=2)
    environ = {"REMOTE_ADDR": "proxy", "HTTP_X_FORWARDED_FOR": "client, edge"}
    assert list(proxy(environ, None)) == [b"ok"]
    assert seen[-1]["REMOTE_ADDR"] == "client"
    assert proxy._get_real_value(2, "only-one") is None
    assert proxy._get_real_value(0, "client") is None
    assert proxy._get_real_value(1, None) is None


def test_natural_sort_helpers_cover_strings_records_and_invalid_ranges():
    assert quicksort.cmp(1, 2)
    assert quicksort.split_string_with_conversion("file10a") == ["file", 10, "a"]
    assert quicksort.natural_key("10x") == ["", 10, "x"]
    assert quicksort.natural_sort({"name": "p2"}, {"name": "p10"}, "name")
    values = ["p10", "p2", "p1"]
    quicksort.quicksort(values, 0, 2)
    assert values == ["p1", "p2", "p10"]
    unchanged = values.copy()
    quicksort.quicksort(values, -1, 2)
    quicksort.quicksort(values, 2, 1)
    assert values == unchanged
    reverse = [3, 1, 2]
    quicksort.bubblesort(reverse)
    assert reverse == [1, 2, 3]


def test_quicksort_script_entrypoint_runs(capsys):
    runpy.run_path(quicksort.__file__, run_name="__main__")
    assert "file1" in capsys.readouterr().out


def test_database_structure_reports_primary_and_unique_columns(tmp_path):
    path = tmp_path / "schema.db"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, email TEXT UNIQUE, name TEXT NOT NULL)")
    conn.execute("CREATE INDEX non_unique_name ON users(name)")
    conn.execute("CREATE UNIQUE INDEX composite_unique ON users(email, name)")
    conn.commit()
    cursor = conn.cursor()
    assert structure._get_unique_columns(cursor, "users") == {"id", "email"}
    tree = structure.print_tree(cursor, "users", level=1)
    assert "Column: id" in tree and "Column: email" in tree and "Unique: 1" in tree
    conn.close()
    assert "Table: users" in structure.cdb(path)


def test_database_structure_prnt_requires_database(monkeypatch):
    monkeypatch.setattr(structure, "db", None)
    with pytest.raises(RuntimeError):
        structure.prnt()

    class SolvedDB:
        def execute(self, query):
            assert query == "SELECT problem_id,user_id FROM problem_solved"
            return [{"problem_id": "p1", "user_id": 1}]

    monkeypatch.setattr(structure, "db", SolvedDB())
    structure.prnt()


def test_database_structure_script_entrypoint_handles_missing_and_present_db(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit, match="database.db not found"):
        runpy.run_path(structure.__file__, run_name="__main__")
    conn = sqlite3.connect("database.db")
    conn.execute("CREATE TABLE sample (id INTEGER PRIMARY KEY)")
    conn.close()
    runpy.run_path(structure.__file__, run_name="__main__")


class RecommendDB:
    def execute(self, query, **kwargs):
        if "SELECT MAX(users.id)" in query:
            return [{"cnt": 2}]
        if query == "SELECT id FROM problems":
            return [{"id": "p1"}, {"id": "p2"}]
        if "WITH ac_time" in query:
            return [{"user_id": 1, "problem_id": "p2", "cnt": 3}]
        return [{"pid": "p2", "name": "Problem 2"}]


def test_problem_recommend_data_shaping_and_cosine(monkeypatch):
    fake = RecommendDB()
    monkeypatch.setattr(problem_recommend, "db", fake)
    assert problem_recommend.fetch_user_interest(1) == [{"pid": "p2", "name": "Problem 2"}]
    users, problems, mapping = problem_recommend.get_users_pids()
    assert (users, problems, mapping) == (2, ["p1", "p2"], {"p1": 0, "p2": 1})
    wrongs = problem_recommend.get_users_wrongs(users, problems, mapping)
    assert wrongs.shape == (3, 2) and wrongs[1, 1] == 3
    assert problem_recommend.cosine_similarity(numpy.array([1, 0]), numpy.array([1, 0])) == 1
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        assert problem_recommend.cosine_similarity(numpy.array([0, 0]), numpy.array([0, 0])) == 0
    assert caught == []


def test_update_interest_builds_matrix_and_delegates_write(monkeypatch):
    monkeypatch.setattr(
        problem_recommend, "get_users_pids", lambda: (10, ["p1", "p2"], {"p1": 0, "p2": 1})
    )
    wrongs = numpy.zeros((11, 2), dtype=int)
    wrongs[1] = [2, 1]
    wrongs[2] = [2, 0]
    monkeypatch.setattr(problem_recommend, "get_users_wrongs", lambda *args: wrongs)
    captured = {}
    monkeypatch.setattr(
        problem_recommend, "write", lambda interest, problems: captured.update(
            interest=interest, problems=problems
        )
    )
    problem_recommend.update_interest()
    assert captured["interest"].shape == (11, 2)
    assert captured["problems"] == ["p1", "p2"]


class LocalSQL:
    def __init__(self, fail=False):
        self.fail = fail
        self.calls = []

    def execute(self, query, *args):
        self.calls.append((query, args))
        if self.fail and query.startswith("INSERT INTO new_interest"):
            raise RuntimeError("write failed")
        return []


def test_problem_recommend_write_batches_and_swaps(monkeypatch):
    local = LocalSQL()
    monkeypatch.setattr(problem_recommend, "SQL", lambda _: local)
    problem_recommend.write(numpy.array([[0, 1.5], [2.0, 0]]), ["p1", "p2"])
    queries = [query for query, _ in local.calls]
    assert "BEGIN IMMEDIATE TRANSACTION" in queries
    assert "INSERT INTO interest SELECT * FROM new_interest" in queries
    assert queries[-1] == "DROP TABLE new_interest"


def test_problem_recommend_write_rolls_back_and_reraises(monkeypatch):
    local = LocalSQL(fail=True)
    monkeypatch.setattr(problem_recommend, "SQL", lambda _: local)
    with pytest.raises(RuntimeError, match="write failed"):
        problem_recommend.write(numpy.array([[1.0]]), ["p1"])
    queries = [query for query, _ in local.calls]
    assert "ROLLBACK" in queries and queries[-1] == "DROP TABLE new_interest"


def test_problem_recommend_script_entrypoint_uses_database_pipeline(monkeypatch):
    class ScriptDB:
        def execute(self, query, **kwargs):
            if "SELECT MAX(users.id)" in query:
                return [{"cnt": 10}]
            if query == "SELECT id FROM problems":
                return [{"id": "p1"}]
            if "WITH ac_time" in query:
                return []
            if "SELECT i.pid" in query:
                return []
            return []

    db_module = types.ModuleType("db")
    db_module.db = ScriptDB()
    cs50_module = types.ModuleType("cs50")
    cs50_module.SQL = lambda _: LocalSQL()
    monkeypatch.setitem(sys.modules, "db", db_module)
    monkeypatch.setitem(sys.modules, "cs50", cs50_module)
    runpy.run_path(problem_recommend.__file__, run_name="__main__")
