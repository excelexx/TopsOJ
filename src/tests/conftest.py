import os
import sys
from pathlib import Path
import pytest

from cs50 import SQL


# Ensure the project root (containing application.py) is on the import path
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


# ---------------------------------------------------------------------------
# Production-data guard.
#
# This suite treats every mutable path as CWD-relative and destroys state on
# purpose: _reset_runtime_state() empties metadata/problems, metadata/contests
# and dl/ before *and* after every test, and the `database` fixture DROPs
# tables. On a deployed server those paths are symlinks into the live data
# directory, so running pytest from the app root wipes real problem metadata.
# Refuse to start when the working tree looks like a deployment.
# ---------------------------------------------------------------------------
_LIVE_PATHS = ("metadata", "dl", "static", "logs", "backups",
               "problemdatabase.db", "database.db")


def _deployment_markers():
    """Return human-readable reasons the CWD looks like a live deployment."""
    markers = []
    for name in _LIVE_PATHS:
        path = Path(name)
        if path.is_symlink():
            markers.append(f"{name} -> {os.readlink(path)}")
        elif name.endswith(".db") and path.exists() and path.stat().st_size > 0:
            markers.append(f"{name} (live database, "
                           f"{path.stat().st_size // 1024} KiB)")
    return markers


_MARKERS = _deployment_markers()
if _MARKERS and os.getenv("TOPSOJ_ALLOW_LIVE_DATA") != "1":
    pytest.exit(
        "Refusing to run the test suite against live data.\n\n"
        "The working directory looks like a deployment:\n  "
        + "\n  ".join(_MARKERS)
        + "\n\nThe suite deletes everything under metadata/problems, "
          "metadata/contests and dl/ around every test, so running it here "
          "would destroy production data. Run it from a clean checkout "
          "instead. Set TOPSOJ_ALLOW_LIVE_DATA=1 only if you understand that "
          "it will erase those directories.",
        returncode=2,
    )

Path("logs").mkdir(parents=True, exist_ok=True)
Path("dl").mkdir(parents=True, exist_ok=True)
Path("metadata").mkdir(parents=True, exist_ok=True)
Path("metadata/contests").mkdir(parents=True, exist_ok=True)
Path("metadata/problems").mkdir(parents=True, exist_ok=True)
Path("metadata/announcements").mkdir(parents=True, exist_ok=True)
Path("backups").mkdir(parents=True, exist_ok=True)
# Flask serves /static from here; provide a favicon so asset tests pass even
# though the real static/ directory is a deploy-time symlink (gitignored).
Path("static").mkdir(parents=True, exist_ok=True)
if not Path("static/favicon.png").exists():
    Path("static/favicon.png").write_bytes(b"\x89PNG\r\n\x1a\n")
# Only seed a key when there isn't one. Overwriting unconditionally replaced a
# deployment's real secret_key.txt with a publicly-known value; the `client`
# fixture sets app.config['SECRET_KEY'] directly, so tests never needed the
# file to contain this particular string.
if not Path("secret_key.txt").exists():
    with open("secret_key.txt", "w") as file:
        file.write("testing_secret_key")

from application import app, limiter  # noqa


def _reset_runtime_state():
    """Remove on-disk state that tests create so it can't leak between them."""
    # Drop cached query results so a value cached by one test (e.g. the homepage
    # weekly leaderboard) can't bleed into another.
    from services.cache import query_cache
    query_cache.invalidate()
    # The submission_locks DDL runs once per process, but the database fixture
    # drops every table between tests, so force re-creation for each test.
    import helpers
    helpers._SUBMISSION_LOCKS_READY = False
    for flag in ("maintenance_mode",):
        if os.path.exists(flag):
            os.remove(flag)
    # Per-contest/problem metadata directories are created by create routes;
    # leaving them behind makes os.makedirs() fail in a later test.
    import shutil
    for base in ("metadata/contests", "metadata/problems", "dl"):
        if os.path.isdir(base):
            for name in os.listdir(base):
                path = os.path.join(base, name)
                shutil.rmtree(path, ignore_errors=True) if os.path.isdir(path) \
                    else os.remove(path)


@pytest.fixture(autouse=True)
def _clean_runtime_flags():
    _reset_runtime_state()
    yield
    _reset_runtime_state()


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
         "'username' varchar(20) NOT NULL UNIQUE, 'password' varchar(64) NOT NULL, "
         "'email' varchar(128) UNIQUE, 'join_date' datetime NOT NULL DEFAULT (0), "
         "'banned' boolean NOT NULL DEFAULT (0), "
         "'verified' boolean NOT NULL DEFAULT (0), 'twofa' boolean NOT NULL DEFAULT (0), "
         "'api' varchar(36) UNIQUE, 'total_points' integer NOT NULL DEFAULT(0), "
         "'contests_completed' integer NOT NULL DEFAULT(0), "
         "'problems_solved' integer NOT NULL DEFAULT(0), "
         "'team_account' boolean NOT NULL DEFAULT (0), "
         "'account_status' text NOT NULL DEFAULT ('active'), "
         "'auth_version' integer NOT NULL DEFAULT (1), "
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
         "'zen' boolean NOT NULL DEFAULT(0), 'submitted_by' integer)"))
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
         "'freeze_seconds' integer NOT NULL DEFAULT(0), "
         "'group_id' varchar(32))"))
    db.execute(
        ("CREATE TABLE 'announcements' ('id' integer PRIMARY KEY NOT NULL, "
         "'name' varchar(256) NOT NULL, 'date' datetime NOT NULL)"))
    db.execute(
        ("CREATE TABLE 'contest_users' ('contest_id' varchar(32) NOT NULL, "
         "'user_id' integer NOT NULL, 'team_id' integer, 'lastAC' datetime, "
         "'hidden' integer NOT NULL DEFAULT(0), 'end_time' datetime, "
         "'submitted' boolean NOT NULL DEFAULT(0), 'points' real NOT NULL DEFAULT(0.0), "
         "'rating' integer, 'admin' boolean NOT NULL DEFAULT(0), "
         "UNIQUE(contest_id, user_id) ON CONFLICT ABORT)"))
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
         "'instanced' boolean NOT NULL DEFAULT(0), "
         "'submission_limit' integer NOT NULL DEFAULT(-1), "
         "'file_submit' boolean NOT NULL DEFAULT(0), "
         "UNIQUE(contest_id, problem_id) ON CONFLICT ABORT)"))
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
    # course_enrollments and course_progress are created lazily at runtime by
    # services.course.ensure_course_tables (keyed by the JSON structure's string
    # lesson ids), so tests exercise the same schema production builds.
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
    db.execute(
        ("CREATE TABLE 'tournaments' ('id' integer PRIMARY KEY, 'name' varchar(256), "
         "'status' integer, 'score' real)"))
    db.execute(
        ("CREATE TABLE 'tournament_contests' ('id' integer PRIMARY KEY, "
         "'contest_id' varchar(32), 'tournament_id' integer, "
         "'score_multiplier' real NOT NULL DEFAULT(1.0), "
         "'category' varchar(16), 'is_bonus' integer)"))
    db.execute(
        ("CREATE TABLE 'tournament_teams' ('id' integer PRIMARY KEY, "
         "'team_user_id' integer, 'team_id' integer, 'tournament_id' integer)"))
    db.execute(
        ("CREATE TABLE 'tournament_team_users' ('id' integer PRIMARY KEY, "
         "'team_user_id' integer, 'user_id' integer, 'tournament_id' integer)"))
    db.execute(
        ("CREATE TABLE 'game_leaderboard' ('id' integer PRIMARY KEY NOT NULL, "
         "'user_id' integer NOT NULL, 'game_type' varchar(64) NOT NULL, "
         "'score' integer NOT NULL DEFAULT(0))"))
    db.execute(
        ("CREATE TABLE 'game_times' ('id' integer PRIMARY KEY NOT NULL, "
         "'user_id' integer NOT NULL, 'game_type' varchar(64) NOT NULL, "
         "'last_play_time' datetime NOT NULL)"))
    db.execute(
        ("CREATE TABLE 'contest_lock' ('contest_id' varchar(32) NOT NULL, "
         "'problem_id' varchar(64) NOT NULL, 'required_id' varchar(64) NOT NULL, "
         "UNIQUE(contest_id, required_id, problem_id) ON CONFLICT IGNORE)"))
    db.execute(
        ("CREATE TABLE 'contest_problem_defaults' ('contest_id' varchar(32) NOT NULL PRIMARY KEY, "
         "'score_type' varchar(16) NOT NULL DEFAULT('static'), 'point_value' integer, "
         "'score_min' integer, 'score_max' integer, 'score_users' integer, "
         "'category' varchar(64), 'submission_limit' integer, "
         "'draft' boolean NOT NULL DEFAULT(0), 'file_submit' boolean NOT NULL DEFAULT(0), "
         "'total_problems' integer, 'total_sets' integer, 'problems_per_set' integer)"))
    db.execute(
        ("CREATE TABLE 'messages' ('id' integer PRIMARY KEY NOT NULL, "
         "'sender_id' integer NOT NULL, 'recipient_id' integer NOT NULL, "
         "'date_sent' datetime NOT NULL DEFAULT(datetime('now')), "
         "'message' varchar(1005) NOT NULL, 'read' boolean NOT NULL DEFAULT(0))"))
    db.execute(
        ("CREATE TABLE 'rate_limit' ('id' integer PRIMARY KEY NOT NULL, "
         "'limit_id' string NOT NULL DEFAULT('psubmit'), 'user_id' integer NOT NULL, "
         "'date' datetime DEFAULT(datetime('now')))"))
    # The public staff-roster team_* tables remain opt-in for their legacy
    # compatibility tests. The new competition team tables are canonical.
    import migrate
    competition_tables = {
        "teams", "team_memberships", "team_invitations", "team_join_codes",
        "team_audit_events", "legacy_team_accounts", "contest_team_roster",
        "user_notifications", "contest_registrations",
        "contest_team_registrations", "site_config",
    }
    # contest_users is created above rather than by migrate, but its indexes --
    # including the partial unique index guarding one entry per team per
    # contest -- still have to exist for tests to exercise them.
    indexed_tables = competition_tables | {"contest_users"}
    for statement in migrate.TABLE_MIGRATIONS:
        if migrate._created_table_name(statement) in competition_tables:
            db.execute(statement)
    for statement in migrate.INDEX_MIGRATIONS:
        if migrate._index_target_table(statement) in indexed_tables:
            db.execute(statement)
    for statement in migrate.TRIGGER_MIGRATIONS:
        db.execute(statement)

    # The keyword-search database (problemdatabase.db) is a separate SQLite
    # file/connection used by the problem CRUD routes.
    pdb = SQL("sqlite:///problemdatabase_test.db")
    pdb.execute("DROP TABLE IF EXISTS problems")
    pdb.execute(
        ("CREATE TABLE 'problems' ('problem_id' varchar(64) NOT NULL, "
         "'keyword' TEXT NOT NULL, UNIQUE (problem_id, keyword) ON CONFLICT IGNORE)"))
    return db
