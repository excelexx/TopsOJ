"""Exhaustive unit tests for services.mock (plan_mock_save + ordered_answers)."""

from services.mock import plan_mock_save, ordered_answers, NO_ANSWER

INFO = {
    "p1": {"flag": "A", "point_value": 6},
    "p2": {"flag": "42", "point_value": 6},
    "p3": {"flag": "C", "point_value": 6},
}


def plan(correct=(), wrong=(), answers=None, info=None, solved=()):
    return plan_mock_save(list(correct), list(wrong), answers or {},
                          INFO if info is None else info, set(solved))


def test_correct_records_submission_solve_and_points():
    p = plan(correct=["p1", "p2"])
    assert p.submissions == [("p1", 1, "A"), ("p2", 1, "42")]
    assert p.newly_solved == ["p1", "p2"]
    assert p.points_delta == 12


def test_already_solved_records_submission_but_no_points():
    p = plan(correct=["p1", "p2"], solved={"p1"})
    assert p.submissions == [("p1", 1, "A"), ("p2", 1, "42")]
    assert p.newly_solved == ["p2"]          # p1 already solved
    assert p.points_delta == 6               # only p2


def test_wrong_records_user_answer():
    p = plan(wrong=["p3"], answers={"p3": "B"})
    assert p.submissions == [("p3", 0, "B")]
    assert p.newly_solved == []
    assert p.points_delta == 0


def test_blank_no_answer_is_skipped():
    p = plan(wrong=["p3"], answers={"p3": NO_ANSWER})
    assert p.submissions == []


def test_wrong_pid_missing_from_answers_is_skipped():
    # Previously raised KeyError; now skipped.
    p = plan(wrong=["p3"], answers={})
    assert p.submissions == []


def test_stale_correct_pid_is_skipped_not_crash():
    # 'pX' is not in problem_info (e.g. a removed problem) -> skipped.
    p = plan(correct=["p1", "pX"])
    assert p.submissions == [("p1", 1, "A")]
    assert p.newly_solved == ["p1"]
    assert p.points_delta == 6


def test_duplicate_correct_pid_double_submits_single_solve():
    p = plan(correct=["p1", "p1"])
    assert p.submissions == [("p1", 1, "A"), ("p1", 1, "A")]  # both recorded
    assert p.newly_solved == ["p1"]                            # solved once
    assert p.points_delta == 6                                 # points once


def test_correct_submissions_precede_wrong():
    p = plan(correct=["p1"], wrong=["p3"], answers={"p3": "B"})
    assert p.submissions == [("p1", 1, "A"), ("p3", 0, "B")]


def test_empty_inputs_produce_empty_plan():
    p = plan()
    assert p.submissions == []
    assert p.newly_solved == []
    assert p.points_delta == 0


def test_points_delta_sums_distinct_newly_solved():
    info = {
        "p1": {"flag": "A", "point_value": 6},
        "p2": {"flag": "B", "point_value": 7},
    }
    p = plan(correct=["p1", "p2"], info=info)
    assert p.points_delta == 13


def test_mixed_realistic_scenario():
    answers = {"p2": "wrong1", "p3": NO_ANSWER}
    p = plan(correct=["p1"], wrong=["p2", "p3"], answers=answers, solved=set())
    assert p.submissions == [("p1", 1, "A"), ("p2", 0, "wrong1")]
    assert p.newly_solved == ["p1"]
    assert p.points_delta == 6


# --- ordered_answers: aligns the answer key to pids regardless of row order ---

def test_ordered_answers_realigns_db_row_order():
    pids = ["p01", "p02", "p03"]
    # rows come back in arbitrary (rowid) order, as SQLite's IN returns them
    rows = [{"id": "p03", "flag": "C"},
            {"id": "p01", "flag": "A"},
            {"id": "p02", "flag": "B"}]
    assert ordered_answers(rows, pids) == ["A", "B", "C"]


def test_ordered_answers_preserves_pids_order_exactly():
    pids = ["b", "a", "c"]
    rows = [{"id": "a", "flag": "1"}, {"id": "b", "flag": "2"}, {"id": "c", "flag": "3"}]
    assert ordered_answers(rows, pids) == ["2", "1", "3"]


def test_ordered_answers_missing_id_yields_blank_without_shifting():
    pids = ["p1", "pMISSING", "p3"]
    rows = [{"id": "p1", "flag": "X"}, {"id": "p3", "flag": "Z"}]
    assert ordered_answers(rows, pids) == ["X", "", "Z"]


def test_ordered_answers_empty():
    assert ordered_answers([], []) == []
    assert ordered_answers([], ["p1"]) == [""]


def test_ordered_answers_repeated_pid():
    pids = ["p1", "p1"]
    rows = [{"id": "p1", "flag": "A"}]
    assert ordered_answers(rows, pids) == ["A", "A"]
