"""Unit tests for services.guts.get_guts_rules (extracted from contest.py)."""

import pytest

from services.guts import (
    get_guts_rules,
    DEFAULT_PROBLEM_ID_REGEX,
    DEFAULT_CATEGORY_REGEX,
    compile_safe_guts_regex,
)


def test_unsafe_nested_quantifier_is_rejected():
    with pytest.raises(ValueError):
        compile_safe_guts_regex(r"^(a+)+$")


def test_none_defaults_uses_builtin_rules():
    assert get_guts_rules(None) == (
        True, DEFAULT_PROBLEM_ID_REGEX, DEFAULT_CATEGORY_REGEX)


def test_empty_row_uses_builtin_rules():
    assert get_guts_rules({}) == (
        True, DEFAULT_PROBLEM_ID_REGEX, DEFAULT_CATEGORY_REGEX)


def test_custom_regexes_override_defaults():
    row = {
        "guts_enforce_naming": 1,
        "guts_problem_id_regex": r"^p\d+$",
        "guts_category_regex": r"^Round \d+$",
    }
    assert get_guts_rules(row) == (True, r"^p\d+$", r"^Round \d+$")


def test_naming_can_be_disabled():
    row = {"guts_enforce_naming": 0}
    enforce, _, _ = get_guts_rules(row)
    assert enforce is False


def test_blank_custom_regex_falls_back_to_default():
    # Empty strings / None are falsy -> keep the defaults.
    row = {
        "guts_enforce_naming": 1,
        "guts_problem_id_regex": "",
        "guts_category_regex": None,
    }
    assert get_guts_rules(row) == (
        True, DEFAULT_PROBLEM_ID_REGEX, DEFAULT_CATEGORY_REGEX)


def test_enforce_naming_none_keeps_default_true():
    row = {"guts_enforce_naming": None, "guts_problem_id_regex": r"^x$"}
    enforce, pid, _ = get_guts_rules(row)
    assert enforce is True
    assert pid == r"^x$"
