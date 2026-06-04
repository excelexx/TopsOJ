"""Unit tests for services.leaderboard.competition_rank."""

from services.leaderboard import competition_rank


def test_no_ties_is_sequential():
    rows = [{"id": 1, "total_points": 30}, {"id": 2, "total_points": 20},
            {"id": 3, "total_points": 10}]
    assert [r["rank"] for r in competition_rank(rows)] == [1, 2, 3]


def test_ties_share_rank_then_skip():
    # SQL RANK(): 1, 1, 3, 4, 4, 6
    rows = [{"total_points": 50}, {"total_points": 50}, {"total_points": 40},
            {"total_points": 30}, {"total_points": 30}, {"total_points": 10}]
    assert [r["rank"] for r in competition_rank(rows)] == [1, 1, 3, 4, 4, 6]


def test_all_tied():
    rows = [{"total_points": 5} for _ in range(4)]
    assert [r["rank"] for r in competition_rank(rows)] == [1, 1, 1, 1]


def test_preserves_other_fields_and_does_not_mutate():
    rows = [{"id": 7, "username": "a", "total_points": 9}]
    out = competition_rank(rows)
    assert out[0] == {"id": 7, "username": "a", "total_points": 9, "rank": 1}
    assert "rank" not in rows[0]  # original untouched


def test_empty():
    assert competition_rank([]) == []


def test_custom_key():
    rows = [{"score": 3}, {"score": 3}, {"score": 1}]
    assert [r["rank"] for r in competition_rank(rows, key="score")] == [1, 1, 3]
