"""CLI entrypoint for the TopsOJ synthetic-data generator.

Examples
--------
    # Build/top-up the default database to the configured targets, then validate
    python -m synthetic.run

    # Custom locations and a smaller smoke test
    python -m synthetic.run --db /tmp/test.db --users 500 --submissions 40000

    # Generate only (skip the validation pass)
    python -m synthetic.run --no-validate
"""

from __future__ import annotations

import argparse
import os
import sys
import time

if __package__ in (None, ""):
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from synthetic import config, generate, gapfill, validate as validate_mod
else:
    from . import config, generate, gapfill, validate as validate_mod


def main(argv=None):
    p = argparse.ArgumentParser(description="Generate synthetic TopsOJ data.")
    p.add_argument("--db", default=config.DATABASE_PATH, help="SQLite database path")
    p.add_argument("--problem-db", default=config.PROBLEM_DATABASE_PATH,
                   help="SQLite keyword-search database path")
    p.add_argument("--users", type=int, default=None,
                   help="Override total USER_TARGET")
    p.add_argument("--submissions", type=int, default=None,
                   help="Pin an absolute total SUBMISSION_TARGET (default: derive "
                        "the volume dynamically from the live DB's real "
                        "submissions-per-user density)")
    p.add_argument("--seed", type=int, default=None, help="Override RANDOM_SEED")
    p.add_argument("--no-validate", action="store_true",
                   help="Skip the post-generation validation report")
    p.add_argument("--no-backup", action="store_true",
                   help="Do NOT snapshot the database before writing (default: backup)")
    p.add_argument("--require-live-refs", action="store_true",
                   help="On a top-up, fail instead of falling back to config "
                        "reference values if the band/caps cannot be derived from "
                        "the live users")
    p.add_argument("--gapfill", action="store_true",
                   help="Reconstruct activity for the [GAPFILL_START, NOW] window "
                        "at the platform's real historical rate (use after a "
                        "rollback so the timeline looks continuous) instead of "
                        "topping up to the full targets")
    p.add_argument("--allow-existing-user-mutation", action="store_true",
                   help="Explicitly permit synthetic solves/submissions for existing users")
    p.add_argument("--force", action="store_true",
                   help="With --gapfill, run even if a previous gap-fill is "
                        "already present (otherwise it refuses to stack another)")
    p.add_argument("--quiet", action="store_true", help="Suppress progress logs")
    args = p.parse_args(argv)

    if args.users is not None:
        config.USER_TARGET = args.users
    if args.submissions is not None:
        config.SUBMISSION_TARGET = args.submissions

    t0 = time.time()
    if args.gapfill:
        stats = gapfill.run_gapfill(db_path=args.db, problem_db_path=args.problem_db,
                                    seed=args.seed, verbose=not args.quiet,
                                    backup=not args.no_backup, force=args.force,
                                    allow_existing_users=args.allow_existing_user_mutation)
    else:
        stats = generate.run(db_path=args.db, problem_db_path=args.problem_db,
                             seed=args.seed, verbose=not args.quiet,
                             require_live_refs=args.require_live_refs,
                             backup=not args.no_backup)
    elapsed = time.time() - t0
    print(f"\nGeneration finished in {elapsed:.1f}s")
    for k, v in stats.items():
        print(f"  {k}: {v}")

    if not args.no_validate:
        print()
        # Scope band/cap checks to the synthetic users on a top-up.
        min_id = stats.get("first_synthetic_id")
        failures = validate_mod.validate(args.db, synthetic_min_id=min_id)
        return 1 if failures else 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
