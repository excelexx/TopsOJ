"""Regression test for the SQLite scaling PRAGMAs configured in db.py.

WAL + busy_timeout + synchronous=NORMAL let the app handle concurrent
readers/writers without serializing on a rollback-journal lock. If a future
change drops the connect listener, these assertions catch it.
"""

from db import db, problem_db


def _pragma(sql, name):
    raw = sql._engine.raw_connection()
    try:
        cur = raw.cursor()
        cur.execute(f"PRAGMA {name}")
        return cur.fetchone()[0]
    finally:
        raw.close()


def test_main_db_uses_wal_and_busy_timeout():
    assert str(_pragma(db, "journal_mode")).lower() == "wal"
    assert int(_pragma(db, "busy_timeout")) >= 5000
    # synchronous NORMAL == 1
    assert int(_pragma(db, "synchronous")) == 1


def test_problem_db_uses_wal_and_busy_timeout():
    assert str(_pragma(problem_db, "journal_mode")).lower() == "wal"
    assert int(_pragma(problem_db, "busy_timeout")) >= 5000
    assert int(_pragma(problem_db, "synchronous")) == 1


def test_read_performance_pragmas_applied():
    # 64 MB cache, file-backed temp store (1), and 256 MB mmap. File-backed
    # temp work prevents attacker-sized sorts from consuming unbounded RAM.
    assert int(_pragma(db, "cache_size")) == -64000
    assert int(_pragma(db, "temp_store")) == 1
    assert int(_pragma(db, "mmap_size")) == 268435456
