"""Self-service contest sign-up, the replacement for the Google Form.

Covers the two rules that make the flow trustworthy: everyone's details are
their own, and confirming a team is what approves it to compete.
"""

import contest_promo
import pytest
from application import db
from services import registration

PW_HASH = ("pbkdf2:sha256:150000$XoLKRd3I$2dbdacb6a37de2168298e419c6c54e768d2"
           "42aee475aadf1fa9e6c30aa02997f")  # 'CTFOJadmin'

CONTEST = "summer2026"

FORM = {
    "full_name": "Ada Lovelace",
    "school": "Analytical High",
    "grade": "11",
    "country": "UK",
    "prize_email": "ada@example.test",
    "discord_handle": "ada#0001",
    "heard_from": "Discord",
}


@pytest.fixture(autouse=True)
def active_promotion(monkeypatch, database):
    """These tests exercise an explicitly enabled promotion."""
    monkeypatch.setattr(contest_promo, "ENABLED", True)


def _user(database, user_id, username, admin=0):
    database.execute(
        "INSERT INTO users (id, username, password, email, verified, admin) "
        "VALUES (?, ?, ?, ?, 1, ?)",
        user_id, username, PW_HASH, f"{username}@example.test", admin)


def _login(client, username="u1"):
    client.post("/login", data={"username": username, "password": "CTFOJadmin"})


def _team(database, team_id, captain_id, name="Alpha"):
    database.execute(
        "INSERT INTO teams (id, name, normalized_name, captain_user_id, "
        "created_by_user_id) VALUES (?, ?, ?, ?, ?)",
        team_id, name, name.lower(), captain_id, captain_id)


def _member(database, team_id, user_id, role, added_by=1):
    database.execute(
        "INSERT INTO team_memberships (team_id, user_id, role, status, "
        "added_by_user_id) VALUES (?, ?, ?, 'active', ?)",
        team_id, user_id, role, added_by)


# ---------------------------------------------------------------------------
# Individual registration
# ---------------------------------------------------------------------------
def test_a_person_registers_themselves(client, database):
    _user(database, 1, "u1")
    _login(client)
    resp = client.post("/summer/register", data=FORM, follow_redirects=True)
    assert resp.status_code == 200
    entry = registration.registration_for(db, CONTEST, 1)
    assert entry["full_name"] == "Ada Lovelace"
    assert entry["discord_handle"] == "ada#0001"
    assert entry["school"] == "Analytical High"


def test_registering_again_updates_rather_than_duplicating(client, database):
    _user(database, 1, "u1")
    _login(client)
    client.post("/summer/register", data=FORM, follow_redirects=True)
    client.post("/summer/register",
                data=dict(FORM, school="Difference Engine School"),
                follow_redirects=True)
    rows = database.execute(
        "SELECT * FROM contest_registrations WHERE contest_id=? AND user_id=1",
        CONTEST)
    assert len(rows) == 1
    assert rows[0]["school"] == "Difference Engine School"


def test_a_name_is_required(client, database):
    _user(database, 1, "u1")
    _login(client)
    client.post("/summer/register", data=dict(FORM, full_name="  "),
                follow_redirects=True)
    assert registration.registration_for(db, CONTEST, 1) is None


def test_registration_requires_an_account(client):
    resp = client.get("/summer/register")
    assert resp.status_code == 302


def test_blank_optional_answers_are_stored_as_null(client, database):
    _user(database, 1, "u1")
    _login(client)
    client.post("/summer/register", data={"full_name": "Solo Entrant"},
                follow_redirects=True)
    entry = registration.registration_for(db, CONTEST, 1)
    assert entry["school"] is None and entry["prize_email"] is None


# ---------------------------------------------------------------------------
# Team registration
# ---------------------------------------------------------------------------
def test_captain_confirms_the_team(client, database):
    _user(database, 1, "u1")
    _user(database, 2, "u2")
    _team(database, 10, 1)
    _member(database, 10, 1, "captain")
    _member(database, 10, 2, "member")
    _login(client)
    client.post("/summer/register", data=FORM, follow_redirects=True)
    client.post("/summer/register/team", follow_redirects=True)
    assert registration.team_registration(db, CONTEST, 10) is not None


def test_a_captain_must_register_themselves_before_confirming(database):
    _user(database, 1, "u1")
    _team(database, 10, 1)
    _member(database, 10, 1, "captain")
    with pytest.raises(registration.RegistrationError):
        registration.register_team(db, CONTEST, 10, 1)
    assert registration.team_registration(db, CONTEST, 10) is None


def test_a_plain_member_cannot_confirm_the_team(client, database):
    _user(database, 1, "u1")
    _user(database, 2, "u2")
    _team(database, 10, 1)
    _member(database, 10, 1, "captain")
    _member(database, 10, 2, "member")
    _login(client, "u2")
    client.post("/summer/register", data=FORM, follow_redirects=True)
    client.post("/summer/register/team", follow_redirects=True)
    assert registration.team_registration(db, CONTEST, 10) is None


def test_confirming_twice_does_not_duplicate_the_entry(database):
    _user(database, 1, "u1")
    _team(database, 10, 1)
    _member(database, 10, 1, "captain")
    registration.register_user(db, CONTEST, 1, FORM)
    registration.register_team(db, CONTEST, 10, 1)
    registration.register_team(db, CONTEST, 10, 1)
    rows = database.execute(
        "SELECT * FROM contest_team_registrations WHERE contest_id=?", CONTEST)
    assert len(rows) == 1


def test_team_readiness_reports_who_still_has_to_register(database):
    _user(database, 1, "u1")
    _user(database, 2, "u2")
    _team(database, 10, 1)
    _member(database, 10, 1, "captain")
    _member(database, 10, 2, "member")
    registration.register_user(db, CONTEST, 1, FORM)
    readiness = registration.team_readiness(db, CONTEST, 10)
    assert [m["username"] for m in readiness["registered"]] == ["u1"]
    assert [m["username"] for m in readiness["missing"]] == ["u2"]


def test_confirming_approves_the_team_when_the_tournament_exists(database):
    """Registration is meant to remove the manual admin approval step."""
    _user(database, 1, "u1")
    _team(database, 10, 1)
    _member(database, 10, 1, "captain")
    database.execute(
        "INSERT INTO tournaments (id, name) VALUES (5, 'Summer')")
    database.execute(
        "INSERT INTO tournament_contests (tournament_id, contest_id) "
        "VALUES (5, ?)", CONTEST)
    registration.register_user(db, CONTEST, 1, FORM)
    assert registration.register_team(db, CONTEST, 10, 1) == "approved"
    linked = database.execute(
        "SELECT * FROM tournament_teams WHERE tournament_id=5 AND team_id=10")
    assert len(linked) == 1


def test_teams_confirmed_before_the_tournament_existed_are_linked_later(database):
    _user(database, 1, "u1")
    _team(database, 10, 1)
    _member(database, 10, 1, "captain")
    registration.register_user(db, CONTEST, 1, FORM)
    # No tournament yet: the confirmation is recorded but cannot be approved.
    assert registration.register_team(db, CONTEST, 10, 1) == "recorded"
    assert registration.link_pending_teams(db, CONTEST) == 0

    database.execute("INSERT INTO tournaments (id, name) VALUES (5, 'Summer')")
    database.execute(
        "INSERT INTO tournament_contests (tournament_id, contest_id) "
        "VALUES (5, ?)", CONTEST)
    assert registration.link_pending_teams(db, CONTEST) == 1
    assert registration.link_pending_teams(db, CONTEST) == 0  # idempotent


# ---------------------------------------------------------------------------
# Admin view
# ---------------------------------------------------------------------------
def test_admin_sees_registrations_and_can_export_them(client, database):
    _user(database, 1, "admin1", admin=1)
    database.execute("INSERT INTO user_perms (user_id, perm_id) VALUES (1, 0)")
    _login(client, "admin1")
    registration.register_user(db, CONTEST, 1, FORM)

    page = client.get("/admin/registrations")
    assert page.status_code == 200
    assert b"Ada Lovelace" in page.data

    csv = client.get("/admin/registrations?format=csv")
    assert csv.status_code == 200
    assert csv.mimetype == "text/csv"
    body = csv.data.decode("utf-8")
    assert "full_name" in body.splitlines()[0]
    assert "Ada Lovelace" in body


def test_registrations_are_admin_only(client, database):
    _user(database, 1, "u1")
    _login(client)
    assert client.get("/admin/registrations").status_code in (302, 403)


def test_a_value_containing_a_comma_is_quoted_in_the_export(client, database):
    _user(database, 1, "admin1", admin=1)
    database.execute("INSERT INTO user_perms (user_id, perm_id) VALUES (1, 0)")
    _login(client, "admin1")
    registration.register_user(
        db, CONTEST, 1, dict(FORM, school="St Mary, Redcliffe"))
    body = client.get("/admin/registrations?format=csv").data.decode("utf-8")
    assert '"St Mary, Redcliffe"' in body


def test_the_promo_config_names_a_contest_to_file_registrations_under():
    assert contest_promo.PROMO["contest_id"]


# ---------------------------------------------------------------------------
# The team card must render real data
#
# layout.html does {% set team = namespace(flag=false) %} at top level, which
# shadows a context variable called `team` in every child template. The page
# passed `team=` and so rendered a Namespace: no team name, and role never
# matched 'captain', so a captain was shown the member text and never got the
# Confirm button. These pin the rendered output rather than the route's locals,
# which is the only place that bug was visible.
# ---------------------------------------------------------------------------
def _team_block(client):
    body = client.get("/summer/register").data.decode("utf-8", errors="replace")
    start = body.find("Your team")
    return body[start:start + 2000]


def test_the_team_card_shows_the_team_name(client, database):
    _user(database, 1, "u1")
    _team(database, 10, 1, name="Team Rocket")
    _member(database, 10, 1, "captain")
    _login(client)
    assert "Team Rocket" in _team_block(client)


def test_a_captain_is_offered_the_confirm_button(client, database):
    _user(database, 1, "u1")
    _team(database, 10, 1)
    _member(database, 10, 1, "captain")
    _login(client)
    block = _team_block(client)
    assert "Confirm team entry" in block
    assert "Your captain confirms" not in block


def test_a_member_is_told_to_wait_for_the_captain(client, database):
    _user(database, 1, "u1")
    _user(database, 2, "u2")
    _team(database, 10, 1)
    _member(database, 10, 1, "captain")
    _member(database, 10, 2, "member")
    _login(client, "u2")
    block = _team_block(client)
    assert "Your captain confirms" in block
    assert "Confirm team entry" not in block


def test_solo_entry_is_still_explained(client, database):
    _user(database, 1, "u1")
    _login(client)
    block = _team_block(client)
    assert "Competing on your own is fine" in block


def test_team_setup_happens_on_the_contest_page(client, database):
    """The forms live here, not just a link to /teams."""
    _user(database, 1, "u1")
    _login(client)
    block = _team_block(client)
    assert 'name="name"' in block   # create a team
    assert 'name="code"' in block   # join with a code


def test_creating_a_team_returns_to_the_contest_page(client, database):
    _user(database, 1, "u1")
    _login(client)
    resp = client.post("/teams", data={"name": "Team Rocket",
                                       "next": "/summer/register"})
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/summer/register")
    assert database.execute("SELECT name FROM teams")[0]["name"] == "Team Rocket"


def test_a_hostile_return_target_is_ignored(client, database):
    """`next` must never carry someone off-site."""
    _user(database, 1, "u1")
    _login(client)
    resp = client.post("/teams", data={"name": "Team Rocket",
                                       "next": "//evil.example.com/x"})
    assert resp.status_code == 302
    assert "evil.example.com" not in resp.headers["Location"]
    # Falls back to the teams dashboard (Flask renders it with a trailing slash).
    assert resp.headers["Location"].rstrip("/").endswith("/teams")
