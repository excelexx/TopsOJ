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

import re

FIELDS = ("full_name", "school", "grade", "country", "prize_email",
          "discord_handle", "heard_from")

REQUIRED = ("full_name",)

# Kept in step with the roster limit teams are built against.
TEAM_LIMIT = 4

# Divisions
# ---------
# A team competes in the Junior division when EVERY member is in grade 10 or
# below; anyone higher, or any member whose grade we do not know, puts the team
# in Open. Past contests already awarded separate "junior category" and "open
# category" prizes by hand -- this is that same split, decided from the grades
# people give at registration.
JUNIOR_MAX_GRADE = 10

# The grade answers offered on the form, and the grade level each one means.
# ``None`` marks an answer that is not a school grade at all, which can never
# be Junior. The label is what gets stored in the free-text ``grade`` column,
# so the admin export stays readable and the value describes itself.
GRADE_CHOICES = (
    ("Grade 6 or below", 6),
    ("Grade 7", 7),
    ("Grade 8", 8),
    ("Grade 9", 9),
    ("Grade 10", 10),
    ("Grade 11", 11),
    ("Grade 12", 12),
    ("University or above", None),
    ("Other / not in school", None),
)


GRADE_LABELS = frozenset(label for label, _ in GRADE_CHOICES)


def parse_grade(text):
    """Grade level as an int, or None when it cannot be read confidently.

    Handles the answers the form offers now plus the free text people gave
    before it became a dropdown ("11", "Grade 7", "10th"). The first number in
    1..12 wins, so a graduation year ("Class of 2028") reads as unknown rather
    than as some grade.

    Deliberately does NOT guess at "freshman"/"sophomore"/"junior"/"senior": a
    "junior" is grade 11 in a US high school but 7-9 at a junior high, and
    guessing wrong moves a team between prize categories.
    """
    if not text:
        return None
    lowered = str(text).strip().lower()
    for label, level in GRADE_CHOICES:
        if lowered == label.lower():
            return level
    for match in re.finditer(r"\d+", lowered):
        value = int(match.group())
        if 1 <= value <= 12:
            return value
    return None


def grade_label(text):
    """The dropdown answer matching a stored grade, or "" when none does.

    Rows written before the field became a dropdown hold free text ("11"), so
    the form preselects the equivalent answer instead of resetting to blank and
    quietly losing what someone already told us.
    """
    if not text:
        return ""
    if text in GRADE_LABELS:
        return text
    level = parse_grade(text)
    if level is None:
        return ""
    if level <= 6:
        return GRADE_CHOICES[0][0]
    for label, value in GRADE_CHOICES:
        if value == level:
            return label
    return ""


def grade_map(db, contest_id):
    """Every registrant's parsed grade level for the contest, by user id."""
    return {
        row["user_id"]: parse_grade(row["grade"])
        for row in db.execute(
            "SELECT user_id, grade FROM contest_registrations WHERE contest_id=?",
            contest_id)
    }


def division_for(db, contest_id, user_ids, grades=None):
    """Which division these people compete in together.

    Junior only when every one of them has registered AND gave a grade of
    ``JUNIOR_MAX_GRADE`` or below. An unregistered or unreadable member leaves
    the team in Open rather than claiming a category we cannot stand behind --
    the team moves to Junior on its own once they fill the form in.
    """
    user_ids = list(user_ids)
    result = {"division": "open", "is_junior": False, "grades": {},
              "unknown": [], "above": []}
    if not user_ids:
        return result

    if grades is None:
        grades = grade_map(db, contest_id)
    for user_id in user_ids:
        level = grades.get(user_id)
        result["grades"][user_id] = level
        if level is None:
            result["unknown"].append(user_id)
        elif level > JUNIOR_MAX_GRADE:
            result["above"].append(user_id)

    if not result["unknown"] and not result["above"]:
        result["division"] = "junior"
        result["is_junior"] = True
    return result


def team_division(db, contest_id, team_id, grades=None):
    """``division_for`` over a team's active roster, members included."""
    members = active_members(db, team_id)
    result = division_for(
        db, contest_id, [m["user_id"] for m in members], grades)
    result["members"] = members
    return result


def divisions_by_user(db, contest_id):
    """Division name for everyone registered, keyed by user id.

    Someone on a team takes their team's division; someone entering alone is
    judged on their own grade, a solo entry being a team of one. Grades are
    read once and passed down, so this stays a couple of queries rather than
    one per registrant.
    """
    grades = grade_map(db, contest_id)
    rows = db.execute(
        "SELECT r.user_id, m.team_id FROM contest_registrations r "
        "LEFT JOIN team_memberships m "
        "  ON m.user_id = r.user_id AND m.status='active' "
        "WHERE r.contest_id=?", contest_id)
    by_team = {}
    result = {}
    for row in rows:
        team_id = row["team_id"]
        if team_id is None:
            result[row["user_id"]] = division_for(
                db, contest_id, [row["user_id"]], grades)["division"]
            continue
        if team_id not in by_team:
            by_team[team_id] = team_division(
                db, contest_id, team_id, grades)["division"]
        result[row["user_id"]] = by_team[team_id]
    return result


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
    grade = values.get("grade")
    if grade:
        # Store the canonical answer rather than whatever arrived, so the
        # column stays classifiable -- divisions are decided from this value.
        # Normalising instead of rejecting keeps an unambiguous older answer
        # ("11") working and files it as "Grade 11".
        normalized = grade_label(grade)
        if not normalized:
            raise RegistrationError("Please choose your grade from the list.")
        values["grade"] = normalized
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
        # t.version travels with the row so the registration page can post the
        # same optimistic-locking token the team dashboard does.
        "SELECT t.id, t.name, t.status, t.version, m.role FROM team_memberships m "
        "JOIN teams t ON t.id = m.team_id "
        "WHERE m.user_id=? AND m.status='active' LIMIT 1",
        user_id)
    return rows[0] if rows else None


def team_join_state(db, team_id, role):
    """What the registration page needs to show about a team's join code.

    The registration panel is where captains actually stand when they need to
    get teammates onto a roster, so it shows the same code state the team
    dashboard does rather than sending them away to find it. Only a digest is
    stored, so ``active`` describes the live code without ever carrying its
    plaintext -- that arrives separately, from the mint that created it.
    """
    if role not in ("captain", "co_captain"):
        return None
    filled = db.execute(
        "SELECT COUNT(*) AS c FROM team_memberships "
        "WHERE team_id=? AND status='active'",
        team_id)[0]["c"]
    rows = db.execute(
        "SELECT remaining_uses, expires_at FROM team_join_codes "
        "WHERE team_id=? AND revoked_at IS NULL AND remaining_uses>0 "
        "AND expires_at>datetime('now') ORDER BY id DESC LIMIT 1",
        team_id)
    return {
        "active": rows[0] if rows else None,
        "open_slots": max(0, TEAM_LIMIT - filled),
    }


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


def registration_contest_for_tournament(db, tournament_id):
    """The contest under this tournament that people register against.

    A tournament holds several round contests, but sign-ups are filed under one
    of them (Summer 2026 registers everyone against ``summer2026`` while the
    rounds are ``summer2026-indiv`` and friends). Rather than hard-code that,
    pick the linked contest that actually carries registrations.
    """
    rows = db.execute(
        "SELECT tc.contest_id AS contest_id, COUNT(r.id) AS n "
        "FROM tournament_contests tc "
        "JOIN contest_registrations r ON r.contest_id = tc.contest_id "
        "WHERE tc.tournament_id = ? "
        "GROUP BY tc.contest_id ORDER BY n DESC LIMIT 1", tournament_id)
    return rows[0]["contest_id"] if rows else None


def _free_team_name(db, base):
    """A display name close to ``base`` that no active team is using."""
    from services.team_security import InvalidTeamNameError, normalize_team_name
    candidates = [base, "%s (solo)" % base]
    candidates += ["%s %d" % (base, n) for n in range(2, 12)]
    for candidate in candidates:
        try:
            display, normalized = normalize_team_name(candidate)
        except InvalidTeamNameError:
            continue
        taken = db.execute(
            "SELECT 1 FROM teams WHERE normalized_name=? AND status!='archived'",
            normalized)
        if not taken:
            return display, normalized
    return None, None


def autoenrol_contestant(db, contest_id, user_id):
    """Get a registered contestant into a team contest they signed up for.

    Registering for the contest is the act that says "I am competing". Two
    things could still leave such a person locked out of the Team and Guts
    rounds, both of which are pure paperwork rather than anything they did
    wrong:

    * they never created a team, even though the contest advertises that
      "entering as a team of one is a normal way to take part"; or
    * they are on a team whose captain never pressed *confirm entry*, so the
      team was never linked to the tournament.

    Both are settled here, at the moment they open the round. Doing it on entry
    rather than pre-creating teams matters: one team per user is a database
    constraint, so handing everyone a team of one in advance would have blocked
    the people still meaning to join a friend's team.

    Returns the team id they may now play as, or ``None`` when this does not
    apply -- notably when they never registered, which is still refused. Never
    raises: a caller that gets ``None`` falls back to refusing entry, the
    previous behaviour.
    """
    try:
        tournament_id = _tournament_for(db, contest_id)
        if tournament_id is None:
            return None
        reg_contest = registration_contest_for_tournament(db, tournament_id)
        if reg_contest is None or registration_for(db, reg_contest, user_id) is None:
            # Not registered for this contest: nothing to infer, so refuse.
            return None

        existing = active_team_for(db, user_id)
        if existing:
            # They have a team; it just was never confirmed. Confirm and
            # approve it exactly as register_team would have.
            team_id = existing["id"]
            members = active_members(db, team_id)
            if not members or len(members) > TEAM_LIMIT:
                return None
        else:
            row = db.execute("SELECT username FROM users WHERE id=?", user_id)
            if not row:
                return None
            display, normalized = _free_team_name(db, row[0]["username"])
            if display is None:
                return None
            team_id = db.execute(
                "INSERT INTO teams (name, normalized_name, captain_user_id, "
                "created_by_user_id) VALUES (?, ?, ?, ?)",
                display, normalized, user_id, user_id)
            db.execute(
                "INSERT INTO team_memberships (team_id, user_id, role, "
                "added_by_user_id) VALUES (?, ?, 'captain', ?)",
                team_id, user_id, user_id)

        if team_registration(db, reg_contest, team_id) is None:
            db.execute(
                "INSERT INTO contest_team_registrations "
                "(contest_id, team_id, registered_by_user_id) VALUES (?, ?, ?)",
                reg_contest, team_id, user_id)
        _link_team_to_tournament(db, tournament_id, team_id)
        return team_id
    except Exception:
        return None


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
