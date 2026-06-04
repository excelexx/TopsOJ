"""Unit tests for services.timeutils.format_hms.

The reference values come from the exact inline expression this replaced:
    h = int(x // 3600); m = int((x % 3600) // 60); s = int(x % 60)
    f"{h:02d}:{m:02d}:{s:02d}"
"""

import pytest

from services.timeutils import format_hms


def _reference(x):
    h = int(x // 3600)
    m = int((x % 3600) // 60)
    s = int(x % 60)
    return f"{h:02d}:{m:02d}:{s:02d}"


@pytest.mark.parametrize("seconds", [
    0, 1, 59, 60, 61, 3599, 3600, 3661, 86399, 90061,
    59.9, 119.9, 3600.5, -1, -100, -3600, -100.0,
])
def test_matches_reference_expression(seconds):
    assert format_hms(seconds) == _reference(seconds)


def test_common_values():
    assert format_hms(0) == "00:00:00"
    assert format_hms(61) == "00:01:01"
    assert format_hms(3661) == "01:01:01"


def test_negative_keeps_leading_sign_for_caller_to_floor():
    # Callers detect this and substitute "00:00:00".
    assert format_hms(-100)[0] == "-"
