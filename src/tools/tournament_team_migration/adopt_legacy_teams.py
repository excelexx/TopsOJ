"""Adopt a tournament's legacy teams onto the self-service team system.

Task 6 of docs/superpowers/plans/2026-08-14-tournament-team-entries.md.

A legacy tournament row names a shared-login ``[TEAM]-*`` identity whose roster
lives in ``tournament_team_users``. Those logins are disabled, so the tournament
cannot run until each row names a real ``teams`` record whose members sign in as
themselves. For every legacy row this creates that team, moves the roster across,
links the legacy history, and re-points the tournament row.

Run from ``src/``::

    python -m tools.tournament_team_migration.adopt_legacy_teams --tournament 3 --dry-run
    python -m tools.tournament_team_migration.adopt_legacy_teams --tournament 3 --apply

Nothing is written without ``--apply``. Conflicts are reported and skipped
rather than guessed at, because every one of them needs a human decision:

* **name taken** - a self-service team already uses that name.
* **member already on a team** - ``uq_active_team_per_user`` allows exactly one
  active membership per person, so someone who already joined a team cannot be
  moved. Their old team is the real one; the tournament row should point at it.
* **no roster** - the legacy team has no members recorded, so there is nobody to
  make captain.
* **over capacity** - more than four members; the trigger would reject the fifth.
"""

from __future__ import annotations

import argparse
import re
import sqlite3
import sys
from typing import Dict, List

TEAM_SIZE_LIMIT = 4
LEGACY_PREFIX = re.compile(r"^\[TEAM\]-", re.IGNORECASE)


def normalize_name(name: str) -> str:
    return re.sub(r"\s+", "", name or "").lower()


def display_name(raw: str, legacy_user_id: int) -> str:
    """The team name to adopt: the legacy name without its ``[TEAM]-`` prefix."""
    cleaned = LEGACY_PREFIX.sub("", raw or "").replace("_", " ").strip()
    return cleaned or f"Legacy team {legacy_user_id}"


def legacy_rows(conn: sqlite3.Connection, tournament_id: int) -> List[sqlite3.Row]:
    return conn.execute(
        "SELECT tt.id AS row_id, tt.team_user_id, "
        "       COALESCE(l.original_username, u.username) AS name "
        "FROM tournament_teams tt "
        "LEFT JOIN users u ON u.id = tt.team_user_id "
        "LEFT JOIN legacy_team_accounts l ON l.legacy_user_id = tt.team_user_id "
        "WHERE tt.tournament_id = ? AND tt.team_user_id IS NOT NULL "
        "ORDER BY tt.id",
        (tournament_id,),
    ).fetchall()


def roster_for(conn: sqlite3.Connection, tournament_id: int, legacy_user_id: int):
    return conn.execute(
        "SELECT ttu.user_id, u.username FROM tournament_team_users ttu "
        "JOIN users u ON u.id = ttu.user_id "
        "WHERE ttu.tournament_id = ? AND ttu.team_user_id = ? "
        "AND u.account_status = 'active' AND u.banned = 0 "
        "ORDER BY ttu.id",
        (tournament_id, legacy_user_id),
    ).fetchall()


def plan(conn: sqlite3.Connection, tournament_id: int) -> Dict[str, list]:
    taken_names = {
        row["normalized_name"]
        for row in conn.execute(
            "SELECT normalized_name FROM teams WHERE status != 'archived'")
    }
    already_on_a_team = {
        row["user_id"]
        for row in conn.execute(
            "SELECT user_id FROM team_memberships WHERE status = 'active'")
    }
    adopt, skip = [], []
    for row in legacy_rows(conn, tournament_id):
        name = display_name(row["name"], row["team_user_id"])
        members = roster_for(conn, tournament_id, row["team_user_id"])
        reason = None
        if not members:
            reason = "no roster recorded; nobody to make captain"
        elif normalize_name(name) in taken_names:
            reason = f"a self-service team is already called {name!r}"
        elif len(members) > TEAM_SIZE_LIMIT:
            reason = f"{len(members)} members exceeds the limit of {TEAM_SIZE_LIMIT}"
        else:
            clash = [m["username"] for m in members if m["user_id"] in already_on_a_team]
            if clash:
                reason = "already on another team: " + ", ".join(sorted(clash))
        if reason:
            skip.append({"legacy_user_id": row["team_user_id"], "name": name,
                         "reason": reason})
            continue
        adopt.append({"row_id": row["row_id"], "legacy_user_id": row["team_user_id"],
                      "name": name, "members": members})
        taken_names.add(normalize_name(name))
        already_on_a_team.update(m["user_id"] for m in members)
    return {"adopt": adopt, "skip": skip}


def apply_plan(conn: sqlite3.Connection, tournament_id: int, entries: list, actor_id: int):
    for entry in entries:
        members = entry["members"]
        captain = members[0]["user_id"]
        conn.execute(
            "INSERT INTO teams (name, normalized_name, captain_user_id, "
            "created_by_user_id) VALUES (?, ?, ?, ?)",
            (entry["name"], normalize_name(entry["name"]), captain, actor_id))
        team_id = conn.execute("SELECT last_insert_rowid() AS id").fetchone()["id"]
        for index, member in enumerate(members):
            conn.execute(
                "INSERT INTO team_memberships (team_id, user_id, role, added_by_user_id) "
                "VALUES (?, ?, ?, ?)",
                (team_id, member["user_id"],
                 "captain" if index == 0 else "member", actor_id))
        # The bridge the team service already provides: the new team inherits the
        # legacy identity's history without rewriting any submission.
        conn.execute(
            "UPDATE legacy_team_accounts SET linked_team_id = ?, linked_by_user_id = ?, "
            "linked_reason = ?, linked_at = datetime('now') WHERE legacy_user_id = ?",
            (team_id, actor_id, "Adopted for tournament %s" % tournament_id,
             entry["legacy_user_id"]))
        # Re-point rather than insert: the identity trigger allows exactly one of
        # team_user_id and team_id per row.
        conn.execute(
            "UPDATE tournament_teams SET team_user_id = NULL, team_id = ? WHERE id = ?",
            (team_id, entry["row_id"]))
        entry["team_id"] = team_id


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", default="database.db")
    parser.add_argument("--tournament", type=int, required=True)
    parser.add_argument("--actor", type=int, default=1,
                        help="admin user id recorded as having performed this")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    if args.apply == args.dry_run:
        parser.error("choose exactly one of --apply or --dry-run")

    conn = sqlite3.connect(args.database)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    result = plan(conn, args.tournament)

    print(f"tournament {args.tournament}: {len(result['adopt'])} to adopt, "
          f"{len(result['skip'])} to skip")
    for entry in result["adopt"]:
        names = ", ".join(m["username"] for m in entry["members"])
        print(f"  ADOPT {entry['name']!r} <- legacy {entry['legacy_user_id']} "
              f"({len(entry['members'])}: {names}); captain "
              f"{entry['members'][0]['username']}")
    for entry in result["skip"]:
        print(f"  SKIP  {entry['name']!r} (legacy {entry['legacy_user_id']}): "
              f"{entry['reason']}")

    if args.dry_run:
        print("dry run; nothing written")
        return 0

    try:
        with conn:
            apply_plan(conn, args.tournament, result["adopt"], args.actor)
    except sqlite3.Error as error:
        print(f"FAILED, rolled back: {error}", file=sys.stderr)
        return 1
    print(f"adopted {len(result['adopt'])} team(s)")
    if result["skip"]:
        print(f"{len(result['skip'])} still need a decision; rerun after resolving")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
