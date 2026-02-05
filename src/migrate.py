"""Utility script for one-off maintenance tasks.

This migration performs the following corrective actions:

1. Ensure the courses schema exists and seed introductory course content.

Run this script from the project root once to apply the fixes::

    python -m migrate --yes

Use ``--database`` to override the default database location when
necessary.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path
from typing import List, Optional, Sequence

COURSE_SEED_DATA = [
    {
        "course": {
            "id": "pre-algebra",
            "name": "Pre-Algebra",
            "slug": "pre-algebra",
            "public": True,
            "summary_md": (
                "Build confidence with arithmetic, fractions, and foundational algebra skills."
            ),
            "summary_html": (
                "<p>Build confidence with arithmetic, fractions, and foundational algebra skills.</p>"
            ),
            "description_md": (
                "Pre-Algebra prepares you for algebra by reviewing number sense, "
                "fractions, decimals, percents, and basic equations."
            ),
            "description_html": (
                "<p>Pre-Algebra prepares you for algebra by reviewing number sense, "
                "fractions, decimals, percents, and basic equations.</p>"
            ),
        },
        "modules": [
            {
                "id": "numbers-operations",
                "title": "Numbers & Operations",
                "lessons": [
                    {
                        "id": "integers",
                        "title": "Integers and Number Lines",
                        "content_md": (
                            "Review positive and negative integers, ordering, and absolute value."
                        ),
                        "content_html": (
                            "<p>Review positive and negative integers, ordering, "
                            "and absolute value.</p>"
                        ),
                    },
                    {
                        "id": "fractions-decimals",
                        "title": "Fractions, Decimals, and Percents",
                        "content_md": (
                            "Convert between fractions, decimals, and percents and "
                            "solve real-world problems."
                        ),
                        "content_html": (
                            "<p>Convert between fractions, decimals, and percents and "
                            "solve real-world problems.</p>"
                        ),
                    },
                ],
            },
            {
                "id": "intro-equations",
                "title": "Intro to Equations",
                "lessons": [
                    {
                        "id": "one-step",
                        "title": "One-Step Equations",
                        "content_md": (
                            "Solve equations using inverse operations and check your work."
                        ),
                        "content_html": (
                            "<p>Solve equations using inverse operations and check your work.</p>"
                        ),
                    }
                ],
            },
        ],
    },
    {
        "course": {
            "id": "algebra-basics",
            "name": "Algebra Basics",
            "slug": "algebra-basics",
            "public": True,
            "summary_md": "Practice linear equations, expressions, and graphing fundamentals.",
            "summary_html": (
                "<p>Practice linear equations, expressions, and graphing fundamentals.</p>"
            ),
            "description_md": (
                "Strengthen your algebra foundation with expressions, equations, "
                "and proportional reasoning."
            ),
            "description_html": (
                "<p>Strengthen your algebra foundation with expressions, equations, "
                "and proportional reasoning.</p>"
            ),
        },
        "modules": [
            {
                "id": "expressions",
                "title": "Expressions",
                "lessons": [
                    {
                        "id": "simplify",
                        "title": "Simplifying Expressions",
                        "content_md": (
                            "Combine like terms and use the distributive property."
                        ),
                        "content_html": (
                            "<p>Combine like terms and use the distributive property.</p>"
                        ),
                    },
                    {
                        "id": "evaluate",
                        "title": "Evaluating Expressions",
                        "content_md": (
                            "Substitute values into expressions and compute the result."
                        ),
                        "content_html": (
                            "<p>Substitute values into expressions and compute the result.</p>"
                        ),
                    },
                ],
            },
            {
                "id": "linear-equations",
                "title": "Linear Equations",
                "lessons": [
                    {
                        "id": "two-step",
                        "title": "Two-Step Equations",
                        "content_md": (
                            "Solve equations that require two inverse operations."
                        ),
                        "content_html": (
                            "<p>Solve equations that require two inverse operations.</p>"
                        ),
                    }
                ],
            },
        ],
    },
    {
        "course": {
            "id": "geometry-intro",
            "name": "Intro to Geometry",
            "slug": "geometry-intro",
            "public": True,
            "summary_md": "Explore shapes, angles, perimeter, area, and volume.",
            "summary_html": "<p>Explore shapes, angles, perimeter, area, and volume.</p>",
            "description_md": (
                "Learn the building blocks of geometry with shapes, angles, and "
                "measurement skills."
            ),
            "description_html": (
                "<p>Learn the building blocks of geometry with shapes, angles, and "
                "measurement skills.</p>"
            ),
        },
        "modules": [
            {
                "id": "shapes",
                "title": "Shapes and Angles",
                "lessons": [
                    {
                        "id": "angles",
                        "title": "Angle Types",
                        "content_md": (
                            "Identify acute, right, obtuse, and straight angles."
                        ),
                        "content_html": (
                            "<p>Identify acute, right, obtuse, and straight angles.</p>"
                        ),
                    },
                    {
                        "id": "triangles",
                        "title": "Triangles",
                        "content_md": (
                            "Classify triangles by sides and angles and apply triangle facts."
                        ),
                        "content_html": (
                            "<p>Classify triangles by sides and angles and apply triangle facts.</p>"
                        ),
                    },
                ],
            },
            {
                "id": "measurement",
                "title": "Measurement",
                "lessons": [
                    {
                        "id": "perimeter-area",
                        "title": "Perimeter and Area",
                        "content_md": (
                            "Calculate perimeter and area for rectangles and triangles."
                        ),
                        "content_html": (
                            "<p>Calculate perimeter and area for rectangles and triangles.</p>"
                        ),
                    }
                ],
            },
        ],
    },
]

COURSE_METADATA_ROOT = Path("metadata/courses")


# ---------------------------------------------------------------------------
# SQLite helpers
# ---------------------------------------------------------------------------


def connect(database: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(str(database))
    connection.row_factory = sqlite3.Row
    return connection


# ---------------------------------------------------------------------------
# Course schema and seed data
# ---------------------------------------------------------------------------


def _table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    return {row["name"] for row in rows}


def _add_column_if_missing(
    conn: sqlite3.Connection, table: str, column: str, definition: str
) -> bool:
    columns = _table_columns(conn, table)
    if column in columns:
        return False
    conn.execute(f"ALTER TABLE {table} ADD COLUMN {definition}")
    return True


def ensure_course_tables(conn: sqlite3.Connection) -> List[str]:
    statements = [
        (
            "CREATE TABLE IF NOT EXISTS courses ("
            "id varchar(64) PRIMARY KEY NOT NULL, "
            "name varchar(256) NOT NULL, "
            "slug varchar(128), "
            "public boolean NOT NULL DEFAULT(0), "
            "summary_md text, "
            "summary_html text, "
            "description_md text, "
            "description_html text, "
            "date_created datetime NOT NULL DEFAULT(datetime('now')), "
            "date_updated datetime"
            ")"
        ),
        (
            "CREATE TABLE IF NOT EXISTS course_modules ("
            "id integer PRIMARY KEY AUTOINCREMENT NOT NULL, "
            "course_id varchar(64) NOT NULL, "
            "title varchar(256) NOT NULL, "
            "slug varchar(128), "
            "position integer NOT NULL DEFAULT(0), "
            "public boolean NOT NULL DEFAULT(0), "
            "date_created datetime NOT NULL DEFAULT(datetime('now')), "
            "date_updated datetime, "
            "FOREIGN KEY (course_id) REFERENCES courses(id)"
            ")"
        ),
        (
            "CREATE TABLE IF NOT EXISTS course_lessons ("
            "id integer PRIMARY KEY AUTOINCREMENT NOT NULL, "
            "course_id varchar(64) NOT NULL, "
            "module_id integer, "
            "title varchar(256) NOT NULL, "
            "slug varchar(128), "
            "content_md text NOT NULL DEFAULT(''), "
            "content_html text NOT NULL DEFAULT(''), "
            "position integer NOT NULL DEFAULT(0), "
            "public boolean NOT NULL DEFAULT(0), "
            "date_created datetime NOT NULL DEFAULT(datetime('now')), "
            "date_updated datetime, "
            "FOREIGN KEY (course_id) REFERENCES courses(id), "
            "FOREIGN KEY (module_id) REFERENCES course_modules(id)"
            ")"
        ),
        (
            "CREATE TABLE IF NOT EXISTS course_enrollments ("
            "id integer PRIMARY KEY AUTOINCREMENT NOT NULL, "
            "course_id varchar(64) NOT NULL, "
            "user_id integer NOT NULL, "
            "status varchar(32) NOT NULL DEFAULT('active'), "
            "date_enrolled datetime NOT NULL DEFAULT(datetime('now')), "
            "FOREIGN KEY (course_id) REFERENCES courses(id), "
            "FOREIGN KEY (user_id) REFERENCES users(id), "
            "UNIQUE (course_id, user_id)"
            ")"
        ),
        (
            "CREATE TABLE IF NOT EXISTS course_progress ("
            "id integer PRIMARY KEY AUTOINCREMENT NOT NULL, "
            "course_id varchar(64) NOT NULL, "
            "module_id integer, "
            "lesson_id integer, "
            "user_id integer NOT NULL, "
            "status varchar(32) NOT NULL DEFAULT('not_started'), "
            "progress_percent integer NOT NULL DEFAULT(0), "
            "last_viewed datetime, "
            "updated_at datetime NOT NULL DEFAULT(datetime('now')), "
            "FOREIGN KEY (course_id) REFERENCES courses(id), "
            "FOREIGN KEY (module_id) REFERENCES course_modules(id), "
            "FOREIGN KEY (lesson_id) REFERENCES course_lessons(id), "
            "FOREIGN KEY (user_id) REFERENCES users(id)"
            ")"
        ),
        (
            "CREATE TABLE IF NOT EXISTS course_resources ("
            "id integer PRIMARY KEY AUTOINCREMENT NOT NULL, "
            "course_id varchar(64) NOT NULL, "
            "lesson_id integer, "
            "name varchar(256) NOT NULL, "
            "resource_type varchar(64) NOT NULL DEFAULT('link'), "
            "url text, "
            "position integer NOT NULL DEFAULT(0), "
            "public boolean NOT NULL DEFAULT(1), "
            "date_created datetime NOT NULL DEFAULT(datetime('now')), "
            "FOREIGN KEY (course_id) REFERENCES courses(id), "
            "FOREIGN KEY (lesson_id) REFERENCES course_lessons(id)"
            ")"
        ),
    ]
    for statement in statements:
        conn.execute(statement)

    altered_tables: List[str] = []
    if _add_column_if_missing(conn, "courses", "summary_md", "summary_md text"):
        altered_tables.append("courses.summary_md")
    if _add_column_if_missing(conn, "courses", "summary_html", "summary_html text"):
        altered_tables.append("courses.summary_html")
    if _add_column_if_missing(conn, "courses", "description_md", "description_md text"):
        altered_tables.append("courses.description_md")
    if _add_column_if_missing(conn, "courses", "description_html", "description_html text"):
        altered_tables.append("courses.description_html")
    if _add_column_if_missing(conn, "courses", "slug", "slug varchar(128)"):
        altered_tables.append("courses.slug")
    if _add_column_if_missing(conn, "course_lessons", "course_id", "course_id varchar(64)"):
        altered_tables.append("course_lessons.course_id")
    if _add_column_if_missing(conn, "course_resources", "course_id", "course_id varchar(64)"):
        altered_tables.append("course_resources.course_id")
    if _add_column_if_missing(conn, "course_resources", "lesson_id", "lesson_id integer"):
        altered_tables.append("course_resources.lesson_id")

    conn.execute("CREATE INDEX IF NOT EXISTS idx_courses_public ON courses(public)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_courses_slug ON courses(slug)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_course_modules_slug ON course_modules(slug)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_course_lessons_slug ON course_lessons(slug)")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_course_progress_user_course "
        "ON course_progress(user_id, course_id)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_course_progress_user_lesson "
        "ON course_progress(user_id, lesson_id)"
    )
    return altered_tables


def _write_course_metadata(course_id: str, course: dict) -> None:
    course_dir = COURSE_METADATA_ROOT / course_id
    course_dir.mkdir(parents=True, exist_ok=True)
    (course_dir / "summary.md").write_text(course["summary_md"], encoding="utf-8")
    (course_dir / "summary.html").write_text(course["summary_html"], encoding="utf-8")
    (course_dir / "description.md").write_text(course["description_md"], encoding="utf-8")
    (course_dir / "description.html").write_text(course["description_html"], encoding="utf-8")


def _write_course_structure(course_id: str, modules: list[dict]) -> None:
    structure = {"modules": []}
    for module_index, module in enumerate(modules, start=1):
        module_entry = {
            "id": module["id"],
            "title": module["title"],
            "order": module_index,
            "published": True,
            "lessons": [],
        }
        for lesson_index, lesson in enumerate(module.get("lessons", []), start=1):
            module_entry["lessons"].append(
                {
                    "id": lesson["id"],
                    "title": lesson["title"],
                    "order": lesson_index,
                    "published": True,
                    "content_md": lesson["content_md"],
                    "content_html": lesson["content_html"],
                    "resources": [],
                }
            )
        structure["modules"].append(module_entry)
    structure_path = COURSE_METADATA_ROOT / course_id / "structure.json"
    structure_path.write_text(json.dumps(structure, indent=2), encoding="utf-8")


def seed_courses(conn: sqlite3.Connection) -> List[str]:
    seeded: List[str] = []
    for package in COURSE_SEED_DATA:
        course = package["course"]
        course_id = course["id"]
        exists = conn.execute(
            "SELECT 1 FROM courses WHERE id = ?",
            (course_id,),
        ).fetchone()
        if exists:
            continue
        conn.execute(
            (
                "INSERT INTO courses "
                "(id, name, slug, public, summary_md, summary_html, description_md, "
                "description_html, date_created) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))"
            ),
            (
                course_id,
                course["name"],
                course["slug"],
                int(course["public"]),
                course["summary_md"],
                course["summary_html"],
                course["description_md"],
                course["description_html"],
            ),
        )
        modules = package.get("modules", [])
        for module_index, module in enumerate(modules, start=1):
            cursor = conn.execute(
                (
                    "INSERT INTO course_modules "
                    "(course_id, title, slug, position, public, date_created) "
                    "VALUES (?, ?, ?, ?, ?, datetime('now'))"
                ),
                (
                    course_id,
                    module["title"],
                    module["id"],
                    module_index,
                    1,
                ),
            )
            module_id = cursor.lastrowid
            for lesson_index, lesson in enumerate(module.get("lessons", []), start=1):
                conn.execute(
                    (
                        "INSERT INTO course_lessons "
                        "(course_id, module_id, title, slug, content_md, content_html, "
                        "position, public, date_created) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))"
                    ),
                    (
                        course_id,
                        module_id,
                        lesson["title"],
                        lesson["id"],
                        lesson["content_md"],
                        lesson["content_html"],
                        lesson_index,
                        1,
                    ),
                )
        _write_course_metadata(course_id, course)
        _write_course_structure(course_id, modules)
        seeded.append(course_id)
    return seeded


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Ensure course schema exists and seed introductory course content.",
    )
    parser.add_argument(
        "--database",
        type=Path,
        default=Path("database.db"),
        help="Path to the SQLite database (default: database.db)",
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help="Skip the confirmation prompt.",
    )
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> None:
    args = parse_args(argv)

    if not args.database.exists():
        raise SystemExit(f"Database not found: {args.database}")

    if not args.yes:
        response = input(
            "This migration will update the course schema and seed introductory courses. "
            "Continue? [y/N] "
        ).strip().lower()
        if response != "y":
            print("Aborting…")
            return

    with connect(args.database) as conn:
        altered_tables = ensure_course_tables(conn)
        if altered_tables:
            conn.commit()
            print("Updated course schema columns:")
            for column in altered_tables:
                print(f"  {column}")
        else:
            print("Course schema already up to date.")

        seeded_courses = seed_courses(conn)
        if seeded_courses:
            conn.commit()
            print("Seeded introductory courses:")
            for course_id in seeded_courses:
                print(f"  {course_id}")
        else:
            print("Introductory courses already seeded.")


if __name__ == "__main__":
    main()
