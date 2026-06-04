"""Unit tests for services.tournament.compute_tournament_scoreboard."""

from services.tournament import compute_tournament_scoreboard


def test_team_name_fallback_when_missing():
    board = compute_tournament_scoreboard(
        team_ids=[5], team_names={}, team_members={}, contests=[], points={})
    assert board[0]["team_name"] == "Team 5"


def test_individual_contest_averages_members():
    contests = [{"contest_id": "indiv1", "score_multiplier": 1}]
    points = {("indiv1", 10): 30, ("indiv1", 20): 50}  # avg = 40
    board = compute_tournament_scoreboard(
        team_ids=[1], team_names={1: "A"}, team_members={1: [10, 20]},
        contests=contests, points=points)
    assert board[0]["indiv_score"] == 40
    assert board[0]["total_score"] == 40


def test_individual_average_ignores_members_without_a_row():
    contests = [{"contest_id": "indiv1", "score_multiplier": 1}]
    points = {("indiv1", 10): 60}  # member 20 has no row -> excluded
    board = compute_tournament_scoreboard(
        team_ids=[1], team_names={1: "A"}, team_members={1: [10, 20]},
        contests=contests, points=points)
    assert board[0]["indiv_score"] == 60  # avg of just member 10


def test_team_contest_uses_team_id_points():
    contests = [{"contest_id": "team_final", "score_multiplier": 1}]
    points = {("team_final", 1): 100}
    board = compute_tournament_scoreboard(
        team_ids=[1], team_names={1: "A"}, team_members={1: [10]},
        contests=contests, points=points)
    assert board[0]["team_score"] == 100
    assert board[0]["total_score"] == 100


def test_guts_contest_is_the_default_category():
    contests = [{"contest_id": "round1", "score_multiplier": 1}]  # no indiv/team
    points = {("round1", 1): 70}
    board = compute_tournament_scoreboard(
        team_ids=[1], team_names={1: "A"}, team_members={1: []},
        contests=contests, points=points)
    assert board[0]["guts_score"] == 70


def test_multiplier_applies_to_total_only_not_category():
    contests = [{"contest_id": "team_x", "score_multiplier": 2}]
    points = {("team_x", 1): 50}
    board = compute_tournament_scoreboard(
        team_ids=[1], team_names={1: "A"}, team_members={1: []},
        contests=contests, points=points)
    assert board[0]["team_score"] == 50          # raw, no multiplier
    assert board[0]["total_score"] == 100         # multiplier applied


def test_bonus_routes_to_bonus_bucket_with_multiplier():
    contests = [{"contest_id": "team_bonus", "score_multiplier": 3}]
    points = {("team_bonus", 1): 10}
    board = compute_tournament_scoreboard(
        team_ids=[1], team_names={1: "A"}, team_members={1: []},
        contests=contests, points=points)
    assert board[0]["team_score"] == 0           # not the category bucket
    assert board[0]["bonus_score"] == 30          # 10 * 3
    assert board[0]["total_score"] == 30


def test_missing_team_points_score_zero():
    contests = [{"contest_id": "team_x", "score_multiplier": 1}]
    board = compute_tournament_scoreboard(
        team_ids=[1], team_names={1: "A"}, team_members={1: []},
        contests=contests, points={})
    assert board[0]["total_score"] == 0


def test_invalid_multiplier_falls_back_to_one():
    contests = [{"contest_id": "team_x", "score_multiplier": "oops"}]
    points = {("team_x", 1): 40}
    board = compute_tournament_scoreboard(
        team_ids=[1], team_names={1: "A"}, team_members={1: []},
        contests=contests, points=points)
    assert board[0]["total_score"] == 40


def test_scoreboard_sorted_by_total_descending():
    contests = [{"contest_id": "team_x", "score_multiplier": 1}]
    points = {("team_x", 1): 10, ("team_x", 2): 90, ("team_x", 3): 50}
    board = compute_tournament_scoreboard(
        team_ids=[1, 2, 3], team_names={1: "A", 2: "B", 3: "C"},
        team_members={}, contests=contests, points=points)
    assert [r["team_name"] for r in board] == ["B", "C", "A"]
    assert [r["total_score"] for r in board] == [90, 50, 10]
