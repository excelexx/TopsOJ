"""Utility script for one-off maintenance tasks.

This migration performs the following corrective actions:

1. Reset passwords for a set of team accounts based on their e-mail
   address and report the new passwords.
2. Tidy up the rotated application logs by correcting common
   misspellings of "tokenization" that were accidentally introduced while
   logging errors.
3. Award a one-point bonus to contest users who submitted a specific
   value for a specific problem in a specific contest.
4. Mark all existing users as verified.
5. Ensure the courses schema exists and seed introductory course content.

Run this script from the project root once to apply the fixes::

    python -m migrate --yes

Use ``--database`` and ``--logs-dir`` to override the default locations
when necessary.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

from werkzeug.security import generate_password_hash

from helpers import USER_PERM, generate_password

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
TOKENIZATION_MISSPELLINGS = {
    "tokeniztion": "tokenization",
    "tokenizaiton": "tokenization",
    "tokenizaitions": "tokenizations",
    "tokanization": "tokenization",
    "Tokeniztion": "Tokenization",
    "Tokenizaiton": "Tokenization",
    "Tokanization": "Tokenization",
}

TEAM_USERNAME_UPDATES: Tuple[Tuple[str, str], ...] = (
    ("duoduozhaoduoduo@gmail.com", "[TEAM]-Zch10"),
    ("ryan.shilpsan@gmail.com", "[TEAM]-GammaMath_VORTEX"),
    ("wamocommittee@gmail.com", "[TEAM]-WAMO"),
    ("aditajpatil2008@gmail.com", "[TEAM]-Baigani-Dhoomketu"),
    ("passioneeagle22@gmail.com", "[TEAM]-passionateeaglechaphamions_23"),
    ("ssnelluri@gmail.com", "[TEAM]-The_Pupils_of_Sensei_Vincent"),
    ("nuclearampeiffel@gmail.com", "[TEAM]-300mm_Solo_Squad"),
    ("andrew11securities@gmail.com", "[TEAM]-pleading_face"),
    ("teamnorzick@gmail.com", "[TEAM]-NORZICK"),
    ("infinitessimallerintellect@gmail.com", "[TEAM]-Infinitessimaller_Intellect"),
    ("teamunemployment161@gmail.com", "[TEAM]-Unemployment"),
    ("chaitrali.ashtekar@gmail.com", "[TEAM]-Panther_Creek_High_School"),
    ("chenweric2009@gmail.com", "[TEAM]-ricE"),
    ("lpieleanu@outlook.com", "[TEAM]-goon_platoon"),
    ("adamfantopsojteam@gmail.com", "[TEAM]-The_best_team_ever_with_Leo_Ji"),
    ("teamnamecontestuser@gmail.com", "[TEAM]-orang_farmers"),
    ("zjohnathan314@gmail.com", "[TEAM]-Yankees"),
    ("riyanrocks1234@outlook.com", "[TEAM]-3brown1yellow"),
    ("applestarmath@gmail.com", "[TEAM]-ahyeetus_and_friends"),
    ("vihaan.s.anand@gmail.com", "[TEAM]-infinitelooplabs"),
    ("mayhapsperbechance@gmail.com", "[TEAM]-mayhapsperbechance"),
    ("topsojtrolls@gmail.com", "[TEAM]-Aura_Farmer"),
)

CONTEST_SCORE_BUMP = {
    "contest_id": "holiday-2026-indiv",
    "problem_id": "p04",
    "submitted_value": "85",
    "increment": 1,
}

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
# Team password resets
# ---------------------------------------------------------------------------


def is_superadmin(conn: sqlite3.Connection, user_id: int) -> bool:
    row = conn.execute(
        "SELECT 1 FROM user_perms WHERE user_id = ? AND perm_id = ?",
        (user_id, USER_PERM["SUPERADMIN"]),
    ).fetchone()
    return row is not None


def reset_team_passwords(
    conn: sqlite3.Connection,
) -> Tuple[List[Tuple[int, str, str]], List[Tuple[int, str, str]]]:
    resets: List[Tuple[int, str, str]] = []
    bad_team_emails: List[Tuple[int, str, str]] = []
    for email, _ in TEAM_USERNAME_UPDATES:
        rows = list(
            conn.execute(
                "SELECT id, username, email, team_account FROM users WHERE lower(email) = lower(?)",
                (email,),
            )
        )
        if not rows:
            continue
        for row in rows:
            user_id = row["id"]
            username = row["username"]
            if not row["team_account"]:
                bad_team_emails.append((user_id, username, row["email"]))
                continue
            if is_superadmin(conn, user_id):
                continue
            password = generate_password()
            conn.execute(
                "UPDATE users SET password = ? WHERE id = ?",
                (generate_password_hash(password), user_id),
            )
            resets.append((user_id, username, password))
    return resets, bad_team_emails


# ---------------------------------------------------------------------------
# Log clean-up
# ---------------------------------------------------------------------------


def fix_tokenization_issues(logs_dir: Path) -> List[Path]:
    if not logs_dir.exists():
        return []

    changed_files: List[Path] = []
    for log_file in sorted(logs_dir.glob("**/application.log")):
        original = log_file.read_text(encoding="utf-8", errors="ignore")
        fixed = original
        for typo, replacement in TOKENIZATION_MISSPELLINGS.items():
            fixed = fixed.replace(typo, replacement)
        if fixed != original:
            log_file.write_text(fixed, encoding="utf-8")
            changed_files.append(log_file)
    return changed_files


# ---------------------------------------------------------------------------
# Contest scoring adjustments
# ---------------------------------------------------------------------------


def bump_contest_scores_for_submission(
    conn: sqlite3.Connection,
    *,
    contest_id: str,
    problem_id: str,
    submitted_value: str,
    increment: int = 1,
) -> List[int]:
    user_rows = conn.execute(
        ("SELECT DISTINCT user_id FROM submissions "
         "WHERE contest_id = :cid AND problem_id = :pid AND submitted = :submitted"),
        {"cid": contest_id, "pid": problem_id, "submitted": submitted_value},
    ).fetchall()
    user_ids = [row["user_id"] for row in user_rows]
    if not user_ids:
        return []

    placeholders = ", ".join("?" for _ in user_ids)
    conn.execute(
        ("UPDATE contest_users SET points = points + ? "
         f"WHERE contest_id = ? AND user_id IN ({placeholders})"),
        (increment, contest_id, *user_ids),
    )
    return user_ids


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
        description=(
            "Reset team passwords, verify users, fix log typos, adjust contest scores, "
            "and ensure course schema/seed data."
        ),
    )
    parser.add_argument(
        "--database",
        type=Path,
        default=Path("database.db"),
        help="Path to the SQLite database (default: database.db)",
    )
    parser.add_argument(
        "--logs-dir",
        type=Path,
        default=Path("logs"),
        help="Directory that contains application.log files (default: logs)",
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
            "This migration will reset team passwords, verify users, update course schema, "
            "seed introductory courses, modify log files, and adjust contest scores. "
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

        resets, bad_team_emails = reset_team_passwords(conn)
        if resets:
            conn.commit()
            print("Reset team account passwords:")
            for user_id, username, password in resets:
                print(f"  user {user_id} ({username}): {password}")
        else:
            print("No team account passwords needed resets.")
        if bad_team_emails:
            print("Bad team emails:")
            for user_id, username, email in bad_team_emails:
                print(f"  user {user_id} ({username}) -> {email}")

        verified_count = conn.execute(
            "UPDATE users SET verified = 1 WHERE verified = 0"
        ).rowcount
        if verified_count:
            conn.commit()
            print(f"Verified {verified_count} users.")
        else:
            print("All users already verified.")

        score_users = bump_contest_scores_for_submission(
            conn,
            contest_id=CONTEST_SCORE_BUMP["contest_id"],
            problem_id=CONTEST_SCORE_BUMP["problem_id"],
            submitted_value=CONTEST_SCORE_BUMP["submitted_value"],
            increment=CONTEST_SCORE_BUMP["increment"],
        )
        if score_users:
            conn.commit()
            print(
                "Adjusted contest scores for users:",
                ", ".join(str(user_id) for user_id in score_users),
            )
        else:
            print("No contest users matched the score adjustment criteria.")

    changed_logs = fix_tokenization_issues(args.logs_dir)
    if changed_logs:
        print("Corrected tokenization spelling in:")
        for path in changed_logs:
            print(f"  {path}")
    else:
        print("No tokenization typos found in application logs.")


if __name__ == "__main__":
    main()
