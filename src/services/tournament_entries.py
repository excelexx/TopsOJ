"""Team entries in contests: approval, roster locking, and scoring principal.

Task 2 of docs/superpowers/plans/2026-08-14-tournament-team-entries.md.

In the legacy model a team *was* a login, so its contest entry was simply the
``contest_users`` row belonging to its shared ``[TEAM]-*`` account. The
self-service migration disabled those logins, which left team contests
unenterable by anyone. This module restores them without reintroducing a shared
password.

Three ideas carry the design:

**Approval.** A team may enter a contest only when an administrator has linked
it to the tournament that contest belongs to. Membership alone is never enough.

**Roster locking.** When a team first enters a contest its active roster is
snapshotted into ``contest_team_roster``. Authorization is read from that
snapshot afterwards, so adding someone mid-contest cannot grant them access to a
round already underway, and removing someone cannot retroactively invalidate
what they already submitted.

**One scoring principal.** A team holds exactly one ``contest_users`` row, and
every member's work scores to it: a shared submission limit, and a problem
solved by one member solved for the team. SQLite requires ``user_id`` to be
non-null, so that row is owned by the captain at lock time -- an implementation
detail of the legacy column, not a statement about who did the work. Display
resolves through ``team_id``, and ``submissions.submitted_by`` records the human
who actually pressed submit.
"""

TEAM_ROSTER_LIMIT = 4


def is_team_contest(db, contest_id):
    rows = db.execute("SELECT team_contest FROM contests WHERE id=?", contest_id)
    return bool(rows and rows[0]["team_contest"])


def approved_team_for(db, contest_id, user_id):
    """The team this user may play this contest as, or None.

    Requires both an administrator-approved link from the team to the
    tournament owning the contest, and active membership of that team.
    """
    if not user_id:
        return None
    rows = db.execute(
        "SELECT tt.team_id FROM tournament_contests tc "
        "JOIN tournament_teams tt ON tt.tournament_id = tc.tournament_id "
        "JOIN team_memberships m ON m.team_id = tt.team_id AND m.status = 'active' "
        "WHERE tc.contest_id = ? AND m.user_id = ? AND tt.team_id IS NOT NULL "
        "LIMIT 1",
        contest_id, user_id)
    return rows[0]["team_id"] if rows else None


def locked_roster(db, contest_id, team_id):
    """User ids frozen for this team in this contest."""
    return [row["user_id"] for row in db.execute(
        "SELECT user_id FROM contest_team_roster WHERE contest_id=? AND team_id=? "
        "ORDER BY user_id", contest_id, team_id)]


def lock_roster(db, contest_id, team_id):
    """Freeze the team's active roster for this contest. Idempotent.

    Returns the locked user ids. A roster already locked is returned unchanged:
    re-locking on a later member's first visit would silently extend
    authorization into a contest that is already running.
    """
    existing = locked_roster(db, contest_id, team_id)
    if existing:
        return existing
    members = [row["user_id"] for row in db.execute(
        "SELECT user_id FROM team_memberships "
        "WHERE team_id=? AND status='active' ORDER BY id LIMIT ?",
        team_id, TEAM_ROSTER_LIMIT)]
    for user_id in members:
        db.execute(
            "INSERT INTO contest_team_roster (contest_id, team_id, user_id) "
            "VALUES (?, ?, ?)", contest_id, team_id, user_id)
    return members


def team_captain(db, team_id):
    rows = db.execute(
        "SELECT user_id FROM team_memberships "
        "WHERE team_id=? AND status='active' AND role='captain' LIMIT 1", team_id)
    return rows[0]["user_id"] if rows else None


def entry_principal(db, contest_id, team_id):
    """The user id that owns the team's single contest entry, or None."""
    rows = db.execute(
        "SELECT user_id FROM contest_users WHERE contest_id=? AND team_id=?",
        contest_id, team_id)
    return rows[0]["user_id"] if rows else None


def ensure_entry(db, contest_id, team_id, end_time=None, rating=None):
    """Create the team's single contest entry if absent; return its principal.

    The partial unique index on ``(contest_id, team_id)`` is the real guarantee
    here -- two members opening the contest simultaneously cannot produce two
    entries, whichever wins the race.
    """
    principal = entry_principal(db, contest_id, team_id)
    if principal is not None:
        return principal
    roster = locked_roster(db, contest_id, team_id)
    principal = team_captain(db, team_id)
    if principal is None or principal not in roster:
        # A captaincy transfer between locking and entry would otherwise pick a
        # principal who is not on the frozen roster.
        principal = roster[0] if roster else None
    if principal is None:
        return None
    try:
        db.execute(
            "INSERT INTO contest_users (contest_id, user_id, team_id, end_time, rating) "
            "VALUES (?, ?, ?, ?, ?)",
            contest_id, principal, team_id, end_time, rating)
    except Exception:
        # Lost the race; the winner's entry is authoritative.
        return entry_principal(db, contest_id, team_id)
    return principal


def scoring_principal(db, contest_id, user_id):
    """``(scoring_user_id, team_id)`` for this user in this contest.

    Returns the user unchanged with ``team_id`` None for ordinary contests, so
    callers can use it on every path without branching.
    """
    if not user_id:
        return user_id, None
    rows = db.execute(
        "SELECT r.team_id AS team_id, e.user_id AS principal "
        "FROM contest_team_roster r "
        "LEFT JOIN contest_users e "
        "  ON e.contest_id = r.contest_id AND e.team_id = r.team_id "
        "WHERE r.contest_id = ? AND r.user_id = ? LIMIT 1",
        contest_id, user_id)
    if not rows:
        return user_id, None
    principal = rows[0]["principal"]
    return (principal if principal is not None else user_id), rows[0]["team_id"]


def team_names(db, team_ids):
    """``{team_id: name}`` for self-service teams."""
    team_ids = [tid for tid in dict.fromkeys(team_ids) if tid]
    if not team_ids:
        return {}
    return {row["id"]: row["name"] for row in db.execute(
        "SELECT id, name FROM teams WHERE id IN (?)", team_ids)}


def apply_team_names(db, rows, team_key="team_id", name_key="username"):
    """Overlay team names onto scoreboard rows carrying a team entry, in place.

    A team's entry row is owned by its captain only because ``user_id`` cannot
    be null, so rendering ``users.username`` would credit the whole team's
    result to one person.
    """
    names = team_names(db, [row.get(team_key) for row in rows])
    if names:
        for row in rows:
            name = names.get(row.get(team_key))
            if name:
                row[name_key] = name
    return rows
