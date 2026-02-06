from flask import Blueprint, render_template, request, session
import json
import os
import threading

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
    payload = get_zen_payload()
    return payload.get("session_token") or payload.get("token")


def get_zen_payload():
    payload = request.get_json(silent=True)
    if payload is None:
        payload = request.form.to_dict()
    return payload or {}


def get_session_state():
    raw_state = request.headers.get("X-Zen-Session-State")
    if not raw_state:
        return {}
    try:
        return json.loads(raw_state) or {}
    except json.JSONDecodeError:
        return {}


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


def normalize_list(value):
    if not value:
        return []
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    if isinstance(value, str):
        return [item.strip() for item in value.split(",") if item.strip()]
    return [str(value).strip()]


def parse_int(value):
    if value is None:
        return None
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        value = value.strip()
        if not value:
            return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def update_settings(settings, payload, session_state=None):
    session_state = session_state or {}
    if "category" in payload:
        settings["category"] = payload.get("category") or None

    if "exclude_categories" in payload:
        settings["exclude_categories"] = normalize_list(payload.get("exclude_categories"))
    elif "exclude_categories" in session_state:
        settings["exclude_categories"] = normalize_list(session_state.get("exclude_categories"))

    min_point = payload.get("min_point", payload.get("min_point_value"))
    max_point = payload.get("max_point", payload.get("max_point_value"))
    if min_point is not None:
        settings["min_point"] = parse_int(min_point)
    if max_point is not None:
        settings["max_point"] = parse_int(max_point)

    if "difficulty" in payload:
        settings["difficulty"] = payload.get("difficulty") or None
    elif "difficulty" in session_state:
        settings["difficulty"] = session_state.get("difficulty")

    if "include_tags" in payload:
        settings["include_tags"] = normalize_list(payload.get("include_tags"))
    elif "include_tags" in session_state:
        settings["include_tags"] = normalize_list(session_state.get("include_tags"))

    if "exclude_tags" in payload:
        settings["exclude_tags"] = normalize_list(payload.get("exclude_tags"))
    elif "exclude_tags" in session_state:
        settings["exclude_tags"] = normalize_list(session_state.get("exclude_tags"))

    return settings


def resolve_point_range(settings):
    min_point = settings.get("min_point")
    max_point = settings.get("max_point")
    if min_point is not None or max_point is not None:
        return min_point, max_point

    difficulty = settings.get("difficulty")
    if not difficulty:
        return None, None
    difficulty = str(difficulty).strip().lower()
    mapping = {
        "easy": (0, 200),
        "medium": (201, 400),
        "hard": (401, None),
    }
    return mapping.get(difficulty, (None, None))


def resolve_difficulty_label(point_value):
    if point_value is None:
        return None
    if point_value <= 200:
        return "Easy"
    if point_value <= 400:
        return "Medium"
    return "Hard"


def build_problem_query(settings, seen):
    sql = (
        "SELECT p.id, p.name, p.point_value, p.category "
        "FROM problems p WHERE p.draft = 0 AND p.private = 0"
    )
    params = {}
    if settings.get("category"):
        sql += " AND p.category = :category"
        params["category"] = settings["category"]
    exclude_categories = normalize_list(settings.get("exclude_categories"))
    if exclude_categories:
        placeholders = []
        for idx, category in enumerate(exclude_categories):
            key = f"exclude_category_{idx}"
            placeholders.append(f":{key}")
            params[key] = category
        sql += f" AND p.category NOT IN ({', '.join(placeholders)})"
    min_point, max_point = resolve_point_range(settings)
    if min_point is not None:
        sql += " AND p.point_value >= :min_point"
        params["min_point"] = min_point
    if max_point is not None:
        sql += " AND p.point_value <= :max_point"
        params["max_point"] = max_point
    include_tags = normalize_list(settings.get("include_tags"))
    if include_tags:
        placeholders = []
        for idx, tag in enumerate(include_tags):
            key = f"include_tag_{idx}"
            placeholders.append(f":{key}")
            params[key] = tag
        sql += (
            " AND EXISTS ("
            "SELECT 1 FROM problem_tags pt "
            "JOIN tags t ON t.id = pt.tag_id "
            "WHERE pt.problem_id = p.id "
            f"AND t.name IN ({', '.join(placeholders)})"
            ")"
        )
    exclude_tags = normalize_list(settings.get("exclude_tags"))
    if exclude_tags:
        placeholders = []
        for idx, tag in enumerate(exclude_tags):
            key = f"exclude_tag_{idx}"
            placeholders.append(f":{key}")
            params[key] = tag
        sql += (
            " AND NOT EXISTS ("
            "SELECT 1 FROM problem_tags pt "
            "JOIN tags t ON t.id = pt.tag_id "
            "WHERE pt.problem_id = p.id "
            f"AND t.name IN ({', '.join(placeholders)})"
            ")"
        )
    if seen:
        placeholders = []
        for idx, pid in enumerate(seen):
            key = f"seen_{idx}"
            placeholders.append(f":{key}")
            params[key] = pid
        sql += f" AND p.id NOT IN ({', '.join(placeholders)})"
    sql += " ORDER BY RANDOM() LIMIT 1"
    return sql, params


def fetch_problem(settings, state):
    seen_list = list(state["seen"])[:MAX_SEEN_FILTER]
    sql, params = build_problem_query(settings, seen_list)
    data = db.execute(sql, **params)
    if not data and seen_list:
        state["seen"].clear()
        sql, params = build_problem_query(settings, [])
        data = db.execute(sql, **params)
    return data[0] if data else None


@zen.route("/zen")
def zen_home():
    return render_template("zen/zen.html")


@zen.route("/zen/settings")
def zen_settings():
    token = get_zen_token()
    settings = DEFAULT_SETTINGS.copy()
    if token:
        settings = get_zen_state(token)["settings"]
    return render_template("zen/settings.html", settings=settings)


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
    settings = state["settings"]
    payload = get_zen_payload()
    session_state = get_session_state()
    update_settings(settings, payload, session_state)
    state["last_filters"] = {
        "include_tags": settings.get("include_tags"),
        "exclude_tags": settings.get("exclude_tags"),
        "exclude_categories": settings.get("exclude_categories"),
        "min_point": settings.get("min_point"),
        "max_point": settings.get("max_point"),
        "difficulty": settings.get("difficulty"),
    }
    problem = fetch_problem(settings, state)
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
    difficulty = resolve_difficulty_label(problem["point_value"])
    image_url = resolve_problem_image(problem_id)
    return json_success({
        "problem_id": problem_id,
        "name": problem["name"],
        "point_value": problem["point_value"],
        "category": problem["category"],
        "difficulty": difficulty,
        "level": problem["point_value"],
        "description_html": description_html,
        "description": description,
        "image_url": image_url,
    })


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
