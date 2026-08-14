"""Answer comparison.

Answers ignore accidental whitespace at the edges. Internal whitespace remains
significant: collapsing it can merge two intentionally distinct free-text
answers and award credit for an answer that was never configured.

Some contests ask for an exact value rather than a letter or a bounded
integer, and there the string is the wrong unit of comparison -- ``1/24`` and
``\\frac{1}{24}`` are the same answer. Those categories opt in to
``services.math_answers`` via ``uses_math_answers``; every other category
keeps byte-for-byte comparison.
"""

# Categories whose answers are values rather than labels, so a solver may
# write them in more than one correct form. The HMMT prefix covers every round
# ("HMMT November Guts", "HMMT February Geometry") without needing an entry per
# round. Náboj is here for the same reason: about a third of its answers are
# expressions rather than integers ("\frac{2}{7}", "25-13\sqrt{2}").
#
# The MIT Integration Bee needs this more than either of them: an indefinite
# integral's answer is an expression in x, and there is rarely one canonical
# way to write one -- \frac{1}{3}(x^2-1)^{3/2} and \frac{(x^2-1)^{3/2}}{3} are
# the same antiderivative.
MATH_ANSWER_PREFIXES = ('HMMT', 'Naboj', 'MIT Integration Bee')


def uses_math_answers(category):
    """True when this category's answers should compare by value, not text."""
    if not category:
        return False
    return str(category).startswith(MATH_ANSWER_PREFIXES)


def normalize_answer(value):
    """Trim surrounding whitespace without changing answer contents."""
    if value is None:
        return ""
    return str(value).strip()


def answers_match(submitted, correct, case_insensitive=False, math=False):
    """True if ``submitted`` equals ``correct`` ignoring edge whitespace.

    With ``case_insensitive=True`` the comparison also folds case -- used for
    single-letter multiple-choice answers, where 'a' and 'A' mean the same
    choice. It is never enabled for free-text answers.

    With ``math=True`` an answer that is not textually identical gets a second
    look from ``services.math_answers``, which compares the two as numbers.
    That check can only ever turn a "no" into a "yes"; when it cannot parse
    either side it declines to answer and the string result stands.
    """
    left = normalize_answer(submitted)
    right = normalize_answer(correct)
    if case_insensitive:
        if left.casefold() == right.casefold():
            return True
    elif left == right:
        return True
    if math:
        # Imported here so that sympy stays an optional dependency: a site
        # without it keeps working, with math categories falling back to the
        # exact comparison above rather than failing every submission.
        try:
            from services.math_answers import math_answers_match
        except ImportError:
            return False
        verdict = math_answers_match(left, right)
        if verdict is not None:
            return verdict
    return False


def is_mcq_problem(problem_data):
    """True when this problem's answers are choice labels rather than free text.

    Never infer this from the answer's *value*: a free-text answer of "A" is
    case-sensitive like any other. Only an explicitly typed MCQ -- or a contest
    problem, which is always choice-style -- folds case.
    """
    return (
        bool(problem_data.get("mcq"))
        or problem_data.get("problem_type") == "mcq"
        or bool(problem_data.get("contest_problem"))
    )


def submission_is_correct(submitted, problem_data):
    """Grade one answer against a ``problems`` row.

    The single place that decides *how* a practice answer is compared, so that
    live submission and rejudge cannot drift apart. They previously did: rejudge
    compared with a raw SQL ``submitted = flag``, which is byte-exact, so every
    correct solver of a value-graded category (HMMT, Náboj, MIT Integration Bee)
    was marked wrong and had their points removed.

    ``problem_data`` is a row-like mapping; only ``flag``, ``category`` and the
    MCQ markers are read, so a caller rejudging against an edited answer can
    pass a copy with ``flag``/``category`` replaced.
    """
    return answers_match(
        submitted,
        problem_data["flag"],
        case_insensitive=is_mcq_problem(problem_data),
        math=uses_math_answers(problem_data.get("category")),
    )
