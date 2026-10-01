from flask import (Blueprint, flash, redirect, render_template, request)
import logging
import re
import json

from helpers import *  # noqa
from db import db
from services.legacy_identity import legacy_display_names
from services.tournament import compute_tournament_scoreboard
from services import site_config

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

def resolve_team_inputs(inputs):
    """Resolve what an admin typed into tournament_teams rows.

    Accepts a self-service team name, a legacy ``[TEAM]-*`` name, or a numeric
    legacy user id. Returns ``(team_ids, legacy_ids, missing)``.

    Self-service teams win a name clash: they are the identities admins manage
    now, and a legacy name has been released for re-registration anyway.
    """
    teams_by_name = {normalize_identifier(row["name"]): row["id"] for row in db.execute(
        "SELECT id, name FROM teams WHERE status='active'")}
    legacy_lookup, legacy_id_set = build_user_lookup(team_only=True)
    team_ids, legacy_ids, missing = set(), set(), []
    for entry in inputs:
        raw = (entry or "").strip()
        if not raw:
            continue
        normalized = normalize_identifier(raw)
        if normalized in teams_by_name:
            team_ids.add(teams_by_name[normalized])
            continue
        numeric = None
        if raw.isdigit():
            numeric = int(raw)
        else:
            match = re.search(r"\((\d+)\)", raw)
            if match:
                numeric = int(match.group(1))
        if numeric is not None:
            if numeric in legacy_id_set:
                legacy_ids.add(numeric)
            else:
                missing.append(raw)
            continue
        resolved = legacy_lookup.get(normalized)
        if resolved:
            legacy_ids.add(resolved)
        else:
            missing.append(raw)
    return team_ids, legacy_ids, missing


def linked_team_rows(tournament_id):
    """Linked teams as display rows: name, kind and roster size.

    The editor used to render bare numeric ids, so an admin reviewing a
    tournament saw "303, 315, 616" with no way to tell which teams those were.
    """
    rows = db.execute(
        "SELECT team_user_id, team_id FROM tournament_teams WHERE tournament_id=?",
        tournament_id)
    legacy_ids = [r["team_user_id"] for r in rows if r["team_user_id"]]
    team_ids = [r["team_id"] for r in rows if r["team_id"]]
    legacy_names = resolve_team_display_names(legacy_ids)
    team_names, team_sizes = {}, {}
    if team_ids:
        team_names = {r["id"]: r["name"] for r in db.execute(
            "SELECT id, name FROM teams WHERE id IN (?)", team_ids)}
        for r in db.execute(
                "SELECT team_id, COUNT(*) AS n FROM team_memberships "
                "WHERE team_id IN (?) AND status='active' GROUP BY team_id", team_ids):
            team_sizes[r["team_id"]] = r["n"]
    display = []
    for row in rows:
        if row["team_id"]:
            display.append({
                "value": team_names.get(row["team_id"], f"Team {row['team_id']}"),
                "label": team_names.get(row["team_id"], f"Team {row['team_id']}"),
                "kind": "team",
                "members": team_sizes.get(row["team_id"], 0),
            })
        else:
            name = legacy_names.get(row["team_user_id"])
            display.append({
                "value": name or str(row["team_user_id"]),
                "label": name or f"Legacy team {row['team_user_id']}",
                "kind": "legacy",
                "members": None,
            })
    return sorted(display, key=lambda item: item["label"].lower())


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
    archived = site_config.get(db, "archived_tournaments", [])
    if (isinstance(archived, list)
            and str(tournament_id) in {str(value) for value in archived}
            and not check_perm(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER", "SITE_TESTER"])):
        return render_template("error/404.html"), 404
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
        "SELECT team_user_id, team_id FROM tournament_teams WHERE tournament_id=? LIMIT ?",
        tournament_id, max_scoreboard_teams)

    # A tournament may hold both kinds of row at once: finished tournaments
    # still name legacy shared-login identities, while new ones name
    # self-service teams. Namespace the scoreboard keys so a legacy user id and
    # a team id that happen to share a number stay distinct rows.
    legacy_ids = [r['team_user_id'] for r in linked_teams if r['team_user_id']]
    new_team_ids = [r['team_id'] for r in linked_teams if r['team_id']]
    team_user_rows = db.execute(
        "SELECT team_user_id, user_id FROM tournament_team_users "
        "WHERE tournament_id=? AND team_user_id IN (?)",
        tournament_id, legacy_ids) if legacy_ids else []
    for row in team_user_rows:
        if row['team_user_id'] not in legacy_ids:
            legacy_ids.append(row['team_user_id'])

    team_members = {}
    for row in team_user_rows:
        team_members.setdefault(f"legacy:{row['team_user_id']}", []).append(row['user_id'])
    if new_team_ids:
        for row in db.execute(
                "SELECT team_id, user_id FROM team_memberships "
                "WHERE team_id IN (?) AND status='active'", new_team_ids):
            team_members.setdefault(f"team:{row['team_id']}", []).append(row['user_id'])

    team_ids = ([f"legacy:{tid}" for tid in sorted(set(legacy_ids))]
                + [f"team:{tid}" for tid in sorted(set(new_team_ids))])
    # Give every row a label up front. compute_tournament_scoreboard falls back
    # to "Team <key>", which would otherwise leak the namespace prefix for a row
    # whose user or team record has since been deleted.
    team_names = {key: f"Team {key.split(':', 1)[1]}" for key in team_ids}
    team_names.update({f"legacy:{tid}": name for tid, name
                       in resolve_team_display_names(sorted(set(legacy_ids))).items()})
    if new_team_ids:
        team_names.update({f"team:{row['id']}": row['name'] for row in db.execute(
            "SELECT id, name FROM teams WHERE id IN (?)", new_team_ids)})

    # A legacy team scored through its own user row; a self-service team scores
    # through its single team entry, so key each contest row by whichever
    # identity owns it.
    points = {}
    contest_ids = [c['contest_id'] for c in linked_contests]
    if contest_ids:
        for r in db.execute(
                "SELECT contest_id, user_id, team_id, points FROM contest_users "
                "WHERE contest_id IN (?)", contest_ids):
            # Two keys per row. The namespaced one scores the team's own rounds;
            # the raw user id is what individual rounds average over, since
            # team_members holds member user ids.
            points[(r['contest_id'], r['user_id'])] = r['points']
            key = f"team:{r['team_id']}" if r['team_id'] else f"legacy:{r['user_id']}"
            points[(r['contest_id'], key)] = r['points']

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
    linked_teams = linked_team_rows(data[0]['id'])
    
    if request.method == "GET":
        return render_template("/tournament/edit_tournament.html", data=data[0], linked_contest_ids=linked_contest_ids, linked_teams=linked_teams)
    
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
        return render_template("/tournament/edit_tournament.html", data=data[0], linked_contest_ids=linked_contest_ids, linked_teams=linked_teams)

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
            return render_template("/tournament/edit_tournament.html", data=data[0], linked_contest_ids=linked_contest_ids, linked_teams=linked_teams)
        if contest_id not in already_linked_contests:
            db.execute("INSERT INTO tournament_contests (contest_id, tournament_id) VALUES (?, ?)", contest_id, tournament_id)
    
    # Update linked teams
    resolved_team_ids, resolved_legacy, missing_teams = resolve_team_inputs(new_teams_input)
    existing = db.execute(
        "SELECT team_user_id, team_id FROM tournament_teams WHERE tournament_id=?",
        tournament_id)
    old_legacy = {r["team_user_id"] for r in existing if r["team_user_id"]}
    old_team_ids = {r["team_id"] for r in existing if r["team_id"]}

    drop_legacy = old_legacy - resolved_legacy
    if drop_legacy:
        db.execute("DELETE FROM tournament_teams WHERE team_user_id IN (?) AND tournament_id=?",
                   list(drop_legacy), tournament_id)
    drop_teams = old_team_ids - resolved_team_ids
    if drop_teams:
        db.execute("DELETE FROM tournament_teams WHERE team_id IN (?) AND tournament_id=?",
                   list(drop_teams), tournament_id)
    for legacy_id in resolved_legacy - old_legacy:
        db.execute("INSERT INTO tournament_teams (team_user_id, tournament_id) VALUES (?, ?)",
                   legacy_id, tournament_id)
    for team_id in resolved_team_ids - old_team_ids:
        db.execute("INSERT INTO tournament_teams (team_id, tournament_id) VALUES (?, ?)",
                   team_id, tournament_id)
    if missing_teams:
        flash(f"Teams not found: {', '.join(sorted(set(missing_teams)))}.", "danger")
    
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
    all_rows = db.execute(
        "SELECT * FROM tournament_teams WHERE tournament_id=?", tournament_id)
    # Only legacy identities still need their roster maintained here. A
    # self-service team's roster belongs to its captain, so this page shows it
    # read-only rather than offering a second, conflicting way to edit it.
    teams = [row for row in all_rows if row['team_user_id']]
    team_ids = [team['team_user_id'] for team in teams]
    managed_teams = []
    new_team_ids = [row['team_id'] for row in all_rows if row['team_id']]
    if new_team_ids:
        names = {r['id']: r['name'] for r in db.execute(
            "SELECT id, name FROM teams WHERE id IN (?)", new_team_ids)}
        roster = {}
        for r in db.execute(
                "SELECT tm.team_id, tm.role, u.username FROM team_memberships tm "
                "JOIN users u ON u.id = tm.user_id "
                "WHERE tm.team_id IN (?) AND tm.status='active' ORDER BY tm.id",
                new_team_ids):
            roster.setdefault(r['team_id'], []).append(
                {"username": r['username'], "role": r['role']})
        managed_teams = [{"name": names.get(tid, f"Team {tid}"),
                          "members": roster.get(tid, [])}
                         for tid in sorted(set(new_team_ids))]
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
        return render_template("/tournament/edit_teamusers.html", data=data[0],
                               teams=teams, team_ids=team_ids,
                               managed_teams=managed_teams)
    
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
