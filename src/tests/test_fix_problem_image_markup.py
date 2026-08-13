"""Coverage for tools/fix_problem_image_markup.py.

The repair targets the real defect seen in production: screenshot problem
statements were written as ``width="900px style="border-radius: 17px;"``, whose
missing closing quote makes browsers parse the width as ``900px style=`` and
throw the style declaration away.
"""

import os
import sys
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[1] / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import fix_problem_image_markup as fixer  # noqa: E402


BROKEN = (
    '<img src="/static/AMC/12/2002/A/02_amc12A_p6.png" '
    'width="900px style="border-radius: 17px;">'
)
FIXED = (
    '<img src="/static/AMC/12/2002/A/02_amc12A_p6.png" '
    'width="900px" style="border-radius: 17px;">'
)


def _problem(root, pid, body, name="description.html"):
    directory = root / "metadata" / "problems" / pid
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_text(body, encoding="utf-8")
    return path


def _contest_problem(root, cid, pid, body):
    directory = root / "metadata" / "contests" / cid / pid
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "description.html"
    path.write_text(body, encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# repair_text
# ---------------------------------------------------------------------------
def test_repair_text_closes_the_quote_and_restores_the_style():
    assert fixer.repair_text(BROKEN) == (FIXED, 1)


def test_repair_text_reports_zero_for_well_formed_markup():
    assert fixer.repair_text(FIXED) == (FIXED, 0)
    assert fixer.repair_text("") == ("", 0)
    assert fixer.repair_text("<p>no images here</p>") == ("<p>no images here</p>", 0)


def test_repair_text_leaves_legitimate_multi_word_values_alone():
    """A space inside a value is only a defect when an attribute name follows."""
    safe = '<img src="/a.png" alt="a nice diagram" title="two words here">'
    assert fixer.repair_text(safe) == (safe, 0)
    # 'style' appears as a word but is not an attribute assignment.
    prose = '<p title="mind the style gap">text</p>'
    assert fixer.repair_text(prose) == (prose, 0)


def test_repair_text_fixes_every_occurrence_in_one_file():
    body = BROKEN + "\n<hr>\n" + BROKEN
    repaired, count = fixer.repair_text(body)
    assert count == 2
    assert BROKEN not in repaired
    assert repaired.count(FIXED) == 2


# ---------------------------------------------------------------------------
# iter_description_files
# ---------------------------------------------------------------------------
def test_iter_description_files_collects_problems_and_contests_sorted(tmp_path):
    _problem(tmp_path, "02_amc12A_p06", BROKEN)
    _problem(tmp_path, "02_amc12A_p06", "md body", name="description.md")
    _contest_problem(tmp_path, "contest1", "probA", BROKEN)
    _problem(tmp_path, "ignored", "not a description", name="notes.txt")

    found = fixer.iter_description_files(str(tmp_path))

    assert found == sorted(found)
    names = {os.path.basename(p) for p in found}
    assert names == {"description.html", "description.md"}
    assert len(found) == 3
    assert not any("notes.txt" in p for p in found)


def test_iter_description_files_returns_empty_when_metadata_is_absent(tmp_path):
    assert fixer.iter_description_files(str(tmp_path)) == []


# ---------------------------------------------------------------------------
# repair_file
# ---------------------------------------------------------------------------
def test_repair_file_dry_run_counts_without_touching_disk(tmp_path):
    path = _problem(tmp_path, "p1", BROKEN)
    assert fixer.repair_file(str(path), apply_changes=False, stamp="S") == 1
    assert path.read_text(encoding="utf-8") == BROKEN
    assert list(path.parent.glob("*.bak-*")) == []


def test_repair_file_apply_rewrites_and_backs_up(tmp_path):
    path = _problem(tmp_path, "p1", BROKEN)
    assert fixer.repair_file(str(path), apply_changes=True, stamp="STAMP") == 1
    assert path.read_text(encoding="utf-8") == FIXED
    backup = path.parent / "description.html.bak-STAMP"
    assert backup.read_text(encoding="utf-8") == BROKEN


def test_repair_file_leaves_clean_files_untouched_even_with_apply(tmp_path):
    path = _problem(tmp_path, "p1", FIXED)
    assert fixer.repair_file(str(path), apply_changes=True, stamp="STAMP") == 0
    assert path.read_text(encoding="utf-8") == FIXED
    assert list(path.parent.glob("*.bak-*")) == []


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------
def test_main_reports_and_exits_nonzero_when_nothing_to_scan(tmp_path, capsys):
    assert fixer.main(["--root", str(tmp_path)]) == 1
    assert "No description files found" in capsys.readouterr().out


def test_main_dry_run_reports_without_writing(tmp_path, capsys):
    path = _problem(tmp_path, "02_amc12A_p06", BROKEN)
    _problem(tmp_path, "clean", FIXED)

    assert fixer.main(["--root", str(tmp_path)]) == 0

    out = capsys.readouterr().out
    assert "would fix" in out
    assert "Would repair 1 attribute(s) across 1 of 2 file(s)." in out
    assert "Re-run with --apply" in out
    assert path.read_text(encoding="utf-8") == BROKEN


def test_main_apply_rewrites_every_broken_description(tmp_path, capsys):
    first = _problem(tmp_path, "02_amc12A_p06", BROKEN)
    second = _contest_problem(tmp_path, "c1", "p1", BROKEN + "\n" + BROKEN)
    clean = _problem(tmp_path, "clean", FIXED)

    assert fixer.main(["--root", str(tmp_path), "--apply"]) == 0

    out = capsys.readouterr().out
    assert "fixed" in out and "would fix" not in out
    assert "Repaired 3 attribute(s) across 2 of 3 file(s)." in out
    assert "Re-run with --apply" not in out
    assert first.read_text(encoding="utf-8") == FIXED
    assert second.read_text(encoding="utf-8") == FIXED + "\n" + FIXED
    assert clean.read_text(encoding="utf-8") == FIXED


def test_main_on_an_already_clean_tree_reports_no_repairs(tmp_path, capsys):
    _problem(tmp_path, "clean", FIXED)
    assert fixer.main(["--root", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "Would repair 0 attribute(s) across 0 of 1 file(s)." in out
    assert "Re-run with --apply" not in out


def test_main_defaults_to_the_current_directory(tmp_path, monkeypatch, capsys):
    _problem(tmp_path, "02_amc12A_p06", BROKEN)
    monkeypatch.chdir(tmp_path)
    assert fixer.main([]) == 0
    assert "Would repair 1 attribute(s)" in capsys.readouterr().out


def test_main_rejects_unknown_flags(tmp_path):
    with pytest.raises(SystemExit):
        fixer.main(["--root", str(tmp_path), "--not-a-flag"])
