"""Standalone, idempotent index migration for TopsOJ problemdatabase.db.

Optimizes case-insensitive keyword search in ``services/search.py``:
    SELECT DISTINCT problem_id FROM problems WHERE LOWER(keyword) IN (?)

Without an expression index on ``LOWER(keyword)``, SQLite cannot use the
existing ``idx_keyword`` index on ``(keyword)`` and falls back to a full scan
across the entire ``problems`` table. Adding a composite expression index on
``(LOWER(keyword), problem_id)`` turns the lookup into an O(log N) index
search without altering the table schema.

Usage (run from the ``src`` directory)::

    python migrate.py
    python migrate.py --database /path/to/problemdatabase.db
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

INDEX_NAME = "idx_problems_lower_keyword_problem_id"
CREATE_INDEX_SQL = (
    f"CREATE INDEX IF NOT EXISTS {INDEX_NAME} "
    "ON problems (LOWER(keyword), problem_id)"
)


def migrate(database: Path) -> None:
    if not database.exists():
        raise FileNotFoundError(f"Database file not found: {database}")

    conn = sqlite3.connect(str(database))
    try:
        table_exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='problems'"
        ).fetchone()
        if not table_exists:
            raise RuntimeError(
                f"Table 'problems' does not exist in {database}"
            )

        already_exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='index' AND name=?",
            (INDEX_NAME,),
        ).fetchone()

        with conn:
            conn.execute(CREATE_INDEX_SQL)
            conn.execute("ANALYZE problems")

        if already_exists:
            print(f"Index '{INDEX_NAME}' already exists in {database}; ran ANALYZE.")
        else:
            print(f"Created index '{INDEX_NAME}' in {database} and ran ANALYZE.")

        plan = conn.execute(
            "EXPLAIN QUERY PLAN "
            "SELECT DISTINCT problem_id FROM problems WHERE LOWER(keyword) IN (?, ?)",
            ("triangle", "circle"),
        ).fetchall()
        print("Query plan:")
        for row in plan:
            print(" ", row)
    finally:
        conn.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Add case-insensitive keyword index to problemdatabase.db."
    )
    parser.add_argument(
        "--database",
        type=Path,
        default=Path("problemdatabase.db"),
        help="Path to problemdatabase.db (default: ./problemdatabase.db)",
    )
    args = parser.parse_args(argv)
    migrate(args.database)
    return 0


if __name__ == "__main__":
    sys.exit(main())
