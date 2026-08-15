"""Schema bootstrap for the synthetic-data generator.

The DDL here is copied verbatim from ``INSTALL.sh`` (the canonical TopsOJ
schema) so the generator can build a fresh, app-compatible ``database.db`` from
nothing -- handy for load testing without a full install.  When run against an
already-installed database every statement is a no-op (``CREATE TABLE IF NOT
EXISTS`` / ``CREATE INDEX IF NOT EXISTS``), so it is safe either way.

Two deltas from the raw INSTALL.sh dump are applied so the result matches a
*migrated* production database rather than a day-one one:

  * ``submissions.zen`` -- added by ``migrate.py`` / ``app/zen``; the live
    submit handler writes it on every row.
  * the hot-path performance indexes that ``db.ensure_performance_indexes`` and
    ``migrate.py`` create.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime

# Core schema, identical column-for-column to INSTALL.sh.  Only the tables the
# generator (and the app paths that read its data) touch are recreated here;
# the long-tail tables (courses, team_*, tournaments, ...) are created too so a
# generated database boots the app cleanly.
SCHEMA_SQL = """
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
    "account_status" text NOT NULL DEFAULT('active'),
    "auth_version" integer NOT NULL DEFAULT(1),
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
    "mobile" boolean DEFAULT(0),
    "zen" boolean NOT NULL DEFAULT(0)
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
CREATE TABLE IF NOT EXISTS "rating_updates" (
    "id" integer PRIMARY KEY NOT NULL,
    "user_id" integer NOT NULL,
    "contest_id" varchar(32) NOT NULL,
    "rating" integer NOT NULL,
    "date" datetime NOT NULL
);
CREATE TABLE IF NOT EXISTS "bookmarks" (
    "uid" integer,
    "pid" varchar(64)
);
CREATE TABLE IF NOT EXISTS "interest" (
    "uid" integer NOT NULL,
    "pid" varchar(64) NOT NULL,
    "interest" float,
    PRIMARY KEY (uid, pid)
);
CREATE TABLE IF NOT EXISTS "organizations" (
    "id" integer PRIMARY KEY NOT NULL,
    "name" varchar(256) NOT NULL,
    "private" boolean NOT NULL DEFAULT(0),
    "owner_id" integer NOT NULL,
    "date_created" datetime NOT NULL DEFAULT(datetime('now')),
    "join_code" varchar(64),
    UNIQUE(name) ON CONFLICT ABORT
);
CREATE TABLE IF NOT EXISTS "organization_members" (
    "org_id" integer NOT NULL,
    "user_id" integer NOT NULL,
    "admin" boolean NOT NULL DEFAULT(0),
    "date_joined" datetime NOT NULL DEFAULT(datetime('now')),
    UNIQUE(org_id, user_id) ON CONFLICT ABORT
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
CREATE TABLE IF NOT EXISTS "messages" (
    "id" integer PRIMARY KEY NOT NULL,
    "sender_id" integer NOT NULL,
    "recipient_id" integer NOT NULL,
    "date_sent" datetime NOT NULL DEFAULT(datetime('now')),
    "message" varchar(1005) NOT NULL,
    "read" boolean NOT NULL DEFAULT(0)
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
CREATE TABLE IF NOT EXISTS "problem_todo" (
    "id" varchar(64),
    "name" varchar(256)
);
CREATE TABLE IF NOT EXISTS "problem_list" (
    "id" integer PRIMARY KEY AUTOINCREMENT,
    "org_id" integer DEFAULT(0),
    "name" varchar(256)
);
CREATE TABLE IF NOT EXISTS "problem_in_list" (
    "pid" varchar(64),
    "list_id" integer DEFAULT(0)
);
CREATE TABLE IF NOT EXISTS "tournaments" (
    "id" integer PRIMARY KEY,
    "name" varchar(256),
    "status" integer,
    "score" real
);
CREATE TABLE IF NOT EXISTS "tournament_teams" (
    "id" integer PRIMARY KEY,
    "team_user_id" integer,
    "tournament_id" integer
);
CREATE TABLE IF NOT EXISTS "tournament_contests" (
    "id" integer PRIMARY KEY,
    "contest_id" varchar(32),
    "tournament_id" integer,
    "score_multiplier" real NOT NULL DEFAULT(1.0),
    "category" varchar(16),
    "is_bonus" integer
);
CREATE TABLE IF NOT EXISTS "tournament_team_users" (
    "id" integer PRIMARY KEY,
    "team_user_id" integer,
    "user_id" integer,
    "tournament_id" integer
);
CREATE TABLE IF NOT EXISTS "api_keys" (
    "apikey" varchar(256) NOT NULL,
    "apikeycreationdate" datetime NOT NULL DEFAULT('1977-01-01'),
    "id" integer NOT NULL,
    "platform" varchar(256) NOT NULL
);
CREATE TABLE IF NOT EXISTS "contest_problem_defaults" (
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
CREATE TABLE IF NOT EXISTS "course_modules" (
    "id" integer PRIMARY KEY AUTOINCREMENT NOT NULL,
    "course_id" varchar(64) NOT NULL,
    "title" varchar(256) NOT NULL,
    "slug" varchar(128),
    "position" integer NOT NULL DEFAULT(0),
    "public" boolean NOT NULL DEFAULT(0),
    "date_created" datetime NOT NULL DEFAULT(datetime('now')),
    "date_updated" datetime
);
CREATE TABLE IF NOT EXISTS "course_lessons" (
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
    "date_updated" datetime
);
CREATE TABLE IF NOT EXISTS "course_enrollments" (
    "id" integer PRIMARY KEY AUTOINCREMENT NOT NULL,
    "course_id" varchar(64) NOT NULL,
    "user_id" integer NOT NULL,
    "status" varchar(32) NOT NULL DEFAULT('active'),
    "date_enrolled" datetime NOT NULL DEFAULT(datetime('now')),
    UNIQUE (course_id, user_id)
);
CREATE TABLE IF NOT EXISTS "course_progress" (
    "id" integer PRIMARY KEY AUTOINCREMENT NOT NULL,
    "course_id" varchar(64) NOT NULL,
    "module_id" integer,
    "lesson_id" integer,
    "user_id" integer NOT NULL,
    "status" varchar(32) NOT NULL DEFAULT('not_started'),
    "progress_percent" integer NOT NULL DEFAULT(0),
    "last_viewed" datetime,
    "updated_at" datetime NOT NULL DEFAULT(datetime('now'))
);
CREATE TABLE IF NOT EXISTS "course_resources" (
    "id" integer PRIMARY KEY AUTOINCREMENT NOT NULL,
    "course_id" varchar(64) NOT NULL,
    "lesson_id" integer,
    "name" varchar(256) NOT NULL,
    "resource_type" varchar(64) NOT NULL DEFAULT('link'),
    "url" text,
    "position" integer NOT NULL DEFAULT(0),
    "public" boolean NOT NULL DEFAULT(1),
    "date_created" datetime NOT NULL DEFAULT(datetime('now'))
);
CREATE TABLE IF NOT EXISTS "team_sections" (
    "id" integer PRIMARY KEY AUTOINCREMENT,
    "name" varchar(128) NOT NULL,
    "slug" varchar(128) NOT NULL,
    "sort_order" integer NOT NULL DEFAULT(0)
);
CREATE TABLE IF NOT EXISTS "team_members" (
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
    "sort_order" integer NOT NULL DEFAULT(0)
);
CREATE TABLE IF NOT EXISTS "team_flex_items" (
    "id" integer PRIMARY KEY AUTOINCREMENT,
    "member_id" integer NOT NULL,
    "content" text NOT NULL,
    "sort_order" integer NOT NULL DEFAULT(0)
);
CREATE TABLE IF NOT EXISTS "team_member_details" (
    "id" integer PRIMARY KEY AUTOINCREMENT,
    "member_id" integer NOT NULL,
    "label" varchar(128) NOT NULL,
    "value" text NOT NULL,
    "position" integer NOT NULL DEFAULT(0)
);
CREATE TABLE IF NOT EXISTS "team_member_additional_info" (
    "id" integer PRIMARY KEY AUTOINCREMENT,
    "member_id" integer NOT NULL,
    "content" text NOT NULL,
    "position" integer NOT NULL DEFAULT(0)
);
CREATE TABLE IF NOT EXISTS "team_member_flex_items" (
    "id" integer PRIMARY KEY AUTOINCREMENT,
    "member_id" integer NOT NULL,
    "content" text NOT NULL,
    "position" integer NOT NULL DEFAULT(0)
);
CREATE TABLE IF NOT EXISTS "teams" (
    "id" integer PRIMARY KEY AUTOINCREMENT,
    "name" text NOT NULL,
    "normalized_name" text NOT NULL,
    "status" text NOT NULL DEFAULT('active') CHECK(status IN ('active','suspended','archived')),
    "captain_user_id" integer NOT NULL,
    "created_by_user_id" integer NOT NULL,
    "created_at" text NOT NULL DEFAULT(datetime('now')),
    "updated_at" text NOT NULL DEFAULT(datetime('now')),
    "archived_at" text,
    "version" integer NOT NULL DEFAULT(1)
);
CREATE TABLE IF NOT EXISTS "team_memberships" (
    "id" integer PRIMARY KEY AUTOINCREMENT,
    "team_id" integer NOT NULL,
    "user_id" integer NOT NULL,
    "role" text NOT NULL CHECK(role IN ('captain','co_captain','member')),
    "status" text NOT NULL DEFAULT('active') CHECK(status IN ('active','left','removed')),
    "joined_at" text NOT NULL DEFAULT(datetime('now')),
    "ended_at" text,
    "added_by_user_id" integer NOT NULL
);
CREATE TABLE IF NOT EXISTS "team_invitations" (
    "id" integer PRIMARY KEY AUTOINCREMENT,
    "team_id" integer NOT NULL,
    "target_user_id" integer NOT NULL,
    "invited_by_user_id" integer NOT NULL,
    "token_digest" text NOT NULL UNIQUE,
    "status" text NOT NULL DEFAULT('pending') CHECK(status IN ('pending','accepted','declined','revoked','expired')),
    "expires_at" text NOT NULL,
    "created_at" text NOT NULL DEFAULT(datetime('now')),
    "resolved_at" text
);
CREATE TABLE IF NOT EXISTS "team_join_codes" (
    "id" integer PRIMARY KEY AUTOINCREMENT,
    "team_id" integer NOT NULL,
    "code_digest" text NOT NULL UNIQUE,
    "created_by_user_id" integer NOT NULL,
    "expires_at" text NOT NULL,
    "remaining_uses" integer NOT NULL CHECK(remaining_uses >= 0 AND remaining_uses <= 4),
    "revoked_at" text,
    "created_at" text NOT NULL DEFAULT(datetime('now'))
);
CREATE TABLE IF NOT EXISTS "team_audit_events" (
    "id" integer PRIMARY KEY AUTOINCREMENT,
    "team_id" integer NOT NULL,
    "actor_user_id" integer NOT NULL,
    "subject_user_id" integer,
    "action" text NOT NULL,
    "before_json" text,
    "after_json" text,
    "reason" text,
    "request_id" text NOT NULL,
    "network_digest" text,
    "created_at" text NOT NULL DEFAULT(datetime('now'))
);
CREATE TABLE IF NOT EXISTS "legacy_team_accounts" (
    "legacy_user_id" integer PRIMARY KEY,
    "original_username" text NOT NULL,
    "original_email" text,
    "disabled_at" text NOT NULL,
    "disabled_reason" text NOT NULL,
    "linked_team_id" integer,
    "linked_by_user_id" integer,
    "linked_reason" text,
    "linked_at" text
);
"""

# Hot-path indexes (union of db.ensure_performance_indexes and migrate.py).
INDEX_SQL = """
CREATE INDEX IF NOT EXISTS idx_users_total_points ON users(total_points DESC, id ASC);
CREATE INDEX IF NOT EXISTS idx_users_rating ON users(rating DESC, id ASC);
CREATE INDEX IF NOT EXISTS idx_users_email ON users(email);
CREATE INDEX IF NOT EXISTS idx_users_username ON users(username);
CREATE INDEX IF NOT EXISTS idx_contest_users_scoreboard ON contest_users(contest_id, points DESC, lastAC ASC);
CREATE INDEX IF NOT EXISTS idx_submissions_correct_date ON submissions(correct, date, user_id, problem_id);
CREATE INDEX IF NOT EXISTS idx_problem_solved_problem ON problem_solved(problem_id);
CREATE INDEX IF NOT EXISTS idx_problem_solved_user ON problem_solved(user_id);
CREATE INDEX IF NOT EXISTS idx_bookmarks_uid ON bookmarks(uid);
CREATE INDEX IF NOT EXISTS idx_submissions_contest ON submissions(contest_id, correct, date);
CREATE INDEX IF NOT EXISTS idx_submissions_user_contest_problem ON submissions(user_id, contest_id, problem_id, date);
CREATE INDEX IF NOT EXISTS idx_contest_solved_contest ON contest_solved(contest_id, problem_id);
CREATE INDEX IF NOT EXISTS idx_contest_solved_user ON contest_solved(contest_id, user_id, problem_id);
CREATE INDEX IF NOT EXISTS idx_problem_tags_problem_id ON problem_tags(problem_id);
CREATE INDEX IF NOT EXISTS idx_problem_tags_tag_id ON problem_tags(tag_id);
CREATE INDEX IF NOT EXISTS idx_submissions_user_problem_contest ON submissions(user_id, problem_id, contest_id);
CREATE INDEX IF NOT EXISTS idx_submissions_problem_contest_graded ON submissions(problem_id, contest_id, graded);
CREATE INDEX IF NOT EXISTS idx_submissions_recent ON submissions(user_id, problem_id, correct, date);
CREATE INDEX IF NOT EXISTS idx_submissions_date ON submissions(date);
CREATE UNIQUE INDEX IF NOT EXISTS uq_active_team_name ON teams(normalized_name) WHERE status != 'archived';
CREATE UNIQUE INDEX IF NOT EXISTS uq_active_team_per_user ON team_memberships(user_id) WHERE status = 'active';
CREATE UNIQUE INDEX IF NOT EXISTS uq_active_user_in_team ON team_memberships(team_id, user_id) WHERE status = 'active';
CREATE UNIQUE INDEX IF NOT EXISTS uq_one_captain_per_team ON team_memberships(team_id) WHERE status = 'active' AND role = 'captain';
CREATE UNIQUE INDEX IF NOT EXISTS uq_pending_team_invitation ON team_invitations(team_id, target_user_id) WHERE status = 'pending';
CREATE UNIQUE INDEX IF NOT EXISTS uq_active_join_code ON team_join_codes(team_id) WHERE revoked_at IS NULL AND remaining_uses > 0;
CREATE INDEX IF NOT EXISTS idx_team_audit_team_time ON team_audit_events(team_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_team_invite_target_status ON team_invitations(target_user_id, status, expires_at);
"""

TRIGGER_SQL = """
CREATE TRIGGER IF NOT EXISTS trg_team_capacity_insert
BEFORE INSERT ON team_memberships WHEN NEW.status = 'active'
BEGIN
    SELECT CASE WHEN (SELECT COUNT(*) FROM team_memberships
        WHERE team_id = NEW.team_id AND status = 'active') >= 4
        THEN RAISE(ABORT, 'team_capacity') END;
END;
CREATE TRIGGER IF NOT EXISTS trg_team_capacity_update
BEFORE UPDATE OF status, team_id ON team_memberships
WHEN NEW.status = 'active' AND OLD.status != 'active'
BEGIN
    SELECT CASE WHEN (SELECT COUNT(*) FROM team_memberships
        WHERE team_id = NEW.team_id AND status = 'active') >= 4
        THEN RAISE(ABORT, 'team_capacity') END;
END;
"""

PROBLEM_DB_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS 'problems'(
    'problem_id' varchar(64) NOT NULL,
    'keyword' TEXT NOT NULL,
    UNIQUE (problem_id,keyword) ON CONFLICT IGNORE
);
"""

# Column template for the id=1 admin row.  Inserted schema-aware, so only the
# columns the live users table actually has are written and any other required
# column is filled with a safe default.  The password is NOT stored here: it is
# supplied per run by ``ensure_admin`` so a synthetic database never ships with
# the known INSTALL.sh default hash.
ADMIN_ROW = {
    "id": 1,
    "username": "admin",
    "email": "admin@topsoj.local",
    "banned": 0, "verified": 1, "twofa": 0, "api": None, "total_points": 0,
    "contests_completed": 0, "problems_solved": 0, "team_account": 0,
    "show_global_tags": 1, "timed_mode": 0, "streak": 0, "rating": None,
    "admin": 1, "profile_customize": 1048575, "zen_onboarding_complete": 0,
    "api_key_create_date": "1970-01-01 00:00:00", "streak_last_date": None,
    "streak_restores": 2, "streak_restore_month": None,
}


# ---------------------------------------------------------------------------
# Schema-aware insert helpers (shared with generate.SchemaInserter)
# ---------------------------------------------------------------------------
def table_meta(conn, table):
    """Ordered column metadata: [{name, type, notnull, dflt, pk}, ...]."""
    return [{"name": r[1], "type": (r[2] or "").upper(), "notnull": r[3],
             "dflt": r[4], "pk": r[5]}
            for r in conn.execute(f'PRAGMA table_info("{table}")').fetchall()]


def default_for_type(ctype):
    """A type-safe value for a NOT-NULL column the caller didn't supply."""
    t = (ctype or "").upper()
    if "INT" in t or "BOOL" in t:
        return 0
    if any(x in t for x in ("REAL", "FLOA", "DOUB", "NUM", "DEC")):
        return 0.0
    return ""  # TEXT / VARCHAR / CHAR / CLOB / DATE / DATETIME / etc.


def plan_insert(conn, table, candidate_cols):
    """Resolve the insert columns for ``table`` against its live schema.

    Returns ``(cols, fill)`` where ``cols`` is the ordered list of columns to
    insert -- the caller's candidates that exist, plus any other NOT-NULL column
    without a default (so the statement can't fail on an unknown required
    column) -- and ``fill`` maps every column to a type-safe default."""
    meta = table_meta(conn, table)
    if not meta:
        raise RuntimeError(f'cannot insert: table "{table}" not found in the database')
    colset = {c["name"] for c in meta}
    cols = [c for c in candidate_cols if c in colset]
    chosen = set(cols)
    for c in meta:
        if c["name"] in chosen:
            continue
        is_auto_pk = c["pk"] and "INT" in c["type"]  # autoincrement rowid
        if c["notnull"] and c["dflt"] is None and not is_auto_pk:
            cols.append(c["name"])
            chosen.add(c["name"])
    if not cols:
        raise RuntimeError(f'no insertable columns resolved for table "{table}"')
    fill = {c["name"]: default_for_type(c["type"]) for c in meta}
    return cols, fill


def insert_row(conn, table, row, conflict=None):
    """Schema-aware single-row insert; returns lastrowid."""
    cols, fill = plan_insert(conn, table, list(row.keys()))
    verb = "INSERT" if not conflict else f"INSERT OR {conflict}"
    quoted = ", ".join(f'"{c}"' for c in cols)
    placeholders = ", ".join("?" for _ in cols)
    sql = f'{verb} INTO "{table}" ({quoted}) VALUES ({placeholders})'
    cur = conn.execute(sql, tuple(row.get(c, fill[c]) for c in cols))
    return cur.lastrowid


def _exec_script(conn: sqlite3.Connection, script: str, tolerant: bool = False) -> None:
    for statement in filter(str.strip, script.split(";")):
        if tolerant:
            try:
                conn.execute(statement)
            except sqlite3.OperationalError:
                pass  # e.g. an index over a column this schema doesn't have
        else:
            conn.execute(statement)


def ensure_schema(conn: sqlite3.Connection) -> None:
    """Create any missing core table + index.  Idempotent and non-destructive.

    Existing tables are never altered -- the generator adapts to whatever columns
    they have (see generate.SchemaInserter), so a live database is used exactly
    as-is.  Index creation is best-effort."""
    _exec_script(conn, SCHEMA_SQL)
    _exec_script(conn, INDEX_SQL, tolerant=True)
    conn.executescript(TRIGGER_SQL)
    # Older databases may predate submissions.zen -- add it defensively.
    cols = {row[1] for row in conn.execute("PRAGMA table_info(submissions)")}
    if "zen" not in cols:
        conn.execute("ALTER TABLE submissions ADD COLUMN zen boolean NOT NULL DEFAULT 0")
    conn.commit()


def ensure_problem_db(conn: sqlite3.Connection) -> None:
    _exec_script(conn, PROBLEM_DB_SCHEMA_SQL)
    conn.commit()


def ensure_admin(conn: sqlite3.Connection, password_hash: str) -> None:
    """Seed the id=1 admin + SUPERADMIN perm using this run's unique credential.

    Schema-aware, so it works against whatever the ``users`` table looks like."""
    if conn.execute("SELECT 1 FROM users WHERE id=1").fetchone():
        return
    row = dict(ADMIN_ROW, password=password_hash,
               join_date=datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"))
    insert_row(conn, "users", row)
    insert_row(conn, "user_perms", {"user_id": 1, "perm_id": 0}, conflict="IGNORE")
    conn.commit()
