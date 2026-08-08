import builtins
import datetime
import os
import runpy

import pytest

import daily_tasks
import default_settings
from services import guts, search


def test_guts_regex_rejects_non_string_and_compiles_safe_pattern():
    with pytest.raises(ValueError, match="too long"):
        guts.compile_safe_guts_regex(None)
    assert guts.compile_safe_guts_regex(r"^Set \d+$").fullmatch("Set 12")


def test_keyword_index_ignores_empty_descriptions(tmp_path):
    path = tmp_path / "description.md"
    path.write_text(" \n\t\n", encoding="utf-8")

    class NoWriteDB:
        def execute(self, *args, **kwargs):
            raise AssertionError("empty descriptions must not write")

    search.index_problem_keywords(NoWriteDB(), "p", path)


def test_daily_tasks_removes_logs_beyond_retention(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "application.log").write_text("active", encoding="utf-8")
    for offset in range(daily_tasks.MAX_ROTATED_LOGS + 3):
        day = datetime.date(2025, 1, 1) + datetime.timedelta(days=offset)
        (logs / f"{day:%d-%m-%Y}-application.log").write_text("old", encoding="utf-8")
    runpy.run_path(daily_tasks.__file__, run_name="daily_tasks_coverage")
    rotated = list(logs.glob("??-??-????-application.log"))
    assert len(rotated) == daily_tasks.MAX_ROTATED_LOGS
    assert (logs / "application.log").read_text(encoding="utf-8") == ""


def test_default_settings_invalid_integer_uses_default(monkeypatch):
    monkeypatch.setenv("BROKEN_INT", "not-an-int")
    assert default_settings._env_int("BROKEN_INT", 17) == 17


def test_default_settings_writes_new_secret_and_parses_boolean(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("TOPSOJ_SECRET_KEY", raising=False)
    values = runpy.run_path(default_settings.__file__, run_name="settings_write_coverage")
    assert (tmp_path / "secret_key.txt").read_text(encoding="utf-8") == values["SECRET_KEY"]
    monkeypatch.setenv("BOOL_VALUE", " yes ")
    assert default_settings._env_bool("BOOL_VALUE", False) is True


def test_default_settings_handles_unwritable_secret_file(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("TOPSOJ_SECRET_KEY", raising=False)
    original_open = builtins.open

    def denied(path, mode="r", *args, **kwargs):
        if os.fspath(path) == "secret_key.txt":
            raise PermissionError("denied")
        return original_open(path, mode, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", denied)
    values = runpy.run_path(default_settings.__file__, run_name="settings_coverage")
    assert len(values["SECRET_KEY"]) == 96
    assert "denied" in capsys.readouterr().err
