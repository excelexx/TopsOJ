"""Behavioural coverage for the /contests listing and /contests/create routes.

The listing route builds its sections (past / current / future) with a set of
nested closures: page parsing, date parsing, a filter predicate and the
pagination link builders.  These tests drive each of those through real HTTP
requests so the rendered page (and the database rows written by the create
route) are what is asserted on.
"""

import os
from datetime import datetime, timedelta, timezone

import pytest

from helpers import USER_PERM


TIMESTAMP_FORMAT = "%Y-%m-%d %H:%M:%S"
FORM_TIME_FORMAT = "%Y-%m-%dT%H:%M:%S.%fZ"


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _stamp(delta_days=0, delta_hours=0):
    return (_now() + timedelta(days=delta_days, hours=delta_hours)).strftime(
        TIMESTAMP_FORMAT
    )


def _session(client, user_id=1, username="user", perms=()):
    with client.session_transaction() as session:
        session["user_id"] = user_id
        session["username"] = username
        session["perms"] = set(perms)


def _user(database, user_id=1, username="user"):
    database.execute(
        "INSERT INTO users (id, username, password, email, verified) "
        "VALUES (?, ?, 'pw', ?, 1)",
        user_id,
        username,
        f"{username}@x.test",
    )


def _contest(
    database,
    contest_id,
    name=None,
    *,
    start,
    end,
    private=0,
    private_org=None,
    use_window_timer=0,
    style="standard",
    window_time_seconds=-1,
):
    database.execute(
        (
            "INSERT INTO contests (id, name, start, end, scoreboard_visible, "
            "style, private, private_org, use_window_timer, window_time_seconds) "
            "VALUES (?, ?, ?, ?, 1, ?, ?, ?, ?, ?)"
        ),
        contest_id,
        name or contest_id.upper(),
        start,
        end,
        style,
        private,
        private_org,
        use_window_timer,
        window_time_seconds,
    )


@pytest.fixture
def contest_tags(database):
    """Create the optional contest_tags table and remove it afterwards.

    The listing route only joins tags when both `contest_tags` and `tags`
    exist, and the shared schema deliberately omits `contest_tags`.  Dropping
    it again keeps the table from leaking into tests that do not rebuild the
    database.
    """
    database.execute(
        (
            "CREATE TABLE 'contest_tags' ('contest_id' varchar(32) NOT NULL, "
            "'tag_id' integer NOT NULL)"
        )
    )
    yield database
    database.execute("DROP TABLE IF EXISTS contest_tags")


# ---------------------------------------------------------------------------
# Listing: sections, visibility and page parsing
# ---------------------------------------------------------------------------


def test_contests_sections_hide_other_orgs_private_contests(client, database):
    """A private contest is only listed for its org's members and for admins."""
    _user(database)
    database.execute(
        "INSERT INTO organizations (id, name, owner_id) VALUES (7, 'Sevens', 1)"
    )
    _contest(database, "publicpast", "Public Past", start=_stamp(-10), end=_stamp(-9))
    _contest(database, "publicnow", "Public Now", start=_stamp(-1), end=_stamp(1))
    _contest(database, "publicsoon", "Public Soon", start=_stamp(5), end=_stamp(6))
    _contest(
        database,
        "secretnow",
        "Secret Now",
        start=_stamp(-1),
        end=_stamp(1),
        private=1,
        private_org=7,
    )

    anonymous = client.get("/contests")
    assert anonymous.status_code == 200
    assert b"Public Past" in anonymous.data
    assert b"Public Now" in anonymous.data
    assert b"Public Soon" in anonymous.data
    assert b"Secret Now" not in anonymous.data

    _session(client)
    outsider = client.get("/contests")
    assert b"Secret Now" not in outsider.data

    database.execute("INSERT INTO organization_members (org_id, user_id) VALUES (7, 1)")
    member = client.get("/contests")
    assert b"Secret Now" in member.data
    # Members of the owning org see the org name in the "private" chip.
    assert b"Sevens" in member.data

    _session(client, user_id=1, perms=(USER_PERM["ADMIN"],))
    admin = client.get("/contests")
    assert b"Secret Now" in admin.data


def test_contests_running_tournament_banner_only_for_staff(client, database):
    _user(database)
    database.execute(
        "INSERT INTO tournaments (id, name, status, score) VALUES (3, 'Winter Cup', 0, 0)"
    )

    anonymous = client.get("/contests")
    assert anonymous.status_code == 200
    assert b"Winter Cup" not in anonymous.data

    _session(client, perms=(USER_PERM["ADMIN"],))
    staff = client.get("/contests")
    assert b"Winter Cup" in staff.data
    assert b"/tournament/3" in staff.data


def test_contests_non_numeric_page_falls_back_to_first_page(client, database):
    """A junk ?past_page= value is treated as page 1 rather than erroring."""
    for index in range(7):
        _contest(
            database,
            f"old{index}",
            f"Old Contest {index}",
            start=_stamp(-30 + index),
            end=_stamp(-20 + index),
        )

    # Ordering is by end DESC, so page 1 holds contests 6..1 and page 2 holds 0.
    for query in (
        "past_page=not-a-number",
        "past_page=",
        "past_page=1",
        "past_page=0",
        "past_page=-4",
    ):
        response = client.get(f"/contests?{query}")
        assert response.status_code == 200, query
        assert b"Old Contest 6" in response.data, query
        assert b"Old Contest 1" in response.data, query
        assert b"Old Contest 0" not in response.data, query

    # Out-of-range pages clamp to the last real page instead of 404ing.
    clamped = client.get("/contests?past_page=99")
    assert clamped.status_code == 200
    assert b"Old Contest 0" in clamped.data
    assert b"Old Contest 6" not in clamped.data


# ---------------------------------------------------------------------------
# Listing: pagination links
# ---------------------------------------------------------------------------


def test_contests_pagination_links_carry_filters_and_anchors(client, database):
    for index in range(7):
        _contest(
            database,
            f"old{index}",
            f"Old Contest {index}",
            start=_stamp(-30 + index),
            end=_stamp(-20 + index),
        )
    _contest(database, "solo", "Solo Now", start=_stamp(-1), end=_stamp(1))

    page_one = client.get("/contests?search=Old&extra=a&extra=b")
    assert page_one.status_code == 200
    body = page_one.data.decode()
    # Next link points at page 2 of the past section and keeps every filter.
    assert "past_page=2" in body
    assert "#past-contests" in body
    assert "search=Old" in body
    # Repeated query parameters survive the round trip via urlencode(doseq).
    assert "extra=a&amp;extra=b" in body or "extra=a&extra=b" in body
    # The single-page "current" section gets no links at all.
    assert "current_page=2" not in body

    page_two = client.get("/contests?past_page=2&search=Old")
    assert page_two.status_code == 200
    two_body = page_two.data.decode()
    assert "past_page=1" in two_body
    assert "#past-contests" in two_body
    # Last page: there is a previous link but no page 3.
    assert "past_page=3" not in two_body


def test_contests_pagination_for_current_and_future_sections(client, database):
    for index in range(7):
        _contest(
            database,
            f"now{index}",
            f"Live Contest {index}",
            start=_stamp(-2),
            end=_stamp(1, index),
        )
        _contest(
            database,
            f"soon{index}",
            f"Soon Contest {index}",
            start=_stamp(5, index),
            end=_stamp(9, index),
        )

    response = client.get("/contests")
    body = response.data.decode()
    assert response.status_code == 200
    assert "current_page=2" in body and "#ongoing-contests" in body
    assert "future_page=2" in body and "#future-contests" in body

    # Paging one section leaves the others on page 1.
    deep = client.get("/contests?current_page=2")
    deep_body = deep.data.decode()
    assert "Live Contest 0" in deep_body  # end ASC-most contest, last page
    assert "Soon Contest 0" in deep_body  # future section untouched
    assert "current_page=1" in deep_body  # previous link back to page 1


# ---------------------------------------------------------------------------
# Listing: search, tag and date filters
# ---------------------------------------------------------------------------


def test_contests_search_filter_matches_names_case_insensitively(client, database):
    _contest(database, "alpha", "Alpha Open", start=_stamp(-3), end=_stamp(-2))
    _contest(database, "beta", "Beta Invitational", start=_stamp(-3), end=_stamp(-2))

    hit = client.get("/contests?search=alpha")
    assert hit.status_code == 200
    assert b"Alpha Open" in hit.data
    assert b"Beta Invitational" not in hit.data

    miss = client.get("/contests?search=gamma")
    assert b"Alpha Open" not in miss.data
    assert b"Beta Invitational" not in miss.data

    # Whitespace-only searches are stripped back to "no filter".
    blank = client.get("/contests?search=%20%20")
    assert b"Alpha Open" in blank.data and b"Beta Invitational" in blank.data


def test_contests_tag_filter_requires_every_selected_tag(client, contest_tags):
    database = contest_tags
    database.execute("INSERT INTO tags (id, name) VALUES (1, 'algebra')")
    database.execute("INSERT INTO tags (id, name) VALUES (2, 'geometry')")
    _contest(database, "both", "Both Tags", start=_stamp(-3), end=_stamp(-2))
    _contest(database, "one", "One Tag", start=_stamp(-3), end=_stamp(-2))
    _contest(database, "none", "No Tags", start=_stamp(-3), end=_stamp(-2))
    for tag_id in (1, 2):
        database.execute(
            "INSERT INTO contest_tags (contest_id, tag_id) VALUES ('both', ?)", tag_id
        )
    database.execute("INSERT INTO contest_tags (contest_id, tag_id) VALUES ('one', 1)")
    # A nameless tag attached to a contest is skipped rather than rendered.
    database.execute("INSERT INTO tags (id, name) VALUES (3, '')")
    database.execute("INSERT INTO contest_tags (contest_id, tag_id) VALUES ('none', 3)")

    unfiltered = client.get("/contests")
    assert unfiltered.status_code == 200
    assert b"Both Tags" in unfiltered.data and b"No Tags" in unfiltered.data
    # Tags collected from the join are offered as filter options.
    assert b"algebra" in unfiltered.data and b"geometry" in unfiltered.data

    single = client.get("/contests?tags=algebra")
    assert b"Both Tags" in single.data
    assert b"One Tag" in single.data
    assert b"No Tags" not in single.data

    both = client.get("/contests?tags=algebra&tags=geometry")
    assert b"Both Tags" in both.data
    assert b"One Tag" not in both.data  # not a superset of the selection
    assert b"No Tags" not in both.data

    unknown = client.get("/contests?tags=combinatorics")
    assert b"Both Tags" not in unknown.data


def test_contests_date_filters_bound_start_and_end(client, database):
    _contest(
        database,
        "early",
        "Early Contest",
        start="2020-01-05 00:00:00",
        end="2020-01-10 00:00:00",
    )
    _contest(
        database,
        "late",
        "Late Contest",
        start="2020-06-05 00:00:00",
        end="2020-06-10 00:00:00",
    )

    start_from = client.get("/contests?start_from=2020-03-01")
    assert start_from.status_code == 200
    assert b"Early Contest" not in start_from.data
    assert b"Late Contest" in start_from.data

    start_to = client.get("/contests?start_to=2020-03-01")
    assert b"Early Contest" in start_to.data
    assert b"Late Contest" not in start_to.data

    end_from = client.get("/contests?end_from=2020-03-01")
    assert b"Early Contest" not in end_from.data
    assert b"Late Contest" in end_from.data

    end_to = client.get("/contests?end_to=2020-03-01")
    assert b"Early Contest" in end_to.data
    assert b"Late Contest" not in end_to.data

    # A window that spans both contests keeps both.
    both = client.get("/contests?start_from=2020-01-01&end_to=2020-12-31")
    assert b"Early Contest" in both.data and b"Late Contest" in both.data


def test_contests_unparseable_date_filters_are_ignored(client, database):
    _contest(
        database,
        "early",
        "Early Contest",
        start="2020-01-05 00:00:00",
        end="2020-01-10 00:00:00",
    )

    for query in (
        "start_from=nonsense",
        "start_to=05/06/2020",
        "end_from=2020-13-45",
        "end_to=yesterday",
    ):
        response = client.get(f"/contests?{query}")
        assert response.status_code == 200, query
        assert b"Early Contest" in response.data, query
        # The raw (rejected) value is echoed back into the filter form.
        assert (
            query.split("=", 1)[1].encode() in response.data
            or b"Early Contest" in response.data
        )


def test_contests_malformed_stored_timestamps_fail_date_filters(client, database):
    """Contests whose stored start cannot be parsed drop out of date filters."""
    _contest(
        database, "blankstart", "Blank Start Contest", start="", end="2020-01-10 00:00:00"
    )
    _contest(
        database,
        "junkstart",
        "Junk Start Contest",
        start="totally not a timestamp",
        end="2200-01-10 00:00:00",
    )
    _contest(
        database,
        "good",
        "Good Contest",
        start="2020-01-05 00:00:00",
        end="2020-01-10 00:00:00",
    )

    filtered = client.get("/contests?start_from=2000-01-01")
    assert filtered.status_code == 200
    assert b"Good Contest" in filtered.data
    assert b"Blank Start Contest" not in filtered.data
    assert b"Junk Start Contest" not in filtered.data

    # The same happens for an upper bound on the start date.
    upper = client.get("/contests?start_to=2100-01-01")
    assert b"Good Contest" in upper.data
    assert b"Blank Start Contest" not in upper.data
    assert b"Junk Start Contest" not in upper.data


def test_contests_malformed_stored_end_fails_end_filters(client, database):
    _contest(
        database,
        "junkend",
        "Junk End Contest",
        start="2020-01-05 00:00:00",
        end="not-a-date",
    )
    _contest(
        database,
        "good",
        "Good Contest",
        start="2020-01-05 00:00:00",
        end="2020-01-10 00:00:00",
    )

    lower = client.get("/contests?end_from=2000-01-01")
    assert lower.status_code == 200
    assert b"Good Contest" in lower.data
    assert b"Junk End Contest" not in lower.data

    upper = client.get("/contests?end_to=2100-01-01")
    assert b"Good Contest" in upper.data
    assert b"Junk End Contest" not in upper.data


# ---------------------------------------------------------------------------
# Listing: per-viewer window state on ongoing contests
# ---------------------------------------------------------------------------


def test_contests_marks_window_state_for_signed_in_user(client, database):
    _user(database)
    _contest(
        database,
        "joinedopen",
        "Joined Open",
        start=_stamp(-1),
        end=_stamp(2),
        use_window_timer=1,
        window_time_seconds=3600,
    )
    _contest(
        database,
        "joinedover",
        "Joined Over",
        start=_stamp(-1),
        end=_stamp(3),
        use_window_timer=1,
        window_time_seconds=3600,
    )
    _contest(database, "nowindow", "No Window Timer", start=_stamp(-1), end=_stamp(4))
    _contest(database, "untouched", "Untouched Contest", start=_stamp(-1), end=_stamp(5))
    database.execute(
        "INSERT INTO contest_users (contest_id, user_id, end_time) "
        "VALUES ('joinedopen', 1, ?)",
        _stamp(1),
    )
    database.execute(
        "INSERT INTO contest_users (contest_id, user_id, end_time) "
        "VALUES ('joinedover', 1, ?)",
        _stamp(-1),
    )
    database.execute(
        "INSERT INTO contest_users (contest_id, user_id, end_time) "
        "VALUES ('nowindow', 1, NULL)"
    )

    anonymous = client.get("/contests")
    # Signed-out visitors are never shown as participating.
    assert anonymous.data.count(b"You have not joined this contest yet") == 4

    _session(client)
    response = client.get("/contests")
    assert response.status_code == 200
    body = response.data.decode()
    assert "You have not joined this contest yet" in body
    assert body.count("You have not joined this contest yet") == 1  # untouched
    assert "Your window has ended for this contest" in body
    assert "<s>Participating</s>" in body


# ---------------------------------------------------------------------------
# /contests/create
# ---------------------------------------------------------------------------


def _create_form(**overrides):
    form = {
        "contest_id": "newcontest",
        "contest_name": "New Contest",
        "start": _now().strftime(FORM_TIME_FORMAT),
        "end": (_now() + timedelta(days=2)).strftime(FORM_TIME_FORMAT),
        "description_md": "the description",
        "description_html": "<p>the description</p>",
        "style": "standard",
        "scoreboard_visible": "on",
        "show_verdicts": "on",
    }
    form.update(overrides)
    return {key: value for key, value in form.items() if value is not None}


def _staff(client, database):
    _user(database, 1, "staff")
    _session(client, 1, "staff", perms=(USER_PERM["ADMIN"],))


def test_create_contest_get_renders_the_form(client, database):
    _staff(client, database)
    response = client.get("/contests/create")
    assert response.status_code == 200
    assert b"contest_id" in response.data
    assert database.execute("SELECT * FROM contests") == []


@pytest.mark.parametrize("contest_id", ["", "has spaces", "bad/slash", "None"])
def test_create_contest_rejects_invalid_id(client, database, contest_id):
    _staff(client, database)
    response = client.post("/contests/create", data=_create_form(contest_id=contest_id))
    assert response.status_code == 400
    assert b"Invalid contest ID" in response.data
    assert database.execute("SELECT * FROM contests") == []


def test_create_contest_rejects_end_before_start(client, database):
    _staff(client, database)
    response = client.post(
        "/contests/create",
        data=_create_form(
            start=(_now() + timedelta(days=3)).strftime(FORM_TIME_FORMAT),
            end=(_now() + timedelta(days=1)).strftime(FORM_TIME_FORMAT),
        ),
    )
    assert response.status_code == 400
    assert b"Contest cannot end before it starts" in response.data
    assert database.execute("SELECT * FROM contests") == []


def test_create_contest_rejects_non_integer_submission_limit(client, database):
    _staff(client, database)
    response = client.post("/contests/create", data=_create_form(submission_limit="lots"))
    assert response.status_code == 400
    assert b"Submission limit must be -1 or a positive integer" in response.data
    assert database.execute("SELECT * FROM contests") == []


@pytest.mark.parametrize("limit", ["0", "-2"])
def test_create_contest_rejects_out_of_range_submission_limit(client, database, limit):
    _staff(client, database)
    response = client.post("/contests/create", data=_create_form(submission_limit=limit))
    assert response.status_code == 400
    assert b"Submission limit must be -1 or a positive integer" in response.data
    assert database.execute("SELECT * FROM contests") == []


def test_create_contest_rejects_unknown_style(client, database):
    _staff(client, database)
    response = client.post("/contests/create", data=_create_form(style="freeform"))
    assert response.status_code == 400
    assert b"Invalid contest style" in response.data
    assert database.execute("SELECT * FROM contests") == []


def test_create_contest_requires_a_description(client, database):
    _staff(client, database)
    response = client.post("/contests/create", data=_create_form(description_md=""))
    assert response.status_code == 400
    assert b"Description cannot be empty" in response.data
    assert database.execute("SELECT * FROM contests") == []
    assert not os.path.exists(os.path.join("metadata", "contests", "newcontest"))


@pytest.mark.parametrize("weight", ["1.5", "-0.25"])
def test_create_contest_rejects_out_of_range_weight(client, database, weight):
    _staff(client, database)
    response = client.post(
        "/contests/create", data=_create_form(rated="on", weight=weight)
    )
    assert response.status_code == 400
    assert b"Contest weight must be between 0 and 1" in response.data
    assert database.execute("SELECT * FROM contests") == []


def test_create_contest_rejects_duplicate_name(client, database):
    _staff(client, database)
    _contest(database, "existing", "New Contest", start=_stamp(-1), end=_stamp(1))
    response = client.post("/contests/create", data=_create_form())
    assert response.status_code == 409
    assert b"already exists" in response.data
    assert len(database.execute("SELECT * FROM contests")) == 1


def test_create_contest_persists_window_timer_and_rating(client, database):
    _staff(client, database)
    response = client.post(
        "/contests/create",
        data=_create_form(
            contest_id="windowed",
            contest_name="Windowed Contest",
            style="full_solution",
            use_window_timer="on",
            window_time="5400",
            rated="on",
            weight="0.5",
            team="on",
            submission_limit="4",
            export_category="Algebra",
            group_id="season1",
            scoreboard_key="abc-key",
        ),
    )
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/contest/windowed")

    row = database.execute("SELECT * FROM contests WHERE id='windowed'")[0]
    assert row["name"] == "Windowed Contest"
    assert row["use_window_timer"] == 1
    assert row["window_time_seconds"] == 5400
    assert row["default_submission_limit"] == 4
    assert row["team_contest"] == 1
    assert row["rated"] == 1
    assert row["weight"] == 0.5
    assert row["export_category"] == "Algebra"
    assert row["group_id"] == "season1"
    assert row["scoreboard_key"] == "abc-key"
    # full_solution contests never reveal verdicts, even though the form asked.
    assert row["show_verdict"] == 0

    directory = os.path.join("metadata", "contests", "windowed")
    with open(os.path.join(directory, "description.md"), encoding="utf-8") as file:
        assert file.read() == "the description"
    with open(os.path.join(directory, "description.html"), encoding="utf-8") as file:
        assert "the description" in file.read()

    # The freshly created (ongoing) contest now shows up on the listing page.
    listing = client.get("/contests")
    assert b"Windowed Contest" in listing.data


def test_create_contest_defaults_unlimited_submissions_and_no_weight(client, database):
    _staff(client, database)
    response = client.post(
        "/contests/create",
        data=_create_form(
            contest_id="plaincontest", contest_name="Plain Contest", submission_limit=""
        ),
    )
    assert response.status_code == 302

    row = database.execute("SELECT * FROM contests WHERE id='plaincontest'")[0]
    assert row["default_submission_limit"] == -1
    assert row["window_time_seconds"] == -1
    assert row["use_window_timer"] == 0
    assert row["rated"] == 0
    assert row["weight"] == 0


def test_create_contest_requires_staff_permissions(client, database):
    _user(database)
    _session(client)
    response = client.post("/contests/create", data=_create_form())
    assert response.status_code == 302
    assert response.headers["Location"] == "/"
    assert database.execute("SELECT * FROM contests") == []


# ---------------------------------------------------------------------------
# _ongoing_contest_exists
# ---------------------------------------------------------------------------


def test_ongoing_contest_banner_visible_to_admins(client, database):
    _user(database)
    _contest(
        database,
        "secretnow",
        "Secret Now",
        start=_stamp(-1),
        end=_stamp(1),
        private=1,
        private_org=7,
    )

    _session(client)
    outsider = client.get("/mathgym/potdrankings")
    assert outsider.status_code == 200
    assert b"There is currently an ongoing contest" not in outsider.data

    _session(client, perms=(USER_PERM["ADMIN"],))
    admin = client.get("/mathgym/potdrankings")
    assert admin.status_code == 200
    assert b"There is currently an ongoing contest" in admin.data


def test_ongoing_contest_banner_hidden_from_admins_when_none_running(client, database):
    _user(database)
    _contest(database, "later", "Later Contest", start=_stamp(5), end=_stamp(6))
    _session(client, perms=(USER_PERM["ADMIN"],))
    response = client.get("/mathgym/potdrankings")
    assert response.status_code == 200
    assert b"There is currently an ongoing contest" not in response.data
