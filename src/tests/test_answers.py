"""Unit tests for services.answers (whitespace-tolerant answer matching)."""

from services.answers import normalize_answer, answers_match


def test_exact_match_still_matches():
    assert answers_match("42", "42")


def test_surrounding_whitespace_ignored():
    assert answers_match("  42 ", "42")
    assert answers_match("42", "\t42\n")


def test_internal_whitespace_is_significant():
    assert not answers_match("1  /  2", "1 / 2")
    assert not answers_match("a   b", "a b")


def test_newlines_and_tabs_are_significant():
    assert not answers_match("foo\tbar\nbaz", "foo bar baz")


def test_different_answers_do_not_match():
    assert not answers_match("42", "43")
    assert not answers_match("123", "1 2 3")  # spacing changes the value
    assert not answers_match("x", "X")        # case is preserved (not folded)


def test_none_is_empty():
    assert normalize_answer(None) == ""
    assert not answers_match(None, "42")
    assert answers_match(None, "")


def test_normalize_is_idempotent():
    once = normalize_answer("  a  b  ")
    assert normalize_answer(once) == once == "a  b"


def test_case_insensitive_mode_folds_case():
    assert answers_match("a", "A", case_insensitive=True)
    assert answers_match("  c ", "C", case_insensitive=True)
    assert not answers_match("a", "B", case_insensitive=True)


def test_case_sensitive_is_the_default():
    assert not answers_match("a", "A")
    assert not answers_match("a", "A", case_insensitive=False)
