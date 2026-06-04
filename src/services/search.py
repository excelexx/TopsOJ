"""Problem keyword search.

The keyword index (problemdatabase.db) stores words verbatim, so matching must
lower-case both sides to be case-insensitive -- consistent with the title
search, which already LOWER()s. Kept as a small function so it can be tested
directly against a seeded keyword DB.
"""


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
