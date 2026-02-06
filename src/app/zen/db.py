"""Data access helpers for tag and problem metadata."""

from __future__ import annotations

from collections import defaultdict
from threading import Lock
from typing import Dict, Iterable, List, Optional

from db import db as default_db

_TagProblemMap = Dict[str, List[str]]
_ProblemTagsMap = Dict[str, List[str]]

_tag_problem_map: Optional[_TagProblemMap] = None
_problem_tags_map: Optional[_ProblemTagsMap] = None
_cache_lock = Lock()


def get_tag_id_by_name(tag_name: str, *, connection=default_db) -> Optional[int]:
    """Return tag ID for a given tag name."""
    rows = connection.execute("SELECT id FROM tags WHERE name = :name", name=tag_name)
    return rows[0]["id"] if rows else None


def list_canonical_tags(*, connection=default_db) -> List[dict]:
    """List canonical tags.

    Notes:
        The current schema only inserts tag names, so canonical tags are the
        contents of the `tags` table.
    """
    return connection.execute("SELECT id, name FROM tags ORDER BY name")


def fetch_problem_tags_join(*, connection=default_db) -> List[dict]:
    """Return problem/tag join rows."""
    return connection.execute(
        "SELECT pt.problem_id, t.id AS tag_id, t.name AS tag_name "
        "FROM problem_tags pt "
        "JOIN tags t ON t.id = pt.tag_id"
    )


def fetch_problem_metadata(*, connection=default_db) -> List[dict]:
    """Return problem metadata rows."""
    return connection.execute("SELECT * FROM problems")


def _build_tag_problem_map(rows: Iterable[dict]) -> _TagProblemMap:
    mapping: Dict[str, List[str]] = defaultdict(list)
    for row in rows:
        mapping[row["tag_name"]].append(row["problem_id"])
    return dict(mapping)


def _build_problem_tags_map(rows: Iterable[dict]) -> _ProblemTagsMap:
    mapping: Dict[str, List[str]] = defaultdict(list)
    for row in rows:
        mapping[row["problem_id"]].append(row["tag_name"])
    return dict(mapping)


def warm_tag_problem_cache(*, connection=default_db) -> None:
    """Build cached tag→problem and problem→tags maps."""
    global _tag_problem_map, _problem_tags_map
    rows = fetch_problem_tags_join(connection=connection)
    _tag_problem_map = _build_tag_problem_map(rows)
    _problem_tags_map = _build_problem_tags_map(rows)


def get_cached_tag_problem_map(*, connection=default_db) -> _TagProblemMap:
    """Fetch cached tag→problem map, building it on first request."""
    global _tag_problem_map
    if _tag_problem_map is None:
        with _cache_lock:
            if _tag_problem_map is None:
                warm_tag_problem_cache(connection=connection)
    return _tag_problem_map or {}


def get_cached_problem_tags_map(*, connection=default_db) -> _ProblemTagsMap:
    """Fetch cached problem→tags map, building it on first request."""
    global _problem_tags_map
    if _problem_tags_map is None:
        with _cache_lock:
            if _problem_tags_map is None:
                warm_tag_problem_cache(connection=connection)
    return _problem_tags_map or {}
