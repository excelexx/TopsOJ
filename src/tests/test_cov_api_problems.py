"""Behavioural coverage for the problem-facing endpoints of views.api.

Exercises /api/problems (paging, title search, solved filter, point clamping,
authenticated vs anonymous), /api/submitproblem, /api/publicproblem,
/api/privateproblem, /api/problemanswer, /api/problemsolved and
/api/problemrecommend, plus the team-account gate on the HTML
``POST /problem/<id>`` counterpart of /api/submitproblem.
"""

import json
import os

from helpers import USER_PERM, sha256sum
from services.problem_feedback import (
    ensure_difficulty_votes_table,
    ensure_problem_upvotes_table,
)


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _payload(response):
    return json.loads(response.data)


def _data(response):
    body = _payload(response)
    assert body["status"] == "success", body
    return body["data"]


def _message(response):
    body = _payload(response)
    assert body["status"] == "fail", body
    return body["message"]


def _user(database, uid=1, username="solver", *, points=0):
    database.execute(
        (
            "INSERT INTO users (id, username, password, email, join_date, verified, "
            "total_points) VALUES (?, ?, 'pw', ?, datetime('now'), 1, ?)"
        ),
        uid,
        username,
        f"{username}@example.test",
        points,
    )


def _login(client, uid=1, username="solver", perms=()):
    with client.session_transaction() as session:
        session["user_id"] = uid
        session["username"] = username
        if perms:
            session["perms"] = set(perms)


def _api_key(database, key, uid, *, age_days=0):
    """Register a bearer key hashed the way /api/login stores it."""
    database.execute(
        "INSERT INTO api_keys VALUES(?, datetime('now', ?), ?, 'Mobile')",
        sha256sum(key),
        f"-{age_days} days",
        uid,
    )
    return {"Authorization": f"Bearer {key}"}


def _problem(
    database,
    pid,
    name,
    *,
    points=5,
    flag="42",
    draft=0,
    private=0,
    private_org=None,
    contest_problem=0,
    flag_hint="",
):
    database.execute(
        (
            "INSERT INTO problems (id, name, point_value, category, flag, draft, "
            "flag_hint, contest_problem, private, private_org) "
            "VALUES (?, ?, ?, 'Math', ?, ?, ?, ?, ?, ?)"
        ),
        pid,
        name,
        points,
        flag,
        draft,
        flag_hint,
        contest_problem,
        private,
        private_org,
    )


def _write_metadata(pid, description="A description", editorial="An editorial"):
    directory = os.path.join("metadata", "problems", pid)
    os.makedirs(directory, exist_ok=True)
    for filename, content in (
        ("description.md", description),
        ("description.html", f"<p>{description}</p>"),
        ("hints.md", "hint"),
        ("hints.html", "<p>hint</p>"),
        ("editorial.md", editorial),
        ("editorial.html", f"<p>{editorial}</p>"),
    ):
        with open(os.path.join(directory, filename), "w", encoding="utf-8") as handle:
            handle.write(content)


def _seed_catalog(database):
    """12 listable problems plus a draft and a private one that must stay hidden.

    q01..q12 get point values 1,2,...,10,1,2 so the point filters have
    predictable populations.
    """
    for index in range(1, 13):
        _problem(
            database, f"q{index:02d}", f"Question {index}", points=((index - 1) % 10) + 1
        )
    _problem(database, "hiddendraft", "Hidden Draft", draft=1)
    _problem(database, "hiddenpriv", "Hidden Private", private=1, private_org=3)


def _ids(data):
    return [row["id"] for row in data["problems"]]


def _count(data):
    return data["length"][0]["cnt"]


# ---------------------------------------------------------------------------
# /api/problems -- anonymous
# ---------------------------------------------------------------------------


def test_problems_anonymous_defaults_hide_draft_and_private(client, database):
    _seed_catalog(database)

    data = _data(client.post("/api/problems"))

    assert _count(data) == 12
    assert len(data["problems"]) == 10  # implicit LIMIT 10
    assert "hiddendraft" not in _ids(data)
    assert "hiddenpriv" not in _ids(data)
    # Anonymous callers get no solved column at all.
    assert set(data["problems"][0]) == {"id", "name", "point_value"}


def test_problems_api_skips_html_only_queries(client, database, monkeypatch):
    _seed_catalog(database)
    import views.api as api_views

    statements = []
    execute = api_views.db.execute

    def record_execute(sql, *args, **kwargs):
        statements.append(str(sql))
        return execute(sql, *args, **kwargs)

    monkeypatch.setattr(api_views.db, "execute", record_execute)

    data = _data(client.post("/api/problems"))

    assert _count(data) == 12
    assert _ids(data) == [f"q{index:02d}" for index in range(1, 11)]
    assert set(data["problems"][0]) == {"id", "name", "point_value"}
    assert sum("from problems p" in statement.lower() for statement in statements) == 2
    assert not any(
        statement.startswith("SELECT DISTINCT p.id FROM problems p")
        for statement in statements
    )
    assert not any(
        statement.startswith("SELECT pt.problem_id, t.name FROM problem_tags")
        for statement in statements
    )
    assert not any(
        "FROM problem_difficulty_votes WHERE problem_id IN" in statement
        for statement in statements
    )
    assert not any(
        "FROM problem_upvotes WHERE problem_id IN" in statement
        for statement in statements
    )


def test_problems_api_preserves_tags_and_aggregate_sorting(client, database):
    _seed_catalog(database)
    database.execute("INSERT INTO tags (id, name) VALUES (1, 'calculus')")
    database.execute(
        "INSERT INTO problem_tags (tag_id, problem_id) VALUES (1, 'q03'), (1, 'q09')"
    )
    ensure_difficulty_votes_table(database)
    ensure_problem_upvotes_table(database)
    database.execute(
        "INSERT INTO problem_difficulty_votes "
        "(problem_id, user_id, difficulty) VALUES ('q12', 1, 5), ('q11', 1, 1)"
    )
    database.execute(
        "INSERT INTO problem_upvotes (problem_id, user_id) "
        "VALUES ('q12', 1), ('q12', 2), ('q11', 1)"
    )

    tagged = _data(
        client.post("/api/problems", data={"tags": json.dumps(["calculus"])})
    )
    assert _ids(tagged) == ["q03", "q09"]
    assert _count(tagged) == 2

    upvoted = _data(client.post("/api/problems", data={"order": "-upvotes"}))
    assert _ids(upvoted)[:2] == ["q12", "q11"]
    assert _count(upvoted) == 12

    difficult = _data(client.post("/api/problems", data={"order": "-difficulty"}))
    assert _ids(difficult)[:2] == ["q12", "q11"]
    assert _count(difficult) == 12


def test_problems_paging_and_invalid_page_falls_back_to_first(client, database):
    _seed_catalog(database)

    first = _data(client.post("/api/problems", data={"page": "1"}))
    second = _data(client.post("/api/problems", data={"page": "2"}))

    assert len(first["problems"]) == 10
    assert len(second["problems"]) == 2
    assert set(_ids(first)).isdisjoint(_ids(second))
    assert _count(second) == 12  # count ignores the offset

    # A non-numeric page, page 0 and a negative page all clamp to page 1.
    for bad in ("abc", "0", "-7", ""):
        assert _ids(_data(client.post("/api/problems", data={"page": bad}))) == _ids(
            first
        )

    # Past the end the page is valid but empty.
    beyond = _data(client.post("/api/problems", data={"page": "9"}))
    assert beyond["problems"] == []
    assert _count(beyond) == 12


def test_problems_title_search_matches_id_or_name_case_insensitively(client, database):
    _seed_catalog(database)

    data = _data(client.post("/api/problems", data={"title": "q1"}))
    assert sorted(_ids(data)) == ["q10", "q11", "q12"]
    assert _count(data) == 3

    # The search lowercases both sides, so the uppercase query is identical.
    upper = _data(client.post("/api/problems", data={"title": "Q1"}))
    assert sorted(_ids(upper)) == ["q10", "q11", "q12"]

    # Names are searched too.
    by_name = _data(client.post("/api/problems", data={"title": "question 7"}))
    assert _ids(by_name) == ["q07"]

    assert (
        _data(client.post("/api/problems", data={"title": "nothingmatches"}))["problems"]
        == []
    )


def test_problems_point_bounds_are_clamped(client, database):
    _seed_catalog(database)

    # maxPoints=2 keeps the 1- and 2-point problems: q01, q02, q11, q12.
    within = _data(client.post("/api/problems", data={"maxPoints": "2"}))
    assert sorted(_ids(within)) == ["q01", "q02", "q11", "q12"]

    # minPoints above maxPoints is pulled down to maxPoints, leaving [5, 5].
    inverted = _data(
        client.post("/api/problems", data={"minPoints": "8", "maxPoints": "5"})
    )
    assert _ids(inverted) == ["q05"]
    assert _count(inverted) == 1

    # Out-of-range bounds clamp back into [1, 10] instead of erroring.
    clamped = _data(
        client.post("/api/problems", data={"minPoints": "-4", "maxPoints": "99"})
    )
    assert _count(clamped) == 12

    # Unparseable bounds fall back to the 1..10 defaults.
    garbage = _data(
        client.post("/api/problems", data={"minPoints": "xyz", "maxPoints": "abc"})
    )
    assert _count(garbage) == 12

    narrow = _data(
        client.post("/api/problems", data={"minPoints": "9", "maxPoints": "10"})
    )
    assert sorted(_ids(narrow)) == ["q09", "q10"]


def test_problems_solved_filter_ignored_when_not_logged_in(client, database):
    _seed_catalog(database)
    _user(database)
    database.execute("INSERT INTO problem_solved VALUES (1, 'q01')")

    for value in ("true", "false"):
        data = _data(client.post("/api/problems", data={"solved": value}))
        assert _count(data) == 12
        assert "solved" not in data["problems"][0]


# ---------------------------------------------------------------------------
# /api/problems -- authenticated
# ---------------------------------------------------------------------------


def test_problems_authenticated_reports_and_filters_solved(client, database):
    _seed_catalog(database)
    _user(database)
    for pid in ("q01", "q02"):
        database.execute("INSERT INTO problem_solved VALUES (1, ?)", pid)
    # Another user's solves must not leak into this user's view.
    _user(database, uid=2, username="other")
    database.execute("INSERT INTO problem_solved VALUES (2, 'q03')")
    _login(client)

    everything = _data(client.post("/api/problems"))
    assert _count(everything) == 12
    flags = {row["id"]: row["solved"] for row in everything["problems"]}
    assert flags["q01"] == 1 and flags["q02"] == 1
    assert flags["q03"] == 0

    only_solved = _data(client.post("/api/problems", data={"solved": "true"}))
    assert sorted(_ids(only_solved)) == ["q01", "q02"]
    assert _count(only_solved) == 2

    only_unsolved = _data(client.post("/api/problems", data={"solved": "false"}))
    assert _count(only_unsolved) == 10
    assert "q01" not in _ids(only_unsolved)

    # Anything other than the two literals means "no filter".
    unrecognised = _data(client.post("/api/problems", data={"solved": "True"}))
    assert _count(unrecognised) == 12


def test_problems_authenticated_combines_every_filter(client, database):
    _seed_catalog(database)
    _user(database)
    for pid in ("q01", "q10", "q11"):
        database.execute("INSERT INTO problem_solved VALUES (1, ?)", pid)
    _login(client)

    # title 'q1' -> q10/q11/q12; solved -> q10/q11; points 1..2 -> q11 only.
    data = _data(
        client.post(
            "/api/problems",
            data={
                "title": "q1",
                "solved": "true",
                "minPoints": "1",
                "maxPoints": "2",
                "page": "1",
            },
        )
    )
    assert _ids(data) == ["q11"]
    assert _count(data) == 1

    unsolved = _data(
        client.post("/api/problems", data={"title": "q1", "solved": "false"})
    )
    assert _ids(unsolved) == ["q12"]


def test_problems_api_key_holder_is_treated_as_logged_in(client, database):
    _seed_catalog(database)
    _user(database, uid=4, username="mobile")
    database.execute("INSERT INTO problem_solved VALUES (4, 'q05')")
    headers = _api_key(database, "11111111-1111-1111-1111-111111111111", 4)

    data = _data(client.post("/api/problems", data={"solved": "true"}, headers=headers))
    assert _ids(data) == ["q05"]

    # The same request without the bearer header sees no solved filter at all.
    anonymous = _data(client.post("/api/problems", data={"solved": "true"}))
    assert _count(anonymous) == 12


# ---------------------------------------------------------------------------
# /api/submitproblem
# ---------------------------------------------------------------------------


def test_submit_problem_requires_login(client, database):
    _seed_catalog(database)
    assert (
        client.post("/api/submitproblem", data={"problem_id": "q01"}).status_code == 401
    )


def test_submit_problem_rejects_keys_whose_user_is_gone_or_disabled(client, database):
    """Bearer keys are now resolved with a JOIN onto a usable ``users`` row.

    A key that points at a deleted, banned, unverified or legacy team-account
    user no longer authenticates at all, so it is refused by
    ``api_login_required`` rather than reaching the view.
    """
    _problem(database, "p1", "P1")

    orphan = _api_key(database, "33333333-3333-3333-3333-333333333333", 999)
    response = client.post(
        "/api/submitproblem", data={"problem_id": "p1", "answer": "42"}, headers=orphan
    )
    assert response.status_code == 401
    assert _message(response) == "Unauthorized"

    _user(database, uid=5, username="banned")
    database.execute("UPDATE users SET banned=1 WHERE id=5")
    banned = _api_key(database, "44444444-4444-4444-4444-444444444444", 5)
    response = client.post(
        "/api/submitproblem", data={"problem_id": "p1", "answer": "42"}, headers=banned
    )
    assert response.status_code == 401
    assert _message(response) == "Unauthorized"

    assert database.execute("SELECT COUNT(*) AS c FROM submissions")[0]["c"] == 0


def test_submit_problem_rejects_a_key_bound_to_user_id_zero(client, database):
    """User id 0 authenticates but is falsy, so the view refuses it itself."""
    _problem(database, "p1", "P1")
    database.execute(
        (
            "INSERT INTO users (id, username, password, email, join_date, verified, "
            "total_points) VALUES (0, 'zero', 'pw', 'zero@example.test', "
            "datetime('now'), 1, 0)"
        )
    )
    zero = _api_key(database, "22222222-2222-2222-2222-222222222222", 0)

    response = client.post(
        "/api/submitproblem", data={"problem_id": "p1", "answer": "42"}, headers=zero
    )

    assert response.status_code == 401
    assert _message(response) == "Unauthorized"
    assert database.execute("SELECT COUNT(*) AS c FROM submissions")[0]["c"] == 0


def test_submit_problem_reports_a_user_deleted_after_session_validation(
    client, database, monkeypatch
):
    """The view's own ``User not found`` guard still fires.

    ``validate_session_account()`` normally tears down a session whose user row
    has vanished, so this branch is only reachable when the row disappears
    between that check and the view's lookup. Neutralise the guard to stand in
    for that race and assert the view refuses rather than crashing.
    """
    import application

    _problem(database, "p1", "P1")
    monkeypatch.setattr(application, "validate_session_account", lambda: True)
    _login(client, uid=999, username="ghost")

    response = client.post(
        "/api/submitproblem", data={"problem_id": "p1", "answer": "42"}
    )

    assert response.status_code == 404
    assert _message(response) == "User not found"
    assert database.execute("SELECT COUNT(*) AS c FROM submissions")[0]["c"] == 0


def test_problem_page_refuses_submissions_from_a_team_account_session(
    client, database, monkeypatch
):
    """The HTML counterpart of /api/submitproblem keeps its team-account gate.

    Legacy team accounts cannot log in any more and the session guard revokes
    any session pointing at one, so ``views.problem.problem()``'s gate is
    defence in depth; bypass only the guard to exercise it.
    """
    import application

    _user(database, uid=1, username="teamacct")
    database.execute("UPDATE users SET team_account=1 WHERE id=1")
    _problem(database, "p1", "P1", flag="42")
    monkeypatch.setattr(application, "validate_session_account", lambda: True)
    _login(client)

    response = client.post("/problem/p1", data={"answer": "42"})

    assert response.status_code == 400
    assert b"allowed to submit to problems" in response.data
    assert database.execute("SELECT COUNT(*) AS c FROM submissions")[0]["c"] == 0
    assert database.execute("SELECT COUNT(*) AS c FROM problem_solved")[0]["c"] == 0


def test_submit_problem_validates_problem_and_answer(client, database):
    _user(database)
    _problem(database, "p1", "P1", flag="42")
    _problem(database, "secret", "Secret", private=1, private_org=9)
    _login(client)

    missing_id = client.post("/api/submitproblem", data={"answer": "42"})
    assert missing_id.status_code == 404
    assert _message(missing_id) == "Invalid problem id"

    unknown = client.post(
        "/api/submitproblem", data={"problem_id": "ghost", "answer": "42"}
    )
    assert unknown.status_code == 404
    assert _message(unknown) == "Problem not exists"

    missing_answer = client.post("/api/submitproblem", data={"problem_id": "p1"})
    assert missing_answer.status_code == 404
    assert _message(missing_answer) == "Invalid answer"

    # verify_flag only accepts printable ASCII; DEL is rejected.
    unprintable = client.post(
        "/api/submitproblem", data={"problem_id": "p1", "answer": "4\x7f2"}
    )
    assert unprintable.status_code == 404
    assert _message(unprintable) == "Invalid answer"

    private = client.post(
        "/api/submitproblem", data={"problem_id": "secret", "answer": "42"}
    )
    assert private.status_code == 404
    assert _message(private) == "Cannot submit to private problem"

    # None of the rejected requests recorded a submission.
    assert database.execute("SELECT COUNT(*) AS c FROM submissions")[0]["c"] == 0


def test_submit_problem_correct_answer_awards_points(client, database):
    _user(database)
    _problem(database, "p1", "P1", points=7, flag="42")
    _login(client)

    wrong = client.post("/api/submitproblem", data={"problem_id": "p1", "answer": "41"})
    assert wrong.status_code == 200
    assert _data(wrong)["check"] is False

    right = client.post("/api/submitproblem", data={"problem_id": "p1", "answer": "42"})
    assert right.status_code == 200
    body = _data(right)
    assert body["check"] is True
    assert body["points_awarded"] == 7
    assert body["first_streak"] is True

    assert (
        database.execute(
            "SELECT COUNT(*) AS c FROM problem_solved WHERE user_id=1 AND problem_id='p1'"
        )[0]["c"]
        == 1
    )
    user_row = database.execute(
        "SELECT total_points, problems_solved FROM users WHERE id=1"
    )[0]
    assert user_row["total_points"] == 7
    assert user_row["problems_solved"] == 1
    assert database.execute("SELECT COUNT(*) AS c FROM submissions")[0]["c"] == 2


def test_submit_problem_returns_429_once_locked(client, database):
    _user(database)
    # contest_problem=1 marks the problem as multiple choice, which locks after
    # two incorrect attempts.
    _problem(database, "mcq", "MCQ", flag="A", contest_problem=1)
    _login(client)

    first = client.post("/api/submitproblem", data={"problem_id": "mcq", "answer": "B"})
    assert first.status_code == 200
    assert _data(first)["check"] is False

    second = client.post("/api/submitproblem", data={"problem_id": "mcq", "answer": "C"})
    assert second.status_code == 429
    assert "24 hours" in _message(second)

    # Even the correct answer stays locked out and awards nothing.
    third = client.post("/api/submitproblem", data={"problem_id": "mcq", "answer": "A"})
    assert third.status_code == 429
    assert database.execute("SELECT COUNT(*) AS c FROM problem_solved")[0]["c"] == 0
    assert (
        database.execute("SELECT total_points FROM users WHERE id=1")[0]["total_points"]
        == 0
    )


# ---------------------------------------------------------------------------
# /api/problemsolved
# ---------------------------------------------------------------------------


def test_problem_solved_requires_login_and_problem_id(client, database):
    _user(database)

    assert client.get("/api/problemsolved?id=p1").status_code == 401

    _login(client)
    response = client.get("/api/problemsolved")
    assert response.status_code == 400
    assert _message(response) == "Must provide problem ID"


def test_problem_solved_reflects_problem_solved_rows(client, database):
    _user(database)
    _problem(database, "p1", "P1")
    _problem(database, "p2", "P2")
    database.execute("INSERT INTO problem_solved VALUES (1, 'p1')")
    _login(client)

    assert _data(client.get("/api/problemsolved?id=p1")) == {"solved": True}
    assert _data(client.get("/api/problemsolved?id=p2")) == {"solved": False}
    # An unknown problem simply has no solve row.
    assert _data(client.get("/api/problemsolved?id=ghost")) == {"solved": False}

    # The answer is scoped to the caller, not to the problem.
    _user(database, uid=2, username="other")
    _login(client, uid=2, username="other")
    assert _data(client.get("/api/problemsolved?id=p1")) == {"solved": False}


# ---------------------------------------------------------------------------
# /api/problemrecommend
# ---------------------------------------------------------------------------


def test_problem_recommend_returns_unattempted_interesting_problems(client, database):
    _user(database)
    _problem(database, "p1", "First")
    _problem(database, "p2", "Second")
    _problem(database, "p3", "Third")
    database.execute("INSERT INTO interest VALUES (1, 'p1', 0.9)")
    database.execute("INSERT INTO interest VALUES (1, 'p2', 0.5)")
    # Zero interest is excluded outright.
    database.execute("INSERT INTO interest VALUES (1, 'p3', 0)")
    _login(client)

    recommended = _data(client.get("/api/problemrecommend"))
    assert [row["pid"] for row in recommended] == ["p1", "p2"]
    assert recommended[0]["name"] == "First"

    # Once the user has submitted to p1 it drops out of the recommendations.
    database.execute(
        (
            "INSERT INTO submissions (date, user_id, problem_id, correct, submitted) "
            "VALUES (datetime('now'), 1, 'p1', 1, '42')"
        )
    )
    assert [row["pid"] for row in _data(client.get("/api/problemrecommend"))] == ["p2"]


def test_problem_recommend_requires_login(client, database):
    assert client.get("/api/problemrecommend").status_code == 401


# ---------------------------------------------------------------------------
# /api/publicproblem
# ---------------------------------------------------------------------------


def test_public_problem_refuses_private_problems(client, database):
    _problem(database, "pub", "Public", flag_hint="hint")
    _problem(database, "priv", "Private", private=1, private_org=3)
    _write_metadata("pub")

    ok = _data(client.get("/api/publicproblem?id=pub"))
    assert ok["problem_name"] == "Public"
    assert ok["flag_hint"] == "hint"

    response = client.get("/api/publicproblem?id=priv")
    assert response.status_code == 403
    assert _message(response) == "Problem is private"


def test_public_problem_validates_id_and_hides_drafts(client, database):
    _user(database)
    _problem(database, "draftprob", "Draft", draft=1)
    _write_metadata("draftprob", description="Unreleased")

    missing = client.get("/api/publicproblem")
    assert missing.status_code == 400
    assert _message(missing) == "Must provide problem ID"

    unknown = client.get("/api/publicproblem?id=ghost")
    assert unknown.status_code == 404
    assert _message(unknown) == "Problem not found"

    # A draft looks like a missing problem to everyone but content staff.
    _login(client)
    assert client.get("/api/publicproblem?id=draftprob").status_code == 404

    _login(client, perms=(USER_PERM["CONTENT_MANAGER"],))
    assert (
        _data(client.get("/api/publicproblem?id=draftprob"))["description_md"]
        == "Unreleased"
    )


# ---------------------------------------------------------------------------
# /api/privateproblem
# ---------------------------------------------------------------------------


def test_private_problem_requires_login_and_id(client, database):
    assert client.get("/api/privateproblem?id=priv").status_code == 401

    _user(database)
    _login(client)
    response = client.get("/api/privateproblem")
    assert response.status_code == 400
    assert _message(response) == "Must provide problem ID"


def test_private_problem_hides_missing_and_draft_problems(client, database):
    _user(database)
    _problem(database, "draftpriv", "Draft Private", draft=1, private=1, private_org=3)
    database.execute("INSERT INTO organization_members (org_id, user_id) VALUES (3, 1)")
    _login(client)

    missing = client.get("/api/privateproblem?id=ghost")
    assert missing.status_code == 404
    assert _message(missing) == "Problem not found"

    # A draft is invisible to a plain member even though they are in the org.
    draft = client.get("/api/privateproblem?id=draftpriv")
    assert draft.status_code == 404
    assert _message(draft) == "Problem not found"

    # A problem manager may see the draft.
    _write_metadata("draftpriv", description="Draft body")
    _login(client, perms=(USER_PERM["PROBLEM_MANAGER"],))
    assert client.get("/api/privateproblem?id=draftpriv").status_code == 200


def test_private_problem_redirects_public_problems_to_the_public_route(client, database):
    _user(database)
    _problem(database, "pub", "Public")
    _login(client)

    response = client.get("/api/privateproblem?id=pub")
    assert response.status_code == 403
    assert _message(response) == "Problem is public, please use /publicproblem path"


def test_private_problem_enforces_org_membership(client, database):
    _user(database)
    _problem(
        database,
        "orgprob",
        "Org Problem",
        private=1,
        private_org=3,
        flag_hint="ask your coach",
    )
    _write_metadata("orgprob", description="Members only")
    _login(client)

    denied = client.get("/api/privateproblem?id=orgprob")
    assert denied.status_code == 403
    assert _message(denied) == "You do not have permission to view this problem"

    database.execute("INSERT INTO organization_members (org_id, user_id) VALUES (3, 1)")
    allowed = _data(client.get("/api/privateproblem?id=orgprob"))
    assert allowed["description_md"] == "Members only"
    assert allowed["editorial_html"] == "<p>An editorial</p>"
    assert allowed["flag_hint"] == "ask your coach"


def test_private_problem_allows_admins_outside_the_org(client, database):
    _user(database, uid=2, username="admin")
    _problem(database, "orgprob", "Org Problem", private=1, private_org=3)
    _write_metadata("orgprob", description="Members only")
    _login(client, uid=2, username="admin", perms=(USER_PERM["ADMIN"],))

    assert not database.execute(
        "SELECT 1 FROM organization_members WHERE org_id=3 AND user_id=2"
    )
    data = _data(client.get("/api/privateproblem?id=orgprob"))
    assert data["description_md"] == "Members only"


# ---------------------------------------------------------------------------
# /api/problemanswer
# ---------------------------------------------------------------------------


def test_problem_answer_is_restricted_to_content_staff(client, database):
    _user(database)
    _problem(database, "p1", "P1", flag="s3cret")

    anonymous = client.get("/api/problemanswer?id=p1")
    assert anonymous.status_code == 401
    assert _message(anonymous) == "Unauthorized"

    # A logged-in user without content permissions is still refused.
    _login(client)
    assert client.get("/api/problemanswer?id=p1").status_code == 401


def test_problem_answer_validates_id_and_returns_the_flag(client, database):
    _user(database)
    _problem(database, "p1", "P1", flag="s3cret")
    _login(client, perms=(USER_PERM["CONTENT_MANAGER"],))

    missing = client.get("/api/problemanswer")
    assert missing.status_code == 400
    assert _message(missing) == "Must provide problem ID"

    unknown = client.get("/api/problemanswer?id=ghost")
    assert unknown.status_code == 404
    assert _message(unknown) == "Problem not found"

    assert _data(client.get("/api/problemanswer?id=p1")) == {"answer": "s3cret"}


def test_problems_api_never_returns_answers_or_internal_columns(client, database):
    _seed_catalog(database)
    for response in (
        client.post("/api/problems"),
        client.post("/api/problems", data={"order": "-points", "title": "Question"}),
    ):
        for row in _data(response)["problems"]:
            assert "flag" not in row
            assert "flag_hint" not in row
            assert set(row) <= {"id", "name", "point_value", "solved"}
