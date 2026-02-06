import json
import os
import random
from typing import Any, Dict, List, Optional, Tuple

_POOL_CACHE: Dict[str, Any] = {
    "path": None,
    "mtime": None,
    "pool": None,
}


def load_cached_eligible_pool(pool_path: Optional[str]) -> List[Any]:
    if not pool_path:
        return []
    if not os.path.exists(pool_path):
        return []
    mtime = os.path.getmtime(pool_path)
    if _POOL_CACHE["path"] == pool_path and _POOL_CACHE["mtime"] == mtime:
        return _POOL_CACHE["pool"] or []
    with open(pool_path, "r", encoding="utf-8") as handle:
        pool = json.load(handle)
    if not isinstance(pool, list):
        pool = []
    _POOL_CACHE.update({"path": pool_path, "mtime": mtime, "pool": pool})
    return pool


def select_zen_item(
    pool: List[Any],
    session_state: Optional[Dict[str, Any]],
    anti_repeat: bool = True,
) -> Tuple[Optional[Any], Dict[str, Any]]:
    if session_state is None:
        session_state = {}
    seen_ids = session_state.get("seen_ids", [])
    seen_set = set(seen_ids) if anti_repeat else set()
    candidates = [item for item in pool if _get_item_id(item) not in seen_set]
    if anti_repeat and not candidates:
        seen_set = set()
        candidates = list(pool)
    if not candidates:
        return None, session_state
    selection = random.choice(candidates)
    selected_id = _get_item_id(selection)
    if anti_repeat and selected_id:
        seen_set.add(selected_id)
        session_state["seen_ids"] = list(seen_set)
    return selection, session_state


def resolve_statement_path(item: Any, fallback_root: str) -> Optional[str]:
    if isinstance(item, dict):
        path = item.get("statement_path") or item.get("statement_file")
        if path:
            return path
    item_id = _get_item_id(item)
    if not item_id:
        return None
    return os.path.join(fallback_root, item_id, "description.html")


def _get_item_id(item: Any) -> Optional[str]:
    if isinstance(item, dict):
        return item.get("problem_id") or item.get("id")
    if isinstance(item, str):
        return item
    return None
