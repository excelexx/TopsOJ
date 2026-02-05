from flask import Blueprint, flash, redirect, render_template, request, session

import logging
import os
import urllib.parse
from typing import Optional
from helpers import *  # noqa
from db import db

api = Blueprint("course", __name__)
logger = logging.getLogger("TOPSOJ")


def get_table_columns(table_name: str) -> set:
    result = db.execute(f"SELECT name FROM pragma_table_info('{table_name}')")
    return {column["name"] for column in result}


def ensure_course_tables():
    db.execute(
        ("CREATE TABLE IF NOT EXISTS courses ("
         "id varchar(64) NOT NULL PRIMARY KEY, "
         "name varchar(256) NOT NULL, "
         "public boolean NOT NULL DEFAULT(0), "
         "date_created datetime NOT NULL DEFAULT (datetime('now')))"
         )
    )
    db.execute(
        ("CREATE TABLE IF NOT EXISTS course_enrollments ("
         "course_id varchar(64) NOT NULL, "
         "user_id integer NOT NULL, "
         "role varchar(32) NOT NULL DEFAULT('student'), "
         "PRIMARY KEY (course_id, user_id))"
         )
    )
    db.execute(
        ("CREATE TABLE IF NOT EXISTS course_lessons ("
         "id integer PRIMARY KEY AUTOINCREMENT, "
         "course_id varchar(64) NOT NULL, "
         "title varchar(256) NOT NULL, "
         "description text, "
         "position integer NOT NULL DEFAULT(0))"
         )
    )
    db.execute(
        ("CREATE TABLE IF NOT EXISTS course_lessons_problems ("
         "lesson_id integer NOT NULL, "
         "problem_id varchar(64) NOT NULL, "
         "position integer NOT NULL DEFAULT(0), "
         "PRIMARY KEY (lesson_id, problem_id))"
         )
    )

    courses_columns = get_table_columns("courses")
    if "public" not in courses_columns:
        db.execute("ALTER TABLE courses ADD COLUMN public boolean NOT NULL DEFAULT(0)")
    if "date_created" not in courses_columns:
        db.execute("ALTER TABLE courses ADD COLUMN date_created datetime")

    enrollment_columns = get_table_columns("course_enrollments")
    if "role" not in enrollment_columns:
        db.execute("ALTER TABLE course_enrollments ADD COLUMN role varchar(32) NOT NULL DEFAULT('student')")

    lesson_columns = get_table_columns("course_lessons")
    if "description" not in lesson_columns:
        db.execute("ALTER TABLE course_lessons ADD COLUMN description text")
    if "position" not in lesson_columns:
        db.execute("ALTER TABLE course_lessons ADD COLUMN position integer NOT NULL DEFAULT(0)")

    mapping_columns = get_table_columns("course_lessons_problems")
    if "position" not in mapping_columns:
        db.execute("ALTER TABLE course_lessons_problems ADD COLUMN position integer NOT NULL DEFAULT(0)")


def can_access_course(course, user_id: Optional[int]) -> bool:
    if check_perm(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER"]):
        return True
    if course.get("public"):
        return True
    if user_id is None:
        return False
    enrolled = db.execute(
        "SELECT 1 FROM course_enrollments WHERE course_id=:cid AND user_id=:uid",
        cid=course["id"],
        uid=user_id,
    )
    return bool(enrolled)


@api.route("/<course_id>")
def course_home(course_id):
    ensure_course_tables()
    course_info = db.execute("SELECT * FROM courses WHERE id=:cid", cid=course_id)
    if len(course_info) != 1:
        return render_template("error/404.html"), 404

    course = course_info[0]
    user_id = session.get("user_id")
    if not can_access_course(course, user_id):
        if user_id is None:
            return redirect("/login?next=" + urllib.parse.quote(request.full_path))
        flash("You are not enrolled in this course.", "danger")
        return redirect("/courses")

    description_path = os.path.join("metadata", "courses", course_id, "description.html")
    description_html = read_file(description_path) if os.path.exists(description_path) else ""

    lessons = db.execute(
        ("SELECT * FROM course_lessons "
         "WHERE course_id=:cid "
         "ORDER BY position ASC, id ASC"),
        cid=course_id,
    )

    return render_template(
        "course/course.html",
        course=course,
        lessons=lessons,
        description_html=description_html,
    )


@api.route("/<course_id>/lesson/<int:lesson_id>")
def course_lesson(course_id, lesson_id):
    ensure_course_tables()
    course_info = db.execute("SELECT * FROM courses WHERE id=:cid", cid=course_id)
    if len(course_info) != 1:
        return render_template("error/404.html"), 404

    course = course_info[0]
    user_id = session.get("user_id")
    if not can_access_course(course, user_id):
        if user_id is None:
            return redirect("/login?next=" + urllib.parse.quote(request.full_path))
        flash("You are not enrolled in this course.", "danger")
        return redirect("/courses")

    lesson_info = db.execute(
        "SELECT * FROM course_lessons WHERE id=:lid AND course_id=:cid",
        lid=lesson_id,
        cid=course_id,
    )
    if len(lesson_info) != 1:
        return render_template("error/404.html"), 404

    lesson = lesson_info[0]
    solved_user_id = user_id if user_id is not None else -1
    problems = db.execute(
        ("SELECT p.id, p.name, p.point_value, p.category, clp.position, "
         "CASE WHEN ps.problem_id IS NULL THEN 0 ELSE 1 END AS solved "
         "FROM course_lessons_problems clp "
         "JOIN problems p ON p.id = clp.problem_id "
         "LEFT JOIN problem_solved ps "
         "ON ps.problem_id = p.id AND ps.user_id = :uid "
         "WHERE clp.lesson_id = :lid "
         "ORDER BY clp.position ASC, p.name ASC"),
        uid=solved_user_id,
        lid=lesson_id,
    )

    total_problems = len(problems)
    completed_problems = sum(1 for problem in problems if problem["solved"])
    completion_rate = int((completed_problems / total_problems) * 100) if total_problems else 0

    return render_template(
        "course/lesson.html",
        course=course,
        lesson=lesson,
        problems=problems,
        total_problems=total_problems,
        completed_problems=completed_problems,
        completion_rate=completion_rate,
    )
