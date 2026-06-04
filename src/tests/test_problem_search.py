"""The /problems keyword search must be case-insensitive.

Keywords are stored verbatim (mixed case) in problemdatabase.db; the search
previously compared raw strings, so 'Algebra' wouldn't match a query of
'algebra' even though the title search was already case-insensitive. The logic
now lives in services.search.problem_ids_for_keywords and is tested directly
against a seeded keyword DB.
"""

from db import problem_db
from services.search import problem_ids_for_keywords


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
