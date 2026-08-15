"""Import the contests in the archive that have no problem rows yet.

    python -m tools.topsoj_contests.newcontests --check
    python -m tools.topsoj_contests.newcontests

Run from ``src/``. Unlike ``build.py``, which only fills statements for
problems that already exist, this creates the ``problems`` rows too, so it is
the only part of the importer that writes to the database.

Two deliberate choices:

* **A problem whose answer could not be read from the source is imported as a
  draft.** The ``flag`` column is what grades a submission, so guessing it
  would mark correct answers wrong. A draft is invisible to solvers and can be
  published once someone fills the answer in, which is strictly safer than an
  authoritative-looking wrong one.

* **Point values are assigned by position, not read from the source.** None of
  these documents state a score; they open straight onto problem 1. The ramp
  below reproduces the shape the existing in-house rounds use (1 point at the
  start rising to 7 at the end) so the new rounds sort sensibly against them,
  but it is a default and worth a review pass.
"""

import argparse
import os
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from topsoj_contests import parse, sources  # noqa: E402
from topsoj_contests.build import (
    METADATA_ROOT,
    REPO_SRC,
    existing_statement,  # noqa: E402
    statement_for,
    write_statement,
)

DATABASE = os.path.join(REPO_SRC, "database.db")

MIN_POINTS, MAX_POINTS = 1, 7


def ramp(index, count):
    """Point value for the ``index``-th problem (1-based) of a ``count``-problem round."""
    if count <= 1:
        return MIN_POINTS
    span = MAX_POINTS - MIN_POINTS
    return MIN_POINTS + round(span * (index - 1) / (count - 1))


# Each spec turns one source document into one round.
SPECS = [
    {
        "source": "Summer 2025/Individuals With Solution/Individuals With Solutions.tex",
        "id": "summer2025_individual-p%02d",
        "name": "TopsOJ Summer 2025 - Individual Round - Problem %d",
        "category": "TopsOJ Summer 2025 Individual Round",
    },
    {
        "source": "Summer 2025/Team With Solutions/Team With Solutions.tex",
        "id": "summer2025_team-p%02d",
        "name": "TopsOJ Summer 2025 - Team Round - Problem %d",
        "category": "TopsOJ Summer 2025 Team Round",
    },
    {
        "source": "Summer 2025/Guts With Solutions/Guts With Solutions.tex",
        "id": "summer2025_guts-p%02d",
        "name": "TopsOJ Summer 2025 - Guts Round - Problem %d",
        "category": "TopsOJ Summer 2025 Guts Round",
    },
    {
        "source": "Holiday Contest 2026/Individuals With Solution/Individuals With Solutions.tex",
        "id": "christmas3_individual-p%02d",
        "name": "Holiday Contest 2026 - Individual Round - Problem %d",
        "category": "Holiday Contest 2026 Individual Round",
    },
    {
        "source": "Holiday Contest 2026/Team With Solutions/Team With Solutions.tex",
        "id": "christmas3_team-p%02d",
        "name": "Holiday Contest 2026 - Team Round - Problem %d",
        "category": "Holiday Contest 2026 Team Round",
    },
    {
        "source": "Holiday Contest 2026/Guts With Solutions/Guts With Solutions.tex",
        "id": "christmas3_guts-p%02d",
        "name": "Holiday Contest 2026 - Guts Round - Problem %d",
        "category": "Holiday Contest 2026 Guts Round",
    },
    {
        "source": "AMC Mock 2025/Mock AMC 10/TopsOJ 2025 Mock AMC 10 With Solutions/"
        "TopsOJ 2025 Mock AMC 10 With Solutions.tex",
        "id": "2025_mock_amc10-p%02d",
        "name": "2025 Mock AMC 10 - Problem %d",
        "category": "Mock AMC 10 (2025)",
        "multiple_choice": True,
    },
    {
        "source": "AMC Mock 2025/Mock AMC 12/TopsOJ 2025 Mock AMC 12 With Solutions/"
        "TopsOJ 2025 Mock AMC 12 With Solutions.tex",
        "id": "2025_mock_amc12-p%02d",
        "name": "2025 Mock AMC 12 - Problem %d",
        "category": "Mock AMC 12 (2025)",
        "multiple_choice": True,
    },
]

# Answers the boxed-value scan cannot read off the source, resolved by reading
# the solution and recorded here so the import stays reproducible. Each entry
# says where the value came from, because an unsourced flag is exactly the kind
# of thing nobody can check later.
RESOLVED = {
    # Solutions that state the answer in prose without boxing it.
    "summer2025_guts-p10": ("255", "solution: 2^8 - 1 = 255"),
    "summer2025_guts-p15": ("7", "solution: a+b+c = 2+2+3"),
    # \fbox rather than \boxed, and the answer choice it maps to.
    "christmas3_guts-p08": ("12", "solution: 12 unit squares"),
    # Asks for the area 'to the nearest integer'; 2*pi*sqrt(3) = 10.88...
    "christmas3_team-p08": (
        "11",
        "solution: 2*pi*sqrt(3) ~ 11, rounded as the problem asks",
    ),
    # Multiple choice: solution gives the value, mapped to its lettered choice.
    "2025_mock_amc10-p14": ("D", "solution: 28 = choice (D)"),
    "2025_mock_amc10-p17": ("E", "solution: 351 = choice (E)"),
    "2025_mock_amc10-p19": ("D", "solution: 32 = choice (D)"),
    "2025_mock_amc10-p20": ("B", "solution: 15 = choice (B)"),
    "2025_mock_amc10-p23": ("E", "solution: 27/5 = choice (E)"),
    "2025_mock_amc12-p16": ("E", "solution: 351 = choice (E)"),
}

# Anything still undecided after RESOLVED is applied. Kept as a draft rather
# than guessed, because `flag` is what grades a submission.
NEEDS_REVIEW = {}


def clean_answer(raw, multiple_choice):
    """Return a gradeable flag, or None when the source answer is unusable."""
    if raw is None:
        return None
    text = raw.strip()
    if multiple_choice:
        # Solutions box things like \textbf{(D) } 704 or \mathrm{D)}\;9; the
        # graded value is the letter.
        import re

        match = re.search(r"\(?\s*([A-E])\s*\)", text)
        if match:
            return match.group(1)
        return None
    # A numeric round wants a plain integer.
    compact = (
        text.replace("{", "").replace("}", "").replace("$", "").replace(",", "").strip()
    )
    if compact.lstrip("-").isdigit():
        return compact
    return None


def collect():
    """Return one record per problem across every new-contest spec."""
    rows = []
    for spec in SPECS:
        path = os.path.join(sources.ZIP_ROOT, spec["source"])
        if not os.path.exists(path):
            raise SystemExit("source not found: %s" % path)
        records = parse.parse_file(path, "problem_env")
        count = len(records)
        for record in records:
            number = record["number"]
            problem_id = spec["id"] % number
            flag = clean_answer(record["answer"], spec.get("multiple_choice", False))
            source = "boxed answer in source"
            if problem_id in RESOLVED:
                flag, source = RESOLVED[problem_id]
            reason = NEEDS_REVIEW.get(problem_id)
            if reason:
                flag = None
            rows.append(
                {
                    "id": problem_id,
                    "name": spec["name"] % number,
                    "category": spec["category"],
                    "points": ramp(number, count),
                    "flag": flag or "",
                    "draft": 0 if flag else 1,
                    "source": source,
                    "reason": reason or (None if flag else "no answer found in source"),
                    "record": record,
                }
            )
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check",
        action="store_true",
        help="report what would be imported and change nothing",
    )
    args = parser.parse_args()

    rows = collect()
    connection = sqlite3.connect(DATABASE)
    try:
        existing = {r[0] for r in connection.execute("select id from problems")}
        to_insert = [r for r in rows if r["id"] not in existing]
        drafts = [r for r in rows if r["draft"]]

        print("problems in new-contest sources: %d" % len(rows))
        print("already in the database:         %d" % (len(rows) - len(to_insert)))
        print("to insert:                       %d" % len(to_insert))
        print("held as drafts (no usable answer): %d" % len(drafts))
        for row in drafts:
            print("   %-28s %s" % (row["id"], row["reason"]))

        if args.check:
            return 0

        written = 0
        for row in to_insert:
            connection.execute(
                "insert into problems (id, name, point_value, category, flag, draft,"
                " flag_hint, instanced, contest_problem, contest_problem_num, private)"
                " values (?,?,?,?,?,?,'',0,0,0,0)",
                (
                    row["id"],
                    row["name"],
                    row["points"],
                    row["category"],
                    row["flag"],
                    row["draft"],
                ),
            )
        connection.commit()

        for row in rows:
            if existing_statement(row["id"]):
                continue
            markdown = statement_for(row["record"], row["id"])
            write_statement(row["id"], markdown)
            written += 1

        print("inserted %d problem rows, wrote %d statements" % (len(to_insert), written))
        return 0
    finally:
        connection.close()


if __name__ == "__main__":
    raise SystemExit(main())
