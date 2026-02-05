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
    open("database_test.db", "w").close()
    db = SQL("sqlite:///database_test.db")
    db.execute(
        ("CREATE TABLE 'users' ('id' integer PRIMARY KEY NOT NULL, "
         "'username' varchar(20) NOT NULL, 'password' varchar(64) NOT NULL, "
         "'email' varchar(128), 'join_date' datetime NOT NULL DEFAULT (0), "
         "'banned' boolean NOT NULL DEFAULT (0), "
         "'verified' boolean NOT NULL DEFAULT (0), 'twofa' boolean NOT NULL DEFAULT (0), "
         "'api' varchar(36), 'total_points' integer NOT NULL DEFAULT(0), "
         "'contests_completed' integer NOT NULL DEFAULT(0), "
         "'problems_solved' integer NOT NULL DEFAULT(0), 'team_account' boolean NOT NULL DEFAULT (0))"))
    db.execute(
        ("CREATE TABLE 'submissions' ('sub_id' integer PRIMARY KEY NOT NULL, "
         "'date' datetime NOT NULL, 'user_id' integer NOT NULL, "
         "'problem_id' varchar(32) NOT NULL, 'contest_id' varchar(32), "
         "'correct' boolean NOT NULL, 'submitted' text NOT NULL DEFAULT(''))"))
    db.execute(
        ("CREATE TABLE 'problems' ('id' varchar(64) NOT NULL, "
         "'name' varchar(256) NOT NULL, 'point_value' integer NOT NULL DEFAULT (0), "
         "'category' varchar(64), 'flag' varchar(256) NOT NULL, "
         "'draft' boolean NOT NULL DEFAULT(0), "
         "'flag_hint' varchar(256) NOT NULL DEFAULT(''), "
         "'instanced' boolean NOT NULL DEFAULT(0))"))
    db.execute(
        ("CREATE TABLE 'contests' ('id' varchar(32) NOT NULL, "
         "'name' varchar(256) NOT NULL, 'start' datetime NOT NULL, "
         "'end' datetime NOT NULL, 'scoreboard_visible' boolean NOT NULL DEFAULT (1), "
         "'scoreboard_key' varchar(36), 'duration_seconds' integer, 'use_window_timer' boolean NOT NULL DEFAULT(1))"))
    db.execute(
        ("CREATE TABLE 'courses' ('id' varchar(64) NOT NULL, "
         "'name' varchar(256) NOT NULL, 'public' boolean NOT NULL DEFAULT(0), "
         "'date_created' datetime NOT NULL)"))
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
        ("CREATE TABLE 'course_enrollments' ('user_id' integer NOT NULL, "
         "'course_id' varchar(64) NOT NULL, "
         "'enrolled_at' datetime NOT NULL DEFAULT (datetime('now')), "
         "PRIMARY KEY ('user_id', 'course_id'))"))
    db.execute(
        ("CREATE TABLE 'course_progress' ('user_id' integer NOT NULL, "
         "'course_id' varchar(64) NOT NULL, "
         "'progress_percent' integer NOT NULL DEFAULT(0), "
         "'completed_at' datetime, 'last_accessed' datetime, "
         "PRIMARY KEY ('user_id', 'course_id'))"))
    db.execute(
        ("CREATE TABLE user_perms ('id' integer PRIMARY KEY NOT NULL, "
         "'user_id' integer NOT NULL, 'perm_id' integer NOT NULL)"))
    db.execute(
        ("CREATE TABLE 'api_keys' ('apikey' varchar(64) NOT NULL, "
         "'apikeycreationdate' datetime NOT NULL, 'id' integer NOT NULL, "
         "'platform' varchar(32) NOT NULL)"))
    return db
