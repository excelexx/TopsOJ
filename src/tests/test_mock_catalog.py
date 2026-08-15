"""The mock generator's contest registry and its catalogue.

These pin the properties that the old six-places-to-edit design kept getting
wrong: a contest offered with nothing behind it, a contest with data that no
code path reached, and answer formats configured separately from the answers.
"""

import random

import mock_contests
from services import mock_catalog


class FakeDB:
    """Stands in for cs50 SQL, including its ``IN (?)`` list expansion."""

    def __init__(self, rows):
        self.rows = rows

    def execute(self, sql, params):
        wanted = set(params)
        return [r for r in self.rows if r["category"] in wanted]


def row(pid, category, flag="A"):
    return {"id": pid, "category": category, "flag": flag}


def paper_rows(prefix, category, count=25, flag="A"):
    return [
        row(f"{prefix}_p{str(n).zfill(2)}", category, flag) for n in range(1, count + 1)
    ]


# ---------------------------------------------------------------------------
# Registry integrity
# ---------------------------------------------------------------------------
def test_every_spec_is_complete_and_keys_are_unique():
    keys = [spec["key"] for spec in mock_contests.CONTESTS]
    assert len(keys) == len(set(keys))
    required = {
        "key", "label", "family", "duration", "categories",
        "id_pattern", "century_pivot", "points", "block_size",
    }
    for spec in mock_contests.CONTESTS:
        assert required <= set(spec), f"{spec['key']} is missing fields"
        assert spec["categories"], f"{spec['key']} joins to no category"


def test_the_contests_that_used_to_be_broken_are_registered():
    """Gauss produced an empty mock and AMC 12 had no code path at all."""
    for key in ("gauss7", "gauss8", "amc12"):
        assert mock_contests.get(key) is not None


def test_answer_kind_is_read_from_the_answer_not_configured():
    assert mock_contests.answer_kind("C") == "mc"
    assert mock_contests.answer_kind(" B ") == "mc"
    assert mock_contests.answer_kind("64") == "fb"        # CEMC 2022+ Q21-25
    assert mock_contests.answer_kind("-1, 0, 1") == "fb"  # HMMT
    assert mock_contests.answer_kind("") == "fb"
    assert mock_contests.answer_kind(None) == "fb"


def test_two_digit_years_resolve_against_the_contest_era():
    ahsme = mock_contests.get("ahsme")
    aime = mock_contests.get("aime")
    amc12 = mock_contests.get("amc12")
    assert mock_contests.resolve_year(ahsme, "50") == 1950
    assert mock_contests.resolve_year(ahsme, "99") == 1999
    assert mock_contests.resolve_year(aime, "83") == 1983
    assert mock_contests.resolve_year(aime, "25") == 2025
    # AMC 12 only ever ran in the 2000s, so nothing maps to the 1900s.
    assert mock_contests.resolve_year(amc12, "00") == 2000


def test_ids_parse_including_the_2021_fall_sitting():
    amc10 = mock_contests.get("amc10")
    assert mock_contests.parse_id(amc10, "02_amc10A_p07") == (2002, "A", 7)
    assert mock_contests.parse_id(amc10, "00_amc10_p01") == (2000, "", 1)
    # 2021 ran a second sitting in the autumn; it is a separate paper.
    assert mock_contests.parse_id(amc10, "21_amc10A_fall_p01") == (2021, "A_fall", 1)
    assert mock_contests.variant_label(amc10, "A_fall") == "A (Fall)"
    # A foreign id in the same category is skipped, not fatal.
    assert mock_contests.parse_id(amc10, "mockamc2025-p1") is None


# ---------------------------------------------------------------------------
# Catalogue
# ---------------------------------------------------------------------------
def test_a_contest_with_no_problems_is_not_offered():
    """The bug this design exists to prevent: an option that dead-ends."""
    index = mock_catalog.build_index(FakeDB(paper_rows("23_amc8", "AMC 8")))
    assert "amc8" in index
    assert "amc12" not in index
    families = mock_catalog.picker_options(index)
    offered = {c["key"] for f in families for c in f["contests"]}
    assert offered == {"amc8"}


def test_index_groups_papers_by_year_and_variant():
    rows = (
        paper_rows("02_amc10A", "AMC 10A")
        + paper_rows("02_amc10B", "AMC 10B")
        + paper_rows("21_amc10A_fall", "AMC 10A")
    )
    index = mock_catalog.build_index(FakeDB(rows))
    assert sorted(index["amc10"]) == [2002, 2021]
    assert sorted(index["amc10"][2002]) == ["A", "B"]
    assert sorted(index["amc10"][2021]) == ["A_fall"]


def test_paper_returns_problems_in_question_order():
    rows = list(reversed(paper_rows("07_amc8", "AMC 8")))
    index = mock_catalog.build_index(FakeDB(rows))
    picked = mock_catalog.paper(index, mock_contests.get("amc8"), 2007)
    assert [n for n, _pid, _flag in picked] == list(range(1, 26))


def test_paper_selects_the_requested_variant_by_its_displayed_label():
    rows = paper_rows("02_amc10A", "AMC 10A") + paper_rows("02_amc10B", "AMC 10B")
    index = mock_catalog.build_index(FakeDB(rows))
    spec = mock_contests.get("amc10")
    picked = mock_catalog.paper(index, spec, 2002, "B")
    assert all("amc10B" in pid for _n, pid, _f in picked)
    assert mock_catalog.paper(index, spec, 2002, "Z") == []


def test_typical_length_follows_the_data_not_a_constant():
    """AHSME ran 50 questions in the 1950s and 30 later."""
    rows = (
        paper_rows("50_ahsme", "AHSME", count=50)
        + paper_rows("74_ahsme", "AHSME", count=30)
        + paper_rows("75_ahsme", "AHSME", count=30)
    )
    index = mock_catalog.build_index(FakeDB(rows))
    assert mock_catalog.typical_length(index, mock_contests.get("ahsme")) == 30


def test_unique_mock_is_full_length_and_never_repeats_a_problem():
    rows = paper_rows("07_amc8", "AMC 8") + paper_rows("08_amc8", "AMC 8")
    index = mock_catalog.build_index(FakeDB(rows))
    spec = mock_contests.get("amc8")
    picked = mock_catalog.sample_unique(index, spec, random.Random(1), 25)
    pids = [pid for _n, pid, _f in picked]
    assert len(pids) == 25
    assert len(set(pids)) == 25
    # One problem per question position, so the difficulty ramp survives.
    assert sorted(n for n, _p, _f in picked) == list(range(1, 26))


def test_unique_mock_draws_only_from_the_requested_contest():
    rows = paper_rows("07_amc8", "AMC 8") + paper_rows("07_pascal", "Pascal")
    index = mock_catalog.build_index(FakeDB(rows))
    picked = mock_catalog.sample_unique(
        index, mock_contests.get("pascal"), random.Random(2), 25)
    assert picked and all("pascal" in pid for _n, pid, _f in picked)


def test_build_problems_carries_statement_and_per_problem_answer_kind():
    picked = [(1, "22_pascal_p01", "C"), (2, "22_pascal_p21", "64")]
    problems = mock_catalog.build_problems(
        picked, lambda path, default="": f"<p>{path}</p>")
    assert [p["kind"] for p in problems] == ["mc", "fb"]
    assert problems[0]["pid"] == "22_pascal_p01"
    # Statements come from metadata, not from static image paths.
    assert "metadata" in problems[0]["statement"]


def test_a_missing_statement_file_degrades_to_empty_not_a_crash():
    problems = mock_catalog.build_problems(
        [(1, "07_amc8_p01", "A")], lambda path, default="": default)
    assert problems[0]["statement"] == ""
