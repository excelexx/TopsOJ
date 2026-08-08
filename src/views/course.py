from flask import Blueprint, flash, redirect, render_template, request, session
from pathlib import Path
from markupsafe import escape

import json
import logging
import re
from helpers import *  # noqa
from db import db
from services import course as course_service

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
    course_service.ensure_course_tables(db)
    can_view_private = check_perm(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER"])
    if can_view_private:
        courses_data = db.execute(
            "SELECT * FROM courses ORDER BY date_created DESC"
        )
    else:
        courses_data = db.execute(
            "SELECT * FROM courses WHERE public=1 ORDER BY date_created DESC"
        )
    # Treat database content as untrusted, including rows created before HTML
    # sanitization was introduced. Templates intentionally render these fields
    # as markup, so sanitize again at the final trust boundary.
    for course in courses_data:
        for field in ("summary", "description_html"):
            if course.get(field):
                course[field] = sanitize_html(course[field])
    # For a logged-in viewer, annotate each card with enrollment + progress so
    # the catalog reflects where they stand.
    user_id = session.get("user_id")
    if user_id:
        enrolled_ids = {row["id"] for row in
                        course_service.enrolled_courses(db, user_id)}
        for course in courses_data:
            course["enrolled"] = course["id"] in enrolled_ids
            if course["enrolled"]:
                structure = _load_structure(course["id"])
                lesson_ids = [l["id"] for _, l in _ordered_lessons(structure, can_edit=False)]
                completed = course_service.completed_lesson_ids(db, course["id"], user_id)
                course["progress_percent"] = course_service.progress_summary(
                    completed, lesson_ids)["percent"]
    return render_template(
        "course/courses.html",
        courses=courses_data,
        can_view_private=can_view_private,
        can_create=can_view_private,
    )


@api.route("/courses/create", methods=["GET", "POST"])
@perm_required(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER"])
def create_course():
    course_service.ensure_course_tables(db)
    if request.method == "GET":
        return render_template("course/create.html")

    course_id = (request.form.get("id") or "").strip()
    name = (request.form.get("name") or "").strip()
    if not course_id or not name:
        flash("Course ID and name are required.", "danger")
        return render_template("course/create.html"), 400
    if not verify_text(course_id):
        flash("Course ID may only contain letters, numbers, underscores and dashes.", "danger")
        return render_template("course/create.html"), 400
    if db.execute("SELECT 1 FROM courses WHERE id=?", course_id):
        flash("A course with that ID already exists.", "danger")
        return render_template("course/create.html"), 400

    summary_md = (request.form.get("summary_md") or "").replace("\r", "")
    summary_html = sanitize_html(request.form.get("summary_html") or "")
    description_md = (request.form.get("description_md") or "").replace("\r", "")
    description_html = sanitize_html(request.form.get("description_html") or "")
    public = 1 if request.form.get("public") else 0

    db.execute(
        "INSERT INTO courses (id, name, slug, public, summary, description_md, "
        "description_html, date_created) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, datetime('now'))",
        course_id, name, course_id, public,
        summary_html or sanitize_html(summary_md),
        description_md, description_html)
    # Seed an empty structure so the editor has something to write into.
    _save_structure(course_id, {"modules": []})
    logger.info((f"User #{session['user_id']} ({session['username']}) created "
                 f"course {course_id}"), extra={"section": "course"})
    flash(f'Course "{name}" created.', "success")
    return redirect(f"/course/{course_id}/edit")


def _get_visible_course(course_id):
    """Return the course row if it exists and is visible to the caller, else None."""
    course_info = db.execute("SELECT * FROM courses WHERE id=:course_id",
                             course_id=course_id)
    if len(course_info) == 0:
        return None
    course = course_info[0]
    if not _course_is_visible(course):
        return None
    if course.get("summary"):
        course["summary"] = sanitize_html(course["summary"])
    if course.get("description_html"):
        course["description_html"] = sanitize_html(course["description_html"])
    return course


def _map_resources(raw_resources):
    """JSON resources are {label, url}; templates read .title/.url."""
    mapped = []
    for resource in raw_resources or []:
        label = resource.get("label") or resource.get("title")
        url = resource.get("url")
        if not url:
            continue
        mapped.append({"title": label or "Resource", "url": url})
    return mapped


def _visible_modules(structure, can_edit):
    """Ordered (module, lessons) pairs honouring published flags.

    Admins/content managers (can_edit) see drafts; everyone else sees only
    published modules and lessons.
    """
    result = []
    for module in _sorted_modules(structure):
        if not can_edit and not module.get("published"):
            continue
        lessons = sorted(module.get("lessons", []),
                         key=lambda item: item.get("order", 0))
        if not can_edit:
            lessons = [lesson for lesson in lessons if lesson.get("published")]
        result.append((module, lessons))
    return result


def _ordered_lessons(structure, can_edit):
    """Flat, ordered list of (module, lesson) for nav / progress."""
    ordered = []
    for module, lessons in _visible_modules(structure, can_edit):
        for lesson in lessons:
            ordered.append((module, lesson))
    return ordered


@api.route("/course/<course_id>")
def course_landing(course_id):
    course = _get_visible_course(course_id)
    if course is None:
        return render_template("error/404.html"), 404
    course_service.ensure_course_tables(db)

    can_edit = check_perm(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER"])
    structure = _load_structure(course_id)
    visible = _visible_modules(structure, can_edit)

    modules = [module for module, _ in visible]
    lessons_by_module = {module["id"]: lessons for module, lessons in visible}
    resources_by_lesson = {}
    for _, lessons in visible:
        for lesson in lessons:
            mapped = _map_resources(lesson.get("resources"))
            if mapped:
                resources_by_lesson[lesson["id"]] = mapped

    user_id = session.get("user_id")
    enrolled = course_service.is_enrolled(db, course_id, user_id)
    completed_ids = course_service.completed_lesson_ids(db, course_id, user_id)
    all_lesson_ids = [lesson["id"] for _, lesson in _ordered_lessons(structure, can_edit)]
    progress = course_service.progress_summary(completed_ids, all_lesson_ids)

    return render_template(
        "course/course.html",
        course=course,
        modules=modules,
        lessons_by_module=lessons_by_module,
        unassigned_lessons=[],
        course_resources=[],
        resources_by_lesson=resources_by_lesson,
        logged_in=bool(user_id),
        enrolled=enrolled,
        completed_ids=completed_ids,
        progress=progress,
        can_edit=can_edit,
    )


@api.route("/course/<course_id>/lesson/<lesson_id>")
def course_lesson(course_id, lesson_id):
    course = _get_visible_course(course_id)
    if course is None:
        return render_template("error/404.html"), 404
    course_service.ensure_course_tables(db)

    can_edit = check_perm(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER"])
    structure = _load_structure(course_id)
    ordered = _ordered_lessons(structure, can_edit)

    index = next((i for i, (_, lesson) in enumerate(ordered)
                  if lesson["id"] == lesson_id), None)
    if index is None:
        return render_template("error/404.html"), 404
    module, lesson = ordered[index]

    user_id = session.get("user_id")
    enrolled = course_service.is_enrolled(db, course_id, user_id)
    completed_ids = course_service.completed_lesson_ids(db, course_id, user_id)
    # Viewing a lesson while enrolled marks it in-progress (never downgrades a
    # completed lesson).
    if enrolled and user_id and lesson_id not in completed_ids:
        course_service.mark_lesson(db, course_id, user_id, lesson_id,
                                   "in_progress", module_id=module.get("id"))

    prev_lesson = ordered[index - 1][1] if index > 0 else None
    next_lesson = ordered[index + 1][1] if index < len(ordered) - 1 else None

    # Practice problems attached to the lesson: fetch live details + the
    # viewer's solved status so the lesson can double as a problem set.
    practice_problems = _lesson_problems(lesson.get("problems"), user_id)

    return render_template(
        "course/lesson.html",
        course=course,
        module=module,
        lesson=lesson,
        resources=_map_resources(lesson.get("resources")),
        enrolled=enrolled,
        completed=lesson_id in completed_ids,
        prev_lesson=prev_lesson,
        next_lesson=next_lesson,
        practice_problems=practice_problems,
    )


def _lesson_problems(problem_ids, user_id):
    """Resolve a lesson's problem-id list to display rows with solved status,
    preserving the authored order and skipping drafts/missing problems."""
    if not problem_ids:
        return []
    rows = db.execute(
        "SELECT id, name, COALESCE(category, 'Uncategorized') AS category, "
        "point_value, private FROM problems WHERE id IN (?) AND draft=0",
        list(problem_ids))
    by_id = {row["id"]: row for row in rows}
    solved = set()
    if user_id:
        solved = {r["problem_id"] for r in db.execute(
            "SELECT problem_id FROM problem_solved WHERE user_id=? AND problem_id IN (?)",
            user_id, list(problem_ids))}
    ordered = []
    for pid in problem_ids:
        row = by_id.get(pid)
        if not row:
            continue
        row = dict(row)
        row["solved"] = pid in solved
        ordered.append(row)
    return ordered


@api.route("/course/<course_id>/enroll", methods=["POST"])
@login_required
def enroll_course(course_id):
    course = _get_visible_course(course_id)
    if course is None:
        return render_template("error/404.html"), 404
    course_service.ensure_course_tables(db)
    course_service.enroll(db, course_id, session["user_id"])
    flash(f'You are now enrolled in "{course["name"]}".', "success")
    return redirect(f"/course/{course_id}")


@api.route("/course/<course_id>/unenroll", methods=["POST"])
@login_required
def unenroll_course(course_id):
    course_service.ensure_course_tables(db)
    course_service.unenroll(db, course_id, session["user_id"])
    flash("You have unenrolled from this course.", "success")
    return redirect(f"/course/{course_id}")


@api.route("/course/<course_id>/lesson/<lesson_id>/complete", methods=["POST"])
@login_required
def complete_lesson(course_id, lesson_id):
    course = _get_visible_course(course_id)
    if course is None:
        return render_template("error/404.html"), 404
    course_service.ensure_course_tables(db)
    user_id = session["user_id"]
    if not course_service.is_enrolled(db, course_id, user_id):
        course_service.enroll(db, course_id, user_id)
    structure = _load_structure(course_id)
    can_edit = check_perm(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER"])
    ordered = _ordered_lessons(structure, can_edit)
    match = next(((m, l) for m, l in ordered if l["id"] == lesson_id), None)
    if match is None:
        return render_template("error/404.html"), 404
    module, _ = match
    course_service.mark_lesson(db, course_id, user_id, lesson_id, "completed",
                               module_id=module.get("id"))
    # Advance to the next lesson if there is one, else back to the landing page.
    idx = next(i for i, (_, l) in enumerate(ordered) if l["id"] == lesson_id)
    if idx < len(ordered) - 1:
        flash("Lesson complete! On to the next one.", "success")
        return redirect(f"/course/{course_id}/lesson/{ordered[idx + 1][1]['id']}")
    flash("Lesson complete! You've reached the end of this course.", "success")
    return redirect(f"/course/{course_id}")


@api.route("/course/<course_id>/continue", methods=["POST", "GET"])
@login_required
def continue_course(course_id):
    course = _get_visible_course(course_id)
    if course is None:
        return render_template("error/404.html"), 404
    course_service.ensure_course_tables(db)
    user_id = session["user_id"]
    if not course_service.is_enrolled(db, course_id, user_id):
        course_service.enroll(db, course_id, user_id)
    structure = _load_structure(course_id)
    ordered = _ordered_lessons(structure, can_edit=False)
    if not ordered:
        flash("This course has no published lessons yet.", "info")
        return redirect(f"/course/{course_id}")
    completed_ids = course_service.completed_lesson_ids(db, course_id, user_id)
    # First not-yet-completed lesson, or the first lesson if all are done.
    target = next((l for _, l in ordered if l["id"] not in completed_ids),
                  ordered[0][1])
    return redirect(f"/course/{course_id}/lesson/{target['id']}")


@api.route("/my-courses")
@login_required
def my_courses():
    course_service.ensure_course_tables(db)
    user_id = session["user_id"]
    rows = course_service.enrolled_courses(db, user_id)
    courses_data = []
    for row in rows:
        structure = _load_structure(row["id"])
        all_lesson_ids = [l["id"] for _, l in _ordered_lessons(structure, can_edit=False)]
        completed_ids = course_service.completed_lesson_ids(db, row["id"], user_id)
        summary = course_service.progress_summary(completed_ids, all_lesson_ids)
        courses_data.append({
            "id": row["id"],
            "name": row["name"],
            "enrolled_at": row["enrolled_at"],
            "progress_percent": summary["percent"],
            "completed": summary["done"],
        })
    return render_template("course/my_courses.html", courses=courses_data)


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
        data = json.load(handle)
    # Legacy/imported course JSON may predate write-time sanitization. Clean it
    # whenever it crosses into the rendering layer as defense in depth.
    for module in data.get("modules", []):
        for lesson in module.get("lessons", []):
            if lesson.get("content_html"):
                lesson["content_html"] = sanitize_html(lesson["content_html"])
    return data


def _save_structure(course_id: str, data: dict) -> None:
    _course_dir(course_id).mkdir(parents=True, exist_ok=True)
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
            lesson.setdefault("problems", [])
    return sorted(modules, key=lambda item: item.get("order", 0))


@api.route("/course/<course_id>/edit")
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


@api.route("/course/<course_id>/status", methods=["PUT"])
@perm_required(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER"])
def update_course_status(course_id):
    payload = request.get_json(silent=True) or request.form
    public = _coerce_bool(payload.get("public"))
    db.execute("UPDATE courses SET public=? WHERE id=?", public, course_id)
    logger.info((f"User #{session['user_id']} ({session['username']}) updated "
                 f"course {course_id} public={public}"), extra={"section": "course"})
    return json_success({"public": public})


@api.route("/course/<course_id>/modules", methods=["POST"])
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


@api.route("/course/<course_id>/modules/<module_id>", methods=["PUT"])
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


@api.route("/course/<course_id>/modules/<module_id>/lessons", methods=["POST"])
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


@api.route("/course/<course_id>/modules/<module_id>/lessons/<lesson_id>", methods=["PUT"])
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
        lesson["content_html"] = sanitize_html(payload.get("content_html"))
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

    problems = payload.get("problems")
    if problems is not None:
        # Accept either a JSON array or a comma/space-separated string of ids.
        if isinstance(problems, str):
            try:
                parsed_problems = json.loads(problems)
            except json.JSONDecodeError:
                parsed_problems = re.split(r"[,\s]+", problems)
        else:
            parsed_problems = problems
        if not isinstance(parsed_problems, list):
            return json_fail("Problems must be a list", 400)
        # Keep only ids that exist, de-duplicated, order preserved.
        seen, cleaned_ids = set(), []
        for pid in parsed_problems:
            pid = str(pid).strip()
            if not pid or pid in seen:
                continue
            if db.execute("SELECT 1 FROM problems WHERE id=?", pid):
                seen.add(pid)
                cleaned_ids.append(pid)
        lesson["problems"] = cleaned_ids

    _save_structure(course_id, structure)
    return json_success({"lesson": lesson})
