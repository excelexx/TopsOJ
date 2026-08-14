"""In-app team notifications.

Team events are delivered on the Teams page rather than by email: production
SMTP is unreliable, and roster building is exactly the flow that must not depend
on it. An invited member who never receives mail has no way to learn they were
invited.
"""

from services.notifications import mark_read, record, unread_count, unread_for


PW_HASH = (
    "pbkdf2:sha256:150000$XoLKRd3I$2dbdacb6a37de2168298e419c6c54e768d2"
    "42aee475aadf1fa9e6c30aa02997f"
)  # 'CTFOJadmin'


def _seed(database, user_id, username):
    database.execute(
        "INSERT INTO users (id, username, password, email, verified) "
        "VALUES (?, ?, ?, ?, 1)",
        user_id,
        username,
        PW_HASH,
        f"{username}@e.com",
    )


def test_record_stores_an_unread_notification(database):
    assert record(database, 1, 7, "invitation.created", "Invited", "Join us") is True
    row = database.execute("SELECT * FROM user_notifications")[0]
    assert (row["user_id"], row["team_id"], row["event"]) == (1, 7, "invitation.created")
    assert row["read_at"] is None
    assert row["created_at"]


def test_record_rejects_incomplete_input(database):
    assert record(database, None, 7, "e", "s", "m") is False
    assert record(database, 1, 7, "", "s", "m") is False
    assert database.execute("SELECT COUNT(*) AS n FROM user_notifications")[0]["n"] == 0


def test_record_tolerates_a_missing_team_and_blank_text(database):
    """Not every event belongs to a team, and a blank body is not a failure."""
    assert record(database, 1, None, "account.event", None, None) is True
    row = database.execute("SELECT * FROM user_notifications")[0]
    assert row["team_id"] is None
    assert row["subject"] == "" and row["message"] == ""


def test_unread_returns_newest_first_and_only_for_that_user(database):
    record(database, 1, 7, "a", "first", "m")
    record(database, 1, 7, "b", "second", "m")
    record(database, 2, 7, "c", "other user", "m")

    rows = unread_for(database, 1)

    assert [r["subject"] for r in rows] == ["second", "first"]
    assert unread_count(database, 1) == 2
    assert unread_count(database, 2) == 1


def test_unread_is_bounded(database):
    for index in range(5):
        record(database, 1, 7, "e", f"s{index}", "m")

    assert len(unread_for(database, 1, limit=3)) == 3


def test_marking_read_removes_them_from_unread(database):
    record(database, 1, 7, "a", "first", "m")
    record(database, 1, 7, "b", "second", "m")

    assert mark_read(database, 1) == 2
    assert unread_for(database, 1) == []
    assert unread_count(database, 1) == 0


def test_marking_specific_ids_leaves_the_rest_unread(database):
    record(database, 1, 7, "a", "first", "m")
    record(database, 1, 7, "b", "second", "m")
    first = unread_for(database, 1)[-1]["id"]

    mark_read(database, 1, [first])

    assert [r["subject"] for r in unread_for(database, 1)] == ["second"]


def test_marking_read_cannot_cross_accounts(database):
    """The id list comes from a request, so it must be scoped to the caller."""
    record(database, 2, 7, "a", "theirs", "m")
    victim = unread_for(database, 2)[0]["id"]

    assert mark_read(database, 1, [victim]) == 0
    assert unread_count(database, 2) == 1


def test_empty_inputs_are_no_ops(database):
    assert unread_for(database, None) == []
    assert unread_count(database, None) == 0
    assert mark_read(database, None) == 0
    assert mark_read(database, 1, []) == 0


def test_teams_page_shows_then_clears_notifications(client, database):
    """The page is the delivery channel, so reading it marks events seen."""
    _seed(database, 1, "captain")
    client.post('/login', data={'username': 'captain', 'password': 'CTFOJadmin'})
    record(
        database,
        1,
        None,
        "invitation.created",
        "You were invited to Coefficient",
        "Open Teams to accept.",
    )

    first = client.get("/teams/").data.decode()
    second = client.get("/teams/").data.decode()

    assert "You were invited to Coefficient" in first
    assert "You were invited to Coefficient" not in second
