from flask import Blueprint, render_template

from helpers import *  # noqa
from db import db

api = Blueprint("course", __name__)


def _course_is_visible(course):
    if course.get("public"):
        return True
    return check_perm(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER"])


@api.route("/courses")
def courses():
    courses_data = db.execute(
        "SELECT * FROM courses WHERE public=1 ORDER BY date_created DESC"
    )
    return render_template("course/courses.html", courses=courses_data)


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
