from flask import (Blueprint, flash, redirect, render_template, request)
import logging
import re
import json

from helpers import *  # noqa
from db import db
from services.legacy_identity import legacy_display_names
from services.tournament import compute_tournament_scoreboard

api = Blueprint("tournament", __name__)

logger = logging.getLogger("TOPSOJ")

TEAM_USERNAME_PREFIX = "[team]-"

# Scoring categories an admin can pin a tournament contest to. NULL/absent
# means "infer from the contest id" (the historical substring behaviour), kept
# so existing tournaments configured purely by naming convention still work.
TOURNAMENT_CATEGORIES = ("indiv", "team", "guts")


def ensure_tournament_contest_columns():
    """Lazily add explicit category/is_bonus columns to tournament_contests.

    These replace the fragile "does the contest id contain 'team'/'bonus'?"
    inference with an admin-controlled value. Both are nullable with no default
    so existing rows read back as NULL, which services.tournament treats as
    "infer from the id" -- preserving current scoreboards until an admin opts in.
    """
    columns = {c["name"] for c in
               db.execute("SELECT name FROM pragma_table_info('tournament_contests')")}
    if "category" not in columns:
        db.execute("ALTER TABLE tournament_contests ADD COLUMN category varchar(16)")
    if "is_bonus" not in columns:
        db.execute("ALTER TABLE tournament_contests ADD COLUMN is_bonus integer")

def normalize_identifier(value):
    return re.sub(r"\s+", "", value or "").lower()

def build_user_lookup(team_only=False):
    query = "SELECT id, username FROM users"
    if team_only:
        query += " WHERE team_account=1"
    rows = db.execute(query)
    lookup = {}
    id_set = set()
    for row in rows:
        normalized = normalize_identifier(row["username"])
        lookup[normalized] = row["id"]
        id_set.add(row["id"])
    if team_only:
        # A migrated team's username is now a __legacy_team_<id> placeholder, so
        # an admin typing the name they actually know ("[TEAM]-Coefficient") got
        # "Teams not found" and could only link by numeric id. Index the
        # snapshotted original names too. setdefault: a live username always
        # wins over a released one that someone may have re-registered.
        for team_id, original in legacy_display_names(db, id_set).items():
            lookup.setdefault(normalize_identifier(original), team_id)
    return lookup, id_set

def resolve_team_display_names(team_ids):
    """``{team_user_id: display name}`` for tournament team rows.

    ``tournament_teams`` points at *user* rows, and the self-service team
    migration releases a legacy shared-login team's username, leaving a
    ``__legacy_team_<id>`` placeholder on the row. Reading the live username
    alone therefore renders placeholders on every historical scoreboard, so
    overlay the snapshotted original name on top.
    """
    team_ids = list(team_ids)
    if not team_ids:
        return {}
    names = {row["id"]: row["username"] for row in db.execute(
        "SELECT id, username FROM users WHERE id IN (?)", team_ids)}
    names.update(legacy_display_names(db, team_ids))
    return names

def resolve_user_inputs(inputs, lookup, id_set, require_team_prefix=False):
    resolved_ids = set()
    missing = []
    invalid = []
    for entry in inputs:
        raw = (entry or "").strip()
        if not raw:
            continue
        id_match = None
        if raw.isdigit():
            id_match = int(raw)
        else:
            match = re.search(r"\((\d+)\)", raw)
            if match:
                id_match = int(match.group(1))
        if id_match is not None:
            if id_match in id_set:
                resolved_ids.add(id_match)
            else:
                missing.append(raw)
            continue
        normalized = normalize_identifier(raw)
        if require_team_prefix and not normalized.startswith(TEAM_USERNAME_PREFIX):
            invalid.append(raw)
            continue
        resolved_id = lookup.get(normalized)
        if resolved_id:
            resolved_ids.add(resolved_id)
        else:
            missing.append(raw)
    return resolved_ids, missing, invalid

# There's only 1 tournament running at a time
# Status 0 - Running
# Status 1 - Ended
# Status 2 - Not started

# Expected procedure (in this specific order):
# 1. create tournament in admin console page
# 2. edit tournament
# 3. start the tournament in the edit page by changing the status
# 4. tournament cannot be set to not started once started (i'm working on this)
# 5. end tournament
# 6. repeat above process

@api.route("/<tournament_id>")
def tournament(tournament_id):
    data = db.execute("SELECT * FROM tournaments WHERE id=?", tournament_id)
    if len(data)==0:
        flash("Tournament not exists","danger")
        return redirect("/")
    if data[0]['status']!=1 and not check_perm(["ADMIN", "SUPERADMIN","CONTENT_MANAGER", "SITE_TESTER"]):
        flash("Tournament has not ended, you do not have permission to view","danger")
        return redirect("/")
    ensure_tournament_contest_columns()
    linked_contests = db.execute("SELECT * FROM tournament_contests WHERE tournament_id=?", tournament_id)
    # Public scoreboards are bounded to prevent a malformed/oversized
    # tournament from forcing unbounded joins and Python aggregation.
    max_scoreboard_teams = 500
    linked_teams = db.execute(
        "SELECT team_user_id FROM tournament_teams WHERE tournament_id=? LIMIT ?",
        tournament_id, max_scoreboard_teams)
    linked_team_ids = {row['team_user_id'] for row in linked_teams}
    team_user_rows = db.execute(
        "SELECT team_user_id, user_id FROM tournament_team_users "
        "WHERE tournament_id=? AND team_user_id IN (?)",
        tournament_id, [row['team_user_id'] for row in linked_teams]
    )
    linked_team_ids.update({row['team_user_id'] for row in team_user_rows})
    team_ids = sorted(linked_team_ids)

    # Batch-fetch everything the scoreboard needs; previously this was computed
    # with O(teams * contests) queries inside nested loops.
    team_members = {}
    for row in team_user_rows:
        team_members.setdefault(row['team_user_id'], []).append(row['user_id'])

    team_names = resolve_team_display_names(team_ids)

    points = {}
    contest_ids = [c['contest_id'] for c in linked_contests]
    if contest_ids:
        for r in db.execute(
                "SELECT contest_id, user_id, points FROM contest_users WHERE contest_id IN (?)",
                contest_ids):
            points[(r['contest_id'], r['user_id'])] = r['points']

    scoreboard = compute_tournament_scoreboard(
        team_ids, team_names, team_members, linked_contests, points)
    return render_template("/tournament/tournament.html", data=data[0], scoreboard=scoreboard)

def actually_create_tournament():
    db.execute("INSERT INTO tournaments (name, status) VALUES ('', 2)")
    flash("Tournament successfully created!", "success")
    return redirect("/admin/console")

@api.route("/create")
@perm_required(["ADMIN","SUPERADMIN","CONTENT_MANAGER"])
def create_tournament():
    tournaments_not_started=db.execute("""SELECT * FROM tournaments WHERE status=2""")
    tournaments_started=db.execute("SELECT * FROM tournaments WHERE status=0")

    if len(tournaments_started)!=0:
        #End Tournament
        return redirect("/tournament/edit")
    else:
        if len(tournaments_not_started)==0:
            #Create Tournament
            return actually_create_tournament()
        else:
            #Edit Tournament
            #when clicked into, display a page that shows different editing options
            #like rename, add team, add contest, start tournament and so on
            #for each editing option create a separate form /tournament/edit/option
            return redirect("/tournament/edit")

@api.route("/edit", methods=["GET", "POST"])
@perm_required(["ADMIN","SUPERADMIN","CONTENT_MANAGER"])
def edit_tournament():
    data = db.execute("SELECT * FROM tournaments WHERE status=2 OR status=0")
    if not data:
        flash("There is no active tournament to edit.", "danger")
        return redirect("/admin/console")
    linked_contests = db.execute("SELECT contest_id FROM tournament_contests WHERE tournament_id=?", data[0]['id'])
    linked_contest_ids = [row['contest_id'] for row in linked_contests]
    linked_teams = db.execute("SELECT team_user_id FROM tournament_teams WHERE tournament_id=?", data[0]['id'])
    linked_team_ids = [row['team_user_id'] for row in linked_teams]
    
    if request.method == "GET":
        return render_template("/tournament/edit_tournament.html", data=data[0], linked_contest_ids=linked_contest_ids, linked_team_ids=linked_team_ids)
    
    new_name = request.form.get("name")
    new_contests_raw = request.form.getlist("cidlist[]")
    new_contests = set(json.loads(new_contests_raw[0])) if new_contests_raw else []
    new_teams_raw = request.form.getlist("tidlist[]")
    new_teams_input = json.loads(new_teams_raw[0]) if new_teams_raw else []
    # status arrives as a form string ("0"/"1"/"2"); keep it an int so the
    # status comparisons below (and the stored value) behave correctly.
    try:
        new_status = int(request.form.get("status"))
    except (TypeError, ValueError):
        new_status = data[0]["status"]
    if new_status not in (0, 1, 2):
        new_status = data[0]["status"]

    if not new_name:
        flash("Name cannot be empty", "danger")
        return render_template("/tournament/edit_tournament.html", data=data[0], linked_contest_ids=linked_contest_ids, linked_team_ids=linked_team_ids)

    db.execute("UPDATE tournaments SET name=?, status=? WHERE id=?", new_name, new_status, data[0]['id'])

    # Update linked contests
    tournament_id = data[0]['id']
    old_contests = {val["contest_id"] for val in db.execute("SELECT contest_id FROM tournament_contests WHERE tournament_id=?", tournament_id)}
    available_contests = {val['id'] for val in db.execute("SELECT id FROM contests")}
    to_delete = old_contests - set(new_contests)
    if to_delete:
        db.execute("DELETE FROM tournament_contests WHERE contest_id IN (?) AND tournament_id=?", list(to_delete), tournament_id)
    already_linked_contests = {val["contest_id"] for val in db.execute("SELECT contest_id FROM tournament_contests WHERE tournament_id=?", tournament_id)}
    for contest_id in new_contests:
        if contest_id not in available_contests:
            flash(f"Contest ID {contest_id} does not exist.", "danger")
            return render_template("/tournament/edit_tournament.html", data=data[0], linked_contest_ids=linked_contest_ids, linked_team_ids=linked_team_ids)
        if contest_id not in already_linked_contests:
            db.execute("INSERT INTO tournament_contests (contest_id, tournament_id) VALUES (?, ?)", contest_id, tournament_id)
    
    # Update linked teams
    old_teams = {val["team_user_id"] for val in db.execute("SELECT team_user_id FROM tournament_teams WHERE tournament_id=?", tournament_id)}
    team_lookup, available_teams = build_user_lookup(team_only=True)
    resolved_teams, missing_teams, invalid_teams = resolve_user_inputs(
        new_teams_input,
        team_lookup,
        available_teams,
        require_team_prefix=True
    )
    to_delete = old_teams - resolved_teams
    if to_delete:
        db.execute("DELETE FROM tournament_teams WHERE team_user_id IN (?) AND tournament_id=?", list(to_delete), tournament_id)
    already_linked_teams = {val["team_user_id"] for val in db.execute("SELECT team_user_id FROM tournament_teams WHERE tournament_id=?", tournament_id)}
    for team_id in resolved_teams:
        if team_id not in already_linked_teams:
            db.execute("INSERT INTO tournament_teams (team_user_id, tournament_id) VALUES (?, ?)", team_id, tournament_id)
    if missing_teams:
        flash(f"Teams not found: {', '.join(sorted(set(missing_teams)))}.", "danger")
    if invalid_teams:
        flash(f"Team usernames must start with [TEAM]-: {', '.join(sorted(set(invalid_teams)))}.", "danger")
    
    flash("Tournament successfully updated!", "success")
    if new_status==0:
        flash("Tournament successfully started","success")
    if new_status==1:
        flash("Tournament successfully ended","success")
    if new_status==2:
        flash("Tournament successfully unstarted","success")
    return redirect("/admin/console")
    
@api.route("/edit/teamusers", methods=["GET", "POST"])
@perm_required(["ADMIN","SUPERADMIN","CONTENT_MANAGER"])
def edit_teamusers():
    data = db.execute("SELECT * FROM tournaments WHERE status=2 OR status=0")
    if not data:
        flash("There is no active tournament to edit.", "danger")
        return redirect("/admin/console")
    tournament_id = data[0]['id']
    teams = db.execute("SELECT * FROM tournament_teams WHERE tournament_id=?", tournament_id)
    team_ids = [team['team_user_id'] for team in teams]
    # Pull every team's membership in one query instead of one per team, then
    # resolve all relevant usernames in a single lookup (was an N+1 per user).
    memberships = db.execute(
        "SELECT team_user_id, user_id FROM tournament_team_users WHERE tournament_id=?",
        tournament_id) if team_ids else []
    needed_ids = set(team_ids) | {m['user_id'] for m in memberships}
    username_map = {}
    if needed_ids:
        username_map = {row['id']: row['username'] for row in db.execute(
            "SELECT id, username FROM users WHERE id IN (?)", list(needed_ids))}
    members_by_team = {}
    for m in memberships:
        members_by_team.setdefault(m['team_user_id'], []).append(
            {"id": m['user_id'], "username": username_map.get(m['user_id'])})
    # Members keep their live usernames; the team row itself may be a released
    # legacy identity, so resolve it through the snapshot table.
    team_display_names = resolve_team_display_names(team_ids)
    for team in teams:
        team['name'] = team_display_names.get(team['team_user_id'])
        team['users'] = members_by_team.get(team['team_user_id'], [])

    if request.method == "GET":
        return render_template("/tournament/edit_teamusers.html", data=data[0], teams=teams, team_ids=team_ids)
    
    user_lookup, available_users = build_user_lookup()
    missing_users = []
    for team_id in team_ids:
        new_users_raw = request.form.getlist(f"userinput-{team_id}[]")
        new_users_list = json.loads(new_users_raw[0]) if new_users_raw else []
        new_users, missing, _ = resolve_user_inputs(new_users_list, user_lookup, available_users)
        missing_users.extend(missing)
        old_users = {val["user_id"] for val in db.execute("SELECT user_id FROM tournament_team_users WHERE team_user_id=? AND tournament_id=?", team_id, data[0]['id'])}
        to_delete = old_users - new_users
        if to_delete:
            db.execute("DELETE FROM tournament_team_users WHERE user_id IN (?) AND team_user_id=? AND tournament_id=?", list(to_delete), team_id, data[0]['id'])
        already_linked_users = {val["user_id"] for val in db.execute("SELECT user_id FROM tournament_team_users WHERE team_user_id=? AND tournament_id=?", team_id, data[0]['id'])}
        for user_id in new_users:
            if user_id not in already_linked_users:
                db.execute("INSERT INTO tournament_team_users (user_id, team_user_id, tournament_id) VALUES (?, ?, ?)", user_id, team_id, data[0]['id'])
    
    if missing_users:
        flash(f"Users not found: {', '.join(sorted(set(missing_users)))}.", "danger")
    flash("Team users successfully updated!", "success")
    return redirect("/admin/console")

@api.route("/edit/multipliers", methods=["GET", "POST"])
@perm_required(["ADMIN","SUPERADMIN","CONTENT_MANAGER"])
def edit_multipliers():
    ensure_tournament_contest_columns()
    data = db.execute("SELECT * FROM tournaments WHERE status=2 OR status=0")
    # Same guard as /edit and /edit/teamusers: indexing data[0] with no active
    # tournament raised IndexError and returned a 500 instead of redirecting.
    if not data:
        flash("There is no active tournament to edit.", "danger")
        return redirect("/admin/console")
    contests = db.execute("SELECT * FROM tournament_contests WHERE tournament_id=?", data[0]['id'])

    if request.method == "GET":
        return render_template("/tournament/edit_multipliers.html", data=data[0],
                               contests=contests, categories=TOURNAMENT_CATEGORIES)

    for contest in contests:
        new_multiplier = request.form.get(f"multiplier-{contest['contest_id']}")
        if not new_multiplier:
            flash(f"Multiplier for contest {contest['contest_id']} cannot be empty.", "danger")
            return render_template("/tournament/edit_multipliers.html", data=data[0],
                                   contests=contests, categories=TOURNAMENT_CATEGORIES)
        try:
            float(new_multiplier)
        except ValueError:
            flash(f"Multiplier for contest {contest['contest_id']} must be a number.", "danger")
            return render_template("/tournament/edit_multipliers.html", data=data[0],
                                   contests=contests, categories=TOURNAMENT_CATEGORIES)

        # "auto" (the default) stores NULL so scoring keeps inferring from the
        # contest id; an explicit choice pins the category/bonus routing.
        category = request.form.get(f"category-{contest['contest_id']}")
        if category not in TOURNAMENT_CATEGORIES:
            category = None
        bonus_raw = request.form.get(f"bonus-{contest['contest_id']}")
        if bonus_raw == "yes":
            is_bonus = 1
        elif bonus_raw == "no":
            is_bonus = 0
        else:
            is_bonus = None

        db.execute(("UPDATE tournament_contests SET score_multiplier=?, category=?, "
                    "is_bonus=? WHERE contest_id=? AND tournament_id=?"),
                   new_multiplier, category, is_bonus, contest['contest_id'], data[0]['id'])

    flash("Multipliers successfully updated!", "success")
    return redirect("/admin/console")
