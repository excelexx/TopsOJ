"""Utility script for one-off maintenance tasks.

This migration performs three corrective actions:

1. Recalculate the final scores for the active 2025 Mock AMC 10 and
   2025 Mock AMC 12 contests so that every participant receives the
   official AMC scoring (6 points for a correct answer, 1.5 points for a
   blank, and 0 points for an incorrect answer).  The migration inspects
   every submission in the affected contests, recomputes the per-user
   totals, updates the `contest_users` leaderboard table, and synchronises
   the `contest_solved` records so they reflect the recomputed results.
2. Rename a set of team accounts based on their e-mail address when the
   team account has drifted from its intended username.
3. Tidy up the rotated application logs by correcting common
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
from typing import Dict, List, Optional, Sequence, Tuple


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

AMC_SCORING = {
    "correct": 6.0,
    "blank": 1.5,
    "wrong": 0.0,
}

CONTEST_MATCHERS: Tuple[Tuple[str, ...], ...] = (
    ("2025", "amc", "10"),
    ("2025", "amc", "12"),
)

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
# Data containers
# ---------------------------------------------------------------------------


@dataclass
class Contest:
    contest_id: str
    name: str


@dataclass
class Submission:
    problem_id: str
    submitted: Optional[str]
    correct: Optional[int]
    timestamp: Optional[str]
    row_id: Optional[int] = None


# ---------------------------------------------------------------------------
# SQLite helpers
# ---------------------------------------------------------------------------


def connect(database: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(str(database))
    connection.row_factory = sqlite3.Row
    return connection


def fetch_contests(conn: sqlite3.Connection) -> List[Contest]:
    contests = []
    query = "SELECT id, name FROM contests"
    for row in conn.execute(query):
        name = row["name"]
        lower_name = name.lower()
        for matcher in CONTEST_MATCHERS:
            if all(token in lower_name for token in matcher):
                contests.append(Contest(contest_id=row["id"], name=name))
                break
    return contests


def fetch_answer_key(conn: sqlite3.Connection, contest_id: str) -> Dict[str, str]:
    query = "SELECT problem_id, flag FROM contest_problems WHERE contest_id = ?"
    key: Dict[str, str] = {}
    for row in conn.execute(query, (contest_id,)):
        key[row["problem_id"].strip()] = (row["flag"] or "").strip()
    return key


def fetch_participants(conn: sqlite3.Connection, contest_id: str) -> Dict[int, bool]:
    query = "SELECT user_id, COALESCE(submitted, 0) AS submitted FROM contest_users WHERE contest_id = ?"
    return {row["user_id"]: bool(row["submitted"]) for row in conn.execute(query, (contest_id,))}


def fetch_submissions(
    conn: sqlite3.Connection, contest_id: str, user_id: int
) -> Dict[str, Submission]:
    query = (
        "SELECT problem_id, submitted, correct, date, ROWID as row_id FROM submissions "
        "WHERE contest_id = ? AND user_id = ?"
    )
    latest: Dict[str, Submission] = {}
    for row in conn.execute(query, (contest_id, user_id)):
        problem_id = row["problem_id"].strip()
        timestamp = row["date"]
        submitted = row["submitted"]
        record = Submission(problem_id, submitted, row["correct"], timestamp, row["row_id"])
        previous = latest.get(problem_id)
        if previous is None:
            latest[problem_id] = record
            continue

        prev_key = ((previous.timestamp or ""), previous.row_id or -1)
        current_key = ((timestamp or ""), row["row_id"])
        if current_key > prev_key:
            latest[problem_id] = record
    return latest


def fetch_existing_solves(
    conn: sqlite3.Connection, contest_id: str, user_id: int
) -> set:
    query = (
        "SELECT problem_id FROM contest_solved WHERE contest_id = ? AND user_id = ?"
    )
    return {row["problem_id"].strip() for row in conn.execute(query, (contest_id, user_id))}


def upsert_contest_solved(
    conn: sqlite3.Connection,
    contest_id: str,
    user_id: int,
    solved: set,
) -> None:
    existing = fetch_existing_solves(conn, contest_id, user_id)
    to_add = solved - existing
    to_remove = existing - solved
    if to_add:
        conn.executemany(
            "INSERT INTO contest_solved (contest_id, user_id, problem_id) VALUES (?, ?, ?)",
            [(contest_id, user_id, pid) for pid in sorted(to_add)],
        )
    if to_remove:
        conn.executemany(
            "DELETE FROM contest_solved WHERE contest_id = ? AND user_id = ? AND problem_id = ?",
            [(contest_id, user_id, pid) for pid in sorted(to_remove)],
        )


def update_contest_points(
    conn: sqlite3.Connection, contest_id: str, user_id: int, score: float
) -> bool:
    cursor = conn.execute(
        "UPDATE contest_users SET points = ? WHERE contest_id = ? AND user_id = ?",
        (score, contest_id, user_id),
    )
    return cursor.rowcount > 0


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
# Scoring logic
# ---------------------------------------------------------------------------


def normalise_submission(value: Optional[str]) -> str:
    if value is None:
        return ""
    return value.strip().lower()


def grade_problem(choice: str, answer: str) -> Tuple[float, bool, bool]:
    """Return (points, is_correct, is_blank)."""

    normalised_choice = normalise_submission(choice)
    if not normalised_choice or normalised_choice in {"blank", "no-answer", "na", "n/a"}:
        return AMC_SCORING["blank"], False, True
    if answer and normalised_choice == answer.strip().lower():
        return AMC_SCORING["correct"], True, False
    return AMC_SCORING["wrong"], False, False


def grade_user(
    submissions: Dict[str, Submission],
    answer_key: Dict[str, str],
) -> Tuple[float, set]:
    total = 0.0
    solved: set = set()
    for problem_id, answer in answer_key.items():
        submission = submissions.get(problem_id)
        choice = submission.submitted if submission else None
        points, is_correct, _ = grade_problem(choice or "", answer)
        total += points
        if is_correct:
            solved.add(problem_id)
    return total, solved


def regrade_contest(conn: sqlite3.Connection, contest: Contest) -> Tuple[int, Dict[int, float]]:
    answer_key = fetch_answer_key(conn, contest.contest_id)
    participants = fetch_participants(conn, contest.contest_id)
    recorded_users = {
        row["user_id"]
        for row in conn.execute(
            "SELECT DISTINCT user_id FROM submissions WHERE contest_id = ?",
            (contest.contest_id,),
        )
    }

    updated_scores: Dict[int, float] = {}
    processed_count = 0

    for user_id in sorted(participants.keys()):
        has_submitted = participants[user_id]
        submissions = fetch_submissions(conn, contest.contest_id, user_id)

        if not has_submitted and not submissions:
            continue

        if not submissions:
            total = len(answer_key) * AMC_SCORING["blank"]
            solved: set = set()
        else:
            total, solved = grade_user(submissions, answer_key)

        if update_contest_points(conn, contest.contest_id, user_id, total):
            upsert_contest_solved(conn, contest.contest_id, user_id, solved)
            updated_scores[user_id] = total
            processed_count += 1

    # Handle users with recorded submissions but missing contest_users rows.
    missing_users = recorded_users - participants.keys()
    for user_id in sorted(missing_users):
        submissions = fetch_submissions(conn, contest.contest_id, user_id)
        if not submissions:
            continue
        total, solved = grade_user(submissions, answer_key)
        if update_contest_points(conn, contest.contest_id, user_id, total):
            upsert_contest_solved(conn, contest.contest_id, user_id, solved)
            updated_scores[user_id] = total
            processed_count += 1

    return processed_count, updated_scores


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
    parser = argparse.ArgumentParser(description="Regrade AMC contests and fix log typos.")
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
            "This migration will recalculate AMC contest standings, rename some team accounts, "
            "and modify log files. Continue? [y/N] "
        ).strip().lower()
        if response != "y":
            print("Aborting…")
            return

    with connect(args.database) as conn:
        contests = fetch_contests(conn)
        if not contests:
            print("No matching AMC contests found. Nothing to do.")
        else:
            for contest in contests:
                participant_count, scores = regrade_contest(conn, contest)
                conn.commit()
                print(
                    f"Regraded contest {contest.name} ({contest.contest_id}) — "
                    f"updated {participant_count} participant(s)."
                )
                for user_id, score in sorted(scores.items()):
                    print(f"  user {user_id}: {score:.1f} points")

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
