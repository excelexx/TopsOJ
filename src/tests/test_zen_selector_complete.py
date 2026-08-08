import random

from app.zen.selector import (
    Candidate,
    _build_candidates,
    _filter_by_tags,
    _normalize_tags,
    _resolve_mode_preferences,
    _resolve_streaks,
    _score_candidates,
    _weighted_choice,
    select_next_problem,
)


PROBLEMS = [
    {"id": "single", "tags": ["algebra"]},
    {"problem_id": "multi", "tags": ["algebra", "geometry"]},
    {"id": "other", "tags": ["number theory"]},
    {"tags": ["ignored"]},
]


def test_selector_empty_filtered_exploration_and_recent_reset():
    assert select_next_problem({}) is None
    assert select_next_problem({"problems": PROBLEMS, "include_tags": ["missing"]}) is None
    state = {
        "problems": PROBLEMS[:2],
        "recent_problem_ids": ["single", "multi"],
        "exploration_rate": 1,
        "random_seed": 3,
    }
    assert select_next_problem(state) in {"single", "multi"}


def test_selector_tag_filters_and_weighted_preferences_are_deterministic():
    state = {
        "problems": PROBLEMS,
        "include_tags": [" algebra ", ""],
        "exclude_tags": ["geometry"],
        "mode": "single",
        "exploration_rate": 0,
        "recent_tags": ["number theory"],
        "random_seed": 1,
    }
    assert select_next_problem(state) == "single"
    assert select_next_problem({
        "problems": PROBLEMS[:2], "mode": "multi", "streak_wrong": 2,
        "streak_correct": 4, "exploration_rate": 0, "random_seed": 2,
    }) in {"single", "multi"}


def test_selector_helpers_cover_streak_and_scoring_branches():
    assert _normalize_tags(None) == set()
    candidates = _build_candidates(PROBLEMS)
    assert [candidate.problem_id for candidate in candidates] == ["single", "multi", "other"]
    assert [c.problem_id for c in _filter_by_tags(candidates, {"algebra"}, {"geometry"})] == [
        "single"
    ]
    assert _resolve_streaks({"recent_results": [False, True, True]}) == (2, 0)
    assert _resolve_streaks({"recent_results": [True, False, False]}) == (0, 2)
    assert _resolve_streaks({"streak_correct": 1, "streak_wrong": 1}) == (1, 1)
    assert _resolve_mode_preferences("single", 0, 0) == (True, False)
    assert _resolve_mode_preferences("multi", 0, 0) == (False, True)
    assert _resolve_mode_preferences("auto", 3, 0) == (False, True)
    assert _resolve_mode_preferences("multi", 0, 2) == (True, False)

    weights = _score_candidates(candidates, True, False, {"algebra"})
    assert all(weight >= 0.01 for _, weight in weights)
    multi_weights = _score_candidates(candidates, False, True, {"algebra", "geometry"})
    assert len(multi_weights) == 3


def test_weighted_choice_handles_nonpositive_and_rounding_fallback():
    candidate = Candidate("p", ())
    assert _weighted_choice(random.Random(1), [(candidate, -1)]) == candidate

    class BeyondOne:
        def random(self):
            return 1.1

    choices = [(Candidate("first", ()), 1), (Candidate("last", ()), 1)]
    assert _weighted_choice(BeyondOne(), choices).problem_id == "last"
