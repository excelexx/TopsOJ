"""Behavioural coverage for the /problems listing, /problems/create and
/problems/draft routes in application.py.

The listing route builds three parallel SQL strings (the paged SELECT, the
COUNT and the "selectable ids" SELECT) out of a shared ``modifier`` clause, so
every filter has to be exercised end-to-end to prove the three stay in sync.
The template renders the selectable id list verbatim as
``const selectableProblems = [...]``, which gives a precise, order-independent handle
on "which problems did this filter actually match".
"""

import io
import json
import os
import re

import pytest

from db import problem_db
from helpers import USER_PERM
from services.problem_feedback import (
    ensure_difficulty_votes_table,
    ensure_problem_upvotes_table,
)


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------


def _user(database, uid=1, username="alice", *, show_tags=1):
    database.execute(
        "INSERT INTO users (id, username, password, email, verified, "
        "show_global_tags) VALUES (?, ?, 'pw', ?, 1, ?)",
        uid,
        username,
        f"{username}@x.test",
        show_tags,
    )


def _login(client, uid=1, username="alice", perms=()):
    with client.session_transaction() as session:
        session["user_id"] = uid
        session["username"] = username
        session["perms"] = set(perms)


def _problem(
    database,
    pid,
    name=None,
    *,
    category="Algebra",
    points=5,
    draft=0,
    private=0,
    private_org=None,
    flag="42",
):
    database.execute(
        "INSERT INTO problems (id, name, point_value, category, flag, draft, "
        "private, private_org) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        pid,
        name or pid.upper(),
        points,
        category,
        flag,
        draft,
        private,
        private_org,
    )


def _tag(database, tag_id, name, *pids):
    database.execute("INSERT INTO tags (id, name) VALUES (?, ?)", tag_id, name)
    for pid in pids:
        database.execute(
            "INSERT INTO problem_tags (tag_id, problem_id) VALUES (?, ?)", tag_id, pid
        )


_ITEMS_RE = re.compile(r"const selectableProblems\s*=\s*(\[.*?\]);")


def _field_value(body, field_id):
    """Value attribute of a form control, tolerant of attribute line wrapping."""
    match = re.search(r'id="%s"[^>]*?value="([^"]*)"' % re.escape(field_id), body, re.S)
    return match.group(1) if match else None


def _tag_checked(body, tag):
    """True when the filter form rendered `tag`'s checkbox pre-ticked."""
    pattern = r'name="tags"\s+value="%s"\s*[^>]*?checked' % re.escape(tag)
    return re.search(pattern, body, re.S) is not None


def _selectable(response):
    """The set of problem ids the listing's filters actually matched."""
    assert response.status_code == 200, response.status_code
    match = _ITEMS_RE.search(response.data.decode())
    assert match, "problems.html did not render selectableProblems"
    return set(json.loads(match.group(1)))


def _rows(response):
    """Problem ids rendered into the paged table body."""
    return set(re.findall(r'<a href="/problem/([^"]+)">', response.data.decode()))


def _basic_catalog(database):
    """Three public problems spread across categories/points, plus a user."""
    _user(database)
    _problem(database, "alpha", "Alpha One", category="Algebra", points=2)
    _problem(database, "bravo", "Bravo Two", category="Geometry", points=5)
    _problem(database, "delta", "Delta Four", category="Geometry", points=9)
    _problem(database, "hidden", "Hidden Draft", category="Algebra", draft=1)


# --------------------------------------------------------------------------
# point-range filter
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("query", "expected"),
    [("pub=8", {"alpha", "bravo"}), ("plb=2", {"alpha", "bravo", "delta"})],
)
def test_half_a_point_range_fills_in_the_missing_bound(client, database, query, expected):
    """One-sided ranges used to be bounced back with a flash. Asking for
    "at most 8 points" is a reasonable request, so the open end now falls back
    to the slider bound instead."""
    _basic_catalog(database)
    response = client.get(f"/problems?{query}")
    assert response.status_code == 200
    assert _selectable(response) == expected


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("plb=abc&pub=6", None),  # non-numeric used to raise ValueError -> 500
        ("plb=9&pub=2", {"alpha", "bravo", "delta"}),  # reversed gets swapped
        ("plb=-5&pub=99", {"alpha", "bravo", "delta"}),  # clamped to 1..10
    ],
)
def test_malformed_point_ranges_do_not_error(client, database, query, expected):
    _basic_catalog(database)
    response = client.get(f"/problems?{query}", follow_redirects=True)
    assert response.status_code == 200
    if expected is not None:
        assert _selectable(response) == expected


def test_point_range_filters_and_echoes_bounds(client, database):
    _basic_catalog(database)
    response = client.get("/problems?plb=4&pub=6")
    assert _selectable(response) == {"bravo"}
    # The range inputs come back carrying the submitted bounds.
    body = response.data.decode()
    assert _field_value(body, "filter-plb") == "4"
    assert _field_value(body, "filter-pub") == "6"


def test_no_point_range_defaults_to_the_full_span(client, database):
    _basic_catalog(database)
    body = client.get("/problems").data.decode()
    assert _field_value(body, "filter-plb") == "1"
    assert _field_value(body, "filter-pub") == "10"


# --------------------------------------------------------------------------
# tag filter parsing
# --------------------------------------------------------------------------


def _tagged_catalog(database):
    _basic_catalog(database)
    _tag(database, 1, "counting", "alpha")
    _tag(database, 2, "circles", "bravo", "delta")


def test_tags_as_json_list(client, database):
    _tagged_catalog(database)
    response = client.get('/problems?tags=["circles"]')
    assert _selectable(response) == {"bravo", "delta"}
    # The matching tag checkbox comes back pre-ticked.
    assert _tag_checked(response.data.decode(), "circles")


def test_tags_as_bare_json_string(client, database):
    _tagged_catalog(database)
    assert _selectable(client.get('/problems?tags="counting"')) == {"alpha"}


def test_tags_as_comma_separated_fallback(client, database):
    """Not valid JSON, so the route falls back to comma splitting."""
    _tagged_catalog(database)
    response = client.get("/problems?tags=counting, circles ,")
    assert _selectable(response) == {"alpha", "bravo", "delta"}


def test_non_list_json_tags_is_rejected(client, database):
    _tagged_catalog(database)
    response = client.get("/problems?tags=5")
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/problems")
    assert (
        b"Invalid tags filter"
        in client.get("/problems?tags=5", follow_redirects=True).data
    )


@pytest.mark.parametrize("raw", ['[]', '["None"]'])
def test_empty_or_placeholder_tag_filter_is_ignored(client, database, raw):
    _tagged_catalog(database)
    assert _selectable(client.get(f"/problems?tags={raw}")) == {"alpha", "bravo", "delta"}


def test_tags_render_on_each_row(client, database):
    _tagged_catalog(database)
    _problem(database, "echo", "Echo Five")  # deliberately untagged
    body = client.get("/problems").data.decode()
    assert 'class="badge tag-pill growable">counting</a>' in body
    assert 'class="badge tag-pill growable">circles</a>' in body
    # A problem with no tags gets the empty-state pill instead.
    assert 'tag-pill--empty">No tags' in body


# --------------------------------------------------------------------------
# user-specific filters
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "query", ["silly=true", "bookmarked=true", "clienthidesolves=true"]
)
def test_user_filters_require_login(client, database, query):
    _basic_catalog(database)
    response = client.get(f"/problems?{query}")
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/login")


def test_silly_filter_lists_problems_first_answered_wrong(client, database):
    _basic_catalog(database)
    _login(client)
    # alpha: first attempt wrong (a "silly"), later correct.
    database.execute(
        "INSERT INTO submissions (date, user_id, problem_id, correct) "
        "VALUES ('2024-01-01 00:00:00', 1, 'alpha', 0)"
    )
    database.execute(
        "INSERT INTO submissions (date, user_id, problem_id, correct) "
        "VALUES ('2024-01-02 00:00:00', 1, 'alpha', 1)"
    )
    # bravo: solved on the first try, so not a silly.
    database.execute(
        "INSERT INTO submissions (date, user_id, problem_id, correct) "
        "VALUES ('2024-01-01 00:00:00', 1, 'bravo', 1)"
    )
    # delta was sillied by somebody else.
    _user(database, 2, "bob")
    database.execute(
        "INSERT INTO submissions (date, user_id, problem_id, correct) "
        "VALUES ('2024-01-01 00:00:00', 2, 'delta', 0)"
    )

    response = client.get("/problems?silly=true")
    assert _selectable(response) == {"alpha"}
    assert _rows(response) == {"alpha"}


def test_bookmarked_filter_lists_only_the_users_bookmarks(client, database):
    _basic_catalog(database)
    _user(database, 2, "bob")
    _login(client)
    database.execute("INSERT INTO bookmarks (uid, pid) VALUES (1, 'delta')")
    database.execute("INSERT INTO bookmarks (uid, pid) VALUES (2, 'alpha')")

    response = client.get("/problems?bookmarked=true")
    assert _selectable(response) == {"delta"}


def test_nosolves_filter_hides_anything_anyone_solved(client, database):
    _basic_catalog(database)
    _user(database, 2, "bob")
    database.execute(
        "INSERT INTO problem_solved (user_id, problem_id) VALUES (2, 'alpha')"
    )
    assert _selectable(client.get("/problems?nosolves=true")) == {"bravo", "delta"}


def test_clienthidesolves_hides_only_my_solves(client, database):
    _basic_catalog(database)
    _user(database, 2, "bob")
    _login(client)
    database.execute(
        "INSERT INTO problem_solved (user_id, problem_id) VALUES (1, 'alpha')"
    )
    database.execute(
        "INSERT INTO problem_solved (user_id, problem_id) VALUES (2, 'bravo')"
    )

    response = client.get("/problems?clienthidesolves=true")
    assert _selectable(response) == {"bravo", "delta"}


def test_two_ctes_are_joined_with_a_comma(client, database):
    """silly + clienthidesolves builds a two-CTE WITH clause."""
    _basic_catalog(database)
    _login(client)
    for pid in ("alpha", "bravo"):
        database.execute(
            "INSERT INTO submissions (date, user_id, problem_id, correct) "
            "VALUES ('2024-01-01 00:00:00', 1, ?, 0)",
            pid,
        )
    # alpha was eventually solved, so clienthidesolves must drop it.
    database.execute(
        "INSERT INTO problem_solved (user_id, problem_id) VALUES (1, 'alpha')"
    )

    response = client.get("/problems?silly=true&clienthidesolves=true")
    assert _selectable(response) == {"bravo"}


def test_solved_and_attempted_markers(client, database):
    _basic_catalog(database)
    _login(client)
    database.execute(
        "INSERT INTO problem_solved (user_id, problem_id) VALUES (1, 'alpha')"
    )
    database.execute(
        "INSERT INTO submissions (date, user_id, problem_id, correct) "
        "VALUES ('2024-01-01 00:00:00', 1, 'bravo', 0)"
    )

    body = client.get("/problems").data.decode()
    assert 'alt="Solved"' in body  # alpha
    assert 'alt="Attempted"' in body  # bravo
    assert 'alt="Did not attempt"' in body  # delta


# --------------------------------------------------------------------------
# keyword / category / title search
# --------------------------------------------------------------------------


def test_keyword_search_uses_the_keyword_index(client, database):
    _basic_catalog(database)
    problem_db.execute(
        "INSERT INTO problems (problem_id, keyword) VALUES ('bravo', 'Vieta')"
    )
    problem_db.execute(
        "INSERT INTO problems (problem_id, keyword) VALUES ('delta', 'lattice')"
    )

    response = client.get("/problems?keywords=vieta")
    assert _selectable(response) == {"bravo"}
    # The raw search text is echoed back into the search box.
    assert _field_value(response.data.decode(), "filter-keywords") == "vieta"


def test_category_filter(client, database):
    _basic_catalog(database)
    response = client.get("/problems?category=Geometry")
    assert _selectable(response) == {"bravo", "delta"}
    assert _rows(response) == {"bravo", "delta"}
    # An unknown category matches nothing rather than erroring.
    assert _selectable(client.get("/problems?category=Nope")) == set()


def test_title_filter_matches_name_or_id_case_insensitively(client, database):
    _basic_catalog(database)
    assert _selectable(client.get("/problems?title=BRAVO")) == {"bravo"}
    assert _selectable(client.get("/problems?title=delta+four")) == {"delta"}


def test_filter_with_no_matches_renders_the_empty_state(client, database):
    _basic_catalog(database)
    response = client.get("/problems?title=nothing-matches-this")
    assert response.status_code == 200
    assert _selectable(response) == set()
    assert "problems-empty-state" in response.data.decode()


# --------------------------------------------------------------------------
# ordering & pagination
# --------------------------------------------------------------------------


def _ordered_ids(response):
    return re.findall(r'<a href="/problem/([^"]+)">', response.data.decode())


@pytest.mark.parametrize(
    "key,expected",
    [
        ("name", ["alpha", "bravo", "delta"]),
        ("category", ["alpha", "bravo", "delta"]),
        ("points", ["alpha", "bravo", "delta"]),
    ],
)
def test_ascending_sorts(client, database, key, expected):
    _basic_catalog(database)
    assert _ordered_ids(client.get(f"/problems?order={key}")) == expected


@pytest.mark.parametrize("key", ["name", "points"])
def test_descending_sorts_reverse_the_order(client, database, key):
    _basic_catalog(database)
    assert _ordered_ids(client.get(f"/problems?order=-{key}")) == [
        "delta",
        "bravo",
        "alpha",
    ]


def test_sort_by_solve_count(client, database):
    _basic_catalog(database)
    for uid, name in ((2, "bob"), (3, "cara")):
        _user(database, uid, name)
    database.execute(
        "INSERT INTO problem_solved (user_id, problem_id) VALUES (2, 'delta')"
    )
    database.execute(
        "INSERT INTO problem_solved (user_id, problem_id) VALUES (3, 'delta')"
    )
    database.execute(
        "INSERT INTO problem_solved (user_id, problem_id) VALUES (2, 'bravo')"
    )
    assert _ordered_ids(client.get("/problems?order=-solves"))[0] == "delta"
    assert _ordered_ids(client.get("/problems?order=solves"))[0] == "alpha"


def test_sort_by_community_signals(client, database):
    _basic_catalog(database)
    ensure_difficulty_votes_table(database)
    ensure_problem_upvotes_table(database)
    database.execute(
        "INSERT INTO problem_difficulty_votes "
        "(problem_id, user_id, difficulty) VALUES ('bravo', 1, 5)"
    )
    database.execute(
        "INSERT INTO problem_upvotes (problem_id, user_id) VALUES ('delta', 1)"
    )
    assert _ordered_ids(client.get("/problems?order=-difficulty"))[0] == "bravo"
    assert _ordered_ids(client.get("/problems?order=-upvotes"))[0] == "delta"
    # Rendered aggregates back the sort.
    body = client.get("/problems").data.decode()
    assert "5.0" in body and "&#9829; 1" in body


def test_pagination_offsets_the_page(client, database):
    _user(database)
    for i in range(51):
        _problem(database, f"p{i:03d}", f"Problem {i:03d}")
    first = client.get("/problems")
    assert len(_ordered_ids(first)) == 50
    assert 'data-pages="2"' in first.data.decode()

    second = client.get("/problems?page=2")
    assert _ordered_ids(second) == ["p050"]
    # Junk page values fall back to page 1 rather than 500ing.
    assert len(_ordered_ids(client.get("/problems?page=wp-admin"))) == 50


# --------------------------------------------------------------------------
# visibility
# --------------------------------------------------------------------------


def _private_catalog(database):
    _basic_catalog(database)
    database.execute(
        "INSERT INTO organizations (id, name, owner_id) VALUES (7, 'Org', 1)"
    )
    _problem(database, "secret", "Secret Set", private=1, private_org=7)


def test_private_org_problems_are_hidden_from_outsiders(client, database):
    _private_catalog(database)
    _login(client)
    assert "secret" not in _selectable(client.get("/problems"))


def test_org_members_see_their_orgs_private_problems(client, database):
    _private_catalog(database)
    database.execute("INSERT INTO organization_members (org_id, user_id) VALUES (7, 1)")
    _login(client)
    response = client.get("/problems")
    assert "secret" in _selectable(response)
    # Private problems are badged in the table.
    assert "This is a private problem." in response.data.decode()


def test_admins_see_every_private_problem(client, database):
    _private_catalog(database)
    _login(client, perms=(USER_PERM["ADMIN"],))
    response = client.get("/problems")
    assert "secret" in _selectable(response)
    # Admins get the admin submissions link for the solve counts.
    assert "/admin/submissions?problem_id=" in response.data.decode()


def test_admin_ongoing_contest_banner_uses_the_unfiltered_query(client, database):
    _private_catalog(database)
    database.execute(
        "INSERT INTO contests (id, name, start, end) VALUES "
        "('c1', 'Live', datetime('now', '-1 hour'), datetime('now', '+1 hour'))"
    )
    _login(client, perms=(USER_PERM["SUPERADMIN"],))
    assert client.get("/problems").status_code == 200


def test_tags_column_can_be_hidden_per_user(client, database):
    _tagged_catalog(database)
    database.execute("UPDATE users SET show_global_tags=0 WHERE id=1")
    _login(client)
    body = client.get("/problems").data.decode()
    assert ">Hidden</a>" in body
    assert 'class="badge tag-pill growable">counting</a>' not in body


def test_recommendations_are_rendered_for_logged_in_users(client, database):
    _basic_catalog(database)
    _login(client)
    database.execute("INSERT INTO interest (uid, pid, interest) VALUES (1, 'delta', 0.9)")
    body = client.get("/problems").data.decode()
    assert "Delta Four" in body


def test_sidebar_widgets_reflect_submission_history(client, database):
    _basic_catalog(database)
    _user(database, 2, "bob")
    # bob's first (and only) attempt on delta was wrong -> "most sillied".
    database.execute(
        "INSERT INTO submissions (date, user_id, problem_id, correct, mobile) "
        "VALUES (datetime('now'), 2, 'delta', 0, 1)"
    )
    body = client.get("/problems").data.decode()
    assert "Delta Four" in body
    assert 'data-total="3"' in body  # three non-draft problems


# --------------------------------------------------------------------------
# /problems/create
# --------------------------------------------------------------------------

_FORM = {
    "id": "newprob",
    "name": "Brand New",
    "description_md": "A shiny new problem",
    "description_html": "<p>A shiny new problem</p>",
    "hints_md": "try harder",
    "hints_html": "<p>try harder</p>",
    "point_value": "4",
    "category": "Algebra",
    "answer": "42",
}


def _creator(client, database):
    _user(database)
    _login(client, perms=(USER_PERM["PROBLEM_MANAGER"],))


def _post_create(client, **overrides):
    data = dict(_FORM)
    data.update(overrides)
    data.setdefault("file", (io.BytesIO(b""), ""))
    return client.post("/problems/create", data=data, content_type="multipart/form-data")


def test_create_problem_requires_permission(client, database):
    _user(database)
    _login(client)
    response = client.get("/problems/create")
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/")


def test_create_problem_form_renders(client, database):
    _creator(client, database)
    response = client.get("/problems/create")
    assert response.status_code == 200
    assert b"description_md" in response.data


def test_create_problem_rejects_missing_fields(client, database):
    _creator(client, database)
    response = _post_create(client, name="")
    assert response.status_code == 400
    assert b"not entered all required fields" in response.data
    assert database.execute("SELECT * FROM problems") == []


def test_create_problem_rejects_bad_id(client, database):
    _creator(client, database)
    response = _post_create(client, id="bad id!")
    assert response.status_code == 400
    assert b"Invalid problem ID" in response.data


def test_create_problem_rejects_non_ascii_flag(client, database):
    _creator(client, database)
    response = _post_create(client, answer="éclair")
    assert response.status_code == 400
    assert b"Invalid flag" in response.data


def test_create_problem_rejects_duplicates(client, database):
    _creator(client, database)
    _problem(database, "newprob", "Brand New")
    response = _post_create(client)
    assert response.status_code == 409
    assert b"already exists" in response.data


def test_create_problem_writes_rows_files_and_tags(client, database):
    _creator(client, database)
    database.execute("INSERT INTO tags (id, name) VALUES (1, 'counting')")

    response = _post_create(
        client,
        draft="on",
        flag_hint="a number",
        instanced="1",
        **{"taglist[]": json.dumps(["counting", "geometry"])},
    )
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/problem/newprob")

    row = database.execute("SELECT * FROM problems WHERE id='newprob'")[0]
    assert row["name"] == "Brand New"
    assert row["point_value"] == 4
    assert row["draft"] == 1
    assert row["flag"] == "42"
    assert row["flag_hint"] == "a number"
    assert row["instanced"] == 1

    # The unknown tag was created, the known one reused, and both attached.
    names = {
        r["name"]
        for r in database.execute(
            "SELECT t.name FROM tags t JOIN problem_tags pt ON pt.tag_id=t.id "
            "WHERE pt.problem_id='newprob'"
        )
    }
    assert names == {"counting", "geometry"}
    assert len(database.execute("SELECT id FROM tags WHERE name='counting'")) == 1

    base = os.path.join("metadata", "problems", "newprob")
    for filename in (
        "description.md",
        "description.html",
        "hints.md",
        "hints.html",
        "editorial.md",
    ):
        assert os.path.exists(os.path.join(base, filename)), filename
    with open(os.path.join(base, "description.md")) as handle:
        assert "A shiny new problem" in handle.read()

    # The description was indexed for keyword search.
    keywords = {
        r["keyword"]
        for r in problem_db.execute(
            "SELECT keyword FROM problems WHERE problem_id='newprob'"
        )
    }
    assert "shiny" in keywords


def test_create_problem_attaches_an_uploaded_file(client, database):
    _creator(client, database)
    response = _post_create(client, file=(io.BytesIO(b"PK\x03\x04payload"), "bundle.zip"))
    assert response.status_code == 302
    assert os.path.exists(os.path.join("dl", "newprob.zip"))
    with open(
        os.path.join("metadata", "problems", "newprob", "description.md")
    ) as handle:
        assert "[newprob.zip](/dl/newprob.zip)" in handle.read()


def test_create_problem_defaults_optional_fields(client, database):
    """No hints, no flag hint, no tags -> empty strings, not NULLs."""
    _creator(client, database)
    response = _post_create(client, hints_md="", flag_hint="")
    assert response.status_code == 302
    row = database.execute("SELECT * FROM problems WHERE id='newprob'")[0]
    assert row["flag_hint"] == ""
    assert row["instanced"] == 0
    assert database.execute("SELECT * FROM problem_tags WHERE problem_id='newprob'") == []
    with open(os.path.join("metadata", "problems", "newprob", "hints.md")) as handle:
        assert handle.read() == ""


# --------------------------------------------------------------------------
# /problems/draft
# --------------------------------------------------------------------------


def test_draft_listing_requires_permission(client, database):
    _user(database)
    _login(client)
    response = client.get("/problems/draft")
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/")


def test_draft_listing_shows_only_drafts_and_paginates(client, database):
    _user(database)
    _login(client, perms=(USER_PERM["CONTENT_MANAGER"],))
    _problem(database, "live", "Live Problem")
    for i in range(51):
        _problem(database, f"d{i:03d}", f"Draft {i:03d}", draft=1)

    first = client.get("/problems/draft")
    assert first.status_code == 200
    body = first.data.decode()
    assert 'data-pages="2"' in body
    assert "Live Problem" not in body
    assert len(re.findall(r'<a href="/problem/d\d{3}">', body)) == 50

    second = client.get("/problems/draft?page=2")
    assert re.findall(r'<a href="/problem/(d\d{3})">', second.data.decode()) == ["d050"]


# --------------------------------------------------------------------------
# /users/<username>/profile
# --------------------------------------------------------------------------


def test_profile_of_unknown_user_is_404(client, database):
    _user(database)
    response = client.get("/users/nobody/profile")
    assert response.status_code == 404
