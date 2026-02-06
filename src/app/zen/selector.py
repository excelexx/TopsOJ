"""Prize selector for Zen sessions.

The selector expects a ``session_state`` dictionary and returns the next
``problem_id`` only. The structure is flexible but should include:

- problems: list[dict] with keys ``id`` or ``problem_id`` and ``tags``.
- include_tags: optional list[str] tags to include (any match).
- exclude_tags: optional list[str] tags to exclude.
- mode: "single", "multi", or "auto" (default).
- exploration_rate: float in [0, 1], default 0.25.
- recent_problem_ids: optional list of recently served problem ids.
- recent_results: optional list[bool] newest-last for streak detection.
- streak_correct / streak_wrong: optional explicit streak counts.
- random_seed: optional seed for deterministic selection.
"""
from __future__ import annotations

from dataclasses import dataclass
import random
from typing import Iterable, Mapping, Sequence


@dataclass(frozen=True)
class Candidate:
    problem_id: str
    tags: tuple[str, ...]


def select_next_problem(session_state: Mapping) -> str | None:
    """Return the next problem_id from the provided session_state."""
    problems = session_state.get("problems") or []
    if not problems:
        return None

    include_tags = _normalize_tags(session_state.get("include_tags"))
    exclude_tags = _normalize_tags(session_state.get("exclude_tags"))
    mode = str(session_state.get("mode") or "auto").lower()
    exploration_rate = float(session_state.get("exploration_rate", 0.25))
    random_seed = session_state.get("random_seed")

    rng = random.Random(random_seed)

    candidates = _build_candidates(problems)
    candidates = _filter_by_tags(candidates, include_tags, exclude_tags)
    if not candidates:
        return None

    recent_problem_ids = set(session_state.get("recent_problem_ids") or [])
    available = [c for c in candidates if c.problem_id not in recent_problem_ids]
    if not available:
        available = candidates

    streak_correct, streak_wrong = _resolve_streaks(session_state)
    prefer_single, prefer_multi = _resolve_mode_preferences(
        mode, streak_correct, streak_wrong
    )

    recent_tags = _normalize_tags(session_state.get("recent_tags"))

    if rng.random() < exploration_rate:
        return rng.choice(available).problem_id

    weighted = _score_candidates(
        available, prefer_single, prefer_multi, recent_tags
    )
    return _weighted_choice(rng, weighted).problem_id


def _normalize_tags(value: Iterable[str] | None) -> set[str]:
    if not value:
        return set()
    return {str(tag).strip() for tag in value if str(tag).strip()}


def _build_candidates(problems: Sequence[Mapping]) -> list[Candidate]:
    candidates: list[Candidate] = []
    for problem in problems:
        problem_id = problem.get("problem_id") or problem.get("id")
        if problem_id is None:
            continue
        tags = tuple(str(tag) for tag in (problem.get("tags") or []) if tag)
        candidates.append(Candidate(problem_id=str(problem_id), tags=tags))
    return candidates


def _filter_by_tags(
    candidates: Sequence[Candidate],
    include_tags: set[str],
    exclude_tags: set[str],
) -> list[Candidate]:
    filtered: list[Candidate] = []
    for candidate in candidates:
        tag_set = set(candidate.tags)
        if exclude_tags and tag_set.intersection(exclude_tags):
            continue
        if include_tags and not tag_set.intersection(include_tags):
            continue
        filtered.append(candidate)
    return filtered


def _resolve_streaks(session_state: Mapping) -> tuple[int, int]:
    streak_correct = session_state.get("streak_correct")
    streak_wrong = session_state.get("streak_wrong")
    if streak_correct is None or streak_wrong is None:
        recent_results = session_state.get("recent_results") or []
        streak_correct = 0
        streak_wrong = 0
        for result in reversed(recent_results):
            if result:
                if streak_wrong:
                    break
                streak_correct += 1
            else:
                if streak_correct:
                    break
                streak_wrong += 1
    return int(streak_correct or 0), int(streak_wrong or 0)


def _resolve_mode_preferences(
    mode: str, streak_correct: int, streak_wrong: int
) -> tuple[bool, bool]:
    prefer_single = False
    prefer_multi = False

    if mode == "single":
        prefer_single = True
    elif mode == "multi":
        prefer_multi = True

    if streak_wrong >= 2:
        prefer_single = True
        prefer_multi = False
    elif streak_correct >= 3:
        prefer_multi = True
    return prefer_single, prefer_multi


def _score_candidates(
    candidates: Sequence[Candidate],
    prefer_single: bool,
    prefer_multi: bool,
    recent_tags: set[str],
) -> list[tuple[Candidate, float]]:
    weighted: list[tuple[Candidate, float]] = []
    for candidate in candidates:
        tag_set = set(candidate.tags)
        score = 1.0

        if prefer_single:
            score *= 1.4 if len(tag_set) == 1 else 0.7
        if prefer_multi:
            score *= 1.4 if len(tag_set) > 1 else 0.7

        if recent_tags:
            overlap = len(tag_set.intersection(recent_tags))
            if overlap == len(tag_set) and overlap > 0:
                score *= 0.5
            elif overlap:
                score *= 1 / (1 + overlap)
            else:
                score *= 1.2

        weighted.append((candidate, max(score, 0.01)))
    return weighted


def _weighted_choice(rng: random.Random, weighted: Sequence[tuple[Candidate, float]]) -> Candidate:
    total = sum(weight for _, weight in weighted)
    if total <= 0:
        return weighted[0][0]
    target = rng.random() * total
    cumulative = 0.0
    for candidate, weight in weighted:
        cumulative += weight
        if cumulative >= target:
            return candidate
    return weighted[-1][0]
