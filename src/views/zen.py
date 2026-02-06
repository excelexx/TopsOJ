from flask import Blueprint, render_template, request, session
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
    "min_point": None,
    "max_point": None,
}
MAX_SEEN = 200
MAX_SEEN_FILTER = 50


def get_zen_token():
    token = request.headers.get("X-Zen-Session-Token") or request.headers.get("X-Zen-Token")
    if token:
        return token
    token = request.args.get("token")
    if token:
        return token
    payload = request.get_json(silent=True) or {}
    token = payload.get("token") or payload.get("session_token")
    if token:
        return token
    session_state = payload.get("session_state")
    if isinstance(session_state, dict):
        token = session_state.get("token") or session_state.get("session_token")
        if token:
            return token
    return request.form.get("token") or request.form.get("session_token")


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


def build_problem_query(settings, seen):
    sql = "SELECT id, name, point_value, category FROM problems WHERE draft = 0 AND private = 0"
    params = {}
    if settings.get("category"):
        sql += " AND category = :category"
        params["category"] = settings["category"]
    if settings.get("min_point") is not None:
        sql += " AND point_value >= :min_point"
        params["min_point"] = settings["min_point"]
    if settings.get("max_point") is not None:
        sql += " AND point_value <= :max_point"
        params["max_point"] = settings["max_point"]
    if seen:
        placeholders = []
        for idx, pid in enumerate(seen):
            key = f"seen_{idx}"
            placeholders.append(f":{key}")
            params[key] = pid
        sql += f" AND id NOT IN ({', '.join(placeholders)})"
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


@zen.route("/api/zen/next", methods=["GET", "POST"])
def zen_next():
    token = get_zen_token()
    if not token:
        return json_fail("Missing zen token", 400)
    state = get_zen_state(token)
    settings = state["settings"]
    problem = fetch_problem(settings, state)
    if not problem:
        return json_fail("No problems available", 404)
    problem_id = problem["id"]
    state["current"] = problem_id
    state["seen"].add(problem_id)
    trim_seen(state)
    description_path = os.path.join("metadata", "problems", problem_id, "description.md")
    description = ""
    if os.path.exists(description_path):
        description = read_file(description_path)
    return json_success({
        "problem_id": problem_id,
        "name": problem["name"],
        "point_value": problem["point_value"],
        "category": problem["category"],
        "description": description,
    })


@zen.route("/api/zen/submit", methods=["POST"])
@csrf.exempt
def zen_submit():
    token = get_zen_token()
    if not token:
        return json_fail("Missing zen token", 400)
    state = get_zen_state(token)
    payload = request.get_json(silent=True) or request.form.to_dict()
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
