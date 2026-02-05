from flask import Blueprint, flash, redirect, render_template, session, current_app as app
from pathlib import Path

import logging
import os
import urllib.parse
from typing import Optional
from helpers import *  # noqa
from db import db

api = Blueprint("course", __name__)
logger = logging.getLogger("TOPSOJ")

COURSE_METADATA_ROOT = Path("metadata/courses")


def ensure_course_tables() -> None:
    db.execute(
        ("CREATE TABLE IF NOT EXISTS course_enrollments ("
         "user_id integer NOT NULL, "
         "course_id varchar(64) NOT NULL, "
         "enrolled_at datetime NOT NULL DEFAULT (datetime('now')), "
         "PRIMARY KEY (user_id, course_id))")
    )
    db.execute(
        ("CREATE TABLE IF NOT EXISTS course_progress ("
         "user_id integer NOT NULL, "
         "course_id varchar(64) NOT NULL, "
         "progress_percent integer NOT NULL DEFAULT (0), "
         "completed_at datetime, "
         "last_accessed datetime, "
         "PRIMARY KEY (user_id, course_id))")
    )


def load_course_description(course_id: str) -> str:
    description_path = COURSE_METADATA_ROOT / course_id / "description.html"
    if description_path.exists():
        return read_file(str(description_path))
    return "<p>No description has been published for this course yet.</p>"


@api.route("/<course_id>")
def course_detail(course_id):
    ensure_course_tables()
    course_rows = db.execute("SELECT id, name, public, date_created FROM courses WHERE id = ?", course_id)
    if not course_rows:
        return render_template("error/404.html"), 404
    course = course_rows[0]
    if not course["public"] and not check_perm(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER"]):
        return render_template("error/404.html"), 404

    enrollment = None
    progress = None
    progress_percent = 0
    completed = False

    if session.get("user_id"):
        enrollment_rows = db.execute(
            "SELECT enrolled_at FROM course_enrollments WHERE user_id = ? AND course_id = ?",
            session["user_id"],
            course_id,
        )
        if enrollment_rows:
            enrollment = enrollment_rows[0]
            progress_rows = db.execute(
                ("SELECT progress_percent, completed_at, last_accessed "
                 "FROM course_progress WHERE user_id = ? AND course_id = ?"),
                session["user_id"],
                course_id,
            )
            if progress_rows:
                progress = progress_rows[0]
                progress_percent = progress.get("progress_percent") or 0
                completed = bool(progress.get("completed_at") or progress_percent >= 100)

    return render_template(
        "course/detail.html",
        course=course,
        description_html=load_course_description(course_id),
        enrollment=enrollment,
        progress=progress,
        progress_percent=progress_percent,
        completed=completed,
    )


@api.route("/<course_id>/enroll", methods=["POST"])
@login_required
def enroll_in_course(course_id):
    ensure_course_tables()
    course_rows = db.execute("SELECT id, public FROM courses WHERE id = ?", course_id)
    if not course_rows:
        return render_template("error/404.html"), 404
    course = course_rows[0]
    if not course["public"] and not check_perm(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER"]):
        return render_template("error/404.html"), 404

    db.execute(
        ("INSERT OR IGNORE INTO course_enrollments (user_id, course_id, enrolled_at) "
         "VALUES (?, ?, datetime('now'))"),
        session["user_id"],
        course_id,
    )
    db.execute(
        ("INSERT OR IGNORE INTO course_progress (user_id, course_id, progress_percent, last_accessed) "
         "VALUES (?, ?, 0, datetime('now'))"),
        session["user_id"],
        course_id,
    )

    flash("You are now enrolled in this course.", "success")
    return redirect(f"/course/{course_id}")


@api.route("/<course_id>/continue", methods=["POST"])
@login_required
def continue_course(course_id):
    ensure_course_tables()
    enrollment_rows = db.execute(
        "SELECT enrolled_at FROM course_enrollments WHERE user_id = ? AND course_id = ?",
        session["user_id"],
        course_id,
    )
    if not enrollment_rows:
        flash("Please enroll in the course before continuing.", "warning")
        return redirect(f"/course/{course_id}")

    db.execute(
        ("INSERT OR IGNORE INTO course_progress (user_id, course_id, progress_percent, last_accessed) "
         "VALUES (?, ?, 0, datetime('now'))"),
        session["user_id"],
        course_id,
    )
    db.execute(
        "UPDATE course_progress SET last_accessed = datetime('now') WHERE user_id = ? AND course_id = ?",
        session["user_id"],
        course_id,
    )

    return redirect(f"/course/{course_id}")
