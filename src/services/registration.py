"""Self-service contest sign-up, replacing the Google Form.

Two rows make up an entry:

  * ``contest_registrations`` -- one per person, holding what the form used to
    ask (name, school, grade, country, prize contact, Discord handle). Solo
    entrants need nothing else.
  * ``contest_team_registrations`` -- the captain confirming the team is
    competing, once, on behalf of the roster.

Everyone registers themselves so the details belong to the person who gave
them, and a captain cannot enter stale information for a teammate. The captain
then confirms the team.

Approval
--------
Confirming a team also links it to the tournament that owns the contest
(``tournament_teams``), which is what ``services.tournament_entries`` reads to
decide whether a team may play. Without that link registration would record
intent and an administrator would still have to approve every team by hand --
which is the manual step this is meant to remove. When the contest has no
tournament yet the confirmation is still recorded, and ``link_pending_teams``
performs the linking once the tournament exists.
"""

FIELDS = ("full_name", "school", "grade", "country", "prize_email",
          "discord_handle", "heard_from")

REQUIRED = ("full_name",)

# Kept in step with the roster limit teams are built against.
TEAM_LIMIT = 4


class RegistrationError(Exception):
    """A registration the user can fix by changing what they submitted."""


def _clean(form):
    """Trim the submitted answers, dropping empties to NULL."""
    values = {}
    for field in FIELDS:
        raw = (form.get(field) or "").strip()
        values[field] = raw or None
    return values


def validate(values):
    missing = [f for f in REQUIRED if not values.get(f)]
    if missing:
        raise RegistrationError("Please give your full name.")
    if len(values["full_name"]) > 120:
        raise RegistrationError("That name is too long.")
    email = values.get("prize_email")
    if email and ("@" not in email or len(email) > 190):
        raise RegistrationError("That prize contact email does not look right.")
    return values


def registration_for(db, contest_id, user_id):
    """This user's registration for the contest, or None."""
    rows = db.execute(
        "SELECT * FROM contest_registrations WHERE contest_id=? AND user_id=?",
        contest_id, user_id)
    return rows[0] if rows else None


def register_user(db, contest_id, user_id, form):
    """Create or update one person's registration. Idempotent by design.

    Re-submitting updates the answers rather than erroring, so someone who
    changes school or mistypes an email can just fill the form in again.
    """
    values = validate(_clean(form))
    existing = registration_for(db, contest_id, user_id)
    if existing:
        db.execute(
            "UPDATE contest_registrations SET full_name=?, school=?, grade=?, "
            "country=?, prize_email=?, discord_handle=?, heard_from=?, "
            "updated_at=datetime('now') WHERE contest_id=? AND user_id=?",
            values["full_name"], values["school"], values["grade"],
            values["country"], values["prize_email"], values["discord_handle"],
            values["heard_from"], contest_id, user_id)
        return "updated"
    db.execute(
        "INSERT INTO contest_registrations "
        "(contest_id, user_id, full_name, school, grade, country, prize_email, "
        "discord_handle, heard_from) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        contest_id, user_id, values["full_name"], values["school"],
        values["grade"], values["country"], values["prize_email"],
        values["discord_handle"], values["heard_from"])
    return "created"


def team_registration(db, contest_id, team_id):
    rows = db.execute(
        "SELECT * FROM contest_team_registrations WHERE contest_id=? AND team_id=?",
        contest_id, team_id)
    return rows[0] if rows else None


def active_members(db, team_id):
    return db.execute(
        "SELECT m.user_id, m.role, u.username FROM team_memberships m "
        "JOIN users u ON u.id = m.user_id "
        "WHERE m.team_id=? AND m.status='active' ORDER BY m.role, u.username",
        team_id)


def active_team_for(db, user_id):
    """The user's one active team, with their role, or None.

    A user has at most one active membership (enforced by the partial unique
    index uq_active_team_per_user), so this is unambiguous.
    """
    rows = db.execute(
        "SELECT t.id, t.name, t.status, m.role FROM team_memberships m "
        "JOIN teams t ON t.id = m.team_id "
        "WHERE m.user_id=? AND m.status='active' LIMIT 1",
        user_id)
    return rows[0] if rows else None


def team_readiness(db, contest_id, team_id):
    """Who on the roster has registered, and who still has not."""
    members = active_members(db, team_id)
    registered = {
        row["user_id"] for row in db.execute(
            "SELECT user_id FROM contest_registrations WHERE contest_id=?",
            contest_id)
    }
    done = [m for m in members if m["user_id"] in registered]
    todo = [m for m in members if m["user_id"] not in registered]
    return {"members": members, "registered": done, "missing": todo}


def _tournament_for(db, contest_id):
    rows = db.execute(
        "SELECT tournament_id FROM tournament_contests WHERE contest_id=? LIMIT 1",
        contest_id)
    return rows[0]["tournament_id"] if rows else None


def _link_team_to_tournament(db, tournament_id, team_id):
    """Approve the team for the tournament, without duplicating the link."""
    existing = db.execute(
        "SELECT id FROM tournament_teams WHERE tournament_id=? AND team_id=?",
        tournament_id, team_id)
    if existing:
        return False
    db.execute(
        "INSERT INTO tournament_teams (tournament_id, team_id) VALUES (?, ?)",
        tournament_id, team_id)
    return True


def register_team(db, contest_id, team_id, actor_id):
    """Confirm a team's entry and approve it to compete.

    The captain must have registered themselves first: confirming a team while
    giving no details for its captain is the one combination that would leave
    an entry with nobody's information attached.
    """
    if registration_for(db, contest_id, actor_id) is None:
        raise RegistrationError(
            "Register yourself for the contest first, then confirm your team.")
    members = active_members(db, team_id)
    if not members:
        raise RegistrationError("This team has no active members.")
    if len(members) > TEAM_LIMIT:
        raise RegistrationError(
            f"A team may hold at most {TEAM_LIMIT} people for this contest.")

    if team_registration(db, contest_id, team_id) is None:
        db.execute(
            "INSERT INTO contest_team_registrations "
            "(contest_id, team_id, registered_by_user_id) VALUES (?, ?, ?)",
            contest_id, team_id, actor_id)

    tournament_id = _tournament_for(db, contest_id)
    if tournament_id is not None:
        _link_team_to_tournament(db, tournament_id, team_id)
        return "approved"
    # No tournament yet: the confirmation stands and link_pending_teams will
    # approve it once the contest is wired up.
    return "recorded"


def link_pending_teams(db, contest_id):
    """Approve every already-confirmed team, once the tournament exists.

    Run after creating the contest and its tournament so teams that registered
    beforehand do not have to come back and confirm again.
    """
    tournament_id = _tournament_for(db, contest_id)
    if tournament_id is None:
        return 0
    linked = 0
    for row in db.execute(
            "SELECT team_id FROM contest_team_registrations WHERE contest_id=?",
            contest_id):
        if _link_team_to_tournament(db, tournament_id, row["team_id"]):
            linked += 1
    return linked


def summary(db, contest_id):
    """Counts for the admin view."""
    people = db.execute(
        "SELECT COUNT(*) AS n FROM contest_registrations WHERE contest_id=?",
        contest_id)[0]["n"]
    teams = db.execute(
        "SELECT COUNT(*) AS n FROM contest_team_registrations WHERE contest_id=?",
        contest_id)[0]["n"]
    return {"people": people, "teams": teams}


def all_registrations(db, contest_id):
    """Every registration with the registrant's username and team, for export."""
    return db.execute(
        "SELECT r.*, u.username, t.name AS team_name FROM contest_registrations r "
        "JOIN users u ON u.id = r.user_id "
        "LEFT JOIN team_memberships m "
        "  ON m.user_id = r.user_id AND m.status='active' "
        "LEFT JOIN teams t ON t.id = m.team_id "
        "WHERE r.contest_id=? ORDER BY r.registered_at",
        contest_id)
