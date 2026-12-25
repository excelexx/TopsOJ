"""Standalone, idempotent schema migration for TopsOJ.

Brings any existing ``database.db`` up to the current application schema.  It is
the canonical fix for the *problem-submission* breakage: ``INSTALL.sh`` creates
the ``submissions`` table **without** the ``zen`` column, but the live submit
handler (``helpers.record_problem_submission`` / ``views/contest.py``) writes
``zen`` (and ``mobile``) on every row -- so any database installed from a raw
``INSTALL.sh`` rejects every practice submission with
``table submissions has no column named zen``.  The original migration only
added the PvP tables + a couple of indexes; the schema deltas lived inside a
giant *commented-out* block and were never applied.  This script applies them
all, idempotently.

What it guarantees (all ``CREATE ... IF NOT EXISTS`` / ``ADD COLUMN`` only if
missing, so it is safe to run repeatedly and never drops or rewrites data):

  * ``submissions``  -> contest_id, point_gained, graded, mobile, zen
  * ``users``        -> rating, profile_customize, zen_onboarding_complete,
                        api_key_create_date, streak_last_date, streak_restores,
                        streak_restore_month, and the other modern aggregate /
                        flag columns
  * ``problems`` / ``contests`` / ``contest_problems`` / ``contest_users`` ->
                        the columns added since the day-one schema
  * PvP tables (``pvp_user``, ``pvp_record``), Zen tables
    (``zen_presets``, ``zen_statement_cache``) and the ``team_*`` tables
  * every hot-path performance index

Usage (run from the ``src`` directory)::

    python migrate.py                 # migrate ./database.db (asks to confirm)
    python migrate.py --yes           # non-interactive
    python migrate.py --database /path/to/database.db --yes
    python migrate.py --dry-run       # report what WOULD change, write nothing

It talks to SQLite directly (no Flask / cs50 import needed), so it can run in a
bare ops environment or a maintenance window.
"""

from __future__ import annotations

import argparse
import os
import sqlite3
import sys
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Sequence


# ---------------------------------------------------------------------------
# Backup
# ---------------------------------------------------------------------------
def backup_database(database: Path) -> Optional[Path]:
    """Take a consistent online snapshot of ``database`` to
    ``<database>.bak-<timestamp>`` before any schema change.

    Uses SQLite's backup API so the copy is transactionally consistent and
    folds in any WAL content -- safe even while the app is reading.  No-op when
    the file is missing or empty.  Returns the backup path (or None)."""
    if not (database.exists() and database.stat().st_size > 0):
        return None
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup_dir = database.parent / "backups" / "migrations"
    backup_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    backup_path = backup_dir / f"{database.name}.bak-{ts}"
    src = sqlite3.connect(str(database))
    dst = sqlite3.connect(str(backup_path))
    try:
        with dst:
            src.backup(dst)
    finally:
        dst.close()
        src.close()
    os.chmod(backup_path, 0o600)
    return backup_path


# ---------------------------------------------------------------------------
# Introspection helpers
# ---------------------------------------------------------------------------
def connect(database: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(database))
    conn.row_factory = sqlite3.Row
    return conn


def table_exists(conn: sqlite3.Connection, table: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone() is not None


def table_columns(conn: sqlite3.Connection, table: str) -> List[str]:
    return [row[1] for row in conn.execute(f"PRAGMA table_info({table})")]


def index_exists(conn: sqlite3.Connection, index: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='index' AND name=?", (index,)
    ).fetchone() is not None


def trigger_exists(conn: sqlite3.Connection, trigger: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='trigger' AND name=?", (trigger,)
    ).fetchone() is not None


# ---------------------------------------------------------------------------
# Desired schema deltas
# ---------------------------------------------------------------------------
# Columns each table must have, with the DDL fragment used to add them when
# absent.  Every NOT NULL entry carries a DEFAULT (required by SQLite's
# ALTER TABLE ADD COLUMN).  Only missing columns are added; existing ones are
# left untouched, so this never rewrites or loses data.
COLUMN_MIGRATIONS: Dict[str, Dict[str, str]] = {
    "submissions": {
        # The breakage: a raw INSTALL.sh submissions table lacks these.
        "contest_id": "varchar(32)",
        "point_gained": "integer NOT NULL DEFAULT(0)",
        "graded": "boolean NOT NULL DEFAULT(0)",
        "mobile": "boolean DEFAULT(0)",
        "zen": "boolean NOT NULL DEFAULT(0)",
        # In a team contest user_id is the team's scoring principal, so this
        # records the human who actually submitted. Nullable: every individual
        # submission leaves it unset and reads user_id as before.
        "submitted_by": "integer",
    },
    "users": {
        "total_points": "integer NOT NULL DEFAULT(0)",
        "contests_completed": "integer NOT NULL DEFAULT(0)",
        "problems_solved": "integer NOT NULL DEFAULT(0)",
        "team_account": "boolean NOT NULL DEFAULT(0)",
        "show_global_tags": "boolean NOT NULL DEFAULT(1)",
        "timed_mode": "boolean NOT NULL DEFAULT(0)",
        "streak": "boolean NOT NULL DEFAULT(0)",
        "rating": "integer",
        "admin": "boolean NOT NULL DEFAULT(0)",
        "profile_customize": "integer DEFAULT(1048575)",
        "zen_onboarding_complete": "boolean NOT NULL DEFAULT(0)",
        "api_key_create_date": "datetime NOT NULL DEFAULT('1970-01-01 00:00:00')",
        "streak_last_date": "text",
        "streak_restores": "integer NOT NULL DEFAULT(2)",
        "streak_restore_month": "text",
        "account_status": "text NOT NULL DEFAULT('active')",
        "auth_version": "integer NOT NULL DEFAULT(1)",
    },
    "problems": {
        "draft": "boolean NOT NULL DEFAULT(0)",
        "flag_hint": "varchar(256) NOT NULL DEFAULT('')",
        "instanced": "boolean NOT NULL DEFAULT(0)",
        "contest_problem": "boolean NOT NULL DEFAULT(0)",
        "contest_problem_num": "integer NOT NULL DEFAULT(0)",
        "private_org": "integer",
        "private": "boolean NOT NULL DEFAULT(0)",
    },
    "contests": {
        "scoreboard_visible": "boolean NOT NULL DEFAULT(1)",
        "scoreboard_key": "varchar(36)",
        "duration_seconds": "integer",
        "window_time_seconds": "integer NOT NULL DEFAULT(-1)",
        "use_window_timer": "boolean NOT NULL DEFAULT(0)",
        "default_submission_limit": "integer NOT NULL DEFAULT(-1)",
        "team_contest": "boolean NOT NULL DEFAULT(0)",
        "show_verdict": "boolean NOT NULL DEFAULT(1)",
        "export_category": "varchar(64)",
        "private_org": "integer",
        "private": "boolean NOT NULL DEFAULT(0)",
        "style": "varchar(64) NOT NULL DEFAULT('standard')",
        "rated": "boolean NOT NULL DEFAULT(0)",
        "weight": "real NOT NULL DEFAULT(0)",
        "group_id": "varchar(32)",
    },
    "tournament_teams": {
        # Exactly one of team_user_id (legacy shared-login identity, kept so
        # finished tournaments still resolve) and team_id (self-service team)
        # is set; trg_tournament_team_one_identity enforces it.
        "team_id": "integer",
    },
    "tournament_contests": {
        # Previously added by views.tournament.ensure_tournament_contest_columns
        # on every public /tournament/<id> request. Schema belongs here.
        "category": "varchar(16)",
        "is_bonus": "integer",
    },
    "contest_problems": {
        "score_min": "integer NOT NULL DEFAULT(0)",
        "score_max": "integer NOT NULL DEFAULT(0)",
        "score_users": "integer NOT NULL DEFAULT(-1)",
        "flag_hint": "varchar(256) NOT NULL DEFAULT('')",
        "instanced": "boolean NOT NULL DEFAULT(0)",
        "submission_limit": "integer NOT NULL DEFAULT(-1)",
        "file_submit": "boolean NOT NULL DEFAULT(0)",
    },
    "contest_users": {
        # A team's single entry in a team contest. NULL on every individual
        # row, so existing contests keep their exact current behaviour.
        "team_id": "integer",
        "lastAC": "datetime",
        "hidden": "integer NOT NULL DEFAULT(0)",
        "end_time": "datetime",
        "submitted": "boolean NOT NULL DEFAULT(0)",
        "points": "real NOT NULL DEFAULT(0.0)",
        "rating": "integer",
        "admin": "boolean NOT NULL DEFAULT(0)",
    },
}

# Tables that may be entirely absent on an older database.  Created only when
# missing; never dropped.
TABLE_MIGRATIONS: Sequence[str] = (
    # PvP ladder (views/api.py).
    ("CREATE TABLE IF NOT EXISTS pvp_user ("
     "userid INTEGER PRIMARY KEY, root INTEGER NOT NULL)"),
    ("CREATE TABLE IF NOT EXISTS pvp_record ("
     "id INTEGER PRIMARY KEY AUTOINCREMENT, winner_id INTEGER NOT NULL, "
     "loser_id INTEGER NOT NULL, match_time DATETIME DEFAULT CURRENT_TIMESTAMP)"),
    # Zen mode auxiliary tables (added by the zen migration intent).
    ("CREATE TABLE IF NOT EXISTS zen_presets ("
     "id INTEGER PRIMARY KEY AUTOINCREMENT, name varchar(128) NOT NULL UNIQUE, "
     "config text NOT NULL DEFAULT('{}'), "
     "created_at datetime NOT NULL DEFAULT(datetime('now')), "
     "updated_at datetime NOT NULL DEFAULT(datetime('now')))"),
    ("CREATE TABLE IF NOT EXISTS zen_statement_cache ("
     "id INTEGER PRIMARY KEY AUTOINCREMENT, cache_key varchar(128) NOT NULL UNIQUE, "
     "statement text NOT NULL, updated_at datetime NOT NULL DEFAULT(datetime('now')))"),
    # Team roster tables (the public /team page).
    ("CREATE TABLE IF NOT EXISTS team_sections ("
     "id INTEGER PRIMARY KEY AUTOINCREMENT, name varchar(128) NOT NULL, "
     "slug varchar(128) NOT NULL, sort_order integer NOT NULL DEFAULT(0))"),
    ("CREATE TABLE IF NOT EXISTS team_members ("
     "id INTEGER PRIMARY KEY AUTOINCREMENT, section_id integer NOT NULL, "
     "user_id integer, display_name varchar(128) NOT NULL, birth_year integer, "
     "tops_username varchar(64), discord_username varchar(64), linkedin_url text, "
     "bio text, roles text, sort_order integer NOT NULL DEFAULT(0))"),
    ("CREATE TABLE IF NOT EXISTS team_flex_items ("
     "id INTEGER PRIMARY KEY AUTOINCREMENT, member_id integer NOT NULL, "
     "content text NOT NULL, sort_order integer NOT NULL DEFAULT(0))"),
    ("CREATE TABLE IF NOT EXISTS team_member_details ("
     "id INTEGER PRIMARY KEY AUTOINCREMENT, member_id integer NOT NULL, "
     "label varchar(128) NOT NULL, value text NOT NULL, position integer NOT NULL DEFAULT(0))"),
    ("CREATE TABLE IF NOT EXISTS team_member_additional_info ("
     "id INTEGER PRIMARY KEY AUTOINCREMENT, member_id integer NOT NULL, "
     "content text NOT NULL, position integer NOT NULL DEFAULT(0))"),
    ("CREATE TABLE IF NOT EXISTS team_member_flex_items ("
     "id INTEGER PRIMARY KEY AUTOINCREMENT, member_id integer NOT NULL, "
     "content text NOT NULL, position integer NOT NULL DEFAULT(0))"),
    # User-owned competition teams. These are intentionally separate from the
    # public-site team_members tables above and from legacy shared-login users.
    ("CREATE TABLE IF NOT EXISTS teams ("
     "id INTEGER PRIMARY KEY AUTOINCREMENT, name text NOT NULL, "
     "normalized_name text NOT NULL, status text NOT NULL DEFAULT('active') "
     "CHECK(status IN ('active','suspended','archived')), "
     "captain_user_id integer NOT NULL, created_by_user_id integer NOT NULL, "
     "created_at text NOT NULL DEFAULT(datetime('now')), "
     "updated_at text NOT NULL DEFAULT(datetime('now')), archived_at text, "
     "version integer NOT NULL DEFAULT(1))"),
    ("CREATE TABLE IF NOT EXISTS team_memberships ("
     "id INTEGER PRIMARY KEY AUTOINCREMENT, team_id integer NOT NULL, "
     "user_id integer NOT NULL, role text NOT NULL "
     "CHECK(role IN ('captain','co_captain','member')), "
     "status text NOT NULL DEFAULT('active') "
     "CHECK(status IN ('active','left','removed')), "
     "joined_at text NOT NULL DEFAULT(datetime('now')), ended_at text, "
     "added_by_user_id integer NOT NULL)"),
    ("CREATE TABLE IF NOT EXISTS team_invitations ("
     "id INTEGER PRIMARY KEY AUTOINCREMENT, team_id integer NOT NULL, "
     "target_user_id integer NOT NULL, invited_by_user_id integer NOT NULL, "
     "token_digest text NOT NULL UNIQUE, status text NOT NULL DEFAULT('pending') "
     "CHECK(status IN ('pending','accepted','declined','revoked','expired')), "
     "expires_at text NOT NULL, created_at text NOT NULL DEFAULT(datetime('now')), "
     "resolved_at text)"),
    ("CREATE TABLE IF NOT EXISTS team_join_codes ("
     "id INTEGER PRIMARY KEY AUTOINCREMENT, team_id integer NOT NULL, "
     "code_digest text NOT NULL UNIQUE, created_by_user_id integer NOT NULL, "
     "expires_at text NOT NULL, remaining_uses integer NOT NULL "
     "CHECK(remaining_uses >= 0 AND remaining_uses <= 4), revoked_at text, "
     "created_at text NOT NULL DEFAULT(datetime('now')))"),
    ("CREATE TABLE IF NOT EXISTS team_audit_events ("
     "id INTEGER PRIMARY KEY AUTOINCREMENT, team_id integer NOT NULL, "
     "actor_user_id integer NOT NULL, subject_user_id integer, action text NOT NULL, "
     "before_json text, after_json text, reason text, request_id text NOT NULL, "
     "network_digest text, created_at text NOT NULL DEFAULT(datetime('now')))"),
    ("CREATE TABLE IF NOT EXISTS legacy_team_accounts ("
     "legacy_user_id INTEGER PRIMARY KEY, original_username text NOT NULL, "
     "original_email text, disabled_at text NOT NULL, disabled_reason text NOT NULL, "
     "linked_team_id integer, linked_by_user_id integer, linked_reason text, "
     "linked_at text)"),
    # In-app delivery for team events. Production SMTP is unreliable and the
    # roster flows must not depend on it, so a notification is a durable row the
    # recipient sees on /teams rather than an email that may never arrive.
    ("CREATE TABLE IF NOT EXISTS user_notifications ("
     "id INTEGER PRIMARY KEY AUTOINCREMENT, user_id integer NOT NULL, "
     "team_id integer, event text NOT NULL, subject text NOT NULL, "
     "message text NOT NULL, "
     "created_at text NOT NULL DEFAULT(datetime('now')), read_at text)"),
    # Who was on a team when a contest locked. A later roster change must not
    # retroactively alter who was authorized to submit during that contest.
    ("CREATE TABLE IF NOT EXISTS contest_team_roster ("
     "contest_id varchar(32) NOT NULL, team_id integer NOT NULL, "
     "user_id integer NOT NULL, "
     "locked_at text NOT NULL DEFAULT(datetime('now')), "
     "PRIMARY KEY (contest_id, team_id, user_id))"),
    # Self-service contest sign-up, replacing the Google Form. One row per
    # person per contest; the details are what the form used to collect and are
    # deliberately stored here rather than on `users`, because they are answers
    # given for a particular contest and go stale between them.
    ("CREATE TABLE IF NOT EXISTS contest_registrations ("
     "id INTEGER PRIMARY KEY AUTOINCREMENT, "
     "contest_id varchar(32) NOT NULL, user_id integer NOT NULL, "
     "full_name text NOT NULL, school text, grade text, country text, "
     "prize_email text, discord_handle text, heard_from text, "
     "registered_at text NOT NULL DEFAULT(datetime('now')), "
     "updated_at text NOT NULL DEFAULT(datetime('now')), "
     "UNIQUE(contest_id, user_id) ON CONFLICT ABORT)"),
    # A captain confirming the team's entry. Separate from the per-person rows
    # so a team can be confirmed once while its members register individually.
    # Admin-editable site configuration. One JSON document per key, so the
    # contest promotion can be retuned from the admin console instead of by
    # editing contest_promo.py and restarting the container.
    ("CREATE TABLE IF NOT EXISTS site_config ("
     "key text PRIMARY KEY, value text NOT NULL, "
     "updated_at text NOT NULL DEFAULT(datetime('now')), "
     "updated_by_user_id integer)"),
    ("CREATE TABLE IF NOT EXISTS contest_team_registrations ("
     "contest_id varchar(32) NOT NULL, team_id integer NOT NULL, "
     "registered_by_user_id integer NOT NULL, "
     "registered_at text NOT NULL DEFAULT(datetime('now')), "
     "PRIMARY KEY (contest_id, team_id))"),
)

# Hot-path indexes -- the union of db.ensure_performance_indexes, INSTALL.sh and
# the prior migrate.py performance set.  All IF NOT EXISTS.
INDEX_MIGRATIONS: Sequence[str] = (
    # One entry per team per contest; partial so the individual rows that
    # leave team_id NULL are unaffected.
    ("CREATE UNIQUE INDEX IF NOT EXISTS uq_contest_team_entry "
     "ON contest_users(contest_id, team_id) WHERE team_id IS NOT NULL"),
    ("CREATE INDEX IF NOT EXISTS idx_contest_team_roster_user "
     "ON contest_team_roster(contest_id, user_id)"),
    ("CREATE INDEX IF NOT EXISTS idx_contest_registrations_contest "
     "ON contest_registrations(contest_id, registered_at)"),
    ("CREATE INDEX IF NOT EXISTS idx_contest_registrations_user "
     "ON contest_registrations(user_id)"),
    ("CREATE INDEX IF NOT EXISTS idx_user_notifications_unread "
     "ON user_notifications(user_id, read_at, id)"),
    "CREATE INDEX IF NOT EXISTS idx_users_total_points ON users(total_points DESC, id ASC)",
    "CREATE INDEX IF NOT EXISTS idx_users_rating ON users(rating DESC, id ASC)",
    "CREATE INDEX IF NOT EXISTS idx_users_email ON users(email)",
    "CREATE INDEX IF NOT EXISTS idx_users_username ON users(username)",
    "CREATE INDEX IF NOT EXISTS idx_contest_users_scoreboard ON contest_users(contest_id, points DESC, lastAC ASC)",
    "CREATE INDEX IF NOT EXISTS idx_submissions_correct_date ON submissions(correct, date, user_id, problem_id)",
    "CREATE INDEX IF NOT EXISTS idx_submissions_user_problem_contest ON submissions(user_id, problem_id, contest_id)",
    "CREATE INDEX IF NOT EXISTS idx_submissions_problem_contest_graded ON submissions(problem_id, contest_id, graded)",
    "CREATE INDEX IF NOT EXISTS idx_submissions_recent ON submissions(user_id, problem_id, correct, date)",
    "CREATE INDEX IF NOT EXISTS idx_submissions_date ON submissions(date)",
    "CREATE INDEX IF NOT EXISTS idx_submissions_contest ON submissions(contest_id, correct, date)",
    "CREATE INDEX IF NOT EXISTS idx_submissions_user_contest_problem ON submissions(user_id, contest_id, problem_id, date)",
    "CREATE INDEX IF NOT EXISTS idx_problem_solved_problem ON problem_solved(problem_id)",
    "CREATE INDEX IF NOT EXISTS idx_problem_solved_user ON problem_solved(user_id)",
    "CREATE INDEX IF NOT EXISTS idx_problem_tags_problem_id ON problem_tags(problem_id)",
    "CREATE INDEX IF NOT EXISTS idx_problem_tags_tag_id ON problem_tags(tag_id)",
    "CREATE INDEX IF NOT EXISTS idx_bookmarks_uid ON bookmarks(uid)",
    "CREATE INDEX IF NOT EXISTS idx_contest_solved_contest ON contest_solved(contest_id, problem_id)",
    "CREATE INDEX IF NOT EXISTS idx_contest_solved_user ON contest_solved(contest_id, user_id, problem_id)",
    "CREATE INDEX IF NOT EXISTS idx_contest_solved_user_contest ON contest_solved(user_id, contest_id)",
    "CREATE INDEX IF NOT EXISTS idx_pvp_user_root ON pvp_user(root)",
    "CREATE INDEX IF NOT EXISTS idx_pvp_record_winner ON pvp_record(winner_id)",
    "CREATE INDEX IF NOT EXISTS idx_pvp_record_loser ON pvp_record(loser_id)",
    "CREATE INDEX IF NOT EXISTS idx_pvp_record_time ON pvp_record(match_time)",
    "CREATE INDEX IF NOT EXISTS idx_team_members_section_order ON team_members(section_id, sort_order)",
    "CREATE INDEX IF NOT EXISTS idx_team_flex_items_member ON team_flex_items(member_id)",
    "CREATE INDEX IF NOT EXISTS idx_team_member_details_member ON team_member_details(member_id)",
    "CREATE INDEX IF NOT EXISTS idx_team_member_additional_member ON team_member_additional_info(member_id)",
    "CREATE INDEX IF NOT EXISTS idx_team_member_flex_items_member ON team_member_flex_items(member_id)",
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_active_team_name ON teams(normalized_name) WHERE status != 'archived'",
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_active_team_per_user ON team_memberships(user_id) WHERE status = 'active'",
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_active_user_in_team ON team_memberships(team_id, user_id) WHERE status = 'active'",
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_one_captain_per_team ON team_memberships(team_id) WHERE status = 'active' AND role = 'captain'",
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_pending_team_invitation ON team_invitations(team_id, target_user_id) WHERE status = 'pending'",
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_active_join_code ON team_join_codes(team_id) WHERE revoked_at IS NULL AND remaining_uses > 0",
    "CREATE INDEX IF NOT EXISTS idx_team_audit_team_time ON team_audit_events(team_id, created_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_team_invite_target_status ON team_invitations(target_user_id, status, expires_at)",
)

TRIGGER_MIGRATIONS: Sequence[str] = (
    # A tournament row names either a legacy identity or a self-service team,
    # never both and never neither. Equality of the two IS NULL tests is true
    # exactly when they agree, i.e. when both or neither are set.
    ("CREATE TRIGGER IF NOT EXISTS trg_tournament_team_one_identity "
     "BEFORE INSERT ON tournament_teams BEGIN "
     "SELECT CASE WHEN (NEW.team_user_id IS NULL) = (NEW.team_id IS NULL) "
     "THEN RAISE(ABORT, 'tournament_team_identity') END; END"),
    ("CREATE TRIGGER IF NOT EXISTS trg_team_capacity_insert "
     "BEFORE INSERT ON team_memberships WHEN NEW.status = 'active' BEGIN "
     "SELECT CASE WHEN (SELECT COUNT(*) FROM team_memberships "
     "WHERE team_id = NEW.team_id AND status = 'active') >= 4 "
     "THEN RAISE(ABORT, 'team_capacity') END; END"),
    ("CREATE TRIGGER IF NOT EXISTS trg_team_capacity_update "
     "BEFORE UPDATE OF status, team_id ON team_memberships "
     "WHEN NEW.status = 'active' AND OLD.status != 'active' BEGIN "
     "SELECT CASE WHEN (SELECT COUNT(*) FROM team_memberships "
     "WHERE team_id = NEW.team_id AND status = 'active') >= 4 "
     "THEN RAISE(ABORT, 'team_capacity') END; END"),
)


# ---------------------------------------------------------------------------
# Migration application
# ---------------------------------------------------------------------------
class LegacyTeamMigrationError(RuntimeError):
    pass


def migrate_legacy_team_accounts(
    conn: sqlite3.Connection, dry_run: bool
) -> List[str]:
    """Disable shared-login team identities without rewriting their history."""
    if not table_exists(conn, "users"):
        return []
    columns = set(table_columns(conn, "users"))
    if not {"id", "username", "team_account"} <= columns:
        return []

    select_parts = ["id", "username", "team_account"]
    select_parts.append("email" if "email" in columns else "NULL AS email")
    select_parts.append(
        "account_status" if "account_status" in columns else "'active' AS account_status"
    )
    select_parts.append(
        "auth_version" if "auth_version" in columns else "1 AS auth_version"
    )
    select_parts.append("api" if "api" in columns else "NULL AS api")
    legacy_users = conn.execute(
        f"SELECT {','.join(select_parts)} FROM users "  # noqa: S608
        "WHERE team_account=1 ORDER BY id"
    ).fetchall()
    if not legacy_users:
        return []

    snapshots = {}
    if table_exists(conn, "legacy_team_accounts"):
        snapshots = {
            row["legacy_user_id"]: row
            for row in conn.execute("SELECT * FROM legacy_team_accounts")
        }

    changes = []
    for user in legacy_users:
        user_id = user["id"]
        reserved_username = f"__legacy_team_{user_id}"
        reserved_email = f"legacy-team-{user_id}@disabled.invalid"
        username_collision = conn.execute(
            "SELECT id FROM users WHERE username=? AND id!=?",
            (reserved_username, user_id),
        ).fetchone()
        if username_collision:
            raise LegacyTeamMigrationError(
                f"Reserved username collision for legacy team user {user_id}."
            )
        if "email" in columns:
            email_collision = conn.execute(
                "SELECT id FROM users WHERE email=? AND id!=?",
                (reserved_email, user_id),
            ).fetchone()
            if email_collision:
                raise LegacyTeamMigrationError(
                    f"Reserved email collision for legacy team user {user_id}."
                )

        snapshot = snapshots.get(user_id)
        already_tombstoned = (
            user["username"] == reserved_username
            and ("email" not in columns or user["email"] == reserved_email)
        )
        if snapshot is None and already_tombstoned:
            raise LegacyTeamMigrationError(
                f"Legacy team user {user_id} is tombstoned without an identity snapshot."
            )

        api_key_count = 0
        if table_exists(conn, "api_keys") and "id" in table_columns(conn, "api_keys"):
            api_key_count = conn.execute(
                "SELECT COUNT(*) FROM api_keys WHERE id=?", (user_id,)
            ).fetchone()[0]
        needs_state_change = (
            user["account_status"] != "disabled"
            or not already_tombstoned
            or user["api"] is not None
            or api_key_count > 0
        )
        if snapshot is None or needs_state_change:
            changes.append(f"DISABLE LEGACY TEAM USER {user_id}")
        if dry_run or (snapshot is not None and not needs_state_change):
            continue

        if snapshot is None:
            conn.execute(
                "INSERT INTO legacy_team_accounts "
                "(legacy_user_id,original_username,original_email,disabled_at,disabled_reason) "
                "VALUES (?,?,?,datetime('now'),?)",
                (
                    user_id,
                    user["username"] or "",
                    user["email"],
                    "Migrated from shared-login team account",
                ),
            )

        assignments = ["username=?", "account_status='disabled'"]
        parameters = [reserved_username]
        if "email" in columns:
            assignments.append("email=?")
            parameters.append(reserved_email)
        if "api" in columns:
            assignments.append("api=NULL")
        if needs_state_change:
            assignments.append("auth_version=auth_version+1")
        parameters.append(user_id)
        conn.execute(
            f"UPDATE users SET {','.join(assignments)} WHERE id=?",  # noqa: S608
            parameters,
        )
        if api_key_count:
            conn.execute("DELETE FROM api_keys WHERE id=?", (user_id,))
    return changes


def plan_and_apply(conn: sqlite3.Connection, dry_run: bool) -> List[str]:
    """Apply (or, in dry-run, just report) every pending migration.

    Returns a human-readable list of the changes performed/needed.  Nothing is
    committed here -- the caller owns the transaction boundary."""
    changes: List[str] = []

    # 1. Missing columns on existing tables.
    for table, columns in COLUMN_MIGRATIONS.items():
        if not table_exists(conn, table):
            # The table itself is missing -- INSTALL.sh / schema bootstrap owns
            # creating core tables; we only patch columns onto present ones.
            continue
        existing = set(table_columns(conn, table))
        for column, definition in columns.items():
            if column in existing:
                continue
            changes.append(f"ADD COLUMN {table}.{column} {definition}")
            if not dry_run:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")

    # 2. Missing tables.
    for statement in TABLE_MIGRATIONS:
        name = _created_table_name(statement)
        if name and not table_exists(conn, name):
            changes.append(f"CREATE TABLE {name}")
        if not dry_run:
            conn.execute(statement)

    # 3. Shared-login team identities become disabled historical principals.
    # This keeps submissions and scores attached to their original user IDs.
    changes.extend(migrate_legacy_team_accounts(conn, dry_run))

    # 4. Missing indexes.  These are pure performance helpers, never
    # correctness-critical, so a single un-creatable index (its table or a
    # referenced column is absent on an older/partial database) must never abort
    # the migration and lose the column fixes above.  Skip on a missing target
    # table up front, and defensively swallow any other error per statement.
    # A table created in step 2 does not exist yet while a dry run is planning,
    # so a dry run would under-report every index and trigger targeting one and
    # disagree with what an apply actually does. The rollout runbook gates on
    # the dry run being an accurate forecast, so treat those tables as present.
    will_exist = {_created_table_name(s) for s in TABLE_MIGRATIONS}

    def target_present(target: str) -> bool:
        return table_exists(conn, target) or target in will_exist

    for statement in INDEX_MIGRATIONS:
        name = _created_index_name(statement)
        target = _index_target_table(statement)
        if target and not target_present(target):
            continue
        missing = bool(name and not index_exists(conn, name))
        if dry_run and missing:
            changes.append(f"CREATE INDEX {name}")
        if not dry_run:
            try:
                conn.execute(statement)
            except sqlite3.OperationalError:
                # Partial legacy schemas may lack a referenced column. This is
                # not an applied migration and must not make every idempotent
                # rerun claim that work was performed.
                pass
            else:
                if missing:
                    changes.append(f"CREATE INDEX {name}")

    # 5. Correctness triggers. Unlike performance indexes, these must be
    # applied successfully whenever their target table exists -- and skipped
    # when it does not. A partial database (a migration test fixture, or an
    # install that predates a table core bootstrap owns) would otherwise abort
    # the whole migration and lose the column fixes above.
    for statement in TRIGGER_MIGRATIONS:
        name = _created_trigger_name(statement)
        target = _trigger_target_table(statement)
        if target and not target_present(target):
            continue
        if name and not trigger_exists(conn, name):
            changes.append(f"CREATE TRIGGER {name}")
        if not dry_run:
            conn.execute(statement)

    return changes


def _created_table_name(statement: str) -> str:
    # "CREATE TABLE IF NOT EXISTS <name> (...)"
    tokens = statement.replace("(", " (").split()
    try:
        return tokens[tokens.index("EXISTS") + 1]
    except (ValueError, IndexError):
        return ""


def _created_index_name(statement: str) -> str:
    # "CREATE INDEX IF NOT EXISTS <name> ON ..."
    tokens = statement.split()
    try:
        return tokens[tokens.index("EXISTS") + 1]
    except (ValueError, IndexError):
        return ""


def _created_trigger_name(statement: str) -> str:
    tokens = statement.split()
    try:
        return tokens[tokens.index("EXISTS") + 1]
    except (ValueError, IndexError):
        return ""


def _trigger_target_table(statement: str) -> str:
    # "CREATE TRIGGER IF NOT EXISTS <name> BEFORE <event> ON <table> BEGIN ..."
    tokens = statement.split()
    try:
        return tokens[tokens.index("ON") + 1]
    except (ValueError, IndexError):
        return ""


def _index_target_table(statement: str) -> str:
    # "... ON <table>(col, ...)" -> "<table>"
    tokens = statement.replace("(", " (").split()
    try:
        return tokens[tokens.index("ON") + 1]
    except (ValueError, IndexError):
        return ""


# ---------------------------------------------------------------------------
# problemdatabase.db (keyword search index)
# ---------------------------------------------------------------------------
# services/search.py looks keywords up with
#     SELECT DISTINCT problem_id FROM problems WHERE LOWER(keyword) IN (?)
# The plain idx_keyword index on (keyword) cannot serve LOWER(keyword), so that
# query full-scans problemdatabase.db. This expression index turns it into an
# index search without touching the table.
PROBLEM_DB_KEYWORD_INDEX = "idx_problems_lower_keyword_problem_id"
PROBLEM_DB_KEYWORD_INDEX_SQL = (
    f"CREATE INDEX IF NOT EXISTS {PROBLEM_DB_KEYWORD_INDEX} "
    "ON problems (LOWER(keyword), problem_id)"
)


def plan_and_apply_problem_db(conn: sqlite3.Connection, dry_run: bool) -> List[str]:
    """Add the case-insensitive keyword index to problemdatabase.db."""
    if not table_exists(conn, "problems"):
        return []
    if index_exists(conn, PROBLEM_DB_KEYWORD_INDEX):
        return []
    if not dry_run:
        conn.execute(PROBLEM_DB_KEYWORD_INDEX_SQL)
        conn.execute("ANALYZE problems")
    return [f"problemdatabase: create index {PROBLEM_DB_KEYWORD_INDEX}"]


def _run_migration(database: Path, planner, dry_run: bool) -> List[str]:
    conn = connect(database)
    try:
        changes = planner(conn, dry_run=dry_run)
        if dry_run:
            conn.rollback()
        else:
            conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return changes


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def parse_args(argv=None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Idempotently migrate a TopsOJ database to the current schema."
    )
    p.add_argument("--database", type=Path, default=Path("database.db"),
                   help="Path to the SQLite database (default: database.db)")
    p.add_argument("--yes", action="store_true",
                   help="Skip the confirmation prompt.")
    p.add_argument("--dry-run", action="store_true",
                   help="Report what would change without writing anything.")
    p.add_argument("--problem-database", type=Path, default=None,
                   help="Path to problemdatabase.db (default: problemdatabase.db "
                        "next to --database; skipped when absent)")
    p.add_argument("--no-backup", action="store_true",
                   help="Do NOT snapshot the database before migrating "
                        "(default: a *.bak-<timestamp> copy is created first).")
    return p.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)

    if not args.database.exists():
        raise SystemExit(f"Database not found: {args.database}")

    if not args.dry_run and not args.yes:
        resp = input(
            f"Migrate '{args.database}' to the current TopsOJ schema "
            "(adds missing columns/tables/indexes only)? [y/N] "
        ).strip().lower()
        if resp != "y":
            print("Aborting; no changes made.")
            return 0

    # Snapshot the database before touching it (unless a dry-run or opted out),
    # so the migration is always recoverable.
    if not args.dry_run and not args.no_backup:
        backup_path = backup_database(args.database)
        if backup_path:
            print(f"Backup created: {backup_path}")
        else:
            print("No backup created (database missing or empty).")

    changes = _run_migration(args.database, plan_and_apply, args.dry_run)

    problem_db = args.problem_database or args.database.parent / "problemdatabase.db"
    if problem_db.exists() and problem_db.resolve() != args.database.resolve():
        pending = _run_migration(problem_db, plan_and_apply_problem_db, True)
        if pending and not args.dry_run:
            if not args.no_backup:
                pdb_backup = backup_database(problem_db)
                if pdb_backup:
                    print(f"Backup created: {pdb_backup}")
            pending = _run_migration(problem_db, plan_and_apply_problem_db, False)
        changes += pending
    elif args.problem_database is not None:
        raise SystemExit(f"Problem database not found: {problem_db}")

    verb = "Would apply" if args.dry_run else "Applied"
    if changes:
        print(f"{verb} {len(changes)} migration step(s):")
        for line in changes:
            print(f"  - {line}")
    else:
        print("Schema already up to date; nothing to do.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
