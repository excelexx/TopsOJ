"""Answer comparison.

Answers ignore accidental whitespace at the edges. Internal whitespace remains
significant: collapsing it can merge two intentionally distinct free-text
answers and award credit for an answer that was never configured.
"""


def normalize_answer(value):
    """Trim surrounding whitespace without changing answer contents."""
    if value is None:
        return ""
    return str(value).strip()


def answers_match(submitted, correct, case_insensitive=False):
    """True if ``submitted`` equals ``correct`` ignoring edge whitespace.

    With ``case_insensitive=True`` the comparison also folds case -- used for
    single-letter multiple-choice answers, where 'a' and 'A' mean the same
    choice. It is never enabled for free-text answers.
    """
    left = normalize_answer(submitted)
    right = normalize_answer(correct)
    if case_insensitive:
        return left.casefold() == right.casefold()
    return left == right
