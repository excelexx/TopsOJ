"""Answer comparison.

Answers were compared with raw string equality, so a submission differing only
by surrounding or repeated whitespace (" 42 " vs "42", "1  /  2" vs "1 / 2")
was marked wrong. Normalization here is deliberately conservative: it only
collapses whitespace. It does NOT change case or rewrite mathematical forms, so
it can never accept a genuinely different answer -- two strings that match after
normalization differ only in whitespace.
"""


def normalize_answer(value):
    """Trim surrounding whitespace and collapse internal runs to one space."""
    if value is None:
        return ""
    return " ".join(str(value).split())


def answers_match(submitted, correct):
    """True if ``submitted`` equals ``correct`` ignoring only whitespace."""
    return normalize_answer(submitted) == normalize_answer(correct)
