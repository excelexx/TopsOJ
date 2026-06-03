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
    "score_multiplier" real NOT NULL DEFAULT(1.0)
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
CREATE TABLE "team_members" (
    "id" integer PRIMARY KEY AUTOINCREMENT,
    "display_name" varchar(128) NOT NULL,
    "birth_year" integer,
    "school" varchar(256),
    "country" varchar(128),
    "topsoj_username" varchar(64),
    "discord_handle" varchar(64),
    "linkedin_url" text,
    "section" varchar(64) NOT NULL,
    "display_order" integer NOT NULL DEFAULT(0),
    "owner_user_id" integer,
    "additional_info" text,
    FOREIGN KEY (owner_user_id) REFERENCES users(id)
);
CREATE TABLE "team_member_roles" (
    "id" integer PRIMARY KEY AUTOINCREMENT,
    "member_id" integer NOT NULL,
    "role_name" varchar(128) NOT NULL,
    "position" integer NOT NULL DEFAULT(0),
    FOREIGN KEY (member_id) REFERENCES team_members(id)
);
CREATE TABLE "team_member_flex_items" (
    "id" integer PRIMARY KEY AUTOINCREMENT,
    "member_id" integer NOT NULL,
    "item_text" text NOT NULL,
    "item_url" text,
    "position" integer NOT NULL DEFAULT(0),
    FOREIGN KEY (member_id) REFERENCES team_members(id)
);
CREATE TABLE "team_member_links" (
    "id" integer PRIMARY KEY AUTOINCREMENT,
    "member_id" integer NOT NULL,
    "link_label" varchar(128) NOT NULL,
    "url" text NOT NULL,
    "position" integer NOT NULL DEFAULT(0),
    FOREIGN KEY (member_id) REFERENCES team_members(id)
);

CREATE TABLE IF NOT EXISTS pvp_user (
    userid INTEGER PRIMARY KEY,
    root INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_pvp_user_root ON pvp_user(root);

CREATE TABLE IF NOT EXISTS pvp_record (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    winner_id INTEGER NOT NULL,
    loser_id INTEGER NOT NULL,
    match_time DATETIME NOT NULL,
    FOREIGN KEY (winner_id) REFERENCES pvp_user(userid),
    FOREIGN KEY (loser_id) REFERENCES pvp_user(userid)
);

CREATE INDEX IF NOT EXISTS idx_pvp_record_winner ON pvp_record(winner_id);
CREATE INDEX IF NOT EXISTS idx_pvp_record_loser ON pvp_record(loser_id);
CREATE INDEX IF NOT EXISTS idx_pvp_record_time ON pvp_record(match_time);

CREATE INDEX "idx_team_members_section_order" ON team_members(section, display_order);
CREATE INDEX "idx_team_member_roles_member" ON team_member_roles(member_id);
CREATE INDEX "idx_team_member_flex_items_member" ON team_member_flex_items(member_id);
CREATE INDEX "idx_team_member_links_member" ON team_member_links(member_id);
INSERT INTO team_members (id, display_name, birth_year, school, country, topsoj_username, discord_handle, linkedin_url, section, display_order, owner_user_id, additional_info)
VALUES
    (1, 'Jerry Li', 2008, NULL, NULL, 'fireheartjerry', 'acidstar.com', 'https://www.linkedin.com/in/jerry-li-366779281/', 'executive-directors', 1, NULL, 'I enjoy competitive math, programming, and physics. I also like playing basketball!!'),
    (2, 'Jerry Yang', 2008, NULL, NULL, 'qgek', 'qgek', 'https://www.linkedin.com/in/jerry-yang-842353252/', 'executive-directors', 2, NULL, 'Hi! I''m Jerry Yang; I love math and the challenge and thrill it gives. I''m also a formula 1 fan, gamer, and poker enthusiast. Just a teenager here to enjoy the ride and keep learning along the way.'),
    (3, 'Alex Zhang', 2008, NULL, NULL, 'excelex', 'excelex', 'https://www.linkedin.com/in/alexander-zhang-24b0ab2a3/', 'executive-directors', 3, NULL, 'Aside from math, music is a big part of my life, and I can be seen walking around Toronto vibing to Taylor Swift. I have been enjoying singing and playing the violin for many years and have been in all sorts of ensembles, including an acapella club.'),
    (4, 'Ansh Agarwal', 2008, NULL, NULL, 'Munch', 'lifewrath', NULL, 'directors', 1, NULL, 'Nickname: munch'),
    (5, 'Joshua Liu', 2010, NULL, NULL, '_blobheart_', 'joshylikesmath', NULL, 'directors', 2, NULL, 'Math is hard, and life is hard. Therefore math is life!\nIf a geo problem exists, I will coordbash it.'),
    (6, 'Jonathan Wu', NULL, 'Harvard University (USA)', NULL, 'jdabtieu', NULL, NULL, 'devs', 1, NULL, 'ctf ctf ctf\nCurrently looking for summer 2025 internships'),
    (7, 'NY0', NULL, NULL, NULL, 'NY0', 'n.y0', NULL, 'devs', 2, NULL, 'Something interesting'),
    (8, 'Jikai Jerry Chen', NULL, 'Lauremont School', NULL, 'Jerrychenjikai', NULL, NULL, 'devs', 3, NULL, 'Wants to get better at math, coding, badminton and ... basically everything\nPlz DP be kind to me...'),
    (9, 'Ming Yang', 2007, NULL, NULL, 'awesomeming327', 'ming327', NULL, 'psetters', 1, NULL, 'I say "xooks" at least 15 times a day.\nXooks.'),
    (10, 'Victor Wen', NULL, 'St. Roberts CHS (Canada)', NULL, 'pro37_497', 'pro37497', NULL, 'psetters', 2, NULL, 'I play badminton and grind apex >~<\nIf fish could fly then I''ll be good at math'),
    (11, 'Lucas Hao Sun', 2010, 'St. Roberts CHS (Canada)', NULL, 'htoshiro', 'rizzilinguini', NULL, 'psetters', 3, NULL, 'I play piano and badminton!\n(I also really really like chem)\nDMOJ: https://dmoj.ca/user/htoshiro'),
    (12, 'Jacob Lu', 2007, 'Earl Haig S.S. (Canada)', NULL, 'JacobLu', 'modern_cat_hastag_3557', NULL, 'psetters', 4, NULL, 'Outside of competitive math, I am heavily involved in music, having an ARCT Diploma in Piano Performance and being part of a choir that won a provincial music festival.'),
    (13, 'Jessica Pu', 2009, 'St. Roberts CHS (Canada)', NULL, 'acise', 'acise', NULL, 'psetters', 5, NULL, 'Blueberries are cool!'),
    (14, 'Tom Sharma', 2008, NULL, 'Canada', 'botman', NULL, NULL, 'psetters', 6, NULL, 'Gaming.\nIn time of difficulties, we must not lose sight of our achievements.'),
    (15, 'Math645', 2011, 'Evergreen Middle School (Redmond, Washington)', NULL, 'Math645', 'royalstar120.', NULL, 'psetters', 7, NULL, 'I like competition math, competitive coding, and playing chess.'),
    (16, 'Mohan Dixit', 2008, 'Bur Oak S.S. (Canada)', NULL, 'mdixit1', 'sudni', NULL, 'psetters', 8, NULL, 'Locked in on Fifa'),
    (17, 'Kevin Yang', 2008, 'St. Roberts CHS (Canada)', NULL, 'wot', 'dagalaxycosmo', 'https://www.linkedin.com/in/kevin-yang-069352255/', 'psetters', 9, NULL, 'Apart from math, I also enjoy coding, badminton and piano.'),
    (18, 'Nathan Yang', 2008, 'St. Roberts CHS (Canada)', NULL, 'n6than', 'nvthzn', 'https://www.linkedin.com/in/nathan-yang-7627492a0/', 'psetters', 10, NULL, 'IB student, Executive at St. Robert Math Club and Debate Club, played hockey for 10 years, debated competitively for 4 years, tutor younger students in mathematics and english'),
    (19, 'Owen Qu', 2008, 'West Point Grey Academy (Vancouver, Canada)', NULL, '[placeholder]', 'megacheese', 'https://www.linkedin.com/in/owen-qu-7469032ba/', 'psetters', 11, NULL, 'I like history about as much as I like math and computer science'),
    (20, 'Leo Wu', 2009, 'Bayview Secondary School (Canada)', NULL, 'lw202277', 'lw202277', NULL, 'psetters', 12, NULL, 'Math is my life! I grind math as if it were my part time job, spending a couple hours a day solving problems. Outside of olympiad math, I enjoy playing the piano, swimming for leisure, and hanging out with friends.'),
    (21, 'Bailey Min', 2008, 'Marc Garneau C.I. (Canada)', NULL, 'Cheese_is_good', 'cheese_isgood', NULL, 'ptesters', 1, NULL, 'I do anywhere from 1-6 hours of math a day depending on how motivated I am at that moment. I also do CS (this one''s definitely a work in progress), play guitar, beatbox, snowboard, and talk about cheese slightly more than the average person.'),
    (22, 'Eric Ning', 2008, 'William Lyon Mackenzie C.I. (Canada)', NULL, 'ninja888', 'ninja888', NULL, 'ptesters', 2, NULL, '(failing) on the math / competitive programming / chess grind'),
    (23, 'Daniel Chen', 2006, 'University of Waterloo (Canada)', NULL, 'get-isekaid-by-truck-kun', NULL, NULL, 'ptesters', 3, NULL, 'I like physics'),
    (24, 'Kaden Wu', 2010, NULL, NULL, 'MoonCaller27', 'mooncaller27', NULL, 'ptesters', 4, NULL, 'I like to play basketball, do comp math and programming. I am also a very avid trombonist and enjoy ethical hacking.'),
    (25, 'Lucas Fang', 2009, 'St Roberts CHS (Canada)', NULL, 'lucas', 'luckuso', NULL, 'marketers', 1, NULL, 'Taylor Swift on top.\nSuccess is one percent inspiration, 98 percent perspiration, and 2 percent attention to detail.'),
    (26, 'Elizabeth Soutchanski', 2008, NULL, NULL, 'lizzybear', 'dinosaeur', NULL, 'marketers', 2, NULL, 'Looking forward to competing at SLC again this year! I''ve participated in a variety of other competitions in my school career, including the Bow Seat Ocean Awareness Art Contest last year, and doing the Junior Breakthrough Contest three years in a row, submitting a high effort digitally hand drawn animation each time. Furthermore, I''ve participated in business and other STEM competitions, including attending the national FUSE business competition in eight grade. In my free time, I enjoy volunteering at a hospital and utilizing my marketing skills in general. :)\n"Know all the theories, master all the techniques, but as you touch a human soul be just another human soul ." -Carl Jung'),
    (27, 'Swapnil Kabir', 2008, 'Marc Garneau C.I. (Canada)', NULL, 'swapnilkabir', 'frenchpeppa', NULL, 'marketers', 3, NULL, 'I tend to gravitate towards the social sciences: history, geography, economics, politics, and the like. Maybe that''s because most of my family are MPs.\n"Geography has made us neighbours. History has made us friends. Economics has made us partners. And necessity has made us allies." - John F. Kennedy, Address Before the Canadian Parliament'),
    (28, 'Maxim Mohareb', 2008, 'Marc Garneau C.I. (Canada)', NULL, 'Retix', 'retix_', NULL, 'marketers', 4, NULL, 'If Napoleon had time to author math proofs while conquering Europe, why can''t you?');

INSERT INTO team_member_roles (member_id, role_name, position)
VALUES
    (1, 'Founder', 1),
    (1, 'Executive Director', 2),
    (1, 'Lead Developer', 3),
    (2, 'Founder', 1),
    (2, 'Executive Director', 2),
    (2, 'Problem Setter', 3),
    (2, 'Problem Tester', 4),
    (3, 'Founder', 1),
    (3, 'Executive Director', 2),
    (3, 'Problem Setter', 3),
    (3, 'Marketer', 4),
    (4, 'Director', 1),
    (4, 'Problem Setter', 2),
    (4, 'Problem Tester', 3),
    (5, 'Director', 1),
    (5, 'Problem Setter', 2),
    (5, 'Problem Tester', 3),
    (6, 'Honorary Developer', 1),
    (7, 'Part Time Developer', 1),
    (8, 'Lead Developer', 1),
    (9, 'Lead Problem Setter', 1),
    (9, 'Problem Tester', 2),
    (10, 'Problem Setter', 1),
    (10, 'Problem Tester', 2),
    (11, 'Problem Setter', 1),
    (11, 'Problem Tester', 2),
    (12, 'Problem Setter', 1),
    (12, 'Problem Tester', 2),
    (13, 'Problem Setter', 1),
    (13, 'Problem Tester', 2),
    (14, 'Problem Setter', 1),
    (15, 'Problem Setter', 1),
    (15, 'Problem Tester', 2),
    (16, 'Problem Setter', 1),
    (16, 'Problem Tester', 2),
    (17, 'Problem Setter', 1),
    (17, 'Problem Tester', 2),
    (18, 'Problem Setter', 1),
    (18, 'Problem Tester', 2),
    (19, 'Problem Setter', 1),
    (19, 'Problem Tester', 2),
    (20, 'Problem Setter', 1),
    (20, 'Problem Tester', 2),
    (21, 'Problem Tester', 1),
    (22, 'Problem Tester', 1),
    (23, 'Problem Tester', 1),
    (24, 'Problem Tester', 1),
    (25, 'Marketer', 1),
    (25, 'Poster Designer', 2),
    (26, 'Marketer', 1),
    (26, 'Graphic Designer', 2),
    (27, 'Marketer', 1),
    (27, 'Outreach Manager', 2),
    (28, 'Founder', 1);

INSERT INTO team_member_flex_items (member_id, item_text, item_url, position)
VALUES
    (1, 'Founder of TopsOJ', NULL, 1),
    (1, '2x AIME Qual', NULL, 2),
    (1, 'USACO - Gold', NULL, 3),
    (1, 'PhysicsBowl 2024 - Top 7 Globally', NULL, 4),
    (2, 'Founder of TopsOJ', NULL, 1),
    (2, 'AMC 10 2023 - 136.5 and 138', NULL, 2),
    (2, 'AMC 12 2024 - 139.5 and 126', NULL, 3),
    (2, 'AIME II 2025 - 12', NULL, 4),
    (2, 'USAMO 2025', NULL, 5),
    (3, 'Founder of TopsOJ', NULL, 1),
    (3, 'AMC 12A 2024 - 127.5', NULL, 2),
    (3, 'AIME I 2025 - 11', NULL, 3),
    (3, 'USAMO 2025', NULL, 4),
    (3, '2x DECA International Finalist', NULL, 5),
    (4, 'AMC 10A 2022 - 120', NULL, 1),
    (4, '5x AIME Qual', NULL, 2),
    (4, 'AMC 12A 2024 - 127.5', NULL, 3),
    (4, 'AIME I 2023 - 7', NULL, 4),
    (4, 'AIME II 2024 - 8', NULL, 5),
    (4, 'AIME I 2025 - 10', NULL, 6),
    (4, 'CMO and APMO 2025', NULL, 7),
    (4, 'CMO 2024 - Top Quartile', NULL, 8),
    (4, 'Euclid 2024 - 96', NULL, 9),
    (4, 'CSMC 2024 - 59/60', NULL, 10),
    (4, 'AMC 8 2022 - Perfect Score', NULL, 11),
    (5, '2x AMC 10 Perfect Score', NULL, 1),
    (5, '5x AIME Qual', NULL, 2),
    (5, '3x MATHCOUNTS National Qualifier', NULL, 3),
    (5, 'AIME I 2024 - 13', NULL, 4),
    (5, 'USAJMO - Honorable Mention', NULL, 5),
    (6, '1st place (perfect) in multiple waterloo contests', NULL, 1),
    (6, 'Accepted into Harvard', NULL, 2),
    (7, '1st place in provicincial grade for various math and CS competitions.', NULL, 1),
    (8, 'Cayley 2024 Perfect Score', NULL, 1),
    (8, 'Euclid 2024 83/100', NULL, 2),
    (8, 'AIME 2024 6', NULL, 3),
    (8, 'AIME I 2025 10', NULL, 4),
    (8, 'CCC Junior 2023 Perfect Score', NULL, 5),
    (8, 'USACO 2025 silver', NULL, 6),
    (8, 'CISAA 2023 JR badminton boys doubles silver', NULL, 7),
    (8, 'Coding Profile', 'https://medium.com/@jerry_chenjikai', 8),
    (9, 'IMO 2023 - Silver', NULL, 1),
    (9, 'IMO 2024 - Silver', NULL, 2),
    (9, 'APMO 2023 - Silver', NULL, 3),
    (9, 'APMO 2024 - Silver', NULL, 4),
    (9, 'USAMO 2023 - Honourable Mention', NULL, 5),
    (9, 'CMO 2023 - Honourable Mention', NULL, 6),
    (9, 'CMO 2024 - Bronze Medal (3rd place)', NULL, 7),
    (9, '2x COMC Perfect Score', NULL, 8),
    (9, 'AIME 2022 - 14', NULL, 9),
    (9, '2021 AMC 10 - Perfect Score', NULL, 10),
    (10, 'AIME II 2025 - 8', NULL, 1),
    (10, 'COMC 2024 - 56.5 (Honourable Mention and CMOQR)', NULL, 2),
    (10, 'CIMC 2024 - Group III HR', NULL, 3),
    (11, 'USACO - Gold', NULL, 1),
    (11, 'AIME II 2025 - 8', NULL, 2),
    (12, 'Euclid 2024 - 86', NULL, 1),
    (12, 'Hypatia 2024 - 34', NULL, 2),
    (12, 'CTMC 2nd Place', NULL, 3),
    (12, 'Won several hackathons', NULL, 4),
    (13, 'AIME Qualifier', NULL, 1),
    (13, 'AMC 10B, 2023, 115.5, Distinction', NULL, 2),
    (14, 'USACO - Gold', NULL, 1),
    (14, 'Fryer 2022 - Perfect Score', NULL, 2),
    (14, 'AMC 10B 2023 - 139.5', NULL, 3),
    (14, 'AIME II 2024 - 8', NULL, 4),
    (14, 'Peak Immortal 2 rank in valorant', NULL, 5),
    (15, 'AMC 10B 2024 - 118.5', NULL, 1),
    (15, 'AIME II 2025 - 8', NULL, 2),
    (15, 'USACO Silver', NULL, 3),
    (15, 'Top 56 at Mathcounts Nationals 2025', NULL, 4),
    (16, 'Honor Roll in multiple CEMC contests', NULL, 1),
    (16, 'Honor Roll in CCC', NULL, 2),
    (16, 'COMC honor distinction', NULL, 3),
    (16, 'Legendary 3 in FC Mobile', NULL, 4),
    (17, 'AIME 2025 - 8', NULL, 1),
    (17, 'Cayley 2024 - Perfect Score', NULL, 2),
    (17, 'Fryer 2024 - 36/40', NULL, 3),
    (17, 'CCC Junior 2024 - Perfect Score', NULL, 4),
    (18, 'CMO 2024', NULL, 1),
    (18, 'Fermat 2024 - Perfect Score', NULL, 2),
    (18, 'Euclid 2024 - Group III HR', NULL, 3),
    (18, '5x AMC HR', NULL, 4),
    (18, 'DECA ICDC Qualifier, Provincial Champion', NULL, 5),
    (19, 'USACO - Platinum', NULL, 1),
    (19, 'USAMO 2025', NULL, 2),
    (19, 'AIME I 2025 - 12', NULL, 3),
    (19, 'COMC - Provincial 3rd Place', NULL, 4),
    (20, 'USAJMO 2024 - Honourable Mention', NULL, 1),
    (20, 'USAJMO 2025', NULL, 2),
    (20, 'CMO 2024', NULL, 3),
    (20, 'CMO 2025', NULL, 4),
    (20, 'ARML 2024 - Tiebreaker Qualifier', NULL, 5),
    (20, 'HMMT Nov 2024 - 2nd place', NULL, 6),
    (20, '2x AMC 10 Perfect Score', NULL, 7),
    (21, '3x AIME Qual', NULL, 1),
    (21, 'AIME II 2024 - 6', NULL, 2),
    (21, 'AIME II 2025 - 7', NULL, 3),
    (21, 'CMO 2025', NULL, 4),
    (21, 'Pascal 2023 - Top 20', NULL, 5),
    (22, 'COMC 2022 - 68/80', NULL, 1),
    (22, 'CSMC 2023 - 50/60', NULL, 2),
    (22, 'AMC 10A/B 2023 - 120+', NULL, 3),
    (22, 'Fermat 2024 - Perfect Score', NULL, 4),
    (23, 'USAMO bronze', NULL, 1),
    (23, 'CMO top quartile', NULL, 2),
    (23, 'IYPT training camp invitee (top 18)', NULL, 3),
    (23, 'Two-time IPHO camp invitee', NULL, 4),
    (24, 'AMC 10 DHR', NULL, 1),
    (24, 'AIME - 10', NULL, 2),
    (24, '4x AIME Qual', NULL, 3),
    (24, 'Multiple 1st and 2nd places in CTF comps', NULL, 4),
    (24, 'CyberPatriot 9th place nationally', NULL, 5),
    (25, 'Been on a reality TV show before', NULL, 1),
    (26, 'HOSA ILC 2023', NULL, 1),
    (26, 'Art Flex', 'https://lizzysart.carrd.co/', 2),
    (27, '2x DECA International Finalist', NULL, 1),
    (28, 'Founder of TopsOJ', NULL, 1);
    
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
    'pbkdf2:sha256:150000\$XoLKRd3I\$2dbdacb6a37de2168298e419c6c54e768d242aee475aadf1fa9e6c30aa02997f',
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
