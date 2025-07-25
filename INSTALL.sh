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
echo "Creating database..."
sqlite3 database.db << EOF
CREATE TABLE 'users' (
    'id' integer PRIMARY KEY NOT NULL,
    'username' varchar(20) NOT NULL UNIQUE,
    'password' varchar(64) NOT NULL,
    'email' varchar(128) UNIQUE,
    'join_date' datetime NOT NULL DEFAULT(0),
    'banned' boolean NOT NULL DEFAULT(0),
    'verified' boolean NOT NULL DEFAULT(0),
    'twofa' boolean NOT NULL DEFAULT(0),
    'api' varchar(36) UNIQUE,
    'total_points' integer NOT NULL DEFAULT(0),
    'contests_completed' integer NOT NULL DEFAULT(0),
    'problems_solved' integer NOT NULL DEFAULT(0),
    'team_account' boolean NOT NULL DEFAULT(0),
    'show_global_tags' boolean NOT NULL DEFAULT(1),
    'timed_mode' boolean NOT NULL DEFAULT(0),
    'streak' integer NOT NULL DEFAULT(0),
    'rating' integer,
    'admin' boolean NOT NULL DEFAULT(0),
    'profile_customize' integer DEFAULT(1048575),
    'api_key_create_date' datetime NOT NULL DEFAULT('1970-01-01 00:00:00')
);
CREATE TABLE 'organizations' (
    'id' integer PRIMARY KEY NOT NULL,
    'name' varchar(256) NOT NULL,
    'private' boolean NOT NULL DEFAULT(0),
    'owner_id' integer NOT NULL,
    'date_created' datetime NOT NULL DEFAULT(datetime('now')),
    'join_code' varchar(64) NOT NULL,
    UNIQUE(name) ON CONFLICT ABORT
);
CREATE TABLE 'organization_members' (
    'org_id' integer NOT NULL,
    'user_id' integer NOT NULL,
    'admin' boolean NOT NULL DEFAULT(0),
    'date_joined' datetime NOT NULL DEFAULT(datetime('now')),
    UNIQUE(org_id, user_id) ON CONFLICT ABORT
);
CREATE TABLE 'user_perms' (
    'user_id' integer NOT NULL,
    'perm_id' integer NOT NULL,
    UNIQUE(perm_id, user_id) ON CONFLICT IGNORE
);
CREATE TABLE 'tags' (
    'id' integer PRIMARY KEY NOT NULL,
    'name' varchar(256) NOT NULL UNIQUE
);
CREATE TABLE 'problem_tags' (
    'id' integer PRIMARY KEY NOT NULL,
    'tag_id' integer KEY NOT NULL,
    'problem_id' varchar(64) NOT NULL,
    UNIQUE(tag_id, problem_id) ON CONFLICT IGNORE
);
CREATE TABLE 'submissions' (
    'id' integer PRIMARY KEY NOT NULL,
    'date' datetime NOT NULL,
    'user_id' integer NOT NULL,
    'problem_id' varchar(32) NOT NULL,
    'contest_id' varchar(32),
    'correct' boolean NOT NULL,
    'submitted' text NOT NULL DEFAULT(''),
    'point_gained' integer NOT NULL DEFAULT(0),
    'graded' boolean NOT NULL DEFAULT(0),
    'mobile' boolean DEFAULT(0)
);
CREATE TABLE 'problems' (
    'id' varchar(64) NOT NULL UNIQUE,
    'name' varchar(256) NOT NULL,
    'point_value' integer NOT NULL DEFAULT(0),
    'category' varchar(64),
    'flag' varchar(256) NOT NULL,
    'draft' boolean NOT NULL DEFAULT(0),
    'flag_hint' varchar(256) NOT NULL DEFAULT(''),
    'instanced' boolean NOT NULL DEFAULT(0),
    'contest_problem' boolean NOT NULL DEFAULT(0),
    'contest_problem_num' integer NOT NULL DEFAULT(0),
    'private_org' integer,
    'private' boolean NOT NULL DEFAULT(0)
);
CREATE TABLE 'problem_solved' (
    'user_id' integer NOT NULL,
    'problem_id' varchar(64) NOT NULL,
    'time_taken" integer DEFAULT(-1),
    UNIQUE(problem_id, user_id) ON CONFLICT ABORT
);
CREATE TABLE 'contests' 
    'id' varchar(32) NOT NULL UNIQUE,
    'name' varchar(256) NOT NULL,
    'start' datetime NOT NULL,
    'end' datetime NOT NULL,
    'scoreboard_visible' boolean NOT NULL DEFAULT (1),
    'scoreboard_key' varchar(36),
    'duration_seconds' integer,
    'style' varchar(64) NOT NULL DEFAULT('standard'),
    'window_time_seconds' integer NOT NULL DEFAULT(-1),
    'use_window_timer' boolean NOT NULL DEFAULT(0),
    'default_submission_limit' integer NOT NULL DEFAULT(-1),
    'team_contest' boolean NOT NULL DEFAULT(0),
    'show_verdict' boolean NOT NULL DEFAULT(1),
    'export_category' varchar(64),
    'private_org' integer,
    'private' boolean NOT NULL DEFAULT(0),
    'rated' boolean NOT NULL DEFAULT(0),
    'weight' real NOT NULL DEFAULT(0),
    'group_id' varchar(64)
);
CREATE TABLE 'announcements' (
    'id' integer PRIMARY KEY NOT NULL,
    'name' varchar(256) NOT NULL,
    'date' datetime NOT NULL
);
CREATE TABLE 'contest_users' (
    'contest_id' varchar(32) NOT NULL,
    'user_id' integer NOT NULL,
    'points' real NOT NULL DEFAULT (0),
    'lastAC' datetime,
    'hidden' integer NOT NULL DEFAULT(0),
    'end_time' datetime,
    'submitted' boolean NOT NULL DEFAULT(0),
    'rating' integer,
    'admin' boolean NOT NULL DEFAULT(0),
    UNIQUE(contest_id, user_id) ON CONFLICT ABORT
);
CREATE TABLE 'contest_solved' (
    'contest_id' varchar(32) NOT NULL,
    'user_id' integer NOT NULL,
    'problem_id' varchar(64) NOT NULL,
    UNIQUE(contest_id, user_id, problem_id) ON CONFLICT ABORT
);
CREATE TABLE 'contest_problems' (
    'contest_id' varchar(32) NOT NULL,
    'problem_id' varchar(64) NOT NULL,
    'name' varchar(256) NOT NULL,
    'point_value' integer NOT NULL DEFAULT(0),
    'category' varchar(64),
    'flag' varchar(256) NOT NULL,
    'draft' boolean NOT NULL DEFAULT(0),
    'score_min' integer NOT NULL DEFAULT(0),
    'score_max' integer NOT NULL DEFAULT(0),
    'score_users' integer NOT NULL DEFAULT(-1),
    'flag_hint' varchar(256) NOT NULL DEFAULT(''),
    'instanced' boolean NOT NULL DEFAULT(0),
    'submission_limit' integer NOT NULL DEFAULT(-1),
    'file_submit' boolean NOT NULL DEFAULT(0),
    UNIQUE(contest_id, problem_id) ON CONFLICT ABORT
);
CREATE TABLE 'contest_lock' (
    'contest_id' varchar(32) NOT NULL,
    'problem_id' varchar(64) NOT NULL,
    'required_id' varchar(64) NOT NULL,
    UNIQUE(contest_id, required_id, problem_id) ON CONFLICT IGNORE
);
CREATE TABLE 'rate_limit' (
    'id' integer PRIMARY KEY NOT NULL,
    'limit_id' string NOT NULL DEFAULT('psubmit')
    'user_id' integer NOT NULL,
    'date' datetime default(datetime('now'))
);
CREATE TABLE 'game_leaderboard' (
    'id' integer PRIMARY KEY NOT NULL,
    'user_id' integer NOT NULL,
    'game_type' varchar(64) NOT NULL,
    'score' integer NOT NULL DEFAULT(0)
);
CREATE TABLE 'game_times' (
    'id' integer PRIMARY KEY NOT NULL,
    'user_id' integer NOT NULL,
    'game_type' varchar(64) NOT NULL,
    'last_play_time' datetime NOT NULL
);
CREATE TABLE 'rating_updates' (
    'id' integer PRIMARY KEY NOT NULL,
    'user_id' integer NOT NULL,
    'contest_id' varchar(32) NOT NULL,
    'rating' integer NOT NULL,
    'date' datetime NOT NULL
);
CREATE TABLE 'courses' (
    'id' varchar(64) NOT NULL UNIQUE,
    'name' varchar(256) NOT NULL,
    'date_created' datetime NOT NULL,
    'public' boolean NOT NULL
);
CREATE TABLE 'unfinished_problems' (
    'problem_id' varchar(64) NOT NULL,
    'user_id' integer NOT NULL,
    'start_time' datetime NOT NULL
);
CREATE TABLE 'problem_todo' (
    'id' varchar(64) NOT NULL,
    'name' varchar(256) NOT NULL
);
CREATE TABLE 'problem_list' (
    'id' INTEGER PRIMARY KEY NOT NULL
    'org_id' integer DEFAULT(0)
    'name' varchar(256)
);
CREATE TABLE 'problem_in_list'(
    'pid' varchar(64)
    'list_id' integer DEFAULT(0)
);
CREATE TABLE tournaments (
    id INTEGER PRIMARY KEY,
    name VARCHAR(256),
    score REAL,
    status INT
);
CREATE TABLE tournament_teams (
    id INTEGER PRIMARY KEY,
    team_user_id INT,
    tournament_id INT
);
CREATE TABLE tournament_contests (
    id INTEGER PRIMARY KEY,
    contest_id varchar(32),
    tournament_id INT,
    score_multiplier REAL NOT NULL DEFAULT(1.0)
);
CREATE TABLE tournament_team_users (
    id INTEGER PRIMARY KEY,
    team_user_id INT,
    user_id INT,
    tournament_id INT
);
CREATE TABLE api_keys (
    apikey varchar(256) NOT NULL,
    apikeycreationdate datetime NOT NULL DEFAULT('1970-01-01 00:00:00'),
    id integer NOT NULL,
    platform varchar(256) NOT NULL
);
CREATE TABLE IF NOT EXISTS interest (
    uid INTEGER NOT NULL,
    pid VARCHAR(64) NOT NULL,
    interest FLOAT,
    PRIMARY KEY (uid, pid)
);
    
INSERT INTO 'users' VALUES(1, 'admin', 'pbkdf2:sha256:150000\$XoLKRd3I\$2dbdacb6a37de2168298e419c6c54e768d242aee475aadf1fa9e6c30aa02997f', 'e', datetime('now'), 0, 1, 0, NULL, 0, 0, 0);
INSERT INTO 'user_perms' VALUES(1, 0); -- helpers.py: SUPERADMIN
EOF
sqlite3 problemdatabase.db << EOF
CREATE TABLE 'problems'(
    'problem_id' varchar(64) NOT NULL,
    'keyword' TEXT NOT NULL,
    UNIQUE (problem_id,keyword) ON CONFLICT IGNORE
);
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
