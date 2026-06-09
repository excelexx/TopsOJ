"""Contest scoring formulas.

Pure functions, no database or request state, so they can be unit-tested in
isolation. The orchestration that reads/writes scores lives in
helpers.update_dyn_score; the math lives here.
"""

import math

# AMC/AIME style defaults: a correct answer is worth 6 points, an unanswered
# (blank) question is worth 1.5 points, and a wrong answer scores nothing.
AMC_CORRECT_POINTS = 6.0
AMC_BLANK_POINTS = 1.5
AMC_WRONG_POINTS = 0.0
BLANK_CHOICE = "blank"


def dynamic_score(n_min, n_max, n_users, solves):
    """Point value of a dynamically-scored problem after ``solves`` solves.

    As more users solve a problem its value decays from ``n_max`` toward
    ``n_min`` along the CTFOJ curve, with ``n_users`` controlling how quickly
    the decay sets in. The result is clamped to the ``[n_min, n_max]`` range.

    The curve is only defined for ``n_max > n_min``; a misconfigured problem
    (equal or inverted bounds, which would otherwise raise a ``math`` domain
    error on every submission) degrades gracefully to the flat ``n_max`` value
    instead of taking down the submit handler.

    See:
        https://www.desmos.com/calculator/eifeir81wk
        https://github.com/jdabtieu/CTFOJ/issues/2
    """
    if n_max <= n_min:
        return n_max
    solves = max(solves, 0)
    d = 11 * math.log(n_max - n_min) + n_users
    value = math.ceil(math.e ** ((d - solves) / 11) + n_min)
    return max(min(value, n_max), n_min)


def amc_score(answers, answer_key, correct_points=AMC_CORRECT_POINTS,
              blank_points=AMC_BLANK_POINTS, wrong_points=AMC_WRONG_POINTS):
    """Score an AMC/AIME-style answer sheet.

    Args:
        answers: ordered iterable of the competitor's submitted choices. A
            falsy/``None`` entry or the literal ``"blank"`` sentinel counts as
            unanswered.
        answer_key: ordered iterable of the correct choices, aligned with
            ``answers`` by position. A ``None`` key entry can never be matched
            (so a blank submission is scored as blank, not "correct").
        correct_points/blank_points/wrong_points: point values for each outcome.

    Returns ``(total_score, results)`` where ``results`` is a list of
    ``"correct"``/``"blank"``/``"wrong"`` strings parallel to ``answers``. The
    per-question breakdown lets callers record submissions and solved rows
    without re-deriving correctness.
    """
    total = 0.0
    results = []
    for submitted, key in zip(answers, answer_key):
        choice = submitted if submitted else BLANK_CHOICE
        if choice == BLANK_CHOICE:
            total += blank_points
            results.append("blank")
        elif key is not None and choice == key:
            total += correct_points
            results.append("correct")
        else:
            total += wrong_points
            results.append("wrong")
    return total, results
