import json
import os
import runpy
import sys
from pathlib import Path

import pytest
import requests
import sqlite3
import urllib.error
import zlib


TOOL_DIR = Path(__file__).resolve().parents[1] / "tools" / "aops_import"
if str(TOOL_DIR) not in sys.path:
    sys.path.insert(0, str(TOOL_DIR))

import contests  # noqa: E402
import dom  # noqa: E402
import parse_live  # noqa: E402
import parse_aops  # noqa: E402
import import_problems  # noqa: E402
import fetch_answers  # noqa: E402
import fetch_aops  # noqa: E402
from md2html import md2html  # noqa: E402


def test_contest_spec_remaining_helpers():
    points = contests._stepped_points([(2, 4), (3, 7)])
    assert points(99) == 7
    spec = contests.ContestSpec("x", "X", "{yy}-{nn}", "{year}-{n}", 1,
                               points, "letter")
    assert spec.wiki_title(2025) is None
    assert spec.problem_id(2025, 1) == "25-01"
    assert spec.name(2025, 1) == "2025-1"
    assert spec.points(1) == 4


def test_dom_node_queries_siblings_and_implied_end_tags():
    root = dom.parse_html(
        "<p class='lead'>one<div>two</div><ul><li>a<li>b</ul>"
        "<table><tr><td>x<td>y<tr><th>z</table><br></br><x/>"
        "</does-not-exist>")
    paragraph = root.find("p")
    assert paragraph.get("class") == "lead"
    assert paragraph.get("missing", "fallback") == "fallback"
    assert paragraph.classes == ["lead"]
    assert paragraph.text == "one"
    assert root.find(predicate=lambda node: node.tag == "div").text == "two"
    assert len(root.find_all("li")) == 2
    assert [node.text for node in root.find_all("td")] == ["x", "y"]
    assert root.find("missing") is None
    assert [node.tag for node in paragraph.siblings_after()][:2] == ["div", "ul"]
    assert list(root.siblings_after()) == []
    assert root.text == "onetwoabxyz"

    detached = dom.Node("span", [("unused", "value")])
    child = dom.Node(None)
    child.data = "child"
    detached.append(child)
    assert list(detached.walk()) == [detached, child]

    builder = dom._Builder()
    row = dom.Node("tr")
    builder.stack = [builder.root, row]
    builder._implied_end("tr")
    assert builder.stack == [builder.root]


def test_md2html_remaining_block_shapes_and_script_entrypoint(tmp_path, capsys,
                                                               monkeypatch):
    markdown = (
        "| Head | Value |\n| --- | --- |\n| **A** | `x<y` |\n\n"
        "> quote $x$\n> second\n\n"
        "<div><u>raw</u></div>\n\n"
        "plain `x<y` and **bold**"
    )
    html = md2html(markdown)
    assert "<table>" in html and "<th>Head</th>" in html
    assert "<code>x&lt;y</code>" in html
    assert "<blockquote>" in html
    assert '<span class="katex--inline">x</span>' in html
    assert "<div><u>raw</u></div>" in html
    assert 'katex--display' in md2html('$$x<y$$')
    assert md2html('A | B\nnot a separator') == '<p>A | B\nnot a separator</p>'
    assert md2html('') == ''

    source = tmp_path / "statement.md"
    source.write_text("**hello**", encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["md2html.py", str(source)])
    import runpy
    runpy.run_path(str(TOOL_DIR / "md2html.py"), run_name="__main__")
    assert "<strong>hello</strong>" in capsys.readouterr().out


class _Response:
    def __init__(self, *, text="", content=b"", error=False):
        self.text = text
        self.content = content
        self.error = error

    def raise_for_status(self):
        if self.error:
            raise requests.RequestException("download failed")


def _live_payload(count):
    questions = []
    for index in range(count):
        questions.append({
            "question": ("Compute \\(x+1\\). "
                         '<img src="/amc10/diagram.png">' if index == 0
                         else "Compute \\(x+1\\)."),
            "a": "one", "b": "two", "c": None, "d": None, "e": None,
            "answer": "b", "answerFillIn": None,
        })
    return "<script id='__NEXT_DATA__' type='application/json'>" + json.dumps({
        "props": {"pageProps": {"baseQuestions": questions}}
    }) + "</script>"


def test_parse_live_end_to_end_with_assets(tmp_path, monkeypatch, capsys):
    output = tmp_path / "manifest.json"
    fake_script = tmp_path / "a" / "b" / "c" / "parse_live.py"
    fake_script.parent.mkdir(parents=True)
    monkeypatch.setattr(parse_live, "__file__", str(fake_script))
    monkeypatch.setattr(sys, "argv", [
        "parse_live.py", "2025 AMC 10A", "https://live.example/contest", "-o", str(output)])

    def get(url, timeout):
        assert timeout == 45
        if url == "https://live.example/contest":
            return _Response(text=_live_payload(25))
        assert url == "https://live.example/images/past-contests/amc10/diagram.png"
        return _Response(content=b"diagram")

    monkeypatch.setattr(parse_live.requests, "get", get)
    parse_live.main()

    manifest = json.loads(output.read_text(encoding="utf-8"))
    assert manifest["contest_key"] == "amc10A"
    assert manifest["problems"][0]["answer"] == "B"
    assert "$x+1$" in manifest["problems"][0]["md"]
    assert "\\textbf{(A)}" in manifest["problems"][0]["md"]
    asset = manifest["problems"][0]["images"][0]
    assert asset.startswith("/static/aops/")
    assert (tmp_path / "data" / "static" / "aops" / Path(asset).name).read_bytes() == b"diagram"
    assert "25/25 problems" in capsys.readouterr().out


def test_parse_live_bad_count_and_failed_image(tmp_path, monkeypatch, capsys):
    output = tmp_path / "manifest.json"
    monkeypatch.setattr(sys, "argv", [
        "parse_live.py", "2025 AMC 10A", "https://live.example/contest", "-o", str(output)])
    monkeypatch.setattr(parse_live, "__file__", str(tmp_path / "a/b/c/parse_live.py"))
    monkeypatch.setattr(
        parse_live.requests, "get",
        lambda url, timeout: _Response(text=_live_payload(1)))
    with pytest.raises(SystemExit, match="expected 25 questions, found 1"):
        parse_live.main()

    page = _live_payload(25)
    calls = iter([_Response(text=page), _Response(error=True)])
    monkeypatch.setattr(parse_live.requests, "get", lambda url, timeout: next(calls))
    parse_live.main()
    manifest = json.loads(output.read_text(encoding="utf-8"))
    assert manifest["warnings"] and manifest["problems"][0]["images"] == []
    assert "warning: problem 1" in capsys.readouterr().out


def test_parse_live_aime_fill_in_answer(tmp_path, monkeypatch):
    output = tmp_path / "aime.json"
    payload = json.loads(_live_payload(25).split(">", 1)[1].rsplit("<", 1)[0])
    questions = payload["props"]["pageProps"]["baseQuestions"][:15]
    payload["props"]["pageProps"]["baseQuestions"] = questions
    for question in questions:
        question["answerFillIn"] = "007"
    page = "<script id='__NEXT_DATA__'>" + json.dumps(payload) + "</script>"
    monkeypatch.setattr(sys, "argv", [
        "parse_live.py", "2025 AIME I", "https://live.example/aime", "-o", str(output)])
    monkeypatch.setattr(parse_live.requests, "get", lambda url, timeout: _Response(text=page))
    parse_live.main()
    assert json.loads(output.read_text(encoding="utf-8"))["problems"][0]["answer"] == "007"


def test_parse_live_script_entrypoint(tmp_path, monkeypatch):
    output = tmp_path / "entrypoint.json"
    payload = json.loads(_live_payload(25).split(">", 1)[1].rsplit("<", 1)[0])
    questions = payload["props"]["pageProps"]["baseQuestions"][:15]
    payload["props"]["pageProps"]["baseQuestions"] = questions
    for question in questions:
        question["question"] = "No image"
        question["answerFillIn"] = "001"
    page = "<script id='__NEXT_DATA__'>" + json.dumps(payload) + "</script>"
    monkeypatch.setattr(sys, "argv", [
        "parse_live.py", "2025 AIME I", "https://live.example/aime", "-o", str(output)])
    monkeypatch.setattr(requests, "get", lambda url, timeout: _Response(text=page))
    runpy.run_path(str(TOOL_DIR / "parse_live.py"), run_name="__main__")
    assert output.exists()


def _import_row(problem_id="p1", name="Problem 1", draft=0):
    return {
        "id": problem_id, "name": name, "num": 1, "point_value": 5,
        "category": "Test", "flag": "A", "draft": draft,
        "contest_problem_num": 1, "md": "alpha beta alpha", "html": "<p>alpha</p>",
    }


def _create_import_databases(root):
    root.mkdir(parents=True, exist_ok=True)
    database = sqlite3.connect(root / "database.db")
    database.execute(
        "CREATE TABLE problems (id TEXT PRIMARY KEY, name TEXT, point_value INTEGER, "
        "category TEXT, flag TEXT, draft INTEGER, flag_hint TEXT, instanced INTEGER, "
        "contest_problem INTEGER, contest_problem_num INTEGER, private INTEGER)")
    database.commit()
    database.close()
    keywords = sqlite3.connect(root / "problemdatabase.db")
    keywords.execute("CREATE TABLE problems (problem_id TEXT, keyword TEXT)")
    keywords.commit()
    keywords.close()


def test_import_problem_validation_backup_write_and_commit(tmp_path, monkeypatch):
    assert import_problems._tokenize("a b a") == ["a", "b"]
    db_path = tmp_path / "src"
    backup_path = tmp_path / "backups"
    metadata = tmp_path / "metadata"
    _create_import_databases(db_path)
    monkeypatch.setattr(import_problems, "SRC_DIR", str(db_path))
    monkeypatch.setattr(import_problems, "BACKUP_DIR", str(backup_path))

    connection = sqlite3.connect(db_path / "database.db")
    connection.execute(
        "INSERT INTO problems VALUES ('existing','Problem 1',1,'Old','B',1,'',0,1,1,0)")
    connection.commit()
    spec = contests.ContestSpec("tiny", "Test", "{yy}-{nn}", "Problem {n}", 3,
                                lambda _, count=None: 5, "letter")
    invalid = [_import_row("existing"), {**_import_row("new", "Clash"), "flag": None, "md": ""}]
    connection.execute(
        "INSERT INTO problems VALUES ('other','Clash',1,'Old','B',1,'',0,1,1,0)")
    connection.commit()
    errors, existing = import_problems.check(invalid, spec, connection, force=False)
    assert existing == {"existing"}
    assert any("no answer" in error for error in errors)
    assert any("empty statement" in error for error in errors)
    assert any("already in the database" in error for error in errors)
    assert any("name 'Clash'" in error for error in errors)
    assert "already in the database" not in " ".join(
        import_problems.check(invalid, spec, connection, force=True)[0])
    connection.close()

    backups = import_problems.backup("tiny")
    assert len(backups) == 2 and all(Path(path).exists() for path in backups)

    row = _import_row("fresh")
    import_problems.write_problem(row, str(metadata))
    hints = metadata / "fresh" / "hints.md"
    hints.write_text("keep me", encoding="utf-8")
    import_problems.write_problem({**row, "md": "changed"}, str(metadata))
    assert hints.read_text(encoding="utf-8") == "keep me"
    assert (metadata / "fresh" / "description.md").read_text(encoding="utf-8") == "changed"

    import_problems.commit([row], set(), str(metadata))
    updated = {**row, "name": "Updated", "flag": "C", "draft": 1}
    import_problems.commit([updated], {"fresh"}, str(metadata))
    connection = sqlite3.connect(db_path / "database.db")
    assert connection.execute("SELECT name, flag, draft FROM problems WHERE id='fresh'").fetchone() == (
        "Updated", "C", 1)
    connection.close()
    keywords = sqlite3.connect(db_path / "problemdatabase.db")
    assert keywords.execute(
        "SELECT keyword FROM problems WHERE problem_id='fresh' ORDER BY rowid").fetchall() == [
            ("alpha",), ("beta",)]
    keywords.close()


def test_import_problem_main_error_dry_run_and_commit(tmp_path, monkeypatch, capsys):
    source = tmp_path / "src"
    _create_import_databases(source)
    monkeypatch.setattr(import_problems, "SRC_DIR", str(source))
    tiny = contests.ContestSpec("tiny", "Tiny", "{yy}_p{nn}", "Tiny {n}", 1,
                                lambda _, count=None: 2, "letter", wiki_template="{year}_Tiny")
    monkeypatch.setitem(import_problems.contests.SPECS, "tiny", tiny)
    manifest_path = tmp_path / "manifest.json"

    manifest_path.write_text(json.dumps({
        "contest_key": "tiny", "year": 2025,
        "problems": [{"num": 1, "md": "Statement", "answer": None}],
        "warnings": ["review this"],
    }), encoding="utf-8")
    assert import_problems.main([str(manifest_path)]) == 1
    output = capsys.readouterr().out
    assert "manifest warning" in output and "ERROR" in output and "not importing" in output

    manifest_path.write_text(json.dumps({
        "contest_key": "tiny", "year": 2025,
        "problems": [{"num": 1, "md": "Statement", "answer": "A"}],
    }), encoding="utf-8")
    assert import_problems.main([str(manifest_path), "--draft"]) == 0
    assert "dry run" in capsys.readouterr().out

    monkeypatch.setattr(import_problems, "backup", lambda label: [str(tmp_path / f"{label}.db")])
    captured = {}
    monkeypatch.setattr(
        import_problems, "commit",
        lambda rows, existing, metadata: captured.update(
            rows=rows, existing=existing, metadata=metadata))
    assert import_problems.main([
        str(manifest_path), "--commit", "--metadata-dir", str(tmp_path / "metadata")]) == 0
    assert captured["rows"][0]["flag"] == "A"
    assert "backed up" in capsys.readouterr().out


def test_import_problem_script_entrypoint(tmp_path, monkeypatch):
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps({
        "contest_key": "amc10A", "year": 2025,
        "problems": [
            {"num": number, "md": f"Statement {number}", "answer": "A"}
            for number in range(1, 26)
        ],
    }), encoding="utf-8")
    connection = sqlite3.connect(":memory:")
    connection.execute("CREATE TABLE problems (id TEXT, name TEXT)")
    monkeypatch.setattr(sqlite3, "connect", lambda path: connection)
    monkeypatch.setattr(sys, "argv", ["import_problems.py", str(manifest_path)])
    with pytest.raises(SystemExit) as exit_info:
        runpy.run_path(str(TOOL_DIR / "import_problems.py"), run_name="__main__")
    assert exit_info.value.code == 0


def test_fetch_answers_boxed_candidates_and_disagreement():
    letter = contests.SPECS["amc10A"]
    aime = contests.SPECS["aimeI"]
    markup = (
        '<img class="plain" alt="\\boxed{(A)}">'
        '<img class="latex" alt="\\boxed{\\textbf{(B)}}">'
        '<p>Text \\boxed{\\textbf{(C)}}</p>')
    assert fetch_answers.boxed_values(markup) == [r"\textbf{(B)}", r"\textbf{(C)}"]
    assert fetch_answers.answer_from_page("<p>nothing</p>", letter) == (
        None, "no boxed answer found")
    answer, why = fetch_answers.answer_from_page(markup, letter)
    assert answer is None and "disagree" in why
    assert fetch_answers.answer_from_page(
        '<img class="latex" alt="\\boxed{7}"><p>\\boxed{007}</p>', aime
    ) == ("007", "unanimous")
    assert fetch_answers.answer_from_page(
        '<p>\\boxed{12 and 13}</p>', aime
    ) == (None, "no boxed answer found")


def test_fetch_answers_main_all_network_outcomes(tmp_path, monkeypatch, capsys):
    spec = contests.ContestSpec(
        "tiny", "Tiny", "{yy}-{nn}", "Tiny {n}", 3, lambda _, count=None: 1, "letter",
        wiki_template="{year}_Tiny")
    monkeypatch.setattr(fetch_answers.contests, "resolve", lambda value: (spec, 2025))
    monkeypatch.setattr(fetch_answers.time, "sleep", lambda delay: None)

    def live(title, user_agent):
        if title.endswith("Problem_1"):
            return '<img class="latex" alt="\\boxed{\\textbf{(A)}}">'
        raise fetch_answers.Blocked("blocked")

    def archived(title, user_agent, capture, delay):
        if title.endswith("Problem_2"):
            return "<p>no answer</p>", "capture", "url"
        raise fetch_answers.NotFound("missing")

    monkeypatch.setattr(fetch_answers, "fetch_page", live)
    monkeypatch.setattr(fetch_answers, "fetch_via_wayback", archived)
    output = tmp_path / "answers.txt"
    assert fetch_answers.main([
        "anything", "-o", str(output), "--delay", "0", "--user-agent", "agent"]) == 0
    text = output.read_text(encoding="utf-8")
    assert "1. A" in text
    assert "# 2. ???  no boxed answer found" in text
    assert "# 3. ???  page unavailable" in text
    printed = capsys.readouterr().out
    assert "1/3 answers" in printed and "fill the ???" in printed


def test_fetch_answers_wayback_only_default_output_and_complete(tmp_path, monkeypatch,
                                                                 capsys):
    spec = contests.ContestSpec(
        "tiny", "Tiny", "{yy}-{nn}", "Tiny {n}", 1, lambda _, count=None: 1, "letter",
        wiki_template="{year}_Tiny")
    monkeypatch.setattr(fetch_answers.contests, "resolve", lambda value: (spec, 2025))
    monkeypatch.setattr(
        fetch_answers, "fetch_page",
        lambda *args: pytest.fail("live fetch must be skipped"))
    monkeypatch.setattr(
        fetch_answers, "fetch_via_wayback",
        lambda *args: ('<p>\\boxed{(D)}</p>', "capture", "url"))
    monkeypatch.setattr(fetch_answers.time, "sleep", lambda delay: None)
    monkeypatch.chdir(tmp_path)
    assert fetch_answers.main(["anything", "--wayback-only", "--delay", "0"]) == 0
    assert (tmp_path / "25_tiny_answers.txt").read_text(encoding="utf-8").endswith("1. D\n")
    assert "fill the ???" not in capsys.readouterr().out


def test_fetch_answers_rejects_series_without_wiki(monkeypatch):
    spec = contests.ContestSpec(
        "tiny", "Tiny", "{yy}-{nn}", "Tiny {n}", 1, lambda _, count=None: 1, "letter")
    monkeypatch.setattr(fetch_answers.contests, "resolve", lambda value: (spec, 2025))
    with pytest.raises(SystemExit):
        fetch_answers.main(["anything"])


def test_fetch_answers_script_entrypoint(tmp_path, monkeypatch):
    spec = contests.ContestSpec(
        "tiny", "Tiny", "{yy}-{nn}", "Tiny {n}", 1, lambda _, count=None: 1, "letter",
        wiki_template="{year}_Tiny")
    monkeypatch.setattr(contests, "resolve", lambda value: (spec, 2025))
    monkeypatch.setattr(
        fetch_aops, "fetch_page",
        lambda *args: '<p>\\boxed{(E)}</p>')
    monkeypatch.setattr(fetch_aops.time, "sleep", lambda delay: None)
    monkeypatch.setattr(sys, "argv", [
        "fetch_answers.py", "anything", "-o", str(tmp_path / "answers.txt"),
        "--delay", "0"])
    with pytest.raises(SystemExit) as exit_info:
        runpy.run_path(str(TOOL_DIR / "fetch_answers.py"), run_name="__main__")
    assert exit_info.value.code == 0


class _UrlOpenResponse:
    def __init__(self, raw):
        self.raw = raw

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return self.raw


def test_fetch_aops_decode_request_and_problem_count(monkeypatch):
    assert fetch_aops._decode(zlib.compress(b"hello")) == "hello"
    assert fetch_aops._decode(b"x-not-zlib") == "x-not-zlib"
    monkeypatch.setattr(
        fetch_aops.urllib.request, "urlopen",
        lambda request, timeout: _UrlOpenResponse(b"ok"))
    assert fetch_aops._request("https://example.test", "agent", timeout=3) == "ok"

    for code, exception in ((403, fetch_aops.Blocked), (429, fetch_aops.Blocked),
                            (503, fetch_aops.Blocked), (404, fetch_aops.NotFound),
                            (500, urllib.error.HTTPError)):
        def fail(request, timeout, status=code):
            raise urllib.error.HTTPError(request.full_url, status, "bad", None, None)
        monkeypatch.setattr(fetch_aops.urllib.request, "urlopen", fail)
        with pytest.raises(exception):
            fetch_aops._request("https://example.test", "agent")

    import parse_aops
    monkeypatch.setattr(parse_aops, "parse_problems", lambda *args: (_ for _ in ()).throw(ValueError()))
    assert fetch_aops.count_problems("bad") == 0


def test_fetch_aops_wayback_capture_retry_and_selection(monkeypatch):
    sleeps = []
    monkeypatch.setattr(fetch_aops.time, "sleep", sleeps.append)
    attempts = iter([ValueError("bad"), ValueError("bad"), json.dumps([
        ["url", "timestamp"], ["url", "old"], ["url", "new"]])])

    def request(*args):
        value = next(attempts)
        if isinstance(value, Exception):
            raise value
        return value

    monkeypatch.setattr(fetch_aops, "_request", request)
    assert fetch_aops.wayback_captures("Title", "agent") == ["new", "old"]
    assert sleeps == [3, 6]
    monkeypatch.setattr(fetch_aops, "_request", lambda *args: (_ for _ in ()).throw(ValueError()))
    assert fetch_aops.wayback_captures("Title", "agent") == []

    monkeypatch.setattr(fetch_aops, "wayback_captures", lambda *args: ["new", "old"])
    monkeypatch.setattr(
        fetch_aops, "_request",
        lambda url, agent: (_ for _ in ()).throw(ValueError()) if "new" in url else "markup")
    monkeypatch.setattr(fetch_aops, "count_problems", lambda markup: 2)
    assert fetch_aops.fetch_via_wayback("Title", "agent", expected=2, delay=0) == (
        "markup", 2, "old")

    monkeypatch.setattr(fetch_aops, "_request", lambda url, agent: url)
    monkeypatch.setattr(fetch_aops, "count_problems", lambda markup: 1 if "new" in markup else 2)
    assert fetch_aops.fetch_via_wayback("Title", "agent", expected=9, delay=0)[1] == 2
    monkeypatch.setattr(fetch_aops, "wayback_captures", lambda *args: [])
    with pytest.raises(fetch_aops.NotFound):
        fetch_aops.fetch_via_wayback("Title", "agent")


def test_fetch_aops_page_api_shapes_errors_and_fallback(monkeypatch):
    monkeypatch.setattr(
        fetch_aops, "_request",
        lambda url, agent: json.dumps({"parse": {"text": {"*": "<p>ok</p>"}}}))
    assert "<p>ok</p>" in fetch_aops.fetch_page("A_Title", retries=0)

    for code in ("missingtitle", "nosuchpageid"):
        monkeypatch.setattr(
            fetch_aops, "_request",
            lambda url, agent, value=code: json.dumps({"error": {"code": value, "info": "gone"}}))
        with pytest.raises(fetch_aops.NotFound):
            fetch_aops.fetch_page("Title", retries=0)

    def denied_then_failed_page(url, agent):
        if fetch_aops.API in url:
            return json.dumps({"error": {"code": "denied", "info": "no"}})
        raise OSError("page unavailable")
    monkeypatch.setattr(fetch_aops, "_request", denied_then_failed_page)
    with pytest.raises(RuntimeError, match="no"):
        fetch_aops.fetch_page("Title", retries=0)

    calls = []
    def transient_then_page(url, agent):
        calls.append(url)
        if fetch_aops.API in url:
            raise ValueError("bad json")
        return "human page"
    monkeypatch.setattr(fetch_aops, "_request", transient_then_page)
    monkeypatch.setattr(fetch_aops.time, "sleep", lambda delay: calls.append(delay))
    assert fetch_aops.fetch_page("Title", retries=1) == "human page"
    assert 2 in calls

    def fail_both(url, agent):
        if fetch_aops.API in url:
            raise ValueError("api")
        raise OSError("page")
    monkeypatch.setattr(fetch_aops, "_request", fail_both)
    with pytest.raises(RuntimeError, match="API error was: api"):
        fetch_aops.fetch_page("Title", retries=0)
    for error in (fetch_aops.Blocked("blocked"), fetch_aops.NotFound("gone")):
        monkeypatch.setattr(fetch_aops, "_request", lambda *args, exc=error: (_ for _ in ()).throw(exc))
        with pytest.raises(type(error)):
            fetch_aops.fetch_page("Title", retries=0)


def test_fetch_aops_missing_contests(tmp_path, monkeypatch):
    database = tmp_path / "database.db"
    connection = sqlite3.connect(database)
    connection.execute("CREATE TABLE problems (id TEXT, category TEXT, contest_problem INTEGER)")
    connection.executemany("INSERT INTO problems VALUES (?, ?, 1)", [
        ("24_amc10A_p01", "AMC 10A"), ("xx_bad", "AMC 10A"),
        ("99_pascal_p01", "Pascal")])
    connection.commit()
    connection.close()
    wanted = fetch_aops.missing_contests(str(database), 2025)
    assert (contests.SPECS["amc10A"], 2025) in wanted
    assert (contests.SPECS["pascal"], 2000) in wanted
    assert all(spec.key != "amc10B" for spec, _ in wanted)


def test_fetch_aops_page_fallback_preserves_blocked(monkeypatch):
    def request(url, agent):
        if fetch_aops.API in url:
            raise ValueError("api failed")
        raise fetch_aops.Blocked("human blocked")
    monkeypatch.setattr(fetch_aops, "_request", request)
    with pytest.raises(fetch_aops.Blocked):
        fetch_aops.fetch_page("Title", retries=0)


def _tiny_fetch_spec(key="tiny", wiki=True):
    return contests.ContestSpec(
        key, key.title(), "{yy}-{nn}", "Tiny {n}", 1, lambda _, count=None: 1, "letter",
        wiki_template="{year}_" + key.title() if wiki else None)


def test_fetch_aops_main_validation_missing_existing_and_blocked(tmp_path, monkeypatch,
                                                                 capsys):
    tiny = _tiny_fetch_spec()
    no_wiki = _tiny_fetch_spec("pdf", wiki=False)
    monkeypatch.setattr(
        fetch_aops.contests, "resolve",
        lambda text: (no_wiki, 2025) if text == "pdf" else (tiny, 2025))
    with pytest.raises(SystemExit):
        fetch_aops.main([])

    monkeypatch.setattr(fetch_aops, "missing_contests", lambda database, through: [(tiny, 2025)])
    existing_dir = tmp_path / "existing"
    existing_dir.mkdir()
    existing = existing_dir / "2025_Tiny.html"
    existing.write_text("cached", encoding="utf-8")
    assert fetch_aops.main([
        "pdf", "--missing", "--through", "2025", "-o", str(existing_dir)]) == 0
    assert "not on the AoPS wiki" in capsys.readouterr().out

    monkeypatch.setattr(fetch_aops, "fetch_page", lambda *args: (_ for _ in ()).throw(
        fetch_aops.Blocked("cloudflare")))
    assert fetch_aops.main([
        "tiny", "-o", str(tmp_path / "blocked"), "--no-wayback"]) == 1
    blocked_output = capsys.readouterr().out
    assert "normal machine" in blocked_output and "1 failed" in blocked_output


def test_fetch_aops_main_archive_outcomes_and_parse(tmp_path, monkeypatch, capsys):
    tiny = _tiny_fetch_spec()
    monkeypatch.setattr(fetch_aops.contests, "resolve", lambda text: (tiny, 2025))
    monkeypatch.setattr(fetch_aops.time, "sleep", lambda delay: None)

    monkeypatch.setattr(fetch_aops, "fetch_page", lambda *args: (_ for _ in ()).throw(
        fetch_aops.Blocked("cloudflare")))
    monkeypatch.setattr(
        fetch_aops, "fetch_via_wayback", lambda *args: ("archive", 1, "blocked-stamp"))
    assert fetch_aops.main(["tiny", "-o", str(tmp_path / "blocked-fallback")]) == 0
    assert "wiki blocked" in capsys.readouterr().out

    monkeypatch.setattr(fetch_aops, "fetch_page", lambda *args: (_ for _ in ()).throw(
        fetch_aops.NotFound("not yet")))
    assert fetch_aops.main(["tiny", "-o", str(tmp_path / "notfound")]) == 0
    assert "no such page" in capsys.readouterr().out

    monkeypatch.setattr(fetch_aops, "fetch_page", lambda *args: (_ for _ in ()).throw(
        RuntimeError("transient")))
    monkeypatch.setattr(fetch_aops, "fetch_via_wayback", lambda *args: (_ for _ in ()).throw(
        fetch_aops.NotFound("no usable capture")))
    assert fetch_aops.main(["tiny", "-o", str(tmp_path / "archive-missing")]) == 0
    assert "trying the archive" in capsys.readouterr().out

    monkeypatch.setattr(fetch_aops, "fetch_via_wayback", lambda *args: (_ for _ in ()).throw(
        RuntimeError("archive offline")))
    assert fetch_aops.main(["tiny", "-o", str(tmp_path / "archive-error")]) == 1
    assert "archive failed" in capsys.readouterr().out

    monkeypatch.setattr(fetch_aops, "fetch_via_wayback", lambda *args: ("partial", 0, "stamp0"))
    assert fetch_aops.main([
        "tiny", "-o", str(tmp_path / "partial"), "--wayback-only"]) == 1
    assert "manual save" in capsys.readouterr().out

    monkeypatch.setattr(
        fetch_aops, "fetch_via_wayback",
        lambda *args: ("<html>complete</html>", 1, "stamp1"))
    import parse_aops
    parse_calls = []
    def parse_main(argv):
        parse_calls.append(argv)
        if len(parse_calls) == 1:
            raise SystemExit(2)
    monkeypatch.setattr(parse_aops, "main", parse_main)
    output_dir = tmp_path / "success"
    assert fetch_aops.main([
        "tiny", "tiny", "-o", str(output_dir), "--wayback-only", "--parse", "--force"]) == 0
    assert (output_dir / "2025_Tiny.html").read_text(encoding="utf-8") == "<html>complete</html>"
    result = capsys.readouterr().out
    assert "from archive capture" in result and "parse failed" in result
    assert len(parse_calls) == 2


def test_fetch_aops_script_entrypoint(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["fetch_aops.py"])
    with pytest.raises(SystemExit):
        runpy.run_path(str(TOOL_DIR / "fetch_aops.py"), run_name="__main__")


def test_parse_aops_image_helpers_and_fetcher(tmp_path, monkeypatch):
    assert parse_aops._absolute("//img.test/a.png") == "https://img.test/a.png"
    assert parse_aops._absolute("/wiki/a.png").startswith("https://artofproblemsolving.com")
    assert parse_aops._absolute("https://img.test/a.png") == "https://img.test/a.png"
    assert parse_aops._local_image_name(
        "https://img.test/" + "a" * 40 + ".png") == "a" * 40 + ".png"
    assert parse_aops._local_image_name("https://img.test/nohash").endswith(".png")

    existing_dir = tmp_path / "existing"
    existing_dir.mkdir()
    existing_name = parse_aops._local_image_name("https://img.test/existing.png")
    (existing_dir / existing_name).write_bytes(b"old")
    existing = parse_aops.ImageFetcher(static_dir=str(existing_dir))
    assert existing.fetch("https://img.test/existing.png").endswith(existing_name)

    disabled = parse_aops.ImageFetcher(enabled=False, static_dir=str(tmp_path / "disabled"))
    disabled.fetch("//img.test/disabled.png")
    assert "downloads disabled" in disabled.failed[0][1]

    class Response:
        content = b"image"
        def raise_for_status(self):
            return None
    monkeypatch.setattr(requests, "get", lambda *args, **kwargs: Response())
    enabled = parse_aops.ImageFetcher(static_dir=str(tmp_path / "saved"))
    saved = enabled.fetch("https://img.test/saved.jpg")
    assert enabled.saved == [saved]
    assert (tmp_path / "saved" / Path(saved).name).read_bytes() == b"image"

    monkeypatch.setattr(requests, "get", lambda *args, **kwargs: (_ for _ in ()).throw(
        requests.RequestException("offline")))
    failed = parse_aops.ImageFetcher(static_dir=str(tmp_path / "failed"))
    failed.fetch("https://img.test/fail.png")
    assert "offline" in failed.failed[0][1]


def test_parse_aops_math_renderer_cleaner_and_answers():
    assert parse_aops._math_from_alt("") == ""
    assert parse_aops._math_from_alt(r"\( x \)") == "$x$"
    assert parse_aops._math_from_alt(r"\[ x \]") == "$$x$$"
    assert parse_aops._math_from_alt("$$x$$") == "$$x$$"
    assert parse_aops._math_from_alt("$x$") == "$x$"
    assert parse_aops._math_from_alt(r"\displaystyle x") == r"$$\displaystyle x$$"
    assert parse_aops._math_from_alt("x\ny") == "$$x\ny$$"
    assert parse_aops._math_from_alt(r"\begin{matrix}x\end{matrix}").startswith("$$")
    assert parse_aops._math_from_alt("x") == "$x$"

    root = dom.parse_html(
        "<div><script>bad</script><style>bad</style>"
        "<span class='toc'>drop</span><br><p>para</p><blockquote>quote</blockquote>"
        "<b>bold</b><strong></strong><i>ital</i><em></em><code>code</code><tt></tt>"
        "<ul><li>item</li></ul><a href='https://example.test'>external</a>"
        "<a href='https://artofproblemsolving.com/wiki/X'>wiki</a><a href='/empty'></a>"
        "<img class='latex' alt='$x$'><img><x>tail</x></div>")
    fetcher = parse_aops.ImageFetcher(enabled=False)
    rendered = parse_aops.StatementRenderer(fetcher).render(root)
    assert "bad" not in rendered and "drop" not in rendered
    assert "<br>" in rendered and "**bold**" in rendered and "*ital*" in rendered
    assert "`code`" in rendered and "- item" in rendered
    assert "[external](https://example.test)" in rendered and "wiki" in rendered
    assert "$x$" in rendered and "tail" in rendered

    diagram = dom.parse_html(
        '<img class="latex" alt="[asy] &quot;x&quot;" src="//img.test/a.png" '
        'width="3" height="4">').find("img")
    renderer = parse_aops.StatementRenderer(fetcher)
    html = renderer.render(diagram)
    assert 'alt="[asy] &quot;x&quot;"' in html
    assert 'width="3"' in html and 'height="4"' in html
    assert renderer.images

    normalized = parse_aops._normalize_math_delimiters(
        r"before \(x\) <img alt='\(keep\)'> after \[y\]")
    assert "$x$" in normalized and "$$y$$" in normalized and "\\(keep\\)" in normalized
    assert parse_aops._clean(" Solution\n\n text   wrapped\n line ") == "text wrapped line"

    answer_root = dom.parse_html(
        "<h2><span class='mw-headline' id='Other'>Other</span></h2>"
        "<h2><span class='mw-headline' id='Answer_Key'>Answers</span></h2>"
        "<p>1) A\n2: B</p><h2><span class='mw-headline' id='End'>End</span></h2>")
    assert parse_aops.parse_answer_key(answer_root) == {1: "A", 2: "B"}
    malformed_heading_root = dom.parse_html("<h2>No headline span</h2>")
    assert parse_aops._headline(malformed_heading_root.find("h2")) is None
    assert parse_aops.parse_problems(
        malformed_heading_root, parse_aops.ImageFetcher(enabled=False)) == []
    assert parse_aops.parse_answer_key(malformed_heading_root) == {}


def test_parse_aops_main_warnings_images_and_errors(tmp_path, monkeypatch, capsys):
    spec = contests.ContestSpec(
        "tiny", "Tiny", "{yy}-{nn}", "Tiny {n}", 4, lambda _, count=None: 1, "letter")
    monkeypatch.setattr(parse_aops.contests, "resolve", lambda value: (spec, 2025))
    no_problems = tmp_path / "none.html"
    no_problems.write_text("<p>none</p>", encoding="utf-8")
    with pytest.raises(SystemExit):
        parse_aops.main([str(no_problems)])

    html = tmp_path / "problems.html"
    html.write_text(
        "<h2><span class='mw-headline' id='Problem_1'>P1</span></h2><p>Solution</p>"
        "<h2><span class='mw-headline' id='Problem_2'>P2</span></h2>"
        "<p>Text <img src='//img.test/a.png'></p>"
        "<h2><span class='mw-headline' id='Problem_3'>P3</span></h2><p>Text</p>",
        encoding="utf-8")
    answers = tmp_path / "answers.txt"
    answers.write_text("1 A\n3 Z\n", encoding="utf-8")
    output = tmp_path / "manifest.json"
    assert parse_aops.main([
        str(html), "--contest", "anything", "--answers", str(answers),
        "--no-images", "--static-dir", str(tmp_path / "static"), "-o", str(output)]) == 0
    manifest = json.loads(output.read_text(encoding="utf-8"))
    warnings = " ".join(manifest["warnings"])
    assert "missing problems: [4]" in warnings
    assert "problem 2: no answer" in warnings
    assert "expected a choice" in warnings
    assert "empty statement" in warnings
    assert "image not downloaded" in warnings
    assert manifest["answer_source"] == str(answers)
    assert "warning:" in capsys.readouterr().out

    class Response:
        content = b"image"
        def raise_for_status(self):
            return None
    monkeypatch.setattr(requests, "get", lambda *args, **kwargs: Response())
    answers.write_text("1 A\n2 B\n3 C\n", encoding="utf-8")
    # No -o, so main() falls back to its default "<yy>_<key>.json" name in the
    # CWD. chdir into tmp_path first: without it this run drops 25_tiny.json
    # into src/ and leaves it behind in the working tree.
    monkeypatch.chdir(tmp_path)
    assert parse_aops.main([
        str(html), "--answers", str(answers), "--static-dir", str(tmp_path / "downloaded")]) == 0
    assert (tmp_path / "25_tiny.json").exists()
    assert "images downloaded: 1" in capsys.readouterr().out


def test_parse_aops_script_entrypoint(tmp_path, monkeypatch):
    html = tmp_path / "none.html"
    html.write_text("<p>none</p>", encoding="utf-8")
    monkeypatch.setattr(sys, "argv", [
        "parse_aops.py", str(html), "--contest", "2025 AMC 10A"])
    with pytest.raises(SystemExit):
        runpy.run_path(str(TOOL_DIR / "parse_aops.py"), run_name="__main__")
