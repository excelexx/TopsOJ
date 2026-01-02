"""Utility script for one-off maintenance tasks.

This migration performs two corrective actions:

1. Rename a set of team accounts based on their e-mail address when the
   team account has drifted from its intended username.
2. Tidy up the rotated application logs by correcting common
   misspellings of "tokenization" that were accidentally introduced while
   logging errors.

Run this script from the project root once to apply the fixes::

    python -m migrate --yes

Use ``--database`` and ``--logs-dir`` to override the default locations
when necessary.
"""

from __future__ import annotations

import argparse
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Sequence, Tuple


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


# ---------------------------------------------------------------------------
# SQLite helpers
# ---------------------------------------------------------------------------


def connect(database: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(str(database))
    connection.row_factory = sqlite3.Row
    return connection


# ---------------------------------------------------------------------------
# Team username adjustments
# ---------------------------------------------------------------------------


@dataclass
class TeamRename:
    user_id: int
    email: str
    old_username: str
    new_username: str


@dataclass
class TeamRenameConflict:
    user_id: int
    email: str
    old_username: str
    new_username: str


def rename_team_usernames(
    conn: sqlite3.Connection,
) -> Tuple[List[TeamRename], List[TeamRenameConflict]]:
    updates: List[TeamRename] = []
    conflicts: List[TeamRenameConflict] = []
    for email, new_username in TEAM_USERNAME_UPDATES:
        rows = list(
            conn.execute(
                "SELECT id, username, email FROM users WHERE lower(email) = lower(?) AND team_account = 1",
                (email,),
            )
        )
        if not rows:
            continue
        for row in rows:
            current_username = row["username"]
            if current_username == new_username:
                continue
            existing = conn.execute(
                "SELECT id FROM users WHERE username = ? AND id != ?",
                (new_username, row["id"]),
            ).fetchone()
            if existing:
                conflicts.append(
                    TeamRenameConflict(
                        user_id=row["id"],
                        email=row["email"],
                        old_username=current_username,
                        new_username=new_username,
                    )
                )
                continue
            conn.execute(
                "UPDATE users SET username = ? WHERE id = ?",
                (new_username, row["id"]),
            )
            updates.append(
                TeamRename(
                    user_id=row["id"],
                    email=row["email"],
                    old_username=current_username,
                    new_username=new_username,
                )
            )
    return updates, conflicts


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
# CLI
# ---------------------------------------------------------------------------


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Rename team accounts and fix log typos.")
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
            "This migration will rename some team accounts and modify log files. Continue? [y/N] "
        ).strip().lower()
        if response != "y":
            print("Aborting…")
            return

    with connect(args.database) as conn:
        renamed, rename_conflicts = rename_team_usernames(conn)
        if renamed:
            conn.commit()
            print("Updated team account usernames:")
            for update in renamed:
                print(
                    f"  user {update.user_id} ({update.email}): "
                    f"{update.old_username} -> {update.new_username}"
                )
        else:
            print("No team account usernames needed updates.")
        if rename_conflicts:
            print("Skipped team account updates due to username conflicts:")
            for conflict in rename_conflicts:
                print(
                    f"  user {conflict.user_id} ({conflict.email}): "
                    f"{conflict.old_username} -> {conflict.new_username}"
                )

    changed_logs = fix_tokenization_issues(args.logs_dir)
    if changed_logs:
        print("Corrected tokenization spelling in:")
        for path in changed_logs:
            print(f"  {path}")
    else:
        print("No tokenization typos found in application logs.")


if __name__ == "__main__":
    main()
