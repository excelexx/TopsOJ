"""Leaderboard helpers."""

from services.cache import query_cache
from services.submission_visibility import public_submission_predicate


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


def ranked_user_page(db, column, order_by, where, args, offset, limit=30, matches=None):
    """One page of users ordered by ``order_by``, each with its RANK() by ``column``.

    Equivalent to ``SELECT *, RANK() OVER (ORDER BY <column> DESC) ... LIMIT/OFFSET``
    over the rows matching ``where``, but without ranking every user on every
    view: a user's rank is 1 + the number of matching users with a strictly
    greater value (NULLs sort last and tie), counted once per distinct value on
    the page with an index range count. ``where`` must start with "WHERE".

    With ``matches`` (every row satisfying ``where``, e.g. a username search
    fetched once for all three boards) the page is sorted and ranked in Python
    instead, so a search scans the users table once rather than once per rank.
    """
    if matches is not None:
        return _rank_in_memory(matches, column, order_by, offset, limit)
    rows = db.execute(
        f"SELECT * FROM users {where} ORDER BY {order_by} LIMIT ? OFFSET ?",
        *args, limit, offset,
    )
    ranks = {}
    for row in rows:
        value = row[column]
        if value not in ranks:
            if value is None:
                ahead = db.execute(
                    f"SELECT COUNT(*) AS cnt FROM users {where} AND {column} IS NOT NULL",
                    *args,
                )
            else:
                ahead = db.execute(
                    f"SELECT COUNT(*) AS cnt FROM users {where} AND {column} > ?",
                    *args, value,
                )
            ranks[value] = ahead[0]["cnt"] + 1
        row["rank"] = ranks[value]
    return rows


def _desc_key(value):
    # SQLite DESC order: larger values first, NULLs last.
    return (value is not None, value if value is not None else 0)


def _rank_in_memory(matches, column, order_by, offset, limit):
    keys = [part.split()[0] for part in order_by.split(",")]
    ordered = list(matches)
    for key in reversed(keys):  # stable sorts, least significant key first
        ordered.sort(key=lambda row: _desc_key(row[key]), reverse=True)
    page = []
    for position, row in enumerate(ordered[offset:offset + limit], start=offset):
        page.append(dict(row))
    # rank = 1 + rows with a strictly greater value (NULLs tie, last)
    by_value = sorted((_desc_key(row[column]) for row in ordered), reverse=True)
    for row in page:
        mine = _desc_key(row[column])
        row["rank"] = 1 + _count_greater(by_value, mine)
    return page


def _count_greater(sorted_desc, key):
    lo, hi = 0, len(sorted_desc)
    while lo < hi:  # first index whose key is not greater than ``key``
        mid = (lo + hi) // 2
        if sorted_desc[mid] > key:
            lo = mid + 1
        else:
            hi = mid
    return lo


WEEKLY_TTL = 60


def _weekly_ranked_points(db):
    """The weekly points board, ranked over every non-banned user.

    RANK() over the points each user earned from public solves in the last
    7 days. Only users with points are kept: RANK() puts every NULL total last
    and tied, so a user without points ranks ``len(scored) + 1``.
    """
    rows = db.execute(
        f"""WITH RankedPoints AS (
                SELECT u.id, u.username, u.rating, u.admin, SUM(p.point_value) AS total_points,
                       RANK() OVER (ORDER BY SUM(p.point_value) DESC) AS rank
                FROM users u
                LEFT JOIN (SELECT DISTINCT s.problem_id, s.user_id
                      FROM submissions s
                      LEFT JOIN contests visibility_contest ON visibility_contest.id=s.contest_id
                      WHERE {public_submission_predicate('s', 'visibility_contest')}
                      AND s.correct = 1
                      AND s.date >= datetime('now', '-7 days')) solved ON u.id = solved.user_id
                LEFT JOIN problems p ON solved.problem_id = p.id
                WHERE u.banned = 0
                GROUP BY u.id, u.username, u.rating, u.admin
            )
            SELECT id, username, rating, admin, total_points, rank
            FROM RankedPoints WHERE total_points IS NOT NULL"""
    )
    return {row["id"]: row for row in rows}


def weekly_board(db):
    """{user id: row} for users with weekly points, shared for WEEKLY_TTL."""
    return query_cache.get_or_set(
        "rankings:weekly_ranked", WEEKLY_TTL, lambda: _weekly_ranked_points(db)
    )


def _unscored_row(db, user_id, rank):
    user = db.execute(
        "SELECT id, username, rating, admin FROM users WHERE id=? AND banned=0", user_id
    )
    return dict(user[0], total_points=None, rank=rank) if user else None


def weekly_rank_row(db, user_id):
    """The /rankings "your week" row: [] for unknown or banned users."""
    scored = weekly_board(db)
    row = scored.get(user_id) or _unscored_row(db, user_id, len(scored) + 1)
    if row is None:
        return []
    return [{k: row[k] for k in ("username", "rating", "admin", "total_points", "rank")}]


def weekly_top(db, user_id, limit):
    """Ranks 1-3 of the weekly board, plus ``user_id``'s row, best first."""
    scored = weekly_board(db)
    unscored_rank = len(scored) + 1
    rows = [r for r in scored.values() if r["rank"] <= 3]
    if unscored_rank <= 3:
        # Fewer than three people scored: users without points share the next rank.
        taken = [r["id"] for r in rows] or [0]
        rows += [
            dict(r, total_points=None, rank=unscored_rank)
            for r in db.execute(
                "SELECT id, username, rating, admin FROM users WHERE banned=0 "
                "AND id NOT IN (?) ORDER BY id LIMIT ?", taken, limit,
            )
        ]
    if user_id is not None and all(r["id"] != user_id for r in rows):
        mine = scored.get(user_id) or _unscored_row(db, user_id, unscored_rank)
        if mine is not None:
            rows.append(mine)
    rows.sort(key=lambda r: r["rank"])
    return rows[:limit]
