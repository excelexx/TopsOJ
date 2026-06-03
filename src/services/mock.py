"""Saving a completed math-gym mock.

The view used to issue a flag/point lookup and a solved-check per correct
problem (plus a points UPDATE per newly-solved one) -- O(n) round-trips that
also crashed mid-loop on a missing/stale problem id, leaving a half-saved mock.

This module holds the pure decision logic: given what the user got correct and
wrong (with their submitted answers), the problems' flags/points, and which the
user has already solved, it computes exactly what to record. The view feeds it
two batched reads and applies the result atomically. Being pure, it is
exhaustively unit-tested.
"""

from collections import namedtuple

# submissions:  list of (problem_id, correct (1/0), submitted) to insert.
# newly_solved: problem ids to add to problem_solved (each at most once).
# points_delta: total point_value to add to the user's total.
MockSavePlan = namedtuple("MockSavePlan", ["submissions", "newly_solved", "points_delta"])

# Sentinel the client sends for a question it left blank (in the "wrong" bucket).
NO_ANSWER = "no-answer"


def plan_mock_save(correct_ids, wrong_ids, pid_to_user_answers, problem_info,
                   already_solved):
    """Compute the database effects of saving a completed mock.

    Args:
        correct_ids: problem ids answered correctly, in display order.
        wrong_ids: problem ids answered incorrectly.
        pid_to_user_answers: {problem_id: submitted_answer}; ``NO_ANSWER`` marks
            a blank that must not be recorded.
        problem_info: {problem_id: {"flag": str, "point_value": int}} for the
            correct ids. Ids absent here (e.g. a since-removed problem) are
            skipped rather than raising.
        already_solved: iterable of problem ids the user has already solved.

    Returns a ``MockSavePlan``. Correct submissions come first (in order),
    storing the canonical flag; wrong submissions follow, storing the user's
    answer. A correct id only awards points/marks solved the first time it is
    seen and only if not already solved.
    """
    submissions = []
    newly_solved = []
    points_delta = 0
    solved = set(already_solved)

    for pid in correct_ids:
        info = problem_info.get(pid)
        if info is None:
            continue
        submissions.append((pid, 1, info["flag"]))
        if pid not in solved:
            solved.add(pid)
            newly_solved.append(pid)
            points_delta += info["point_value"]

    for pid in wrong_ids:
        answer = pid_to_user_answers.get(pid)
        if answer is None or answer == NO_ANSWER:
            continue
        submissions.append((pid, 0, answer))

    return MockSavePlan(submissions, newly_solved, points_delta)
