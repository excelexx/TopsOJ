"""Unit tests for helpers.rank_window.

This is the pagination-window math extracted from /api/rankings "username
mode" (previously copy-pasted identically across the four leaderboard types).
Because the endpoint itself only has live-server integration tests (skipped in
CI), these pure-function tests are the unit-level safety net for the math.
"""

import pytest

from helpers import rank_window


@pytest.mark.parametrize(
    "r, total, expected",
    [
        # Comfortably in the middle: window is centered on r (r-3 .. r+3).
        (10, 20, (7, 7)),
        (4, 7, (1, 7)),          # exactly `size` rows, r centered at the edge
        (5, 8, (2, 7)),          # after == span boundary -> still centered
        # Near the top (before < span): clamp to rank 1.
        (1, 20, (1, 7)),
        (2, 20, (1, 7)),
        (3, 20, (1, 7)),         # before == span - 1 still clamps to top
        # Near the bottom (before >= span, after < span): clamp to the end.
        (20, 20, (14, 7)),
        (19, 20, (14, 7)),
        (6, 8, (2, 7)),          # after == span - 1 -> bottom-clamped
        # Lists shorter than `size`: fetch_limit shrinks to `total`.
        (1, 1, (1, 1)),
        (2, 3, (1, 3)),
        (3, 5, (1, 5)),
        (4, 5, (1, 5)),          # bottom-clamp on a short list
    ],
)
def test_rank_window(r, total, expected):
    assert rank_window(r, total) == expected


def test_offset_is_never_negative():
    """start_rank is 1-based; callers use start_rank - 1 as a SQL OFFSET."""
    for total in range(1, 30):
        for r in range(1, total + 1):
            start_rank, fetch_limit = rank_window(r, total)
            assert start_rank >= 1
            assert 0 <= start_rank - 1
            assert 1 <= fetch_limit <= min(7, total)


def test_window_includes_target_rank():
    """The returned window must always contain the target rank r."""
    for total in range(1, 30):
        for r in range(1, total + 1):
            start_rank, fetch_limit = rank_window(r, total)
            assert start_rank <= r <= start_rank + fetch_limit - 1
