"""Unit tests for services.scoring.dynamic_score.

This is the dynamic point-decay formula extracted out of
helpers.update_dyn_score. The first test pins it to the exact original inline
expression so the extraction can't have drifted; the rest assert the curve's
expected shape.
"""

import math

import pytest

from services.scoring import (amc_score, dynamic_score, AMC_CORRECT_POINTS,
                              AMC_BLANK_POINTS, AMC_WRONG_POINTS)


def _original_formula(n_min, n_max, n_users, solves):
    """The expression that used to live inline in update_dyn_score."""
    d = 11 * math.log(n_max - n_min) + n_users
    return min(math.ceil(math.e ** ((d - solves) / 11) + n_min), n_max)


@pytest.mark.parametrize("n_min", [0, 100, 500])
@pytest.mark.parametrize("n_max", [1000, 5000])
@pytest.mark.parametrize("n_users", [1, 10, 50])
@pytest.mark.parametrize("solves", [1, 2, 5, 25, 100, 500])
def test_matches_original_formula(n_min, n_max, n_users, solves):
    assert dynamic_score(n_min, n_max, n_users, solves) == \
        _original_formula(n_min, n_max, n_users, solves)


def test_early_solves_are_capped_at_max():
    # The first solvers get the full value (the curve starts above n_max).
    assert dynamic_score(100, 500, 10, 1) == 500
    assert dynamic_score(100, 500, 10, 2) == 500


def test_score_is_non_increasing_in_solves():
    prev = None
    for solves in range(1, 300):
        value = dynamic_score(0, 1000, 50, solves)
        if prev is not None:
            assert value <= prev
        prev = value


def test_score_never_exceeds_max_or_drops_below_min():
    for solves in range(1, 1000):
        value = dynamic_score(50, 800, 20, solves)
        assert value <= 800
        assert value >= 50


# --- dynamic_score: misconfiguration guards ------------------------------

def test_equal_bounds_degrade_gracefully():
    # n_max == n_min would raise math domain error (log 0); guard -> n_max.
    assert dynamic_score(300, 300, 10, 5) == 300


def test_inverted_bounds_degrade_gracefully():
    assert dynamic_score(500, 100, 10, 5) == 100


def test_negative_solves_treated_as_zero():
    # update_dyn_score passes solves-1; the first solve passes 0, but guard
    # against any negative value slipping through to the curve.
    assert dynamic_score(100, 500, 10, -3) == dynamic_score(100, 500, 10, 0)


# --- amc_score -----------------------------------------------------------

def test_amc_all_correct():
    score, results = amc_score(["A", "B", "C"], ["A", "B", "C"])
    assert score == 3 * AMC_CORRECT_POINTS
    assert results == ["correct", "correct", "correct"]


def test_amc_blank_variants_score_partial_credit():
    # "blank" sentinel, None, and empty string all count as unanswered.
    score, results = amc_score(["blank", None, ""], ["A", "B", "C"])
    assert score == 3 * AMC_BLANK_POINTS
    assert results == ["blank", "blank", "blank"]


def test_amc_wrong_scores_zero():
    score, results = amc_score(["A", "B"], ["C", "D"])
    assert score == 0 == 2 * AMC_WRONG_POINTS
    assert results == ["wrong", "wrong"]


def test_amc_mixed_sheet():
    score, results = amc_score(["A", "Z", "blank"], ["A", "B", "C"])
    assert score == AMC_CORRECT_POINTS + AMC_WRONG_POINTS + AMC_BLANK_POINTS
    assert results == ["correct", "wrong", "blank"]


def test_amc_none_key_is_never_correct():
    # A problem missing from the key (None) must never score as correct.
    _, results = amc_score(["A"], [None])
    assert results == ["wrong"]
    _, results = amc_score(["blank"], [None])
    assert results == ["blank"]


def test_amc_custom_point_values():
    score, _ = amc_score(["A", "blank"], ["A", "B"],
                         correct_points=10, blank_points=2, wrong_points=-1)
    assert score == 12
