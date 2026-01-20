"""Utility script for one-off maintenance tasks.

This migration performs four corrective actions:

1. Reset passwords for a set of team accounts based on their e-mail
   address and report the new passwords.
2. Tidy up the rotated application logs by correcting common
   misspellings of "tokenization" that were accidentally introduced while
   logging errors.
3. Award a one-point bonus to contest users who submitted a specific
   value for a specific problem in a specific contest.
4. Mark all existing users as verified.

Run this script from the project root once to apply the fixes::

    python -m migrate --yes

Use ``--database`` and ``--logs-dir`` to override the default locations
when necessary.
"""

from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

from werkzeug.security import generate_password_hash

from helpers import USER_PERM, generate_password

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

CONTEST_SCORE_BUMP = {
    "contest_id": "holiday-2026-indiv",
    "problem_id": "p04",
    "submitted_value": "85",
    "increment": 1,
}


# ---------------------------------------------------------------------------
# SQLite helpers
# ---------------------------------------------------------------------------


def connect(database: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(str(database))
    connection.row_factory = sqlite3.Row
    return connection


# ---------------------------------------------------------------------------
# Team password resets
# ---------------------------------------------------------------------------


def is_superadmin(conn: sqlite3.Connection, user_id: int) -> bool:
    row = conn.execute(
        "SELECT 1 FROM user_perms WHERE user_id = ? AND perm_id = ?",
        (user_id, USER_PERM["SUPERADMIN"]),
    ).fetchone()
    return row is not None


def reset_team_passwords(
    conn: sqlite3.Connection,
) -> Tuple[List[Tuple[int, str, str]], List[Tuple[int, str, str]]]:
    resets: List[Tuple[int, str, str]] = []
    bad_team_emails: List[Tuple[int, str, str]] = []
    for email, _ in TEAM_USERNAME_UPDATES:
        rows = list(
            conn.execute(
                "SELECT id, username, email, team_account FROM users WHERE lower(email) = lower(?)",
                (email,),
            )
        )
        if not rows:
            continue
        for row in rows:
            user_id = row["id"]
            username = row["username"]
            if not row["team_account"]:
                bad_team_emails.append((user_id, username, row["email"]))
                continue
            if is_superadmin(conn, user_id):
                continue
            password = generate_password()
            conn.execute(
                "UPDATE users SET password = ? WHERE id = ?",
                (generate_password_hash(password), user_id),
            )
            resets.append((user_id, username, password))
    return resets, bad_team_emails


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
# Contest scoring adjustments
# ---------------------------------------------------------------------------


def bump_contest_scores_for_submission(
    conn: sqlite3.Connection,
    *,
    contest_id: str,
    problem_id: str,
    submitted_value: str,
    increment: int = 1,
) -> List[int]:
    user_rows = conn.execute(
        ("SELECT DISTINCT user_id FROM submissions "
         "WHERE contest_id = :cid AND problem_id = :pid AND submitted = :submitted"),
        {"cid": contest_id, "pid": problem_id, "submitted": submitted_value},
    ).fetchall()
    user_ids = [row["user_id"] for row in user_rows]
    if not user_ids:
        return []

    placeholders = ", ".join("?" for _ in user_ids)
    conn.execute(
        ("UPDATE contest_users SET points = points + ? "
         f"WHERE contest_id = ? AND user_id IN ({placeholders})"),
        (increment, contest_id, *user_ids),
    )
    return user_ids


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Reset team passwords, verify users, fix log typos, and adjust contest scores.",
    )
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
            "This migration will reset team passwords, verify users, modify log files, "
            "and adjust contest scores. Continue? [y/N] "
        ).strip().lower()
        if response != "y":
            print("Aborting…")
            return

    with connect(args.database) as conn:
        resets, bad_team_emails = reset_team_passwords(conn)
        if resets:
            conn.commit()
            print("Reset team account passwords:")
            for user_id, username, password in resets:
                print(f"  user {user_id} ({username}): {password}")
        else:
            print("No team account passwords needed resets.")
        if bad_team_emails:
            print("Bad team emails:")
            for user_id, username, email in bad_team_emails:
                print(f"  user {user_id} ({username}) -> {email}")

        verified_count = conn.execute(
            "UPDATE users SET verified = 1 WHERE verified = 0"
        ).rowcount
        if verified_count:
            conn.commit()
            print(f"Verified {verified_count} users.")
        else:
            print("All users already verified.")

        score_users = bump_contest_scores_for_submission(
            conn,
            contest_id=CONTEST_SCORE_BUMP["contest_id"],
            problem_id=CONTEST_SCORE_BUMP["problem_id"],
            submitted_value=CONTEST_SCORE_BUMP["submitted_value"],
            increment=CONTEST_SCORE_BUMP["increment"],
        )
        if score_users:
            conn.commit()
            print(
                "Adjusted contest scores for users:",
                ", ".join(str(user_id) for user_id in score_users),
            )
        else:
            print("No contest users matched the score adjustment criteria.")

    changed_logs = fix_tokenization_issues(args.logs_dir)
    if changed_logs:
        print("Corrected tokenization spelling in:")
        for path in changed_logs:
            print(f"  {path}")
    else:
        print("No tokenization typos found in application logs.")


if __name__ == "__main__":
    main()
