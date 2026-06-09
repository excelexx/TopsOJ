"""Problem keyword search.

The keyword index (problemdatabase.db) stores words verbatim, so matching must
lower-case both sides to be case-insensitive -- consistent with the title
search, which already LOWER()s. Kept as a small function so it can be tested
directly against a seeded keyword DB.
"""

import logging

logger = logging.getLogger("TOPSOJ")


def tokenize_description(content_lines):
    """Split description lines into the keyword tokens used by the index.

    Splits on any whitespace and de-duplicates, preserving first-seen order.
    The previous indexer split each line on the literal space character, so the
    last word of every line kept its trailing newline ("heap\\n") and could
    never match a query term ("heap"); splitting on whitespace makes those
    end-of-line words searchable and also collapses tabs / repeated spaces.
    """
    seen = set()
    tokens = []
    for line in content_lines:
        for word in line.split():
            if word not in seen:
                seen.add(word)
                tokens.append(word)
    return tokens


def index_problem_keywords(problem_db, pid, description_path=None):
    """(Re)build the keyword index for a single problem.

    Reads ``metadata/problems/<pid>/description.md`` and inserts its distinct
    word tokens into the keyword table in one transaction. The table's
    ``UNIQUE(problem_id, keyword) ON CONFLICT IGNORE`` constraint makes
    duplicate rows no-ops, so the previous one-INSERT-per-word-wrapped-in-
    try/except (the same code copy-pasted into three modules) is unnecessary.

    Raises ``RuntimeError`` if the description file is missing -- callers index
    right after writing it, so a missing file signals a real inconsistency.
    """
    path = description_path or f"metadata/problems/{pid}/description.md"
    try:
        with open(path) as file:
            content = file.readlines()
    except OSError as exc:
        logger.error("Problem markdown file missing for %s (%s); the keyword "
                     "index may be out of sync.", pid, exc)
        raise RuntimeError("problem markdown file missing") from exc

    tokens = tokenize_description(content)
    if not tokens:
        return
    problem_db.execute("BEGIN")
    for word in tokens:
        problem_db.execute(
            "INSERT INTO problems (problem_id, keyword) VALUES (:pid, :word)",
            pid=pid, word=word)
    problem_db.execute("COMMIT")


def problem_ids_for_keywords(problem_db, keywords):
    """Return distinct problem ids whose stored keywords match any of
    ``keywords`` (case-insensitively). Empty/blank input yields an empty list.
    """
    terms = [k.lower() for k in keywords if k]
    if not terms:
        return []
    rows = problem_db.execute(
        "SELECT DISTINCT problem_id FROM problems WHERE LOWER(keyword) IN (?)",
        terms)
    return [row["problem_id"] for row in rows]
