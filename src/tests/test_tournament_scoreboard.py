"""Unit tests for services.tournament.compute_tournament_scoreboard."""

from services.tournament import classify_contest, compute_tournament_scoreboard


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


# --- classify_contest -----------------------------------------------------

def test_classify_infers_category_from_id():
    assert classify_contest({"contest_id": "spring_indiv"}) == ("indiv", False)
    assert classify_contest({"contest_id": "team_final"}) == ("team", False)
    assert classify_contest({"contest_id": "round1"}) == ("guts", False)


def test_classify_infers_bonus_flag_from_id():
    assert classify_contest({"contest_id": "team_bonus"}) == ("team", True)


def test_classify_explicit_overrides_id_inference():
    # An id that says "team" but an explicit indiv category -> indiv.
    contest = {"contest_id": "team_thing", "category": "indiv", "is_bonus": True}
    assert classify_contest(contest) == ("indiv", True)


def test_classify_invalid_explicit_category_falls_back_to_id():
    contest = {"contest_id": "team_thing", "category": "garbage"}
    assert classify_contest(contest) == ("team", False)


def test_classify_explicit_is_bonus_false_overrides_id():
    contest = {"contest_id": "team_bonus", "is_bonus": False}
    assert classify_contest(contest) == ("team", False)


# --- explicit category routing in the scoreboard --------------------------

def test_explicit_category_routes_score_independent_of_id():
    # Id contains no category hint, but explicit category sends it to indiv.
    contests = [{"contest_id": "qual", "score_multiplier": 1, "category": "indiv"}]
    points = {("qual", 10): 40, ("qual", 20): 60}
    board = compute_tournament_scoreboard(
        team_ids=[1], team_names={1: "A"}, team_members={1: [10, 20]},
        contests=contests, points=points)
    assert board[0]["indiv_score"] == 50
    assert board[0]["guts_score"] == 0


# --- ranking and tie-breaks ----------------------------------------------

def test_rank_is_assigned_in_score_order():
    contests = [{"contest_id": "team_x", "score_multiplier": 1}]
    points = {("team_x", 1): 10, ("team_x", 2): 90, ("team_x", 3): 50}
    board = compute_tournament_scoreboard(
        team_ids=[1, 2, 3], team_names={1: "A", 2: "B", 3: "C"},
        team_members={}, contests=contests, points=points)
    assert [(r["team_name"], r["rank"]) for r in board] == \
        [("B", 1), ("C", 2), ("A", 3)]


def test_ties_share_a_rank_and_next_rank_skips():
    # Standard competition ("1224") ranking for tied totals.
    contests = [{"contest_id": "team_x", "score_multiplier": 1}]
    points = {("team_x", 1): 50, ("team_x", 2): 50, ("team_x", 3): 10}
    board = compute_tournament_scoreboard(
        team_ids=[1, 2, 3], team_names={1: "A", 2: "B", 3: "C"},
        team_members={}, contests=contests, points=points)
    ranks = {r["team_name"]: r["rank"] for r in board}
    assert ranks == {"A": 1, "B": 1, "C": 3}


def test_equal_scores_break_ties_by_team_name():
    # Deterministic ordering: equal totals sort by team_name ascending.
    contests = [{"contest_id": "team_x", "score_multiplier": 1}]
    points = {("team_x", 1): 50, ("team_x", 2): 50}
    board = compute_tournament_scoreboard(
        team_ids=[2, 1], team_names={1: "Alpha", 2: "Zeta"},
        team_members={}, contests=contests, points=points)
    assert [r["team_name"] for r in board] == ["Alpha", "Zeta"]


def test_row_includes_team_id():
    board = compute_tournament_scoreboard(
        team_ids=[7], team_names={7: "G"}, team_members={},
        contests=[], points={})
    assert board[0]["team_id"] == 7


def test_float_scores_are_rounded():
    # Averaging members can introduce float noise; scores are rounded.
    contests = [{"contest_id": "indiv1", "score_multiplier": 1}]
    points = {("indiv1", 10): 10, ("indiv1", 20): 10, ("indiv1", 30): 10}
    board = compute_tournament_scoreboard(
        team_ids=[1], team_names={1: "A"}, team_members={1: [10, 20, 30]},
        contests=contests, points=points)
    assert board[0]["indiv_score"] == 10  # 30/3, no 9.99999 drift


def test_disqualified_team_round_scores_zero_not_minus_a_million():
    """-999999 is a disqualification marker, not a score.

    Letting it through summed a team to roughly minus a million, which both
    invented a nonsense total and pushed every other team's placing around it.
    """
    contests = [{"contest_id": "team1", "score_multiplier": 1}]
    points = {("team1", 1): -999999}
    board = compute_tournament_scoreboard(
        team_ids=[1], team_names={1: "A"}, team_members={1: [10]},
        contests=contests, points=points)
    assert board[0]["team_score"] == 0
    assert board[0]["total_score"] == 0


def test_disqualified_member_is_left_out_of_the_individual_average():
    """A disqualified member counts as absent, not as a zero.

    Averaging them in as -999999 would wipe out the whole team; averaging them
    in as 0 would still punish their teammates for someone else's conduct.
    """
    contests = [{"contest_id": "indiv1", "score_multiplier": 1}]
    points = {("indiv1", 10): 80, ("indiv1", 20): -999999}
    board = compute_tournament_scoreboard(
        team_ids=[1], team_names={1: "A"}, team_members={1: [10, 20]},
        contests=contests, points=points)
    assert board[0]["indiv_score"] == 80


def test_disqualification_in_one_round_leaves_the_others_standing():
    """Organisers disqualify per round, so only that round is forfeited."""
    contests = [{"contest_id": "team1", "score_multiplier": 1},
                {"contest_id": "guts1", "score_multiplier": 1}]
    points = {("team1", 1): -999999, ("guts1", 1): 250}
    board = compute_tournament_scoreboard(
        team_ids=[1], team_names={1: "A"}, team_members={1: [10]},
        contests=contests, points=points)
    assert board[0]["team_score"] == 0
    assert board[0]["guts_score"] == 250
    assert board[0]["total_score"] == 250
