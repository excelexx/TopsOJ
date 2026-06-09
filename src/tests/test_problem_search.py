"""The /problems keyword search must be case-insensitive.

Keywords are stored verbatim (mixed case) in problemdatabase.db; the search
previously compared raw strings, so 'Algebra' wouldn't match a query of
'algebra' even though the title search was already case-insensitive. The logic
now lives in services.search.problem_ids_for_keywords and is tested directly
against a seeded keyword DB.
"""

from db import problem_db
from services.search import (problem_ids_for_keywords, tokenize_description,
                            index_problem_keywords)


def _seed(database):
    # The `database` fixture rebuilds problemdatabase.db's problems table.
    problem_db.execute("DELETE FROM problems")
    problem_db.execute(
        "INSERT INTO problems (problem_id, keyword) VALUES ('p_alg', 'Algebra')")
    problem_db.execute(
        "INSERT INTO problems (problem_id, keyword) VALUES ('p_geo', 'Geometry')")


def test_lowercase_query_matches_mixedcase_keyword(database):
    _seed(database)
    assert problem_ids_for_keywords(problem_db, ["algebra"]) == ["p_alg"]


def test_uppercase_query_matches_mixedcase_keyword(database):
    _seed(database)
    assert problem_ids_for_keywords(problem_db, ["ALGEBRA"]) == ["p_alg"]


def test_nonmatching_keyword_returns_nothing(database):
    _seed(database)
    assert problem_ids_for_keywords(problem_db, ["calculus"]) == []


def test_multiple_keywords_match_any(database):
    _seed(database)
    result = set(problem_ids_for_keywords(problem_db, ["algebra", "GEOMETRY"]))
    assert result == {"p_alg", "p_geo"}


def test_blank_input_returns_empty(database):
    _seed(database)
    assert problem_ids_for_keywords(problem_db, []) == []
    assert problem_ids_for_keywords(problem_db, [""]) == []


# --- tokenize_description -------------------------------------------------

def test_tokenize_splits_on_spaces_per_line():
    assert tokenize_description(["the quick", "brown"]) == ["the", "quick", "brown"]


def test_tokenize_drops_empty_tokens_from_double_spaces():
    # "a  b" -> ["a", "", "b"]; the empty token (which can't match a real query)
    # is dropped.
    assert tokenize_description(["a  b"]) == ["a", "b"]


def test_tokenize_dedupes_preserving_first_seen_order():
    assert tokenize_description(["foo bar", "foo baz"]) == ["foo", "bar", "baz"]


# --- index_problem_keywords ----------------------------------------------

def test_index_missing_file_raises(database, tmp_path):
    problem_db.execute("DELETE FROM problems")
    try:
        index_problem_keywords(problem_db, "nope",
                               description_path=str(tmp_path / "missing.md"))
        assert False, "expected RuntimeError for missing description"
    except RuntimeError:
        pass


def test_index_inserts_distinct_keywords_and_is_searchable(database, tmp_path):
    problem_db.execute("DELETE FROM problems")
    desc = tmp_path / "description.md"
    desc.write_text("binary search tree\nbinary heap\n")
    index_problem_keywords(problem_db, "p_idx", description_path=str(desc))
    # "binary" appears twice in the source but is indexed once.
    rows = problem_db.execute(
        "SELECT keyword FROM problems WHERE problem_id='p_idx' AND keyword='binary'")
    assert len(rows) == 1
    assert problem_ids_for_keywords(problem_db, ["heap"]) == ["p_idx"]


def test_reindex_is_idempotent(database, tmp_path):
    problem_db.execute("DELETE FROM problems")
    desc = tmp_path / "description.md"
    desc.write_text("alpha beta\n")
    index_problem_keywords(problem_db, "p_re", description_path=str(desc))
    index_problem_keywords(problem_db, "p_re", description_path=str(desc))
    # ON CONFLICT IGNORE means re-indexing doesn't duplicate rows.
    rows = problem_db.execute(
        "SELECT keyword FROM problems WHERE problem_id='p_re'")
    assert sorted(r["keyword"] for r in rows) == ["alpha", "beta"]
