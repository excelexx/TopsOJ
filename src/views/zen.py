import json
import os
import threading

from flask import Blueprint, render_template, request, session

from app.zen.selector import select_next_problem
from db import db
from helpers import (
    get_submission_lock_message,
    json_fail,
    json_success,
    read_file,
    record_problem_submission,
    verify_flag,
    zen_login_required,
)
import zen as zen_module

zen = Blueprint("zen", __name__)

ZEN_STATE = {}
ZEN_STATE_LOCK = threading.Lock()
DEFAULT_SETTINGS = {
    "category": None,
    "exclude_categories": [],
    "min_point": None,
    "max_point": None,
    "difficulty": None,
    "include_tags": [],
    "exclude_tags": [],
}
DEFAULT_ZEN_SETTINGS = {
    "focus_mode": True,
    "mute_notifications": False,
    "compact_layout": True,
    "reduce_motion": False,
    "eligible_only": True,
    "hide_solved": False,
    "difficulty": "all",
    "mode": "focus",
    "include_tags": [],
    "exclude_tags": [],
    "exploration": 50,
    "allow_images": True,
    "exclude_categories": [],
}
DIFFICULTY_POINT_RANGES = {
    "easy": (0, 200),
    "medium": (201, 500),
    "hard": (501, None),
}
MAX_SEEN = 200


def get_zen_token():
    token = (
        request.headers.get("X-Zen-Session-Token")
        or request.headers.get("X-Zen-Token")
        or request.args.get("token")
    )
    if token:
        return token if isinstance(token, str) and 1 <= len(token) <= 128 else None
    payload = request.get_json(silent=True) or {}
    return payload.get("session_token") or payload.get("token") or request.form.get("token")


def _safe_load_json(value):
    if not value:
        return None
    if isinstance(value, dict):
        return value
    if not isinstance(value, str):
        return None
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return None


def get_session_state():
    header_state = _safe_load_json(request.headers.get("X-Zen-Session-State"))
    if isinstance(header_state, dict):
        return header_state
    payload = request.get_json(silent=True) or {}
    return _safe_load_json(payload.get("session_state")) or {}


def normalize_settings(session_state):
    settings = session_state.get("settings", {}) if isinstance(session_state, dict) else {}
    merged = {**DEFAULT_ZEN_SETTINGS, **(settings if isinstance(settings, dict) else {})}
    difficulty = str(merged.get("difficulty") or "all").lower()
    merged["difficulty"] = difficulty if difficulty in {
        "all", "easy", "medium", "hard", "extreme"} else "all"
    merged["include_tags"] = _normalize_list(merged.get("include_tags"))
    merged["exclude_tags"] = _normalize_list(merged.get("exclude_tags"))
    merged["exclude_categories"] = _normalize_list(
        merged.get("exclude_categories"))
    merged["hide_solved"] = bool(merged.get("hide_solved"))
    merged["eligible_only"] = bool(merged.get("eligible_only"))
    merged["allow_images"] = bool(merged.get("allow_images"))
    return merged


def resolve_difficulty(point_value):
    if point_value is None:
        return "Unknown"
    for label, bounds in DIFFICULTY_POINT_RANGES.items():
        min_point, max_point = bounds
        if min_point is not None and point_value < min_point:
            continue
        if max_point is not None and point_value > max_point:
            continue
        return label.title()
    return "Unknown"


def resolve_difficulty_label(point_value):
    if point_value is None:
        return "unknown"
    for label, bounds in DIFFICULTY_POINT_RANGES.items():
        min_point, max_point = bounds
        if min_point is not None and point_value < min_point:
            continue
        if max_point is not None and point_value > max_point:
            continue
        return label
    return "unknown"


def _coerce_int(value):
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _normalize_list(value):
    if value is None:
        return []
    if isinstance(value, list):
        return [item.strip() for item in value[:100]
                if isinstance(item, str) and item.strip()][:100]
    if isinstance(value, str):
        loaded = _safe_load_json(value)
        if isinstance(loaded, list):
            return _normalize_list(loaded)
        return [item.strip()[:128] for item in value.split(",")[:100]
                if item.strip()]
    return []


def get_zen_payload():
    payload = request.get_json(silent=True)
    if payload is None:
        payload = request.form.to_dict()
    return payload or {}


def update_settings(state_settings, payload, session_state):
    incoming = {}
    if isinstance(payload, dict):
        payload_settings = payload.get("settings")
        if isinstance(payload_settings, str):
            payload_settings = _safe_load_json(payload_settings) or payload_settings
        if isinstance(payload_settings, dict):
            incoming.update(payload_settings)
        for key in DEFAULT_SETTINGS:
            if key in payload:
                incoming[key] = payload[key]
    if not incoming and isinstance(session_state, dict):
        session_settings = session_state.get("settings")
        if isinstance(session_settings, dict):
            incoming.update(session_settings)
    if "category" in incoming:
        state_settings["category"] = incoming.get("category")
    if "exclude_categories" in incoming:
        state_settings["exclude_categories"] = _normalize_list(incoming.get("exclude_categories"))
    if "min_point" in incoming:
        value = _coerce_int(incoming.get("min_point"))
        state_settings["min_point"] = max(0, min(value, 1000)) if value is not None else None
    if "max_point" in incoming:
        value = _coerce_int(incoming.get("max_point"))
        state_settings["max_point"] = max(0, min(value, 1000)) if value is not None else None
    if "difficulty" in incoming:
        difficulty = incoming.get("difficulty")
        normalized = str(difficulty).lower() if difficulty else "all"
        state_settings["difficulty"] = normalized if normalized in {
            "all", "easy", "medium", "hard", "extreme"} else "all"
    if "include_tags" in incoming:
        state_settings["include_tags"] = _normalize_list(incoming.get("include_tags"))
    if "exclude_tags" in incoming:
        state_settings["exclude_tags"] = _normalize_list(incoming.get("exclude_tags"))


def get_zen_state(token):
    with ZEN_STATE_LOCK:
        state = ZEN_STATE.get(token)
        if not state:
            state = {
                "seen": set(),
                "current": None,
                "settings": DEFAULT_SETTINGS.copy(),
            }
            ZEN_STATE[token] = state
    return state


def trim_seen(state):
    while len(state["seen"]) > MAX_SEEN:
        state["seen"].pop()


def _zen_pool_path():
    return os.path.join("metadata", "zen_pool.json")


def _get_item_id(item):
    if isinstance(item, dict):
        return item.get("problem_id") or item.get("id")
    if isinstance(item, str):
        return item
    return None


def _coerce_point_value(item):
    if not isinstance(item, dict):
        return None
    for key in ("point_value", "points", "point"):
        if key in item:
            try:
                return float(item[key]) if item[key] is not None else None
            except (TypeError, ValueError):
                return None
    return None


def _is_item_eligible(item):
    if not isinstance(item, dict):
        return True
    for key in ("eligible", "is_eligible", "eligible_only"):
        if key in item:
            return bool(item.get(key))
    return True


def _filter_pool_for_settings(pool, settings, solved_ids=None):
    filtered = []
    include_tags = set(settings.get("include_tags") or [])
    exclude_tags = set(settings.get("exclude_tags") or [])
    exclude_categories = set(settings.get("exclude_categories") or [])
    category = settings.get("category")
    min_point = settings.get("min_point")
    max_point = settings.get("max_point")
    difficulty = settings.get("difficulty")
    eligible_only = settings.get("eligible_only")

    for item in pool:
        item_id = _get_item_id(item)
        if not item_id:
            continue
        if solved_ids and item_id in solved_ids:
            continue
        if eligible_only and not _is_item_eligible(item):
            continue
        if category and isinstance(item, dict) and item.get("category") != category:
            continue
        if exclude_categories and isinstance(item, dict):
            if item.get("category") in exclude_categories:
                continue
        point_value = _coerce_point_value(item)
        if min_point is not None and point_value is not None and point_value < min_point:
            continue
        if max_point is not None and point_value is not None and point_value > max_point:
            continue
        if difficulty and difficulty != "all":
            bounds = DIFFICULTY_POINT_RANGES.get(difficulty)
            if bounds:
                min_bound, max_bound = bounds
                if point_value is None:
                    continue
                if min_bound is not None and point_value < min_bound:
                    continue
                if max_bound is not None and point_value > max_bound:
                    continue
        if include_tags or exclude_tags:
            if not isinstance(item, dict):
                continue
            item_tags = {str(tag) for tag in (item.get("tags") or []) if tag}
            if exclude_tags and item_tags.intersection(exclude_tags):
                continue
            if include_tags and not item_tags.intersection(include_tags):
                continue
        filtered.append(item)
    return filtered


def _build_selector_state(session_state, settings, pool, seen_ids):
    selector_state = {
        "problems": pool,
        "include_tags": settings.get("include_tags") or [],
        "exclude_tags": settings.get("exclude_tags") or [],
        "mode": settings.get("mode") or "auto",
        "exploration_rate": float(settings.get("exploration", 0)) / 100.0,
        "recent_problem_ids": seen_ids or [],
        "recent_tags": session_state.get("tags") or session_state.get("recent_tags") or [],
        "random_seed": session_state.get("random_seed"),
    }
    streaks = session_state.get("streaks")
    if isinstance(streaks, dict):
        if "correct" in streaks:
            selector_state["streak_correct"] = streaks.get("correct")
        if "wrong" in streaks:
            selector_state["streak_wrong"] = streaks.get("wrong")
    return selector_state


@zen.route("/zen")
@zen_login_required
def zen_home():
    user_id = session.get("user_id")
    onboarding_complete = False
    if user_id:
        onboarding_row = db.execute(
            "SELECT zen_onboarding_complete FROM users WHERE id=?",
            user_id,
        )
        if onboarding_row:
            onboarding_complete = bool(onboarding_row[0]["zen_onboarding_complete"])
    return render_template(
        "zen/zen.html",
        show_onboarding=not onboarding_complete,
        onboarding_complete=onboarding_complete,
    )


@zen.route("/zen/settings")
@zen_login_required
def zen_settings():
    return render_template("zen_settings.html")


@zen.route("/api/zen/onboarding", methods=["POST"])
def zen_onboarding():
    user_id = session.get("user_id")
    if not user_id:
        return json_fail("Login required", 401)
    payload = request.get_json(silent=True) or {}
    completed = bool(payload.get("completed"))
    db.execute(
        "UPDATE users SET zen_onboarding_complete=? WHERE id=?",
        int(completed),
        user_id,
    )
    return json_success({"completed": completed})


def resolve_problem_image(problem_id):
    metadata_root = os.path.join("metadata", "problems", problem_id)
    url_path = os.path.join(metadata_root, "image_url.txt")
    if os.path.exists(url_path):
        return read_file(url_path).strip() or None
    for ext in ("png", "jpg", "jpeg", "gif", "webp", "svg"):
        filename = f"image.{ext}"
        image_path = os.path.join(metadata_root, filename)
        if os.path.exists(image_path):
            return f"/metadata/problems/{problem_id}/{filename}"
    return None


@zen.route("/api/zen/next", methods=["GET", "POST"])
@zen_login_required
def zen_next():
    token = get_zen_token()
    if not token:
        return json_fail("Missing zen token", 400)
    state = get_zen_state(token)
    session_state = get_session_state()
    if not isinstance(session_state, dict):
        session_state = {}
    settings = normalize_settings(session_state)
    pool_path = _zen_pool_path()
    pool = zen_module.load_cached_eligible_pool(pool_path)
    if not pool:
        return json_fail("No problems available", 404)
    # The client persists its anti-repeat history under "recent_ids" (see
    # zen_session.js); fall back to the legacy "seen_ids" key and then to the
    # server-side in-memory set. Without reading "recent_ids" the client's
    # history was silently ignored and problems could repeat across reloads.
    seen_ids = list(
        session_state.get("recent_ids")
        or session_state.get("seen_ids")
        or state.get("seen")
        or [])
    if seen_ids and "seen_ids" not in session_state:
        session_state["seen_ids"] = list(seen_ids)
    solved_ids = None
    user_id = session.get("user_id")
    if settings.get("hide_solved") and user_id:
        solved_rows = db.execute(
            "SELECT problem_id FROM submissions WHERE user_id = :user_id AND correct = 1",
            user_id=user_id,
        )
        solved_ids = {row["problem_id"] for row in solved_rows}
    filtered_pool = _filter_pool_for_settings(pool, settings, solved_ids=solved_ids)
    selector_state = _build_selector_state(session_state, settings, filtered_pool, seen_ids)
    selected_id = select_next_problem(selector_state)
    if not selected_id:
        return json_fail("No problems available", 404)
    selected_item = next(
        (item for item in filtered_pool if _get_item_id(item) == selected_id),
        None,
    )
    if not selected_item:
        return json_fail("No problems available", 404)
    selection, updated_state = zen_module.select_zen_item(
        [selected_item],
        session_state,
        anti_repeat=True,
    )
    if not selection:
        return json_fail("No problems available", 404)
    if isinstance(updated_state, dict):
        state["seen"] = set(updated_state.get("seen_ids", state["seen"]))
    state["current"] = selected_id
    state["seen"].add(selected_id)
    trim_seen(state)
    problem_rows = db.execute(
        "SELECT id, name, point_value, category FROM problems "
        "WHERE id = :pid AND draft = 0 AND private = 0 "
        "AND COALESCE(contest_problem, 0) = 0",
        pid=selected_id,
    )
    if not problem_rows:
        return json_fail("Problem not available", 404)
    problem = problem_rows[0]
    description_html_path = os.path.join("metadata", "problems", selected_id, "description.html")
    description_md_path = os.path.join("metadata", "problems", selected_id, "description.md")
    description = ""
    if os.path.exists(description_html_path):
        description = read_file(description_html_path)
    elif os.path.exists(description_md_path):
        description = read_file(description_md_path)
    description_html = description
    payload = {
        "problem_id": selected_id,
        "name": problem["name"],
        "point_value": problem["point_value"],
        "category": problem["category"],
        "difficulty": resolve_difficulty(problem["point_value"]),
        "description": description,
        "description_html": description_html,
        "settings": settings,
    }
    image_url = resolve_problem_image(selected_id)
    if image_url:
        payload["image_url"] = image_url
    return json_success(payload)


@zen.route("/api/zen/submit", methods=["POST"])
@zen_login_required
def zen_submit():
    token = get_zen_token()
    if not token:
        return json_fail("Missing zen token", 400)
    state = get_zen_state(token)
    payload = get_zen_payload()
    session_state = get_session_state()
    update_settings(state["settings"], payload, session_state)
    state["last_filters"] = {
        "include_tags": state["settings"].get("include_tags"),
        "exclude_tags": state["settings"].get("exclude_tags"),
        "exclude_categories": state["settings"].get("exclude_categories"),
        "min_point": state["settings"].get("min_point"),
        "max_point": state["settings"].get("max_point"),
        "difficulty": state["settings"].get("difficulty"),
    }
    problem_id = payload.get("problem_id") or state.get("current")
    ans = payload.get("answer") or payload.get("flag") or payload.get("submitted")
    if not problem_id:
        return json_fail("Missing problem id", 400)
    if not session.get("user_id"):
        return json_fail("You must be logged in to submit an answer", 401)
    if not ans or not verify_flag(ans):
        return json_fail("Invalid answer", 400)
    data = db.execute(
        "SELECT * FROM problems WHERE id = :pid "
        "AND COALESCE(contest_problem, 0) = 0",
        pid=problem_id,
    )
    if len(data) != 1 or data[0]["draft"] or data[0]["private"]:
        return json_fail("Problem not available", 404)
    correct, locked, returned = record_problem_submission(
        data,
        session["user_id"],
        problem_id,
        ans,
        zen=True,
    )
    if locked:
        return json_fail(get_submission_lock_message(returned), 429)
    return json_success({
        "problem_id": problem_id,
        "correct": correct,
        "points_awarded": returned.get("points_awarded", 0),
    })
