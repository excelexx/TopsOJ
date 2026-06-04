import pytest

# The PvP ranking solver is a compiled C++/pybind11 extension (see src/cpp).
# Skip these tests gracefully when it hasn't been built.
math_pvp_leaderboard_sorter = pytest.importorskip("math_pvp_leaderboard_sorter")


def _rank(n, edges):
    """Rank n players given directed 'a beats b' edges; best group first."""
    solver = math_pvp_leaderboard_sorter.MathPvpRanking()
    return solver.mathPvpRanking(n, len(edges), edges)


def test_cycle_ties_all_players():
    # A 3-cycle (rock-paper-scissors) leaves everyone tied in one group.
    assert _rank(3, [(0, 1), (1, 2), (2, 0)]) == [[2, 1, 0]]


def test_linear_chain_is_strictly_ordered():
    # 0 beats 1 beats 2 -> a strict ranking, best player first.
    assert _rank(3, [(0, 1), (1, 2)]) == [[0], [1], [2]]


def test_independent_players_each_get_a_rank():
    assert _rank(2, []) == [[0], [1]]
