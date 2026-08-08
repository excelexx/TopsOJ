#!/bin/bash

# Make sure important tools are installed
echo "Starting precheck..."
PYTH=$(which python3)
PYTHPIP=$(which pip3)
python3 --version
if [[ $? != 0 ]]; then
    python --version
    if [[ $? != 0 ]]; then
        echo "Python 3 not installed. Make sure you have Python 3 installed and available in PATH."
        echo "**STOPPING**"
        exit 1
    fi
    if [[ $(python --version | grep "Python 3" | wc -c) -eq 0 ]]; then
        echo "Python 3 not installed. Make sure you have Python 3 installed and available in PATH."
        echo "**STOPPING**"
        exit 1
    else
        pip --version
        if [[ $? != 0 ]]; then
            echo "pip not installed. Make sure you have pip installed and available in PATH."
            echo "**STOPPING**"
            exit 1
        fi
        PYTH=$(which python)
        PYTHPIP=$(which pip)
    fi
else
    pip3 --version
    if [[ $? != 0 ]]; then
        echo "pip3 not installed. Make sure you have pip3 installed and available in PATH."
        echo "**STOPPING**"
        exit 1
    fi
fi

if [[ $(which sqlite3 | wc -c) -eq 0 ]]; then
    echo "sqlite3 not installed. Make sure it is installed and available in PATH."
    echo "**STOPPING**"
    exit 1
fi
if [[ $(which nano | wc -c) -eq 0 ]]; then
    echo "nano not installed. Make sure it is installed and available in PATH."
    echo "**STOPPING**"
    exit 1
fi

# Create virtualenv to isolate dependencies
python3 -m venv .
if [[ $? != 0 ]]; then
    echo "venv creation failed. Make sure you have Python 3 and the virtualenv package installed."
    echo "**STOPPING**"
    exit 1
fi
echo "Precheck complete!"
. bin/activate || . Scripts/activate
cd src
echo "Installing dependencies..."
pip install wheel
pip install -r requirements.txt
echo "Data directory (if using Docker, enter the directory that the volume is bound to): "
echo "This directory can be absolute or relative to the src directory"
read DATA_DIR
mkdir "$DATA_DIR"
touch "$DATA_DIR/database.db"
ln -s "$DATA_DIR/database.db" database.db

# Never provision a privileged account with a shared or repository-known
# credential.  Automation may provide TOPSOJ_ADMIN_PASSWORD; interactive
# installs prompt without echoing the password.
if [[ -z "${TOPSOJ_ADMIN_PASSWORD:-}" ]]; then
    read -r -s -p "Choose the initial admin password (12+ characters): " TOPSOJ_ADMIN_PASSWORD
    echo
    read -r -s -p "Confirm the initial admin password: " ADMIN_PASSWORD_CONFIRM
    echo
    if [[ "$TOPSOJ_ADMIN_PASSWORD" != "$ADMIN_PASSWORD_CONFIRM" ]]; then
        echo "Admin passwords do not match. **STOPPING**"
        exit 1
    fi
fi
if [[ ${#TOPSOJ_ADMIN_PASSWORD} -lt 12 ]]; then
    echo "The initial admin password must be at least 12 characters. **STOPPING**"
    exit 1
fi
ADMIN_PASSWORD_HASH=$(TOPSOJ_ADMIN_PASSWORD="$TOPSOJ_ADMIN_PASSWORD" "$PYTH" - <<'PY'
import os
from werkzeug.security import generate_password_hash

print(generate_password_hash(os.environ["TOPSOJ_ADMIN_PASSWORD"], method="pbkdf2:sha256:600000"))
PY
)
unset TOPSOJ_ADMIN_PASSWORD ADMIN_PASSWORD_CONFIRM

echo "Creating database..."
sqlite3 database.db << EOF
CREATE TABLE IF NOT EXISTS "announcements" (
    "id" integer PRIMARY KEY NOT NULL,
    "name" varchar(256) NOT NULL,
    "date" datetime NOT NULL
);
CREATE TABLE IF NOT EXISTS "users" (
    "id" integer PRIMARY KEY NOT NULL,
    "username" varchar(20) NOT NULL UNIQUE,
    "password" varchar(64) NOT NULL,
    "email" varchar(128) UNIQUE,
    "join_date" datetime NOT NULL DEFAULT(0),
    "banned" boolean NOT NULL DEFAULT(0),
    "verified" boolean NOT NULL DEFAULT(0),
    "twofa" boolean NOT NULL DEFAULT(0),
    "api" varchar(256) UNIQUE,
    "total_points" integer NOT NULL DEFAULT(0),
    "contests_completed" integer NOT NULL DEFAULT(0),
    "problems_solved" integer NOT NULL DEFAULT(0),
    "team_account" boolean NOT NULL DEFAULT(0),
    "show_global_tags" boolean NOT NULL DEFAULT(1),
    "timed_mode" boolean NOT NULL DEFAULT(0),
    "streak" boolean NOT NULL DEFAULT(0),
    "rating" integer,
    "admin" boolean NOT NULL DEFAULT(0),
    "profile_customize" integer DEFAULT(1048575),
    "zen_onboarding_complete" boolean NOT NULL DEFAULT(0),
    "api_key_create_date" datetime NOT NULL DEFAULT('1970-01-01 00:00:00'),
    "streak_last_date" text,
    "streak_restores" integer NOT NULL DEFAULT(2),
    "streak_restore_month" text
);
CREATE TABLE IF NOT EXISTS "user_perms" (
    "user_id" integer NOT NULL,
    "perm_id" integer NOT NULL,
    UNIQUE(perm_id, user_id) ON CONFLICT IGNORE
);
CREATE TABLE IF NOT EXISTS "tags" (
    "id" integer PRIMARY KEY NOT NULL,
    "name" varchar(256) NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS "problem_tags" (
    "id" integer PRIMARY KEY NOT NULL,
    "tag_id" integer KEY NOT NULL,
    "problem_id" varchar(64) NOT NULL,
    UNIQUE(tag_id, problem_id) ON CONFLICT IGNORE
);
CREATE TABLE IF NOT EXISTS "submissions" (
    "id" integer PRIMARY KEY NOT NULL,
    "date" datetime NOT NULL DEFAULT(datetime('now')),
    "user_id" integer NOT NULL,
    "problem_id" varchar(32) NOT NULL,
    "contest_id" varchar(32),
    "correct" boolean NOT NULL,
    "submitted" text NOT NULL DEFAULT(''),
    "point_gained" integer NOT NULL DEFAULT(0),
    "graded" boolean NOT NULL DEFAULT(0),
    "mobile" boolean DEFAULT(0)
);
CREATE TABLE IF NOT EXISTS "problems" (
    "id" varchar(64) NOT NULL UNIQUE,
    "name" varchar(256) NOT NULL,
    "point_value" integer NOT NULL DEFAULT(0),
    "category" varchar(64),
    "flag" varchar(256) NOT NULL,
    "draft" boolean NOT NULL DEFAULT(0),
    "flag_hint" varchar(256) NOT NULL DEFAULT(''),
    "instanced" boolean NOT NULL DEFAULT(0),
    "contest_problem" boolean NOT NULL DEFAULT(0),
    "contest_problem_num" integer NOT NULL DEFAULT(0),
    "private_org" integer,
    "private" boolean NOT NULL DEFAULT(0)
);
CREATE TABLE IF NOT EXISTS "problem_solved" (
    "user_id" integer NOT NULL,
    "problem_id" varchar(64) NOT NULL,
    UNIQUE(problem_id, user_id) ON CONFLICT ABORT
);
CREATE TABLE IF NOT EXISTS "contests" (
    "id" varchar(32) NOT NULL UNIQUE,
    "name" varchar(256) NOT NULL,
    "start" datetime NOT NULL,
    "end" datetime NOT NULL,
    "scoreboard_visible" boolean NOT NULL DEFAULT(1),
    "scoreboard_key" varchar(36),
    "duration_seconds" integer,
    "window_time_seconds" integer NOT NULL DEFAULT(-1),
    "use_window_timer" boolean NOT NULL DEFAULT(0),
    "default_submission_limit" integer NOT NULL DEFAULT(-1),
    "team_contest" boolean NOT NULL DEFAULT(0),
    "show_verdict" boolean NOT NULL DEFAULT(1),
    "export_category" varchar(64),
    "private_org" integer,
    "private" boolean NOT NULL DEFAULT(0),
    "style" varchar(64) NOT NULL DEFAULT('standard'),
    "rated" boolean NOT NULL DEFAULT(0),
    "weight" real NOT NULL DEFAULT(0),
    "group_id" varchar(32)
);
CREATE TABLE IF NOT EXISTS "contest_users" (
    "contest_id" varchar(32) NOT NULL,
    "user_id" integer NOT NULL,
    "lastAC" datetime,
    "hidden" integer NOT NULL DEFAULT(0),
    "end_time" datetime,
    "submitted" boolean NOT NULL DEFAULT(0),
    "points" real NOT NULL DEFAULT(0.0),
    "rating" integer,
    "admin" boolean NOT NULL DEFAULT(0),
    UNIQUE(contest_id, user_id) ON CONFLICT ABORT
);
CREATE TABLE IF NOT EXISTS "contest_solved" (
    "contest_id" varchar(32) NOT NULL,
    "user_id" integer NOT NULL,
    "problem_id" varchar(64) NOT NULL,
    UNIQUE(contest_id, user_id, problem_id) ON CONFLICT ABORT
);
CREATE TABLE IF NOT EXISTS "contest_problems" (
    "contest_id" varchar(32) NOT NULL,
    "problem_id" varchar(64) NOT NULL,
    "name" varchar(256) NOT NULL,
    "point_value" integer NOT NULL DEFAULT(0),
    "category" varchar(64),
    "flag" varchar(256) NOT NULL,
    "draft" boolean NOT NULL DEFAULT(0),
    "score_min" integer NOT NULL DEFAULT(0),
    "score_max" integer NOT NULL DEFAULT(0),
    "score_users" integer NOT NULL DEFAULT(-1),
    "flag_hint" varchar(256) NOT NULL DEFAULT(''),
    "instanced" boolean NOT NULL DEFAULT(0),
    "submission_limit" integer NOT NULL DEFAULT(-1),
    "file_submit" boolean NOT NULL DEFAULT(0),
    UNIQUE(contest_id, problem_id) ON CONFLICT ABORT
);
CREATE TABLE IF NOT EXISTS "contest_lock" (
    "contest_id" varchar(32) NOT NULL,
    "problem_id" varchar(64) NOT NULL,
    "required_id" varchar(64) NOT NULL,
    UNIQUE(contest_id, required_id, problem_id) ON CONFLICT IGNORE
);
CREATE TABLE IF NOT EXISTS "rate_limit" (
    "id" integer PRIMARY KEY NOT NULL,
    "limit_id" string NOT NULL DEFAULT('psubmit'),
    "user_id" integer NOT NULL,
    "date" datetime DEFAULT(datetime('now'))
);
CREATE TABLE IF NOT EXISTS "game_leaderboard" (
    "id" integer PRIMARY KEY NOT NULL,
    "user_id" integer NOT NULL,
    "game_type" varchar(64) NOT NULL,
    "score" integer NOT NULL DEFAULT(0)
);
CREATE TABLE IF NOT EXISTS "game_times" (
    "id" integer PRIMARY KEY NOT NULL,
    "user_id" integer NOT NULL,
    "game_type" varchar(64) NOT NULL,
    "last_play_time" datetime NOT NULL
);
CREATE TABLE "organizations" (
    "id" integer PRIMARY KEY NOT NULL,
    "name" varchar(256) NOT NULL,
    "private" boolean NOT NULL DEFAULT(0),
    "owner_id" integer NOT NULL,
    "date_created" datetime NOT NULL DEFAULT(datetime('now')),
    "join_code" varchar(64),
    UNIQUE(name) ON CONFLICT ABORT
);
CREATE TABLE "organization_members" (
    "org_id" integer NOT NULL,
    "user_id" integer NOT NULL,
    "admin" boolean NOT NULL DEFAULT(0),
    "date_joined" datetime NOT NULL DEFAULT(datetime('now')),
    UNIQUE(org_id, user_id) ON CONFLICT ABORT
);
CREATE TABLE "messages" (
    "id" integer PRIMARY KEY NOT NULL,
    "sender_id" integer NOT NULL,
    "recipient_id" integer NOT NULL,
    "date_sent" datetime NOT NULL DEFAULT(datetime('now')),
    "message" varchar(1005) NOT NULL,
    "read" boolean NOT NULL DEFAULT(0)
);
CREATE TABLE IF NOT EXISTS "rating_updates" (
    "id" integer PRIMARY KEY NOT NULL,
    "user_id" integer NOT NULL,
    "contest_id" varchar(32) NOT NULL,
    "rating" integer NOT NULL,
    "date" datetime NOT NULL
);
CREATE TABLE IF NOT EXISTS "courses" (
    "id" varchar(64) NOT NULL UNIQUE,
    "name" varchar(256) NOT NULL,
    "date_created" datetime NOT NULL,
    "public" boolean NOT NULL,
    "summary_md" text,
    "summary_html" text,
    "description_md" text,
    "description_html" text,
    "slug" varchar(128)
);
CREATE TABLE "problem_todo" (
    "id" varchar(64),
    "name" varchar(256)
);
CREATE TABLE "problem_list" (
    "id" integer PRIMARY KEY AUTOINCREMENT,
    "org_id" integer DEFAULT(0),
    "name" varchar(256)
);
CREATE TABLE "sqlite_sequence" (
    "name",
    "seq"
);
CREATE TABLE "problem_in_list" (
    "pid" varchar(64),
    "list_id" integer DEFAULT(0)
);
CREATE TABLE "tournaments" (
    "id" integer PRIMARY KEY,
    "name" varchar(256),
    "status" integer,
    "score" real
);
CREATE TABLE "tournament_teams" (
    "id" integer PRIMARY KEY,
    "team_user_id" integer,
    "tournament_id" integer
);
CREATE TABLE "tournament_contests" (
    "id" integer PRIMARY KEY,
    "contest_id" varchar(32),
    "tournament_id" integer,
    "score_multiplier" real NOT NULL DEFAULT(1.0),
    "category" varchar(16),
    "is_bonus" integer
);
CREATE TABLE "tournament_team_users" (
    "id" integer PRIMARY KEY,
    "team_user_id" integer,
    "user_id" integer,
    "tournament_id" integer
);
CREATE TABLE "bookmarks" (
    "uid" integer,
    "pid" varchar(64)
);
CREATE TABLE "api_keys" (
    "apikey" varchar(256) NOT NULL,
    "apikeycreationdate" datetime NOT NULL DEFAULT('1977-01-01'),
    "id" integer NOT NULL,
    "platform" varchar(256) NOT NULL
);
CREATE TABLE "interest" (
    "uid" integer NOT NULL,
    "pid" varchar(64) NOT NULL,
    "interest" float,
    PRIMARY KEY (uid, pid)
);
CREATE TABLE "contest_problem_defaults" (
    "contest_id" varchar(32) NOT NULL PRIMARY KEY,
    "score_type" varchar(16) NOT NULL DEFAULT('static'),
    "point_value" integer,
    "score_min" integer,
    "score_max" integer,
    "score_users" integer,
    "category" varchar(64),
    "submission_limit" integer,
    "draft" boolean NOT NULL DEFAULT(0),
    "file_submit" boolean NOT NULL DEFAULT(0),
    "total_problems" integer,
    "total_sets" integer,
    "problems_per_set" integer
);
CREATE TABLE "course_modules" (
    "id" integer PRIMARY KEY AUTOINCREMENT NOT NULL,
    "course_id" varchar(64) NOT NULL,
    "title" varchar(256) NOT NULL,
    "slug" varchar(128),
    "position" integer NOT NULL DEFAULT(0),
    "public" boolean NOT NULL DEFAULT(0),
    "date_created" datetime NOT NULL DEFAULT(datetime('now')),
    "date_updated" datetime,
    FOREIGN KEY (course_id) REFERENCES courses(id)
);
CREATE TABLE "course_lessons" (
    "id" integer PRIMARY KEY AUTOINCREMENT NOT NULL,
    "course_id" varchar(64) NOT NULL,
    "module_id" integer,
    "title" varchar(256) NOT NULL,
    "slug" varchar(128),
    "content_md" text NOT NULL DEFAULT(''),
    "content_html" text NOT NULL DEFAULT(''),
    "position" integer NOT NULL DEFAULT(0),
    "public" boolean NOT NULL DEFAULT(0),
    "date_created" datetime NOT NULL DEFAULT(datetime('now')),
    "date_updated" datetime,
    FOREIGN KEY (course_id) REFERENCES courses(id),
    FOREIGN KEY (module_id) REFERENCES course_modules(id)
);
CREATE TABLE "course_enrollments" (
    "id" integer PRIMARY KEY AUTOINCREMENT NOT NULL,
    "course_id" varchar(64) NOT NULL,
    "user_id" integer NOT NULL,
    "status" varchar(32) NOT NULL DEFAULT('active'),
    "date_enrolled" datetime NOT NULL DEFAULT(datetime('now')),
    FOREIGN KEY (course_id) REFERENCES courses(id),
    FOREIGN KEY (user_id) REFERENCES users(id),
    UNIQUE (course_id, user_id)
);
CREATE TABLE "course_progress" (
    "id" integer PRIMARY KEY AUTOINCREMENT NOT NULL,
    "course_id" varchar(64) NOT NULL,
    "module_id" integer,
    "lesson_id" integer,
    "user_id" integer NOT NULL,
    "status" varchar(32) NOT NULL DEFAULT('not_started'),
    "progress_percent" integer NOT NULL DEFAULT(0),
    "last_viewed" datetime,
    "updated_at" datetime NOT NULL DEFAULT(datetime('now')),
    FOREIGN KEY (course_id) REFERENCES courses(id),
    FOREIGN KEY (module_id) REFERENCES course_modules(id),
    FOREIGN KEY (lesson_id) REFERENCES course_lessons(id),
    FOREIGN KEY (user_id) REFERENCES users(id)
);
CREATE TABLE "course_resources" (
    "id" integer PRIMARY KEY AUTOINCREMENT NOT NULL,
    "course_id" varchar(64) NOT NULL,
    "lesson_id" integer,
    "name" varchar(256) NOT NULL,
    "resource_type" varchar(64) NOT NULL DEFAULT('link'),
    "url" text,
    "position" integer NOT NULL DEFAULT(0),
    "public" boolean NOT NULL DEFAULT(1),
    "date_created" datetime NOT NULL DEFAULT(datetime('now')),
    FOREIGN KEY (course_id) REFERENCES courses(id),
    FOREIGN KEY (lesson_id) REFERENCES course_lessons(id)
);
CREATE INDEX "idx_courses_public" ON courses(public);
CREATE INDEX "idx_courses_slug" ON courses(slug);
CREATE INDEX "idx_course_modules_slug" ON course_modules(slug);
CREATE INDEX "idx_course_lessons_slug" ON course_lessons(slug);
CREATE INDEX "idx_course_progress_user_course" ON course_progress(user_id, course_id);
CREATE INDEX "idx_course_progress_user_lesson" ON course_progress(user_id, lesson_id);
CREATE INDEX IF NOT EXISTS idx_problem_tags_problem_id ON problem_tags(problem_id);
CREATE INDEX IF NOT EXISTS idx_problem_tags_tag_id ON problem_tags(tag_id);
CREATE INDEX IF NOT EXISTS idx_submissions_user_problem_contest ON submissions(user_id, problem_id, contest_id);
CREATE INDEX IF NOT EXISTS idx_submissions_problem_contest_graded ON submissions(problem_id, contest_id, graded);
CREATE INDEX IF NOT EXISTS idx_submissions_recent ON submissions(user_id, problem_id, correct, date);
CREATE INDEX IF NOT EXISTS idx_submissions_date ON submissions(date);
CREATE INDEX IF NOT EXISTS idx_contest_solved_contest_problem ON contest_solved(contest_id, problem_id);
CREATE INDEX IF NOT EXISTS idx_contest_solved_user_contest ON contest_solved(user_id, contest_id);
CREATE TABLE "team_sections" (
    "id" integer PRIMARY KEY AUTOINCREMENT,
    "name" varchar(128) NOT NULL,
    "slug" varchar(128) NOT NULL,
    "sort_order" integer NOT NULL DEFAULT(0)
);
CREATE TABLE "team_members" (
    "id" integer PRIMARY KEY AUTOINCREMENT,
    "section_id" integer NOT NULL,
    "user_id" integer,
    "display_name" varchar(128) NOT NULL,
    "birth_year" integer,
    "tops_username" varchar(64),
    "discord_username" varchar(64),
    "linkedin_url" text,
    "bio" text,
    "roles" text,
    "sort_order" integer NOT NULL DEFAULT(0),
    FOREIGN KEY (section_id) REFERENCES team_sections(id),
    FOREIGN KEY (user_id) REFERENCES users(id)
);
CREATE TABLE "team_flex_items" (
    "id" integer PRIMARY KEY AUTOINCREMENT,
    "member_id" integer NOT NULL,
    "content" text NOT NULL,
    "sort_order" integer NOT NULL DEFAULT(0),
    FOREIGN KEY (member_id) REFERENCES team_members(id)
);
CREATE TABLE "team_member_details" (
    "id" integer PRIMARY KEY AUTOINCREMENT,
    "member_id" integer NOT NULL,
    "label" varchar(128) NOT NULL,
    "value" text NOT NULL,
    "position" integer NOT NULL DEFAULT(0),
    FOREIGN KEY (member_id) REFERENCES team_members(id)
);
CREATE TABLE "team_member_additional_info" (
    "id" integer PRIMARY KEY AUTOINCREMENT,
    "member_id" integer NOT NULL,
    "content" text NOT NULL,
    "position" integer NOT NULL DEFAULT(0),
    FOREIGN KEY (member_id) REFERENCES team_members(id)
);
CREATE TABLE "team_member_flex_items" (
    "id" integer PRIMARY KEY AUTOINCREMENT,
    "member_id" integer NOT NULL,
    "content" text NOT NULL,
    "position" integer NOT NULL DEFAULT(0),
    FOREIGN KEY (member_id) REFERENCES team_members(id)
);
CREATE INDEX "idx_team_members_section_order" ON team_members(section_id, sort_order);
CREATE INDEX "idx_team_flex_items_member" ON team_flex_items(member_id);
CREATE INDEX "idx_team_member_details_member" ON team_member_details(member_id);
CREATE INDEX "idx_team_member_additional_member" ON team_member_additional_info(member_id);
CREATE INDEX "idx_team_member_flex_items_member" ON team_member_flex_items(member_id);
INSERT INTO team_sections (name, slug, sort_order) VALUES
    ('Executive Directors', 'executive-directors', 0),
    ('Directors', 'directors', 1),
    ('Developers', 'developers', 2),
    ('Problem Setters', 'problem-setters', 3),
    ('Problem Testers', 'problem-testers', 4),
    ('Marketers+', 'marketers', 5);
    
INSERT INTO "users" (
    "id",
    "username",
    "password",
    "email",
    "join_date",
    "banned",
    "verified",
    "twofa",
    "api",
    "total_points",
    "contests_completed",
    "problems_solved",
    "team_account",
    "show_global_tags",
    "timed_mode",
    "streak",
    "rating",
    "admin",
    "profile_customize",
    "api_key_create_date",
    "streak_last_date",
    "streak_restores",
    "streak_restore_month"
) VALUES (
    1,
    'admin',
    '$ADMIN_PASSWORD_HASH',
    'e',
    datetime('now'),
    0,
    1,
    0,
    NULL,
    0,
    0,
    0,
    0,
    1,
    0,
    0,
    NULL,
    1,
    1048575,
    '1970-01-01 00:00:00',
    NULL,
    2,
    NULL
);
INSERT INTO 'user_perms' VALUES(1, 0); -- helpers.py: SUPERADMIN
EOF
sqlite3 problemdatabase.db << EOF
CREATE TABLE 'problems'(
    'problem_id' varchar(64) NOT NULL,
    'keyword' TEXT NOT NULL,
    UNIQUE (problem_id,keyword) ON CONFLICT IGNORE
);
EOF
mkdir -p "$DATA_DIR/logs" "$DATA_DIR/dl" "$DATA_DIR/backups" "$DATA_DIR/metadata/contests"
mkdir -p "$DATA_DIR/metadata/problems" "$DATA_DIR/metadata/announcements"
echo "Finishing setup..."
ln -s "$DATA_DIR/logs" logs
ln -s "$DATA_DIR/dl" dl
ln -s "$DATA_DIR/metadata" metadata
ln -s "$DATA_DIR/backups" backups
chmod +x daily_tasks.py
python daily_tasks.py
cp default_settings.py "$DATA_DIR/settings.py"
ln -s "$DATA_DIR/settings.py" settings.py
cp templates/default_homepage.html metadata/homepage.html
echo "Configuring settings..."
echo "Admin Email: "
read ADMIN_EMAIL
sqlite3 database.db << EOF
UPDATE 'users' SET email='$ADMIN_EMAIL' WHERE id=1;
EOF
nano settings.py
echo "Success! TOPSOJ is now set up."
echo "Running application as debug... You may exit anytime by hitting Ctrl+C"
python application.py
deactivate
