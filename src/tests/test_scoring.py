"""Unit tests for services.scoring.dynamic_score.

This is the dynamic point-decay formula extracted out of
helpers.update_dyn_score. The first test pins it to the exact original inline
expression so the extraction can't have drifted; the rest assert the curve's
expected shape.
"""

import math

import pytest

from services.scoring import dynamic_score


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
