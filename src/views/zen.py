import json
import os
import threading

from flask import Blueprint, render_template, request, session

from application import csrf
from db import db
from helpers import json_fail, json_success, read_file, verify_flag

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
MAX_SEEN_FILTER = 50


def get_zen_token():
    token = (
        request.headers.get("X-Zen-Session-Token")
        or request.headers.get("X-Zen-Token")
        or request.args.get("token")
    )
    if token:
        return token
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
    merged["difficulty"] = str(merged.get("difficulty") or "all").lower()
    merged["include_tags"] = merged.get("include_tags") or []
    merged["exclude_tags"] = merged.get("exclude_tags") or []
    merged["exclude_categories"] = merged.get("exclude_categories") or []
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
        return value
    if isinstance(value, str):
        loaded = _safe_load_json(value)
        if isinstance(loaded, list):
            return loaded
        return [item.strip() for item in value.split(",") if item.strip()]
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
        state_settings["min_point"] = _coerce_int(incoming.get("min_point"))
    if "max_point" in incoming:
        state_settings["max_point"] = _coerce_int(incoming.get("max_point"))
    if "difficulty" in incoming:
        difficulty = incoming.get("difficulty")
        state_settings["difficulty"] = str(difficulty).lower() if difficulty else None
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


def build_problem_query(settings, seen, user_id=None):
    sql = ("SELECT p.id, p.name, p.point_value, p.category FROM problems p "
           "WHERE p.draft = 0 AND p.private = 0")
    params = {}
    if settings.get("category"):
        sql += " AND p.category = :category"
        params["category"] = settings["category"]
    if settings.get("min_point") is not None:
        sql += " AND p.point_value >= :min_point"
        params["min_point"] = settings["min_point"]
    if settings.get("max_point") is not None:
        sql += " AND p.point_value <= :max_point"
        params["max_point"] = settings["max_point"]
    difficulty = settings.get("difficulty")
    if difficulty and difficulty != "all":
        bounds = DIFFICULTY_POINT_RANGES.get(difficulty)
        if bounds:
            min_point, max_point = bounds
            if min_point is not None:
                sql += " AND p.point_value >= :difficulty_min"
                params["difficulty_min"] = min_point
            if max_point is not None:
                sql += " AND p.point_value <= :difficulty_max"
                params["difficulty_max"] = max_point
    exclude_categories = settings.get("exclude_categories") or []
    if exclude_categories:
        placeholders = []
        for idx, category in enumerate(exclude_categories):
            key = f"exclude_category_{idx}"
            placeholders.append(f":{key}")
            params[key] = category
        sql += f" AND p.category NOT IN ({', '.join(placeholders)})"
    include_tags = settings.get("include_tags") or []
    if include_tags:
        placeholders = []
        for idx, tag in enumerate(include_tags):
            key = f"include_tag_{idx}"
            placeholders.append(f":{key}")
            params[key] = tag
        sql += (
            " AND p.id IN (SELECT pt.problem_id FROM problem_tags pt "
            "JOIN tags t ON t.id = pt.tag_id "
            f"WHERE t.name IN ({', '.join(placeholders)}) "
            "GROUP BY pt.problem_id "
            "HAVING COUNT(DISTINCT t.name) = :include_tag_count)"
        )
        params["include_tag_count"] = len(include_tags)
    exclude_tags = settings.get("exclude_tags") or []
    if exclude_tags:
        placeholders = []
        for idx, tag in enumerate(exclude_tags):
            key = f"exclude_tag_{idx}"
            placeholders.append(f":{key}")
            params[key] = tag
        sql += (
            " AND p.id NOT IN (SELECT pt.problem_id FROM problem_tags pt "
            "JOIN tags t ON t.id = pt.tag_id "
            f"WHERE t.name IN ({', '.join(placeholders)}))"
        )
    if settings.get("hide_solved") and user_id:
        sql += (
            " AND p.id NOT IN (SELECT problem_id FROM submissions "
            "WHERE user_id = :solved_user AND correct = 1)"
        )
        params["solved_user"] = user_id
    if seen:
        placeholders = []
        for idx, pid in enumerate(seen):
            key = f"seen_{idx}"
            placeholders.append(f":{key}")
            params[key] = pid
        sql += f" AND p.id NOT IN ({', '.join(placeholders)})"
    sql += " ORDER BY RANDOM() LIMIT 1"
    return sql, params


def fetch_problem(settings, state, user_id=None):
    seen_list = list(state["seen"])[:MAX_SEEN_FILTER]
    sql, params = build_problem_query(settings, seen_list, user_id=user_id)
    data = db.execute(sql, **params)
    if not data and seen_list:
        state["seen"].clear()
        sql, params = build_problem_query(settings, [], user_id=user_id)
        data = db.execute(sql, **params)
    return data[0] if data else None


@zen.route("/zen")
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
def zen_next():
    token = get_zen_token()
    if not token:
        return json_fail("Missing zen token", 400)
    state = get_zen_state(token)
    session_state = get_session_state()
    settings = normalize_settings(session_state)
    user_id = session.get("user_id")
    problem = fetch_problem(settings, state, user_id=user_id)
    if not problem:
        return json_fail("No problems available", 404)
    problem_id = problem["id"]
    state["current"] = problem_id
    state["seen"].add(problem_id)
    trim_seen(state)
    description_html_path = os.path.join("metadata", "problems", problem_id, "description.html")
    description_md_path = os.path.join("metadata", "problems", problem_id, "description.md")
    description_html = ""
    description = ""
    if os.path.exists(description_html_path):
        description_html = read_file(description_html_path)
    if os.path.exists(description_md_path):
        description = read_file(description_md_path)
    image_url = resolve_problem_image(problem_id)
    payload = {
        "problem_id": problem_id,
        "name": problem["name"],
        "point_value": problem["point_value"],
        "category": problem["category"],
        "difficulty": resolve_difficulty(problem["point_value"]),
        "description": description,
        "description_html": description_html,
        "settings": settings,
    }
    if image_url:
        payload["image_url"] = image_url
    return json_success(payload)


@zen.route("/api/zen/submit", methods=["POST"])
@csrf.exempt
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
    if not ans or not verify_flag(ans):
        return json_fail("Invalid answer", 400)
    data = db.execute(
        "SELECT flag, draft, private FROM problems WHERE id = :pid",
        pid=problem_id,
    )
    if len(data) != 1 or data[0]["draft"] or data[0]["private"]:
        return json_fail("Problem not available", 404)
    correct = ans == data[0]["flag"]
    db.execute(
        ("INSERT INTO submissions (date, user_id, problem_id, correct, submitted, mobile) "
         "VALUES (datetime('now'), :user_id, :problem_id, :correct, :submitted, :mobile)"),
        user_id=session.get("user_id"),
        problem_id=problem_id,
        correct=correct,
        submitted=ans,
        mobile=False,
    )
    return json_success({"problem_id": problem_id, "correct": correct})
