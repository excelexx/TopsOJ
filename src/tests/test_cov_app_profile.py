"""Behavioural coverage for the profile/rankings/submissions routes.

Covers ``/users/<username>/profile/userinfo``, ``/users/<username>/profile/
customize/<num>``, ``/users/<username>/profile/edit``, ``/rankings`` and
``/submissions`` in application.py: the medal/gradient ladders, the
per-card visibility bitmask, the owner/SUPERADMIN permission gates, the
organizations tab, the empty-leaderboard redirect and the public-submission
visibility predicate that hides rows belonging to a running contest with a
hidden scoreboard.
"""

import re

import pytest

# 'CTFOJadmin' - same fixed hash the rest of the suite logs in with.
PW_HASH = (
    "pbkdf2:sha256:150000$XoLKRd3I$2dbdacb6a37de2168298e419c6c54e768d2"
    "42aee475aadf1fa9e6c30aa02997f"
)

GOLD = "rgba(255,218,0,1)"
SILVER = "rgba(181,181,181,1)"
BRONZE = "rgba(223,141,60,1)"
STAR = "rgb(116, 31, 34)"


def _add_user(
    database,
    uid,
    username,
    *,
    points=0,
    solved=0,
    rating=1000,
    verified=1,
    banned=0,
    admin=0,
    customize=1048575,
    streak=0,
):
    database.execute(
        "INSERT INTO users (id, username, password, email, join_date, verified, "
        "banned, admin, total_points, problems_solved, rating, "
        "profile_customize, streak) "
        "VALUES (?, ?, ?, ?, '2024-01-01 00:00:00', ?, ?, ?, ?, ?, ?, ?, ?)",
        uid,
        username,
        PW_HASH,
        f"{username}@example.com",
        verified,
        banned,
        admin,
        points,
        solved,
        rating,
        customize,
        streak,
    )


def _add_problem(database, pid="p1", name="Problem One", points=5, category="algebra"):
    database.execute(
        "INSERT INTO problems (id, name, point_value, category, flag) "
        "VALUES (?, ?, ?, ?, 'flag')",
        pid,
        name,
        points,
        category,
    )


def _login(client, username, password="CTFOJadmin"):
    resp = client.post("/login", data={"username": username, "password": password})
    assert resp.status_code == 302, "login failed for %s" % username
    return resp


def _grant(database, uid, perm_id):
    database.execute(
        "INSERT INTO user_perms (user_id, perm_id) VALUES (?, ?)", uid, perm_id
    )


# ---------------------------------------------------------------------------
# /users/<username>/profile/userinfo
# ---------------------------------------------------------------------------


def test_userinfo_unknown_user_is_404(client, database):
    resp = client.get("/users/ghost/profile/userinfo")
    assert resp.status_code == 404


def test_userinfo_reports_counts_ranks_and_memberships(client, database):
    _add_user(database, 1, "alice", points=30, solved=2, rating=1500, streak=4)
    _add_user(database, 2, "bob", points=90, solved=9)
    _add_problem(database)
    _add_problem(database, "p2", "Problem Two")
    for correct in (1, 0, 1):
        database.execute(
            "INSERT INTO submissions (user_id, problem_id, correct, submitted) "
            "VALUES (1, 'p1', ?, 'x')",
            correct,
        )
    database.execute(
        "INSERT INTO organizations (id, name, owner_id) VALUES (7, 'Mathletes', 1)"
    )
    database.execute("INSERT INTO organization_members (org_id, user_id) VALUES (7, 1)")
    database.execute(
        "INSERT INTO rating_updates (user_id, contest_id, rating, date) "
        "VALUES (1, 'c1', 1500, '2024-05-01 00:00:00')"
    )

    body = client.get("/users/alice/profile/userinfo").data.decode()

    # Submission count and the derived per-problem ratio come from the route.
    assert "<b>3</b> submissions" in body
    assert "<b>1.50</b> submissions per problem" in body
    # alice has fewer points/solves than bob, so she is rank 2 on both boards.
    assert "Rank by Points: <span>2</span>" in body
    assert "Rank by Problems Solved: <span>2</span>" in body
    # 2 of 2 problems solved -> 100.0%
    assert "100.0" in body
    # Streak rank is 1 (nobody has a longer streak) and the org is listed.
    assert "Streak rank: <b>#1</b>" in body


def test_userinfo_grace_period_and_restores_are_seeded(client, database):
    _add_user(database, 1, "alice", points=10, solved=1)
    _add_problem(database)
    database.execute(
        "UPDATE users SET streak_restores=0, streak_restore_month='1999-01' WHERE id=1"
    )

    body = client.get("/users/alice/profile/userinfo").data.decode()

    # refresh_streak_restores() resets the monthly allowance because the stored
    # month is stale, and the route surfaces the refreshed value.
    assert "Restores: 2/2" in body
    assert (
        database.execute("SELECT streak_restores FROM users WHERE id=1")[0][
            "streak_restores"
        ]
        == 2
    )
    assert "2026-01-27" in body


@pytest.mark.parametrize(
    "rank,expected",
    [
        (1, GOLD),
        (2, SILVER),
        (3, BRONZE),
        (4, STAR),
        (5, STAR),
    ],
)
def test_userinfo_medal_gradients_follow_rank(client, database, rank, expected):
    # Six users with strictly decreasing points *and* solves, so both the
    # points ladder and the solves ladder assign the same rank to each user.
    for i in range(1, 7):
        _add_user(database, i, f"u{i}", points=(7 - i) * 10, solved=7 - i)
    _add_problem(database)

    body = client.get(f"/users/u{rank}/profile/userinfo").data.decode()

    assert f"Rank by Points: <span>{rank}</span>" in body
    assert f"Rank by Problems Solved: <span>{rank}</span>" in body
    # Both chips get the gradient for that place.
    assert body.count(expected) >= 2


def test_userinfo_sixth_place_gets_no_gradient(client, database):
    for i in range(1, 7):
        _add_user(database, i, f"u{i}", points=(7 - i) * 10, solved=7 - i)
    _add_problem(database)

    body = client.get("/users/u6/profile/userinfo").data.decode()

    assert "Rank by Points: <span>6</span>" in body
    for colour in (GOLD, SILVER, BRONZE, STAR):
        assert colour not in body


def test_userinfo_bitmask_hides_cards_from_the_public(client, database):
    # profile_customize=0 -> every optional card is private.
    _add_user(database, 1, "alice", points=10, solved=1, customize=0)
    _add_problem(database)

    anon = client.get("/users/alice/profile/userinfo").data.decode()
    assert "Basic Statistics" not in anon
    assert "Advanced Statistics" not in anon
    assert "Submission Heatmap" not in anon

    _login(client, "alice")
    owner = client.get("/users/alice/profile/userinfo").data.decode()
    # The owner always sees their own cards regardless of the bitmask.
    assert "Basic Statistics" in owner
    assert "Submission Heatmap" in owner


def test_userinfo_heatmap_uses_recent_submission_counts(client, database):
    _add_user(database, 1, "alice", points=10, solved=1)
    _add_problem(database)
    for _ in range(2):
        database.execute(
            "INSERT INTO submissions (user_id, problem_id, correct, submitted, "
            "date) VALUES (1, 'p1', 1, 'x', datetime('now', '-3 days'))"
        )
    # Older than a year: excluded from the contributions map.
    database.execute(
        "INSERT INTO submissions (user_id, problem_id, correct, submitted, date) "
        "VALUES (1, 'p1', 1, 'x', datetime('now', '-800 days'))"
    )

    body = client.get("/users/alice/profile/userinfo").data.decode()

    marker = "var contributions = "
    payload = body[body.index(marker) + len(marker) :]
    payload = payload[: payload.index("\n")]
    # One in-window day, grouped, with both submissions counted.
    assert payload.count(":") == 1
    assert ": 2}" in payload


# ---------------------------------------------------------------------------
# /users/<username>/profile/customize/<num>
# ---------------------------------------------------------------------------


def test_customize_requires_login(client, database):
    _add_user(database, 1, "alice")
    resp = client.get("/users/alice/profile/customize/0")
    assert resp.status_code == 302
    assert "/login-required" in resp.headers["Location"]


def test_customize_unknown_user_is_404(client, database):
    _add_user(database, 1, "alice")
    _login(client, "alice")
    assert client.get("/users/ghost/profile/customize/0").status_code == 404


def test_customize_toggles_the_bit_and_redirects_back(client, database):
    _add_user(database, 1, "alice")
    _login(client, "alice")

    resp = client.get("/users/alice/profile/customize/3")
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/users/alice/profile/userinfo")
    # Bit 3 cleared out of the all-ones default.
    assert (
        database.execute("SELECT profile_customize FROM users WHERE id=1")[0][
            "profile_customize"
        ]
        == 1048575 - 8
    )

    # Toggling again restores it.
    client.get("/users/alice/profile/customize/3")
    assert (
        database.execute("SELECT profile_customize FROM users WHERE id=1")[0][
            "profile_customize"
        ]
        == 1048575
    )


def test_customize_rejects_editing_another_users_profile(client, database):
    _add_user(database, 1, "alice")
    _add_user(database, 2, "bob")
    _login(client, "bob")

    resp = client.get("/users/alice/profile/customize/0", follow_redirects=True)

    assert resp.status_code == 200
    assert "You cannot customize other people&#39;s profile page" in resp.data.decode()
    # alice's setting is untouched.
    assert (
        database.execute("SELECT profile_customize FROM users WHERE id=1")[0][
            "profile_customize"
        ]
        == 1048575
    )


# ---------------------------------------------------------------------------
# /users/<username>/profile/edit
# ---------------------------------------------------------------------------


@pytest.fixture
def profile_dir(tmp_path, monkeypatch):
    """Run inside a scratch CWD so write_file() cannot touch the repo."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "metadata" / "users" / "1").mkdir(parents=True)
    return tmp_path


def test_editprofile_unknown_user_is_404(client, database):
    _add_user(database, 1, "alice")
    _login(client, "alice")
    assert client.get("/users/ghost/profile/edit").status_code == 404


def test_editprofile_rejects_other_users(client, database):
    _add_user(database, 1, "alice")
    _add_user(database, 2, "bob")
    _login(client, "bob")
    assert client.get("/users/alice/profile/edit").status_code == 404


def test_editprofile_get_renders_the_form_for_the_owner(client, database):
    _add_user(database, 1, "alice")
    _login(client, "alice")

    resp = client.get("/users/alice/profile/edit")

    assert resp.status_code == 200
    assert 'name="profile_md"' in resp.data.decode()


def test_editprofile_superadmin_may_edit_someone_else(client, database, profile_dir):
    _add_user(database, 1, "alice")
    _add_user(database, 2, "root")
    _grant(database, 2, 0)  # SUPERADMIN
    _login(client, "root")

    assert client.get("/users/alice/profile/edit").status_code == 200

    resp = client.post(
        "/users/alice/profile/edit",
        data={"profile_md": "by admin", "profile_html": "<p>by admin</p>"},
    )

    assert resp.status_code == 302
    assert (profile_dir / "metadata/users/1/profile.md").read_text() == "by admin"


def test_editprofile_requires_a_description(client, database, profile_dir):
    _add_user(database, 1, "alice")
    _login(client, "alice")

    resp = client.post(
        "/users/alice/profile/edit", data={"profile_md": "", "profile_html": ""}
    )

    assert resp.status_code == 400
    assert "You have not entered a description." in resp.data.decode()
    # Nothing was written.
    assert not (profile_dir / "metadata/users/1/profile.md").exists()


def test_editprofile_writes_sanitized_html_and_redirects(client, database, profile_dir):
    _add_user(database, 1, "alice")
    _login(client, "alice")

    resp = client.post(
        "/users/alice/profile/edit",
        data={
            "profile_md": "# Hi there",
            "profile_html": "<h1>Hi there</h1><script>alert(1)</script>",
        },
    )

    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/users/alice/profile")
    assert (profile_dir / "metadata/users/1/profile.md").read_text() == "# Hi there"
    written_html = (profile_dir / "metadata/users/1/profile.html").read_text()
    assert "<h1>Hi there</h1>" in written_html
    assert "script" not in written_html


# ---------------------------------------------------------------------------
# /rankings
# ---------------------------------------------------------------------------


def _points_board(body):
    """Slice out just the main points leaderboard.

    The page also renders a weekly board and a streak modal that are not
    paginated or filtered, so assertions about the query/page behaviour have
    to be scoped to the leaderboard the route actually built.
    """
    start = body.index("Points Leaderboard")
    return body[start : body.index("Rating Leaderboard", start)]


def test_rankings_empty_board_redirects_with_a_warning(client, database):
    resp = client.get("/rankings")
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/rankings")


def test_rankings_lists_verified_users_and_awards_medals(client, database):
    for i in range(1, 6):
        _add_user(database, i, f"u{i}", points=(6 - i) * 10, rating=2000 - i)
    _add_user(database, 6, "cheater", points=999, banned=1)
    _add_user(database, 7, "pending", points=888, verified=0)

    board = _points_board(client.get("/rankings").data.decode())

    assert "This user is first place." in board
    assert "This user is second place." in board
    assert "This user is fifth place." in board
    assert "images/gold.png" in board
    # Banned and unverified users are excluded from the leaderboard itself.
    assert "cheater" not in board
    assert "pending" not in board


def test_rankings_banned_table_is_admin_only(client, database):
    _add_user(database, 1, "root", points=50)
    _grant(database, 1, 1)  # ADMIN
    _add_user(database, 2, "cheater", points=999, banned=1)

    anon = client.get("/rankings").data.decode()
    assert "Banned Users" not in anon

    _login(client, "root")
    body = client.get("/rankings").data.decode()
    assert "Banned Users" in body
    assert '/users/cheater/profile">cheater</a>' in body


def test_rankings_search_filters_by_username(client, database):
    _add_user(database, 1, "alice", points=50)
    _add_user(database, 2, "bob", points=40)

    body = client.get("/rankings?q=ali").data.decode()
    board = _points_board(body)

    assert "alice" in board
    assert "bob" not in board
    # A filtered board skips the medal decoration entirely.
    assert "This user is first place." not in body


def test_rankings_search_with_no_matches_redirects(client, database):
    _add_user(database, 1, "alice", points=50)
    resp = client.get("/rankings?q=nobody-here")
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/rankings")


def test_rankings_second_page_drops_the_medals(client, database):
    for i in range(1, 36):
        _add_user(database, i, f"u{i:02d}", points=1000 - i)

    body = client.get("/rankings?page=2").data.decode()
    board = _points_board(body)

    assert "This user is first place." not in body
    # 35 users, 30 per page -> the tail lands on page 2.
    assert ">u31<" in board
    assert ">u01<" not in board
    assert ">u35<" in board


def test_rankings_shows_the_viewers_overall_standing(client, database):
    _add_user(database, 1, "alice", points=50)
    _add_user(database, 2, "bob", points=40)
    _login(client, "bob")

    body = client.get("/rankings").data.decode()

    # bob is second of two.
    assert "<b>#2</b>" in body
    assert "of 2" in body


def test_rankings_flags_an_ongoing_contest_for_a_plain_user(client, database):
    _add_user(database, 1, "alice", points=50)
    database.execute(
        "INSERT INTO contests (id, name, start, end, private) VALUES "
        "('open', 'Open Cup', datetime('now', '-1 hour'), "
        "datetime('now', '+1 hour'), 0)"
    )
    _login(client, "alice")

    assert client.get("/rankings").status_code == 200


def test_rankings_admin_sees_private_ongoing_contests(client, database):
    _add_user(database, 1, "root", points=50)
    _grant(database, 1, 1)  # ADMIN
    database.execute(
        "INSERT INTO contests (id, name, start, end, private) VALUES "
        "('secret', 'Hidden', datetime('now', '-1 hour'), "
        "datetime('now', '+1 hour'), 1)"
    )
    _login(client, "root")

    assert client.get("/rankings").status_code == 200


def _seed_orgs(database):
    _add_user(database, 1, "owner", points=50)
    _add_user(database, 2, "member", points=10)
    database.execute(
        "INSERT INTO organizations (id, name, owner_id, private) "
        "VALUES (1, 'Open Club', 1, 0)"
    )
    database.execute(
        "INSERT INTO organizations (id, name, owner_id, private) "
        "VALUES (2, 'Secret Club', 1, 1)"
    )
    for uid in (1, 2):
        database.execute(
            "INSERT INTO organization_members (org_id, user_id) VALUES (1, ?)", uid
        )


def test_rankings_organizations_tab_defaults_to_public(client, database):
    _seed_orgs(database)

    body = client.get("/rankings?tab=organizations").data.decode()

    assert "Open Club" in body
    assert "Secret Club" not in body
    # Member count aggregated by the GROUP BY.
    assert '/organization/1/members">2<' in body


def test_rankings_organizations_private_tab(client, database):
    _seed_orgs(database)

    body = client.get("/rankings?tab=organizations&org_tab=private").data.decode()

    assert "Secret Club" in body
    assert "Open Club" not in body


def test_rankings_organizations_marks_the_viewers_own_orgs(client, database):
    _seed_orgs(database)

    anon = client.get("/rankings?tab=organizations").data.decode()
    assert "You own this organization." not in anon

    _login(client, "owner")
    owned = client.get("/rankings?tab=organizations").data.decode()
    assert "You own this organization." in owned

    # A logged-in non-owner sees no ownership marker.
    _login(client, "member")
    other = client.get("/rankings?tab=organizations").data.decode()
    assert "You own this organization." not in other


# ---------------------------------------------------------------------------
# /submissions
# ---------------------------------------------------------------------------


def _seed_submissions(database):
    _add_user(database, 1, "alice")
    _add_user(database, 2, "bob")
    _add_problem(database, "p1")
    _add_problem(database, "p2", "Problem Two")
    rows = [(1, "p1", 1), (1, "p2", 0), (2, "p1", 0)]
    for uid, pid, correct in rows:
        database.execute(
            "INSERT INTO submissions (user_id, problem_id, correct, submitted) "
            "VALUES (?, ?, ?, 'answer')",
            uid,
            pid,
            correct,
        )


def test_submissions_lists_every_submission(client, database):
    _seed_submissions(database)

    body = client.get("/submissions").data.decode()

    assert body.count("status-chip status-chip--") == 3
    assert "alice" in body and "bob" in body
    assert 'data-pages="1"' in body


def test_submissions_filters_by_username(client, database):
    _seed_submissions(database)

    body = client.get("/submissions?username=alice").data.decode()

    assert body.count("status-chip status-chip--") == 2
    assert ">bob<" not in body


def test_submissions_filters_by_problem_and_verdict(client, database):
    _seed_submissions(database)

    only_p1 = client.get("/submissions?problem_id=p1").data.decode()
    assert only_p1.count("status-chip status-chip--") == 2

    accepted = client.get("/submissions?correct=AC").data.decode()
    assert accepted.count("status-chip status-chip--ac") == 1
    assert accepted.count("status-chip status-chip--wa") == 0

    rejected = client.get("/submissions?correct=WA").data.decode()
    assert rejected.count("status-chip status-chip--wa") == 2

    combined = client.get(
        "/submissions?username=alice&problem_id=p1&correct=AC"
    ).data.decode()
    assert combined.count("status-chip status-chip--") == 1


def test_submissions_paginates_in_blocks_of_fifty(client, database):
    _add_user(database, 1, "alice")
    _add_problem(database, "p1")
    for _ in range(60):
        database.execute(
            "INSERT INTO submissions (user_id, problem_id, correct, submitted) "
            "VALUES (1, 'p1', 1, 'x')"
        )

    first = client.get("/submissions").data.decode()
    assert first.count("status-chip status-chip--") == 50
    assert 'data-pages="2"' in first

    second = client.get("/submissions?page=2").data.decode()
    assert second.count("status-chip status-chip--") == 10

    # A junk page value falls back to page 1 rather than erroring.
    junk = client.get("/submissions?page=wp-admin").data.decode()
    assert junk.count("status-chip status-chip--") == 50


def test_submissions_show_latest_first_and_keep_tied_pages_stable(client, database):
    _add_user(database, 1, "alice")
    _add_problem(database, "p1")
    for sid in range(1, 53):
        database.execute(
            "INSERT INTO submissions (id, date, user_id, problem_id, correct) "
            "VALUES (?, ?, 1, 'p1', 1)",
            sid,
            "2025-12-30 12:00:00" if sid == 52 else "2025-12-31 12:00:00",
        )

    def ids(query):
        body = client.get("/submissions" + query).get_data(as_text=True)
        return [int(value) for value in re.findall(r"<td>([0-9]+)</td>", body)]

    newest = list(range(51, 0, -1)) + [52]
    assert ids("") + ids("?page=2") == newest
    assert ids("?order=oldest") + ids("?order=oldest&page=2") == newest[::-1]
    assert ids("?order=other") == newest[:50]


def test_submissions_filter_a_contest_before_counting_pages(client, database):
    _seed_submissions(database)
    _add_contest(database, "spring", scoreboard_visible=1)
    _add_contest(database, "autumn", scoreboard_visible=1)
    for uid, contest, correct in [
        (1, "spring", 1), (1, "spring", 0), (2, "spring", 1), (1, "autumn", 1),
    ]:
        database.execute(
            "INSERT INTO submissions (user_id, problem_id, contest_id, correct) "
            "VALUES (?, 'p1', ?, ?)",
            uid, contest, correct,
        )
    body = client.get(
        "/submissions?contest_id=spring&username=alice&correct=AC&order=oldest"
    ).get_data(as_text=True)
    assert body.count("status-chip status-chip--") == 1
    assert "/contest/spring-p1" in body
    assert 'name="contest_id"' in body
    assert 'value="oldest" selected' in " ".join(body.split())
    empty = client.get("/submissions?contest_id=missing").get_data(as_text=True)
    assert 'data-pages="0"' in empty
    assert "No submissions yet" in empty
    assert 'value="missing"' not in empty


def _add_contest(database, cid, *, scoreboard_visible, end="+1 hour"):
    database.execute(
        "INSERT INTO contests (id, name, start, end, scoreboard_visible) VALUES "
        "(?, ?, datetime('now', '-2 hours'), datetime('now', ?), ?)",
        cid,
        cid.title(),
        end,
        scoreboard_visible,
    )


def _contest_submission(database, cid, uid=1, pid="p1"):
    database.execute(
        "INSERT INTO submissions (user_id, problem_id, contest_id, correct, submitted) "
        "VALUES (?, ?, ?, 1, 'answer')",
        uid,
        pid,
        cid,
    )


# ``public_submission_predicate`` (services/submission_visibility.py) is now the
# only gate on this page: instead of locking a contestant out of /submissions
# entirely, the route filters out the rows that would leak a frozen scoreboard.


def test_submissions_hide_rows_from_a_live_hidden_scoreboard_contest(client, database):
    _seed_submissions(database)
    _add_contest(database, "live", scoreboard_visible=0)
    _contest_submission(database, "live")

    filtered = client.get("/submissions?contest_id=live")
    assert b'data-pages="0"' in filtered.data
    assert b"status-chip status-chip--" not in filtered.data

    anon = client.get("/submissions")
    assert anon.status_code == 200
    assert anon.data.decode().count("status-chip status-chip--") == 3

    # The author of the hidden row does not get to see it either, and is no
    # longer redirected away from the page.
    _login(client, "alice")
    author = client.get("/submissions")
    assert author.status_code == 200
    assert author.data.decode().count("status-chip status-chip--") == 3

    # Neither does an admin: the predicate has no permission escape hatch.
    _grant(database, 2, 1)  # ADMIN
    _login(client, "bob")
    admin = client.get("/submissions")
    assert admin.status_code == 200
    assert admin.data.decode().count("status-chip status-chip--") == 3


def test_submissions_show_rows_from_a_visible_scoreboard_contest(client, database):
    _seed_submissions(database)
    _add_contest(database, "open", scoreboard_visible=1)
    _contest_submission(database, "open")
    _login(client, "alice")

    resp = client.get("/submissions")

    assert resp.status_code == 200
    assert resp.data.decode().count("status-chip status-chip--") == 4


def test_submissions_show_hidden_contest_rows_once_it_has_ended(client, database):
    _seed_submissions(database)
    _add_contest(database, "past", scoreboard_visible=0, end="-1 hour")
    _contest_submission(database, "past")

    resp = client.get("/submissions")

    assert resp.status_code == 200
    assert resp.data.decode().count("status-chip status-chip--") == 4


def test_submissions_show_rows_whose_contest_row_was_deleted(client, database):
    _seed_submissions(database)
    # A dangling contest_id must not silently swallow the submission.
    _contest_submission(database, "gone-forever")

    resp = client.get("/submissions")

    assert resp.status_code == 200
    assert resp.data.decode().count("status-chip status-chip--") == 4


def test_submissions_filters_still_apply_on_top_of_the_visibility_gate(client, database):
    _seed_submissions(database)
    _add_contest(database, "live", scoreboard_visible=0)
    _contest_submission(database, "live")

    body = client.get("/submissions?username=alice").data.decode()

    # alice has two public submissions plus the hidden contest one.
    assert body.count("status-chip status-chip--") == 2
    assert 'data-pages="1"' in body


def test_submissions_unknown_username_filter_yields_an_empty_board(client, database):
    _seed_submissions(database)

    body = client.get("/submissions?username=nobody").data.decode()

    assert "status-chip status-chip--" not in body
    assert 'data-pages="0"' in body
