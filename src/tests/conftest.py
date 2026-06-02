import os
import sys
from pathlib import Path
import pytest

from cs50 import SQL


# Ensure the project root (containing application.py) is on the import path
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

Path("logs").mkdir(parents=True, exist_ok=True)
Path("dl").mkdir(parents=True, exist_ok=True)
Path("metadata").mkdir(parents=True, exist_ok=True)
Path("metadata/contests").mkdir(parents=True, exist_ok=True)
Path("metadata/problems").mkdir(parents=True, exist_ok=True)
Path("metadata/announcements").mkdir(parents=True, exist_ok=True)
Path("backups").mkdir(parents=True, exist_ok=True)
with open("secret_key.txt", "w") as file:
    file.write("testing_secret_key")

from application import app, limiter  # noqa


@pytest.fixture(autouse=True)
def _clean_runtime_flags():
    """Ensure global on-disk flags can't leak between tests.

    A test that enables maintenance mode and then fails (e.g. on an
    assertion) would otherwise leave the ``maintenance_mode`` file behind,
    making every subsequent test return HTTP 503.
    """
    for flag in ("maintenance_mode",):
        if os.path.exists(flag):
            os.remove(flag)
    yield
    for flag in ("maintenance_mode",):
        if os.path.exists(flag):
            os.remove(flag)


@pytest.fixture
def client():
    app.config['TESTING'] = True
    app.config['USE_CAPTCHA'] = False
    app.config['WTF_CSRF_ENABLED'] = False
    app.config['SECRET_KEY'] = 'testing_secret_key'
    app.config['RATELIMIT_ENABLED'] = False
    limiter.enabled = False
    return app.test_client()


@pytest.fixture
def database():
    # Reset by dropping existing tables rather than truncating the file with
    # open("w"): the application's db connection (created at import) keeps the
    # file open, and truncating it underneath that connection causes
    # order-dependent "no such table" errors. Dropping tables commits cleanly
    # and is visible to every connection.
    db = SQL("sqlite:///database_test.db")
    existing = db.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")
    for row in existing:
        db.execute("DROP TABLE IF EXISTS \"%s\"" % row["name"])
    db.execute(
        ("CREATE TABLE 'users' ('id' integer PRIMARY KEY NOT NULL, "
         "'username' varchar(20) NOT NULL, 'password' varchar(64) NOT NULL, "
         "'email' varchar(128), 'join_date' datetime NOT NULL DEFAULT (0), "
         "'banned' boolean NOT NULL DEFAULT (0), "
         "'verified' boolean NOT NULL DEFAULT (0), 'twofa' boolean NOT NULL DEFAULT (0), "
         "'api' varchar(36), 'total_points' integer NOT NULL DEFAULT(0), "
         "'contests_completed' integer NOT NULL DEFAULT(0), "
         "'problems_solved' integer NOT NULL DEFAULT(0), "
         "'team_account' boolean NOT NULL DEFAULT (0), "
         "'show_global_tags' boolean NOT NULL DEFAULT(1), "
         "'timed_mode' boolean NOT NULL DEFAULT(0), "
         "'streak' boolean NOT NULL DEFAULT(0), "
         "'rating' integer, 'admin' boolean NOT NULL DEFAULT(0), "
         "'profile_customize' integer DEFAULT(1048575), "
         "'zen_onboarding_complete' boolean NOT NULL DEFAULT(0), "
         "'api_key_create_date' datetime NOT NULL DEFAULT('1970-01-01 00:00:00'), "
         "'streak_last_date' text, 'streak_restores' integer NOT NULL DEFAULT(2), "
         "'streak_restore_month' text)"))
    db.execute(
        ("CREATE TABLE 'submissions' ('id' integer PRIMARY KEY NOT NULL, "
         "'date' datetime NOT NULL DEFAULT(datetime('now')), 'user_id' integer NOT NULL, "
         "'problem_id' varchar(32) NOT NULL, 'contest_id' varchar(32), "
         "'correct' boolean NOT NULL, 'submitted' text NOT NULL DEFAULT(''), "
         "'point_gained' integer NOT NULL DEFAULT(0), "
         "'graded' boolean NOT NULL DEFAULT(0), 'mobile' boolean DEFAULT(0), "
         "'zen' boolean NOT NULL DEFAULT(0))"))
    db.execute(
        ("CREATE TABLE 'problems' ('id' varchar(64) NOT NULL UNIQUE, "
         "'name' varchar(256) NOT NULL, 'point_value' integer NOT NULL DEFAULT (0), "
         "'category' varchar(64), 'flag' varchar(256) NOT NULL, "
         "'draft' boolean NOT NULL DEFAULT(0), "
         "'flag_hint' varchar(256) NOT NULL DEFAULT(''), "
         "'instanced' boolean NOT NULL DEFAULT(0), "
         "'contest_problem' boolean NOT NULL DEFAULT(0), "
         "'contest_problem_num' integer NOT NULL DEFAULT(0), "
         "'private_org' integer, 'private' boolean NOT NULL DEFAULT(0))"))
    db.execute(
        ("CREATE TABLE 'contests' ('id' varchar(32) NOT NULL UNIQUE, "
         "'name' varchar(256) NOT NULL, 'start' datetime NOT NULL, "
         "'end' datetime NOT NULL, 'scoreboard_visible' boolean NOT NULL DEFAULT (1), "
         "'scoreboard_key' varchar(36), 'duration_seconds' integer, "
         "'window_time_seconds' integer NOT NULL DEFAULT(-1), "
         "'use_window_timer' boolean NOT NULL DEFAULT(0), "
         "'default_submission_limit' integer NOT NULL DEFAULT(-1), "
         "'team_contest' boolean NOT NULL DEFAULT(0), "
         "'show_verdict' boolean NOT NULL DEFAULT(1), 'export_category' varchar(64), "
         "'private_org' integer, 'private' boolean NOT NULL DEFAULT(0), "
         "'style' varchar(64) NOT NULL DEFAULT('standard'), "
         "'rated' boolean NOT NULL DEFAULT(0), 'weight' real NOT NULL DEFAULT(0), "
         "'group_id' varchar(32))"))
    db.execute(
        ("CREATE TABLE 'announcements' ('id' integer PRIMARY KEY NOT NULL, "
         "'name' varchar(256) NOT NULL, 'date' datetime NOT NULL)"))
    db.execute(
        ("CREATE TABLE 'contest_users' ('contest_id' varchar(32) NOT NULL, "
         "'user_id' integer NOT NULL, 'points' integer NOT NULL DEFAULT(0), "
         "'lastAC' datetime, 'hidden' integer NOT NULL DEFAULT(0), 'time_end' datetime)"))
    db.execute(
        ("CREATE TABLE 'contest_solved' ('contest_id' varchar(32) NOT NULL, "
         "'user_id' integer NOT NULL, 'problem_id' varchar(64) NOT NULL)"))
    db.execute(
        ("CREATE TABLE 'contest_problems' ('contest_id' varchar(32) NOT NULL, "
         "'problem_id' varchar(64) NOT NULL, 'name' varchar(256) NOT NULL, "
         "'point_value' integer NOT NULL DEFAULT(0), 'category' varchar(64), "
         "'flag' varchar(256) NOT NULL, 'draft' boolean NOT NULL DEFAULT(0), "
         "'score_min' integer NOT NULL DEFAULT(0), "
         "'score_max' integer NOT NULL DEFAULT(0), "
         "'score_users' integer NOT NULL DEFAULT(-1), "
         "'flag_hint' varchar(256) NOT NULL DEFAULT(''), "
         "'instanced' boolean NOT NULL DEFAULT(0))"))
    db.execute(
        ("CREATE TABLE 'problem_solved' ('user_id' integer NOT NULL, "
         "'problem_id' varchar(64) NOT NULL)"))
    db.execute(
        ("CREATE TABLE user_perms ('id' integer PRIMARY KEY NOT NULL, "
         "'user_id' integer NOT NULL, 'perm_id' integer NOT NULL)"))
    db.execute(
        ("CREATE TABLE 'api_keys' ('apikey' varchar(64) NOT NULL, "
         "'apikeycreationdate' datetime NOT NULL, 'id' integer NOT NULL, "
         "'platform' varchar(32) NOT NULL)"))
    db.execute(
        ("CREATE TABLE 'courses' ('id' varchar(64) PRIMARY KEY NOT NULL, "
         "'name' varchar(256) NOT NULL, 'slug' varchar(128), "
         "'public' boolean NOT NULL DEFAULT(0), "
         "'date_created' datetime NOT NULL, 'date_updated' datetime)"))
    db.execute(
        ("CREATE TABLE 'course_modules' ('id' integer PRIMARY KEY AUTOINCREMENT NOT NULL, "
         "'course_id' varchar(64) NOT NULL, 'title' varchar(256) NOT NULL, "
         "'slug' varchar(128), 'position' integer NOT NULL DEFAULT(0), "
         "'public' boolean NOT NULL DEFAULT(0), "
         "'date_created' datetime NOT NULL DEFAULT(datetime('now')), "
         "'date_updated' datetime, FOREIGN KEY (course_id) REFERENCES courses(id))"))
    db.execute(
        ("CREATE TABLE 'course_lessons' ('id' integer PRIMARY KEY AUTOINCREMENT NOT NULL, "
         "'module_id' integer NOT NULL, 'title' varchar(256) NOT NULL, "
         "'slug' varchar(128), 'content_md' text NOT NULL DEFAULT(''), "
         "'content_html' text NOT NULL DEFAULT(''), "
         "'position' integer NOT NULL DEFAULT(0), "
         "'public' boolean NOT NULL DEFAULT(0), "
         "'date_created' datetime NOT NULL DEFAULT(datetime('now')), "
         "'date_updated' datetime, FOREIGN KEY (module_id) REFERENCES course_modules(id))"))
    db.execute(
        ("CREATE TABLE 'course_enrollments' ('id' integer PRIMARY KEY AUTOINCREMENT NOT NULL, "
         "'course_id' varchar(64) NOT NULL, 'user_id' integer NOT NULL, "
         "'status' varchar(32) NOT NULL DEFAULT('active'), "
         "'date_enrolled' datetime NOT NULL DEFAULT(datetime('now')), "
         "FOREIGN KEY (course_id) REFERENCES courses(id), "
         "FOREIGN KEY (user_id) REFERENCES users(id), "
         "UNIQUE (course_id, user_id))"))
    db.execute(
        ("CREATE TABLE 'course_progress' ('id' integer PRIMARY KEY AUTOINCREMENT NOT NULL, "
         "'course_id' varchar(64) NOT NULL, 'module_id' integer, "
         "'lesson_id' integer, 'user_id' integer NOT NULL, "
         "'status' varchar(32) NOT NULL DEFAULT('not_started'), "
         "'progress_percent' integer NOT NULL DEFAULT(0), "
         "'last_viewed' datetime, "
         "'updated_at' datetime NOT NULL DEFAULT(datetime('now')), "
         "FOREIGN KEY (course_id) REFERENCES courses(id), "
         "FOREIGN KEY (module_id) REFERENCES course_modules(id), "
         "FOREIGN KEY (lesson_id) REFERENCES course_lessons(id), "
         "FOREIGN KEY (user_id) REFERENCES users(id))"))
    db.execute(
        ("CREATE TABLE 'course_resources' ('id' integer PRIMARY KEY AUTOINCREMENT NOT NULL, "
         "'lesson_id' integer NOT NULL, 'name' varchar(256) NOT NULL, "
         "'resource_type' varchar(64) NOT NULL DEFAULT('link'), 'url' text, "
         "'position' integer NOT NULL DEFAULT(0), 'public' boolean NOT NULL DEFAULT(1), "
         "'date_created' datetime NOT NULL DEFAULT(datetime('now')), "
         "FOREIGN KEY (lesson_id) REFERENCES course_lessons(id))"))
    db.execute("CREATE INDEX idx_courses_public ON courses(public)")
    db.execute("CREATE INDEX idx_courses_slug ON courses(slug)")
    db.execute("CREATE INDEX idx_course_modules_slug ON course_modules(slug)")
    db.execute("CREATE INDEX idx_course_lessons_slug ON course_lessons(slug)")
    db.execute("CREATE INDEX idx_course_progress_user_course ON course_progress(user_id, course_id)")
    db.execute("CREATE INDEX idx_course_progress_user_lesson ON course_progress(user_id, lesson_id)")
    db.execute(
        ("CREATE TABLE 'organizations' ('id' integer PRIMARY KEY NOT NULL, "
         "'name' varchar(256) NOT NULL, 'private' boolean NOT NULL DEFAULT(0), "
         "'owner_id' integer NOT NULL, "
         "'date_created' datetime NOT NULL DEFAULT(datetime('now')), "
         "'join_code' varchar(64), UNIQUE(name) ON CONFLICT ABORT)"))
    db.execute(
        ("CREATE TABLE 'organization_members' ('org_id' integer NOT NULL, "
         "'user_id' integer NOT NULL, 'admin' boolean NOT NULL DEFAULT(0), "
         "'date_joined' datetime NOT NULL DEFAULT(datetime('now')), "
         "UNIQUE(org_id, user_id) ON CONFLICT ABORT)"))
    db.execute(
        ("CREATE TABLE 'rating_updates' ('id' integer PRIMARY KEY NOT NULL, "
         "'user_id' integer NOT NULL, 'contest_id' varchar(32) NOT NULL, "
         "'rating' integer NOT NULL, 'date' datetime NOT NULL)"))
    db.execute("CREATE TABLE 'bookmarks' ('uid' integer, 'pid' varchar(64))")
    db.execute(
        ("CREATE TABLE 'tags' ('id' integer PRIMARY KEY NOT NULL, "
         "'name' varchar(256) NOT NULL UNIQUE)"))
    db.execute(
        ("CREATE TABLE 'problem_tags' ('id' integer PRIMARY KEY NOT NULL, "
         "'tag_id' integer NOT NULL, 'problem_id' varchar(64) NOT NULL, "
         "UNIQUE(tag_id, problem_id) ON CONFLICT IGNORE)"))
    db.execute(
        ("CREATE TABLE 'problem_list' ('id' integer PRIMARY KEY AUTOINCREMENT, "
         "'org_id' integer DEFAULT(0), 'name' varchar(256))"))
    db.execute(
        "CREATE TABLE 'problem_in_list' ('pid' varchar(64), 'list_id' integer DEFAULT(0))")
    db.execute("CREATE TABLE 'problem_todo' ('id' varchar(64), 'name' varchar(256))")
    db.execute(
        ("CREATE TABLE 'interest' ('uid' integer NOT NULL, 'pid' varchar(64) NOT NULL, "
         "'interest' float, PRIMARY KEY (uid, pid))"))
    return db
