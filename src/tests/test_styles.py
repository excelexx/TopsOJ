"""Unit tests for services.styles.normalize_style."""

from services.styles import normalize_style, CONTEST_STYLES


def test_euclid_alias_maps_to_full_solution():
    assert normalize_style("euclid") == "full_solution"


def test_canonical_styles_are_unchanged():
    for style in CONTEST_STYLES:
        assert normalize_style(style) == style


def test_unknown_style_passes_through():
    # Not an alias and not canonical -> returned as-is (no surprise rewrites).
    assert normalize_style("mystery") == "mystery"


def test_idempotent():
    assert normalize_style(normalize_style("euclid")) == "full_solution"
