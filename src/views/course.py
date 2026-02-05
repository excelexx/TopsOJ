from flask import Blueprint, render_template

from flask import Blueprint, flash, redirect, render_template, session, current_app as app
from pathlib import Path
from markupsafe import escape

import json
import logging
import os
from datetime import datetime, timedelta
from pathlib import Path

import urllib.parse
from typing import Optional
from helpers import *  # noqa
from db import db

api = Blueprint("course", __name__)


def _course_is_visible(course):
    if course.get("public"):
        return True
    return check_perm(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER"])


def _course_card_summary(course: dict) -> str | None:
    summary = (
        course.get("summary")
        or course.get("short_description")
        or course.get("description_html")
        or course.get("description_md")
    )
    if not summary:
        return None
    return escape(summary)


@api.route("/courses")
def courses():
    is_admin = check_perm(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER"])
    public_courses = db.execute(
        "SELECT * FROM courses WHERE public=1 ORDER BY date_created DESC"
    )
    all_courses = []
    if is_admin:
        all_courses = db.execute(
            "SELECT * FROM courses ORDER BY date_created DESC"
        )
    return render_template(
        "course/courses.html",
        public_courses=public_courses,
        all_courses=all_courses,
        is_admin=is_admin
    )


@api.route("/course/<course_id>")
def course_landing(course_id):
    course_info = db.execute(
        "SELECT * FROM courses WHERE id=:course_id",
        course_id=course_id
    )
    if len(course_info) == 0:
        return render_template("error/404.html"), 404
    course = course_info[0]
    if not _course_is_visible(course):
        return render_template("error/404.html"), 404

    modules = db.execute(
        ("SELECT * FROM course_modules WHERE course_id=:course_id "
         "ORDER BY position ASC, id ASC"),
        course_id=course_id
    )
    lessons = db.execute(
        ("SELECT * FROM course_lessons WHERE course_id=:course_id "
         "ORDER BY position ASC, id ASC"),
        course_id=course_id
    )
    resources = db.execute(
        ("SELECT * FROM course_resources WHERE course_id=:course_id "
         "ORDER BY position ASC, id ASC"),
        course_id=course_id
    )

    lessons_by_module = {}
    for lesson in lessons:
        module_id = lesson.get("module_id") or None
        lessons_by_module.setdefault(module_id, []).append(lesson)

    course_resources = [resource for resource in resources if not resource.get("lesson_id")]
    resources_by_lesson = {}
    for resource in resources:
        lesson_id = resource.get("lesson_id")
        if lesson_id:
            resources_by_lesson.setdefault(lesson_id, []).append(resource)

    unassigned_lessons = lessons_by_module.pop(None, [])

    return render_template(
        "course/course.html",
        course=course,
        modules=modules,
        lessons_by_module=lessons_by_module,
        unassigned_lessons=unassigned_lessons,
        course_resources=course_resources,
        resources_by_lesson=resources_by_lesson
    )


@api.route("/course/<course_id>/lesson/<lesson_id>")
def course_lesson(course_id, lesson_id):
    course_info = db.execute(
        "SELECT * FROM courses WHERE id=:course_id",
        course_id=course_id
    )
    if len(course_info) == 0:
        return render_template("error/404.html"), 404
    course = course_info[0]
    if not _course_is_visible(course):
        return render_template("error/404.html"), 404

    lesson_info = db.execute(
        ("SELECT * FROM course_lessons "
         "WHERE course_id=:course_id AND id=:lesson_id"),
        course_id=course_id,
        lesson_id=lesson_id
    )
    if len(lesson_info) == 0:
        return render_template("error/404.html"), 404
    lesson = lesson_info[0]

    module = None
    module_id = lesson.get("module_id")
    if module_id:
        module_info = db.execute(
            ("SELECT * FROM course_modules "
             "WHERE course_id=:course_id AND id=:module_id"),
            course_id=course_id,
            module_id=module_id
        )
        if len(module_info) > 0:
            module = module_info[0]

    resources = db.execute(
        ("SELECT * FROM course_resources "
         "WHERE course_id=:course_id AND lesson_id=:lesson_id "
         "ORDER BY position ASC, id ASC"),
        course_id=course_id,
        lesson_id=lesson_id
    )

    return render_template(
        "course/lesson.html",
        course=course,
        module=module,
        lesson=lesson,
        resources=resources
    )
logger = logging.getLogger("TOPSOJ")

COURSE_METADATA_ROOT = Path("metadata/courses")


def _course_dir(course_id: str) -> Path:
    return COURSE_METADATA_ROOT / course_id


def _structure_path(course_id: str) -> Path:
    return _course_dir(course_id) / "structure.json"


def _load_structure(course_id: str) -> dict:
    course_dir = _course_dir(course_id)
    course_dir.mkdir(parents=True, exist_ok=True)
    structure_path = _structure_path(course_id)
    if not structure_path.exists():
        data = {"modules": []}
        structure_path.write_text(json.dumps(data, indent=2))
        return data
    with structure_path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _save_structure(course_id: str, data: dict) -> None:
    structure_path = _structure_path(course_id)
    structure_path.write_text(json.dumps(data, indent=2))


def _find_module(structure: dict, module_id: str) -> dict | None:
    for module in structure.get("modules", []):
        if module.get("id") == module_id:
            return module
    return None


def _find_lesson(module: dict, lesson_id: str) -> dict | None:
    for lesson in module.get("lessons", []):
        if lesson.get("id") == lesson_id:
            return lesson
    return None


def _coerce_bool(value) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    return str(value).lower() in {"1", "true", "yes", "on"}


def _sorted_modules(structure: dict) -> list:
    modules = structure.get("modules", [])
    for index, module in enumerate(modules, start=1):
        module.setdefault("order", index)
        module.setdefault("published", False)
        module.setdefault("lessons", [])
        for lesson_index, lesson in enumerate(module["lessons"], start=1):
            lesson.setdefault("order", lesson_index)
            lesson.setdefault("published", False)
            lesson.setdefault("content_md", "")
            lesson.setdefault("content_html", "")
            lesson.setdefault("resources", [])
    return sorted(modules, key=lambda item: item.get("order", 0))


@api.route("/<course_id>/edit")
@perm_required(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER"])
def edit_course(course_id):
    courses = db.execute("SELECT * FROM courses WHERE id=?", course_id)
    if len(courses) == 0:
        flash("Course not found", "warning")
        return redirect("/courses")
    course = courses[0]
    structure = _load_structure(course_id)
    modules = _sorted_modules(structure)
    return render_template("course/edit.html", course=course, modules=modules)


@api.route("/<course_id>/status", methods=["PUT"])
@perm_required(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER"])
def update_course_status(course_id):
    payload = request.get_json(silent=True) or request.form
    public = _coerce_bool(payload.get("public"))
    db.execute("UPDATE courses SET public=? WHERE id=?", public, course_id)
    logger.info((f"User #{session['user_id']} ({session['username']}) updated "
                 f"course {course_id} public={public}"), extra={"section": "course"})
    return json_success({"public": public})


@api.route("/<course_id>/modules", methods=["POST"])
@perm_required(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER"])
def create_module(course_id):
    module_id = request.form.get("module_id")
    title = request.form.get("title")
    if not module_id or not title:
        flash("Module ID and title are required", "danger")
        return redirect(f"/course/{course_id}/edit")
    if not verify_text(module_id):
        flash("Invalid module ID", "danger")
        return redirect(f"/course/{course_id}/edit")

    structure = _load_structure(course_id)
    if _find_module(structure, module_id):
        flash("Module already exists", "warning")
        return redirect(f"/course/{course_id}/edit")

    modules = structure.setdefault("modules", [])
    modules.append({
        "id": module_id,
        "title": title,
        "order": len(modules) + 1,
        "published": False,
        "lessons": [],
    })
    _save_structure(course_id, structure)
    flash("Module created", "success")
    return redirect(f"/course/{course_id}/edit")


@api.route("/<course_id>/modules/<module_id>", methods=["PUT"])
@perm_required(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER"])
def update_module(course_id, module_id):
    payload = request.get_json(silent=True) or request.form
    structure = _load_structure(course_id)
    module = _find_module(structure, module_id)
    if not module:
        return json_fail("Module not found", 404)

    title = payload.get("title")
    order = payload.get("order")
    published = payload.get("published")
    if title is not None:
        module["title"] = title
    if order is not None:
        try:
            module["order"] = int(order)
        except ValueError:
            return json_fail("Invalid order", 400)
    if published is not None:
        module["published"] = _coerce_bool(published)

    _save_structure(course_id, structure)
    return json_success({"module": module})


@api.route("/<course_id>/modules/<module_id>/lessons", methods=["POST"])
@perm_required(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER"])
def create_lesson(course_id, module_id):
    lesson_id = request.form.get("lesson_id")
    title = request.form.get("title")
    if not lesson_id or not title:
        flash("Lesson ID and title are required", "danger")
        return redirect(f"/course/{course_id}/edit")
    if not verify_text(lesson_id):
        flash("Invalid lesson ID", "danger")
        return redirect(f"/course/{course_id}/edit")

    structure = _load_structure(course_id)
    module = _find_module(structure, module_id)
    if not module:
        flash("Module not found", "danger")
        return redirect(f"/course/{course_id}/edit")

    if _find_lesson(module, lesson_id):
        flash("Lesson already exists", "warning")
        return redirect(f"/course/{course_id}/edit")

    lessons = module.setdefault("lessons", [])
    lessons.append({
        "id": lesson_id,
        "title": title,
        "order": len(lessons) + 1,
        "published": False,
        "content_md": "",
        "content_html": "",
        "resources": [],
    })
    _save_structure(course_id, structure)
    flash("Lesson created", "success")
    return redirect(f"/course/{course_id}/edit")


@api.route("/<course_id>/modules/<module_id>/lessons/<lesson_id>", methods=["PUT"])
@perm_required(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER"])
def update_lesson(course_id, module_id, lesson_id):
    payload = request.get_json(silent=True) or request.form
    structure = _load_structure(course_id)
    module = _find_module(structure, module_id)
    if not module:
        return json_fail("Module not found", 404)

    lesson = _find_lesson(module, lesson_id)
    if not lesson:
        return json_fail("Lesson not found", 404)

    if payload.get("title") is not None:
        lesson["title"] = payload.get("title")
    if payload.get("order") is not None:
        try:
            lesson["order"] = int(payload.get("order"))
        except ValueError:
            return json_fail("Invalid order", 400)
    if payload.get("published") is not None:
        lesson["published"] = _coerce_bool(payload.get("published"))
    if payload.get("content_md") is not None:
        lesson["content_md"] = payload.get("content_md").replace("\r", "")
    if payload.get("content_html") is not None:
        lesson["content_html"] = payload.get("content_html")
    resources = payload.get("resources")
    if resources is not None:
        try:
            parsed = json.loads(resources) if isinstance(resources, str) else resources
        except json.JSONDecodeError:
            return json_fail("Invalid resources JSON", 400)
        if not isinstance(parsed, list):
            return json_fail("Resources must be a list", 400)
        cleaned = []
        for entry in parsed:
            label = str(entry.get("label", "")).strip()
            url = str(entry.get("url", "")).strip()
            if not label or not url:
                continue
            cleaned.append({"label": label, "url": url})
        lesson["resources"] = cleaned

    _save_structure(course_id, structure)
    return json_success({"lesson": lesson})
