import json
import runpy
import sys
import types
from pathlib import Path

TOPICS_INJECTOR = Path(__file__).parents[1] / "topics_injector.py"


class TopicDB:
    def __init__(self):
        self.inserts = []

    def execute(self, query, **kwargs):
        if query.startswith("SELECT id FROM tags"):
            return [{"id": {"Counting and probability": 1, "Algebra": 2}[kwargs["name"]]}]
        self.inserts.append(kwargs)
        return []


def test_topics_injector_script_and_helpers(tmp_path, monkeypatch, capsys):
    static = tmp_path / "static"
    static.mkdir()
    (static / "topics_aime.json").write_text(json.dumps([
        {"problem": "2024_AIME_I_1", "topic": "combinatorics"},
        {"problem": "2024_AIME_I_2", "topic": "probability"},
        {"problem": "2024_AIME_I_3", "topic": "algebra"},
    ]), encoding="utf-8")
    database = TopicDB()
    cs50 = types.ModuleType("cs50")
    cs50.SQL = lambda _: database
    monkeypatch.setitem(sys.modules, "cs50", cs50)
    monkeypatch.chdir(tmp_path)
    values = runpy.run_path(str(TOPICS_INJECTOR), run_name="topics_coverage")
    assert [row["tid"] for row in database.inserts] == [1, 1, 2]
    assert values["process"]("AIME_1") == "AIME_01"
    assert values["process"]("AIME_x") == "AIME_x"
    output = tmp_path / "out.txt"
    values["write_file"](output, "hello")
    assert output.read_text() == "hello"
    assert "Added tag" in capsys.readouterr().out
