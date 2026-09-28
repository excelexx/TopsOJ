"""ranked_user_page must match SQLite RANK() OVER (...) on every page."""
import random
import sqlite3

import pytest

from services.leaderboard import ranked_user_page


class _DB:
    def __init__(self, conn):
        self.conn = conn

    def execute(self, sql, *args):
        cur = self.conn.execute(sql, args)
        names = [d[0] for d in cur.description]
        return [dict(zip(names, row)) for row in cur.fetchall()]


@pytest.fixture
def db():
    random.seed(11)
    conn = sqlite3.connect(":memory:")
    conn.execute(
        "CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT, verified INT,"
        " banned INT, total_points INT, rating INT, streak INT, streak_last_date TEXT)"
    )
    for i in range(1, 400):
        conn.execute(
            "INSERT INTO users VALUES (?,?,?,?,?,?,?,?)",
            (i, f"user{i}", int(random.random() < 0.9), int(random.random() < 0.05),
             random.choice([0, 0, 5, 10, 10, 30, random.randint(0, 500)]),
             random.choice([None, None, random.randint(800, 2400), 1500]),
             random.choice([0, 0, 1, 2, 7]),
             random.choice([None, "2026-09-01", "2026-09-20"])),
        )
    return _DB(conn)


BOARDS = [
    ("total_points", "total_points DESC"),
    ("rating", "rating DESC"),
    ("streak", "streak DESC, streak_last_date DESC"),
]
WHERES = [
    ("WHERE verified=1 AND banned=0", []),
    ("WHERE verified=1 AND banned=0 AND username LIKE ?", ["%1%"]),
]


@pytest.mark.parametrize("column,order_by", BOARDS)
@pytest.mark.parametrize("where,args", WHERES)
@pytest.mark.parametrize("in_memory", [False, True])
def test_ranks_match_window_function(db, column, order_by, where, args, in_memory):
    full = db.execute(
        f"SELECT id, RANK() OVER (ORDER BY {column} DESC) AS rank "
        f"FROM users {where} ORDER BY {order_by}", *args
    )
    rank_of = {r["id"]: r["rank"] for r in full}
    matches = db.execute(f"SELECT * FROM users {where}", *args) if in_memory else None
    seen = []
    for offset in range(0, len(full) + 30, 30):
        page = ranked_user_page(db, column, order_by, where, args, offset, matches=matches)
        assert [r["rank"] for r in page] == [rank_of[r["id"]] for r in page]
        seen += [r["id"] for r in page]
    assert sorted(seen) == sorted(rank_of)  # every user appears exactly once
