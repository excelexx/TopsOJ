"""Regression test for the leaderboard performance indexes (db.py).

At import time the users table may not exist yet, so the indexes are created
best-effort. Here we create them explicitly (the database fixture has built the
schema) and confirm they land, and that the leaderboard query plan uses one.
"""

from db import ensure_performance_indexes


def test_leaderboard_indexes_created(database):
    ensure_performance_indexes(database)
    indexes = {row["name"] for row in database.execute(
        "SELECT name FROM sqlite_master WHERE type='index'")}
    assert "idx_users_total_points" in indexes
    assert "idx_users_rating" in indexes
    assert "idx_contest_users_scoreboard" in indexes
    assert "idx_submissions_correct_date" in indexes


def test_weekly_aggregate_subquery_uses_covering_index(database):
    ensure_performance_indexes(database)
    raw = database._engine.raw_connection()
    try:
        cur = raw.cursor()
        cur.execute(
            "EXPLAIN QUERY PLAN SELECT DISTINCT problem_id, user_id FROM submissions "
            "WHERE correct = 1 AND date >= datetime('now', '-7 days')")
        detail = " ".join(str(row[-1]) for row in cur.fetchall())
    finally:
        raw.close()
    assert "idx_submissions_correct_date" in detail


def test_scoreboard_query_uses_index(database):
    ensure_performance_indexes(database)
    raw = database._engine.raw_connection()
    try:
        cur = raw.cursor()
        cur.execute(
            "EXPLAIN QUERY PLAN SELECT user_id, points, lastAC FROM contest_users "
            "WHERE contest_id='c1' ORDER BY points DESC, lastAC ASC")
        detail = " ".join(str(row[-1]) for row in cur.fetchall())
    finally:
        raw.close()
    assert "idx_contest_users_scoreboard" in detail
    assert "USE TEMP B-TREE FOR ORDER BY" not in detail


def test_total_points_query_uses_index(database):
    ensure_performance_indexes(database)
    # cs50 doesn't return rows for EXPLAIN QUERY PLAN, so use the raw connection.
    raw = database._engine.raw_connection()
    try:
        cur = raw.cursor()
        cur.execute(
            "EXPLAIN QUERY PLAN SELECT username, id, total_points FROM users "
            "WHERE verified=1 AND banned=0 ORDER BY total_points DESC, id ASC LIMIT 30")
        detail = " ".join(str(row[-1]) for row in cur.fetchall())
    finally:
        raw.close()
    # Using an index means SQLite avoids a temp B-tree sort for the ORDER BY.
    # (idx_users_board_points, which also covers the verified/banned filter,
    # is preferred over idx_users_total_points when both exist.)
    assert ("idx_users_board_points" in detail) or ("idx_users_total_points" in detail)
    assert "USE TEMP B-TREE FOR ORDER BY" not in detail
