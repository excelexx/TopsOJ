"""Leaderboard helpers (pure logic, unit-testable without a database)."""


def competition_rank(rows, key="total_points"):
    """Assign SQL ``RANK()``-style ranks to ``rows`` already ordered by ``key``
    descending.

    Ties share a rank and the next distinct value skips ahead (1, 1, 3, ...),
    matching ``RANK() OVER (ORDER BY <key> DESC)``. Returns a new list of dicts,
    each a shallow copy of the input row with a ``rank`` field added; the input
    rows are not mutated.
    """
    ranked = []
    prev_value = object()  # sentinel that won't equal any real value
    rank = 0
    for position, row in enumerate(rows, start=1):
        value = row[key]
        if value != prev_value:
            rank = position
            prev_value = value
        ranked.append({**row, "rank": rank})
    return ranked
