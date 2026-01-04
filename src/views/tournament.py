from flask import (Blueprint, flash, redirect, render_template, request, session,
                   current_app as app, url_for)
import logging
import os
import re
from werkzeug.security import generate_password_hash

from helpers import *  # noqa
from db import db

from flask import (Blueprint, flash, redirect, render_template, request, session, jsonify, 
                   current_app as app, url_for)
import logging
import os
import json

api = Blueprint("tournament", __name__)

logger = logging.getLogger("TOPSOJ")

TEAM_USERNAME_PREFIX = "[team]-"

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
    return lookup, id_set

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
    linked_contests = db.execute("SELECT * FROM tournament_contests WHERE tournament_id=?", tournament_id)
    linked_teams = db.execute("SELECT team_user_id FROM tournament_teams WHERE tournament_id=?", tournament_id)
    linked_team_ids = {row['team_user_id'] for row in linked_teams}
    linked_team_users = db.execute(
        "SELECT DISTINCT team_user_id FROM tournament_team_users WHERE tournament_id=?",
        tournament_id
    )
    linked_team_ids.update({row['team_user_id'] for row in linked_team_users})
    scoreboard = []
    for team_id in sorted(linked_team_ids):
        row = {
            "team_name": "",
            "indiv_score": 0,
            "team_score": 0,
            "guts_score": 0,
            "bonus_score": 0,
            "total_score": 0,
        }
        team = db.execute("SELECT username FROM users WHERE id=?", team_id)
        row['team_name'] = team[0]['username'] if team else f"Team {team_id}"
        linked_users_raw = db.execute(
            "SELECT user_id FROM tournament_team_users WHERE team_user_id=? AND tournament_id=?",
            team_id,
            tournament_id
        )
        linked_users = [user_row['user_id'] for user_row in linked_users_raw]
        for contest in linked_contests:
            contest_id = contest['contest_id']
            multiplier = contest.get('score_multiplier') or 1
            try:
                multiplier = float(multiplier)
            except (TypeError, ValueError):
                multiplier = 1
            is_bonus = "bonus" in contest_id
            if "indiv" in contest_id:
                avg_indiv_score = 0
                if linked_users:
                    avg_indiv_score = db.execute(
                        "SELECT AVG(points) AS ap FROM contest_users WHERE contest_id=? AND user_id IN (?)",
                        contest_id,
                        linked_users
                    )[0]['ap'] or 0
                if is_bonus:
                    row['bonus_score'] += avg_indiv_score * multiplier
                else:
                    row['indiv_score'] += avg_indiv_score
                row['indiv_score'] += avg_indiv_score
                row['total_score'] += avg_indiv_score * multiplier
            elif "team" in contest_id:
                team_score_row = db.execute(
                    "SELECT points FROM contest_users WHERE contest_id=? AND user_id=?",
                    contest_id,
                    team_id
                )
                team_score = team_score_row[0]['points'] if team_score_row else 0
                if is_bonus:
                    row['bonus_score'] += team_score * multiplier
                else:
                    row['team_score'] += team_score
                row['team_score'] += team_score
                row['total_score'] += team_score * multiplier
            else:
                guts_score_row = db.execute(
                    "SELECT points FROM contest_users WHERE contest_id=? AND user_id=?",
                    contest_id,
                    team_id
                )
                guts_score = guts_score_row[0]['points'] if guts_score_row else 0
                if is_bonus:
                    row['bonus_score'] += guts_score * multiplier
                else:
                    row['guts_score'] += guts_score
                row['guts_score'] += guts_score
                row['total_score'] += guts_score * multiplier
        scoreboard.append(row)
    scoreboard.sort(key=lambda x: x['total_score'], reverse=True)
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
    tournaments_ended=db.execute("SELECT * FROM tournaments WHERE status=1")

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
    new_status = request.form.get("status")
    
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
    teams = db.execute("SELECT * FROM tournament_teams WHERE tournament_id=?", data[0]['id'])
    team_ids_raw = db.execute("SELECT team_user_id FROM tournament_teams WHERE tournament_id=?", data[0]['id'])
    team_ids = [team['team_user_id'] for team in team_ids_raw]
    for team in teams:
        # add new key called users that links to a list of user ids and username map
        team_users = db.execute("SELECT user_id FROM tournament_team_users WHERE team_user_id=? AND tournament_id=?", team['team_user_id'], data[0]['id'])
        team['name'] = db.execute("SELECT username FROM users WHERE id=?", team['team_user_id'])[0]['username']
        team['users'] = [{"id": user['user_id'], "username": db.execute("SELECT username FROM users WHERE id=?", user['user_id'])[0]['username']} for user in team_users]
    
    if request.method == "GET":
        return render_template("/tournament/edit_teamusers.html", data=data[0], teams=teams, team_ids=team_ids)
    
    user_lookup, available_users = build_user_lookup()
    missing_users = []
    invalid_users = []
    for team_id in team_ids:
        new_users_raw = request.form.getlist(f"userinput-{team_id}[]")
        new_users_list = json.loads(new_users_raw[0]) if new_users_raw else []
        new_users, missing, invalid = resolve_user_inputs(new_users_list, user_lookup, available_users)
        missing_users.extend(missing)
        invalid_users.extend(invalid)
        old_users = {val["user_id"] for val in db.execute("SELECT user_id FROM tournament_team_users WHERE team_user_id=? AND tournament_id=?", team_id, data[0]['id'])}
        to_delete = old_users - new_users
        if to_delete:
            db.execute("DELETE FROM tournament_team_users WHERE user_id IN (?) AND team_user_id=? AND tournament_id=?", list(to_delete), team_id, data[0]['id'])
        already_linked_users = {val["user_id"] for val in db.execute("SELECT user_id FROM tournament_team_users WHERE team_user_id=? AND tournament_id=?", team_id, data[0]['id'])}
        for user_id in new_users:
            if user_id not in already_linked_users:
                pass
                db.execute("INSERT INTO tournament_team_users (user_id, team_user_id, tournament_id) VALUES (?, ?, ?)", user_id, team_id, data[0]['id'])
    
    if missing_users:
        flash(f"Users not found: {', '.join(sorted(set(missing_users)))}.", "danger")
    if invalid_users:
        flash(f"Invalid users: {', '.join(sorted(set(invalid_users)))}.", "danger")
    flash("Team users successfully updated!", "success")
    return redirect("/admin/console")

@api.route("/edit/multipliers", methods=["GET", "POST"])
@perm_required(["ADMIN","SUPERADMIN","CONTENT_MANAGER"])
def edit_multipliers():
    data = db.execute("SELECT * FROM tournaments WHERE status=2 OR status=0")
    contests = db.execute("SELECT * FROM tournament_contests WHERE tournament_id=?", data[0]['id'])

    if request.method == "GET":
        return render_template("/tournament/edit_multipliers.html", data=data[0], contests=contests)
    
    for contest in contests:
        new_multiplier = request.form.get(f"multiplier-{contest['contest_id']}")
        if not new_multiplier:
            flash(f"Multiplier for contest {contest['contest_id']} cannot be empty.", "danger")
            return render_template("/tournament/edit_multipliers.html", data=data[0], contests=contests)
        db.execute("UPDATE tournament_contests SET score_multiplier=? WHERE contest_id=? AND tournament_id=?", new_multiplier, contest['contest_id'], data[0]['id'])
    
    flash("Multipliers successfully updated!", "success")
    return redirect("/admin/console")
