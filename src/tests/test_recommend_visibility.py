"""Recommendations must only ever point at problems the user can open.

The recommender selected straight from ``interest`` and the tag fallback with
no draft or privacy filter, so it could send a user to a draft, or to another
organisation's private problem -- a suggestion that 404s or is refused is worse
than no suggestion. It also returned only ``pid`` and ``name``, which is why
the widget displayed a raw internal id instead of a problem.
"""

import problem_recommend
from application import db


def _user(database, user_id=1, username="u1"):
    database.execute(
        "INSERT INTO users (id, username, password, email, verified) "
        "VALUES (?, ?, 'x', ?, 1)", user_id, username, f"{username}@e.test")


def _problem(database, pid, name="Problem", draft=0, private=0, org=None,
             category="Algebra", points=5):
    database.execute(
        "INSERT INTO problems (id, name, point_value, category, flag, draft, "
        "private, private_org) VALUES (?, ?, ?, ?, 'A', ?, ?, ?)",
        pid, name, points, category, draft, private, org)


def _interest(database, uid, pid, score=0.9):
    database.execute(
        "INSERT INTO interest (uid, pid, interest) VALUES (?, ?, ?)",
        uid, pid, score)


def _pids(rows):
    return [row["pid"] for row in rows]


def test_a_draft_is_never_recommended(database):
    _user(database)
    _problem(database, "live", "Live one")
    _problem(database, "wip", "Work in progress", draft=1)
    _interest(database, 1, "live")
    _interest(database, 1, "wip")
    assert _pids(problem_recommend.fetch_user_interest(1, k=5)) == ["live"]


def test_another_orgs_private_problem_is_never_recommended(database):
    _user(database)
    _problem(database, "open", "Open one")
    _problem(database, "secret", "Org only", private=1, org=7)
    _interest(database, 1, "open")
    _interest(database, 1, "secret")
    assert _pids(problem_recommend.fetch_user_interest(1, k=5)) == ["open"]


def test_a_private_problem_is_recommended_to_a_member_of_that_org(database):
    _user(database)
    _problem(database, "secret", "Org only", private=1, org=7)
    _interest(database, 1, "secret")
    assert _pids(
        problem_recommend.fetch_user_interest(1, k=5, org_ids={7})) == ["secret"]
    # ...and still not to someone in a different organisation.
    assert problem_recommend.fetch_user_interest(1, k=5, org_ids={9}) == []


def test_recommendations_carry_what_the_widget_needs_to_show(database):
    """The widget printed "Problem 25_amc12A_p07" because only pid came back."""
    _user(database)
    _problem(database, "p1", "Counting Paths", category="Combinatorics",
             points=7)
    _interest(database, 1, "p1")
    row = problem_recommend.fetch_user_interest(1, k=5)[0]
    assert row["name"] == "Counting Paths"
    assert row["category"] == "Combinatorics"
    assert row["point_value"] == 7


def test_the_tag_fallback_respects_visibility_too(database):
    """A new user has no interest rows, so the fallback is what they see."""
    _user(database)
    _problem(database, "open", "Open one")
    _problem(database, "wip", "Draft one", draft=1)
    _problem(database, "secret", "Private one", private=1, org=7)
    rows = problem_recommend.fetch_user_interest(1, k=5)
    assert "wip" not in _pids(rows)
    assert "secret" not in _pids(rows)
    assert "open" in _pids(rows)


def test_k_bounds_how_many_come_back(database):
    _user(database)
    for n in range(8):
        _problem(database, f"p{n}", f"Problem {n}")
        _interest(database, 1, f"p{n}", 0.5 + n)
    assert len(problem_recommend.fetch_user_interest(1, k=3)) == 3


def test_no_problems_at_all_is_an_empty_list_not_an_error(database):
    _user(database)
    assert problem_recommend.fetch_user_interest(1, k=5) == []
