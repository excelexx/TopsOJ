import runpy
import sys
import types

import pytest

import db


class FailingHandle:
    def __init__(self, disconnect_fails=False):
        self.disconnect_fails = disconnect_fails
        self.disconnected = False

    def execute(self, *args, **kwargs):
        raise ValueError("query failed")

    def _disconnect(self):
        self.disconnected = True
        if self.disconnect_fails:
            raise RuntimeError("disconnect failed")


class BrokenStartupHandle:
    @property
    def _engine(self):
        raise RuntimeError("no engine")

    @property
    def execute(self):
        raise RuntimeError("no execute")


def test_execute_guard_disconnects_and_preserves_original_error():
    handle = FailingHandle()
    db._guard_execute(handle)
    with pytest.raises(ValueError, match="query failed"):
        handle.execute("SELECT broken")
    assert handle.disconnected

    handle = FailingHandle(disconnect_fails=True)
    db._guard_execute(handle)
    with pytest.raises(ValueError, match="query failed"):
        handle.execute("SELECT broken")


def test_performance_indexes_are_individually_best_effort():
    handle = FailingHandle()
    db.ensure_performance_indexes(handle)


def _fake_import_modules(monkeypatch, handles):
    cs50 = types.ModuleType("cs50")
    cs50.SQL = lambda url: handles.append(url) or FailingHandle()
    sqlalchemy = types.ModuleType("sqlalchemy")

    class Event:
        @staticmethod
        def listens_for(*args, **kwargs):
            return lambda function: function

    sqlalchemy.event = Event()
    monkeypatch.setitem(sys.modules, "cs50", cs50)
    monkeypatch.setitem(sys.modules, "sqlalchemy", sqlalchemy)


def test_db_import_creates_test_databases_when_missing(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOPSOJ_TESTING", "1")
    handles = []
    _fake_import_modules(monkeypatch, handles)
    runpy.run_path(db.__file__, run_name="db_test_import")
    assert (tmp_path / "database_test.db").exists()
    assert (tmp_path / "problemdatabase_test.db").exists()
    assert handles == ["sqlite:///database_test.db", "sqlite:///problemdatabase_test.db"]


def test_db_import_uses_production_paths_outside_pytest(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("TOPSOJ_TESTING", raising=False)
    monkeypatch.delitem(sys.modules, "pytest", raising=False)
    handles = []
    _fake_import_modules(monkeypatch, handles)
    runpy.run_path(db.__file__, run_name="db_production_import")
    assert handles == ["sqlite:///database.db", "sqlite:///problemdatabase.db"]


def test_db_import_reports_tuning_and_guard_install_failures(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOPSOJ_TESTING", "1")
    cs50 = types.ModuleType("cs50")
    cs50.SQL = lambda _: BrokenStartupHandle()
    sqlalchemy = types.ModuleType("sqlalchemy")
    sqlalchemy.event = types.SimpleNamespace(listens_for=lambda *args, **kwargs: lambda fn: fn)
    monkeypatch.setitem(sys.modules, "cs50", cs50)
    monkeypatch.setitem(sys.modules, "sqlalchemy", sqlalchemy)
    runpy.run_path(db.__file__, run_name="db_broken_import")
    errors = capsys.readouterr().err
    assert "Failed to tune SQLite pragmas" in errors
    assert "Failed to install execute guard" in errors
