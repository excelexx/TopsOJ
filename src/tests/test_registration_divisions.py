"""Junior/Open divisions, decided from the grades people give at registration.

A team is Junior only when EVERY member is grade 10 or below. The rule has to
fail closed: an unregistered or unreadable teammate leaves the team in Open,
because the division picks which prize category a team competes for and
claiming Junior wrongly costs someone else a prize.
"""

import pytest
import contest_promo
from services import registration

PW_HASH = ("pbkdf2:sha256:150000$XoLKRd3I$2dbdacb6a37de2168298e419c6c54e768d2"
           "42aee475aadf1fa9e6c30aa02997f")  # 'CTFOJadmin'

CONTEST = "summer2026"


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


def _member(database, team_id, user_id, role="member"):
    database.execute(
        "INSERT INTO team_memberships (team_id, user_id, role, status, "
        "added_by_user_id) VALUES (?, ?, ?, 'active', 1)",
        team_id, user_id, role)


def _register(database, user_id, grade):
    database.execute(
        "INSERT INTO contest_registrations (contest_id, user_id, full_name, "
        "grade) VALUES (?, ?, ?, ?)",
        CONTEST, user_id, f"User {user_id}", grade)


# ---------------------------------------------------------------------------
# Reading a grade
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("text,expected", [
    ("Grade 9", 9),
    ("Grade 10", 10),
    ("Grade 6 or below", 6),
    ("11", 11),          # written before the field became a dropdown
    ("10th", 10),
    ("year 8", 8),
    ("University or above", None),
    ("Other / not in school", None),
    ("", None),
    (None, None),
])
def test_parse_grade(text, expected):
    assert registration.parse_grade(text) == expected


def test_a_graduation_year_is_not_read_as_a_grade():
    """"Class of 2028" must not become grade 2 or grade 8."""
    assert registration.parse_grade("Class of 2028") is None
    assert registration.parse_grade("2026") is None


def test_school_year_words_are_left_unread():
    """"junior" is grade 11 in high school but 7-9 at a junior high."""
    assert registration.parse_grade("sophomore") is None
    assert registration.parse_grade("junior") is None


def test_older_free_text_maps_onto_a_dropdown_answer():
    assert registration.grade_label("11") == "Grade 11"
    assert registration.grade_label("5") == "Grade 6 or below"
    assert registration.grade_label("Class of 2028") == ""


def test_saving_normalizes_the_grade():
    values = registration.validate({"full_name": "Ada", "grade": "9"})
    assert values["grade"] == "Grade 9"


def test_saving_rejects_a_grade_that_cannot_be_classified():
    with pytest.raises(registration.RegistrationError):
        registration.validate({"full_name": "Ada", "grade": "whenever"})


# ---------------------------------------------------------------------------
# Deciding a division
# ---------------------------------------------------------------------------
def test_a_team_all_in_grade_10_or_below_is_junior(database):
    from application import db

    for uid, grade in ((1, "Grade 9"), (2, "Grade 10"), (3, "Grade 6 or below")):
        _user(database, uid, f"u{uid}")
        _register(database, uid, grade)
    _team(database, 7, 1)
    for uid in (1, 2, 3):
        _member(database, 7, uid)

    result = registration.team_division(db, CONTEST, 7)
    assert result["is_junior"] is True
    assert result["division"] == "junior"
    assert result["above"] == []
    assert result["unknown"] == []


def test_one_member_above_grade_10_puts_the_whole_team_in_open(database):
    from application import db

    for uid, grade in ((1, "Grade 9"), (2, "Grade 11")):
        _user(database, uid, f"u{uid}")
        _register(database, uid, grade)
    _team(database, 7, 1)
    _member(database, 7, 1)
    _member(database, 7, 2)

    result = registration.team_division(db, CONTEST, 7)
    assert result["is_junior"] is False
    assert result["division"] == "open"
    assert result["above"] == [2]


def test_an_unregistered_member_leaves_the_team_in_open(database):
    """Fails closed: no grade means no Junior claim, not an assumed one."""
    from application import db

    _user(database, 1, "u1")
    _user(database, 2, "u2")
    _register(database, 1, "Grade 8")
    _team(database, 7, 1)
    _member(database, 7, 1)
    _member(database, 7, 2)

    result = registration.team_division(db, CONTEST, 7)
    assert result["is_junior"] is False
    assert result["unknown"] == [2]


def test_a_blank_grade_leaves_the_team_in_open(database):
    from application import db

    _user(database, 1, "u1")
    _register(database, 1, None)
    _team(database, 7, 1)
    _member(database, 7, 1)

    assert registration.team_division(db, CONTEST, 7)["is_junior"] is False


def test_someone_entering_alone_is_judged_on_their_own_grade(database):
    from application import db

    _user(database, 1, "u1")
    _register(database, 1, "Grade 7")
    assert registration.division_for(db, CONTEST, [1])["is_junior"] is True

    _user(database, 2, "u2")
    _register(database, 2, "Grade 12")
    assert registration.division_for(db, CONTEST, [2])["is_junior"] is False


def test_no_people_is_not_junior(database):
    from application import db

    assert registration.division_for(db, CONTEST, [])["is_junior"] is False


def test_divisions_by_user_covers_teams_and_solo_entrants(database):
    from application import db

    for uid, grade in ((1, "Grade 9"), (2, "Grade 10"), (3, "Grade 12")):
        _user(database, uid, f"u{uid}")
        _register(database, uid, grade)
    _team(database, 7, 1)
    _member(database, 7, 1)
    _member(database, 7, 2)

    result = registration.divisions_by_user(db, CONTEST)
    assert result[1] == "junior"
    assert result[2] == "junior"
    assert result[3] == "open"     # solo, grade 12


# ---------------------------------------------------------------------------
# What a competitor sees
# ---------------------------------------------------------------------------
def test_the_registration_page_offers_the_grade_list(client, database):
    _user(database, 1, "u1")
    _login(client)
    body = client.get("/summer/register").data.decode()
    assert "<select" in body
    for label, _ in registration.GRADE_CHOICES:
        assert label in body


def test_the_registration_page_names_the_division(client, database):
    _user(database, 1, "u1")
    _login(client)
    _register(database, 1, "Grade 9")
    body = client.get("/summer/register").data.decode()
    assert "Junior division" in body


def test_the_registration_page_says_open_when_a_grade_is_missing(
        client, database):
    _user(database, 1, "u1")
    _login(client)
    body = client.get("/summer/register").data.decode()
    assert "Open division" in body


def test_registering_through_the_form_files_a_canonical_grade(
        client, database):
    _user(database, 1, "u1")
    _login(client)
    client.post("/summer/register",
                data={"full_name": "Ada", "grade": "Grade 10"},
                follow_redirects=True)

    from application import db
    entry = registration.registration_for(db, CONTEST, 1)
    assert entry["grade"] == "Grade 10"
    assert registration.division_for(db, CONTEST, [1])["is_junior"] is True


def test_the_admin_export_carries_the_division(client, database):
    """Prizes are split by category, so the export has to say which."""
    _user(database, 1, "admin1", admin=1)
    database.execute("INSERT INTO user_perms (user_id, perm_id) VALUES (1, 0)")
    _login(client, "admin1")
    _register(database, 1, "Grade 9")

    page = client.get("/admin/registrations")
    assert page.status_code == 200
    assert b"Division" in page.data
    assert b"Junior" in page.data

    body = client.get("/admin/registrations?format=csv").data.decode()
    assert "division" in body.splitlines()[0]
    assert "junior" in body
