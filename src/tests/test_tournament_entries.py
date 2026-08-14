"""Team entries in contests (plan 2026-08-14, tasks 2-4).

A team plays through one shared contest entry: approval by an administrator,
a roster frozen at entry, and every member's work scoring to the same row.
"""

import pytest

from services.tournament_entries import (
    apply_team_names,
    approved_team_for,
    ensure_entry,
    entry_principal,
    is_team_contest,
    lock_roster,
    locked_roster,
    scoring_principal,
    team_captain,
)

PW_HASH = ("pbkdf2:sha256:150000$XoLKRd3I$2dbdacb6a37de2168298e419c6c54e768d2"
           "42aee475aadf1fa9e6c30aa02997f")  # 'CTFOJadmin'


def seed_user(database, user_id, username):
    database.execute(
        "INSERT INTO users (id, username, password, email, verified) "
        "VALUES (?, ?, ?, ?, 1)", user_id, username, PW_HASH, f"{username}@e.com")


def seed_team(database, team_id, name, captain_id, members=()):
    database.execute(
        "INSERT INTO teams (id, name, normalized_name, captain_user_id, "
        "created_by_user_id) VALUES (?, ?, ?, ?, ?)",
        team_id, name, name.lower(), captain_id, captain_id)
    database.execute(
        "INSERT INTO team_memberships (team_id, user_id, role, added_by_user_id) "
        "VALUES (?, ?, 'captain', ?)", team_id, captain_id, captain_id)
    for user_id in members:
        database.execute(
            "INSERT INTO team_memberships (team_id, user_id, role, added_by_user_id) "
            "VALUES (?, ?, 'member', ?)", team_id, user_id, captain_id)


def seed_team_contest(database, contest_id="team_round", tournament_id=1,
                      team_id=None, team_contest=1):
    database.execute(
        "INSERT INTO contests (id, name, start, end, scoreboard_visible, team_contest) "
        "VALUES (?, 'Team Round', '2020-01-01 00:00:00', '2099-01-01 00:00:00', 1, ?)",
        contest_id, team_contest)
    database.execute(
        "INSERT INTO tournaments (id, name, status) VALUES (?, 'T', 0)", tournament_id)
    database.execute(
        "INSERT INTO tournament_contests (contest_id, tournament_id) VALUES (?, ?)",
        contest_id, tournament_id)
    if team_id is not None:
        database.execute(
            "INSERT INTO tournament_teams (team_id, tournament_id) VALUES (?, ?)",
            team_id, tournament_id)


# --- approval --------------------------------------------------------------

def test_member_of_an_approved_team_is_authorised(database):
    seed_user(database, 1, "cap")
    seed_team(database, 7, "Coefficient", 1)
    seed_team_contest(database, team_id=7)

    assert approved_team_for(database, "team_round", 1) == 7


def test_membership_alone_is_not_enough(database):
    """The team must be linked to the tournament by an administrator."""
    seed_user(database, 1, "cap")
    seed_team(database, 7, "Coefficient", 1)
    seed_team_contest(database, team_id=None)

    assert approved_team_for(database, "team_round", 1) is None


def test_a_non_member_is_not_authorised(database):
    seed_user(database, 1, "cap")
    seed_user(database, 2, "outsider")
    seed_team(database, 7, "Coefficient", 1)
    seed_team_contest(database, team_id=7)

    assert approved_team_for(database, "team_round", 2) is None


def test_a_removed_member_is_not_authorised(database):
    seed_user(database, 1, "cap")
    seed_user(database, 2, "gone")
    seed_team(database, 7, "Coefficient", 1, members=[2])
    database.execute(
        "UPDATE team_memberships SET status='removed' WHERE user_id=2")
    seed_team_contest(database, team_id=7)

    assert approved_team_for(database, "team_round", 2) is None


def test_legacy_tournament_rows_do_not_authorise_anyone(database):
    """A row naming a legacy identity has team_id NULL and must be ignored."""
    seed_user(database, 1, "cap")
    seed_team(database, 7, "Coefficient", 1)
    seed_team_contest(database, team_id=None)
    database.execute(
        "INSERT INTO tournament_teams (team_user_id, tournament_id) VALUES (99, 1)")

    assert approved_team_for(database, "team_round", 1) is None


def test_is_team_contest(database):
    seed_team_contest(database, contest_id="team_round", team_contest=1)
    seed_team_contest(database, contest_id="indiv", tournament_id=2, team_contest=0)

    assert is_team_contest(database, "team_round") is True
    assert is_team_contest(database, "indiv") is False


# --- roster locking --------------------------------------------------------

def test_locking_freezes_the_active_roster(database):
    for uid in (1, 2, 3):
        seed_user(database, uid, f"u{uid}")
    seed_team(database, 7, "Coefficient", 1, members=[2, 3])
    seed_team_contest(database, team_id=7)

    assert lock_roster(database, "team_round", 7) == [1, 2, 3]
    assert locked_roster(database, "team_round", 7) == [1, 2, 3]


def test_locking_is_idempotent_and_does_not_absorb_later_members(database):
    """Re-locking would extend authorization into a running contest."""
    seed_user(database, 1, "cap")
    seed_user(database, 2, "late")
    seed_team(database, 7, "Coefficient", 1)
    seed_team_contest(database, team_id=7)
    lock_roster(database, "team_round", 7)

    database.execute(
        "INSERT INTO team_memberships (team_id, user_id, role, added_by_user_id) "
        "VALUES (7, 2, 'member', 1)")

    assert lock_roster(database, "team_round", 7) == [1]
    assert locked_roster(database, "team_round", 7) == [1]


def test_locking_captures_a_full_four_person_team(database):
    """The LIMIT must not truncate a legitimate full roster.

    Four is also the hard ceiling: trg_team_capacity_insert aborts a fifth
    active membership, so the service bound is defence in depth rather than the
    only guard.
    """
    for uid in range(1, 6):
        seed_user(database, uid, f"u{uid}")
    seed_team(database, 7, "Coefficient", 1, members=[2, 3, 4])
    seed_team_contest(database, team_id=7)

    assert lock_roster(database, "team_round", 7) == [1, 2, 3, 4]

    with pytest.raises(Exception):
        database.execute(
            "INSERT INTO team_memberships (team_id, user_id, role, added_by_user_id) "
            "VALUES (7, 5, 'member', 1)")


# --- the single entry ------------------------------------------------------

def test_entry_is_created_once_and_owned_by_the_captain(database):
    seed_user(database, 1, "cap")
    seed_user(database, 2, "mate")
    seed_team(database, 7, "Coefficient", 1, members=[2])
    seed_team_contest(database, team_id=7)
    lock_roster(database, "team_round", 7)

    assert ensure_entry(database, "team_round", 7) == 1
    assert ensure_entry(database, "team_round", 7) == 1
    rows = database.execute(
        "SELECT user_id, team_id FROM contest_users WHERE contest_id='team_round'")
    assert len(rows) == 1
    assert (rows[0]["user_id"], rows[0]["team_id"]) == (1, 7)
    assert team_captain(database, 7) == 1


def test_a_second_entry_for_the_same_team_is_impossible(database):
    seed_user(database, 1, "cap")
    seed_team(database, 7, "Coefficient", 1)
    seed_team_contest(database, team_id=7)
    lock_roster(database, "team_round", 7)
    ensure_entry(database, "team_round", 7)

    with pytest.raises(Exception):
        database.execute(
            "INSERT INTO contest_users (contest_id, user_id, team_id) "
            "VALUES ('team_round', 2, 7)")


def test_entry_falls_back_when_the_captain_left_after_locking(database):
    seed_user(database, 1, "cap")
    seed_user(database, 2, "mate")
    seed_team(database, 7, "Coefficient", 1, members=[2])
    seed_team_contest(database, team_id=7)
    lock_roster(database, "team_round", 7)
    database.execute("UPDATE team_memberships SET status='left' WHERE user_id=1")

    principal = ensure_entry(database, "team_round", 7)

    assert principal in locked_roster(database, "team_round", 7)


def test_entry_needs_a_locked_roster(database):
    seed_user(database, 1, "cap")
    seed_team(database, 7, "Coefficient", 1)
    seed_team_contest(database, team_id=7)

    assert ensure_entry(database, "team_round", 7) is None
    assert entry_principal(database, "team_round", 7) is None


# --- scoring principal -----------------------------------------------------

def test_every_member_scores_to_the_same_principal(database):
    seed_user(database, 1, "cap")
    seed_user(database, 2, "mate")
    seed_team(database, 7, "Coefficient", 1, members=[2])
    seed_team_contest(database, team_id=7)
    lock_roster(database, "team_round", 7)
    ensure_entry(database, "team_round", 7)

    assert scoring_principal(database, "team_round", 1) == (1, 7)
    assert scoring_principal(database, "team_round", 2) == (1, 7)


def test_outside_a_team_contest_the_user_is_unchanged(database):
    seed_user(database, 5, "solo")

    assert scoring_principal(database, "some_contest", 5) == (5, None)
    assert scoring_principal(database, "some_contest", None) == (None, None)


def test_a_locked_member_resolves_before_the_entry_exists(database):
    """Locking happens first; the principal falls back to the member itself."""
    seed_user(database, 1, "cap")
    seed_team(database, 7, "Coefficient", 1)
    seed_team_contest(database, team_id=7)
    lock_roster(database, "team_round", 7)

    assert scoring_principal(database, "team_round", 1) == (1, 7)


# --- display ---------------------------------------------------------------

def test_team_rows_render_the_team_name_not_the_captain(database):
    seed_user(database, 1, "cap")
    seed_team(database, 7, "Coefficient", 1)
    rows = [{"user_id": 1, "team_id": 7, "username": "cap"},
            {"user_id": 2, "team_id": None, "username": "solo"}]

    apply_team_names(database, rows)

    assert rows[0]["username"] == "Coefficient"
    assert rows[1]["username"] == "solo"
