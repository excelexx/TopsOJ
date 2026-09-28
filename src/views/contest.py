from flask import (Blueprint, flash, redirect, render_template, request,
                   send_file, session, current_app as app)
import logging
import os
import shutil
import zipfile
import quicksort
from math import sqrt
import re
from re import match, search
from io import BytesIO

from helpers import *  # noqa
from db import db
from services.answers import answers_match
from services.guts import compile_safe_guts_regex, get_guts_rules
from services.legacy_identity import apply_legacy_names
from services import registration
from services.tournament_entries import (
    apply_team_names,
    approved_team_for,
    ensure_entry,
    is_team_contest,
    lock_roster,
    scoring_principal,
)
from services.scoring import amc_score
from services import contest_window
from services.styles import normalize_style, uses_bulk_answer_flow
from services.timeutils import format_hms, format_ms
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from werkzeug.utils import secure_filename


api = Blueprint("contest", __name__)
logger = logging.getLogger("TOPSOJ")

def record_window_start(contest_id, user_id):
    """Stamp when this entry's personal window opened. Never raises.

    ``end_time`` alone forces every later question to reconstruct the start from
    the *current* configured duration, so editing ``window_time_seconds``
    mid-contest silently rewrites how long everyone already underway has had.
    The start is the durable fact; record it, at millisecond resolution.
    """
    _stamp_column(contest_id, user_id, "started_at",
                  "could not record a window start")


def record_finish_time(contest_id, user_id):
    """Stamp this entry's finish to the millisecond. Never raises.

    Adding the column up-front and then writing is not reliable: SQLite caches a
    connection's view of the schema, so after another process (or, in the test
    suite, another test) recreates ``contest_users``, ``pragma_table_info`` can
    still report a column that the real table no longer has. Write first and
    repair on the actual failure instead of trusting the pre-check.

    A failure here costs a hundredth-of-a-second tiebreak on one scoreboard row.
    Letting it propagate would cost the contestant their whole submission, so it
    is swallowed and logged.
    """
    _stamp_column(contest_id, user_id, "finished_at",
                  "could not record a finish time")


def _stamp_column(contest_id, user_id, column, complaint):
    """Write ``now`` at millisecond resolution into ``column``. Never raises.

    Writes first and repairs on the actual failure rather than trusting a
    ``pragma_table_info`` pre-check: SQLite caches a connection's view of the
    schema, so the pragma can report a column the live table no longer has.

    Swallowed on failure by design. These stamps decide a tiebreak and a clock
    display; letting one propagate would cost the contestant the run they just
    typed, which is not a trade worth making.
    """
    sql = ("UPDATE contest_users SET %s=strftime('%%Y-%%m-%%d %%H:%%M:%%f','now') "
           "WHERE contest_id=:cid AND user_id=:uid" % column)
    try:
        db.execute(sql, cid=contest_id, uid=user_id)
        return
    except Exception:
        pass
    try:
        ensure_window_columns()
        db.execute(sql, cid=contest_id, uid=user_id)
    except Exception:
        logger.warning(
            f"{complaint} for user #{user_id} in contest {contest_id}",
            extra={"section": "contest"})


def ensure_window_columns():
    """Lazily add the millisecond window stamps to ``contest_users``.

    ``lastAC`` and ``end_time`` are written with ``datetime('now')``, so they
    resolve only to whole seconds -- fine for a multi-hour contest, useless for
    ranking a ten-minute speed round where a whole field lands in the same
    second. ``started_at`` and ``finished_at`` carry milliseconds, and anchoring
    on the start means elapsed time is one subtraction instead of a
    reconstruction from the currently configured duration.

    Both are nullable with no default, so every historical row reads back NULL
    and falls back to the ``end_time``/``lastAC`` behaviour exactly as before.
    Mirrors the lazy pattern in
    ``views/tournament.ensure_tournament_contest_columns``.

    Deliberately re-checks every call rather than caching the answer in a module
    global: the table is recreated between tests, so a cached "already added"
    would be wrong for every case after the first, and the check is one PRAGMA
    against an open connection. If ``contest_users`` does not exist yet, do
    nothing -- whatever creates it will create the columns too.
    """
    columns = {c["name"] for c in
               db.execute("SELECT name FROM pragma_table_info('contest_users')")}
    if not columns:
        return
    for name in ("started_at", "finished_at"):
        if name not in columns:
            db.execute("ALTER TABLE contest_users ADD COLUMN %s text" % name)


def ensure_contest_freeze_column():
    """Lazily add contests.freeze_seconds (0 = no scoreboard freeze)."""
    columns = {c["name"] for c in
               db.execute("SELECT name FROM pragma_table_info('contests')")}
    if "freeze_seconds" not in columns:
        db.execute(
            "ALTER TABLE contests ADD COLUMN freeze_seconds integer NOT NULL DEFAULT(0)")


def ensure_contest_problem_defaults_table():
    db.execute(
        ("CREATE TABLE IF NOT EXISTS contest_problem_defaults ("
         "contest_id varchar(32) NOT NULL PRIMARY KEY, "
         "score_type varchar(16) NOT NULL DEFAULT('static'), "
         "point_value integer, "
         "score_min integer, "
         "score_max integer, "
         "score_users integer, "
         "category varchar(64), "
         "submission_limit integer, "
         "total_problems integer, "
         "total_sets integer, "
         "problems_per_set integer, "
         "guts_enforce_naming boolean NOT NULL DEFAULT(1), "
         "guts_problem_id_regex varchar(128), "
         "guts_category_regex varchar(128), "
         "draft boolean NOT NULL DEFAULT(0), "
         "file_submit boolean NOT NULL DEFAULT(0))")
    )
    result = db.execute(
        "SELECT name FROM pragma_table_info('contest_problem_defaults')"
    )
    columns = {column["name"] for column in result}
    if "total_problems" not in columns:
        db.execute(
            "ALTER TABLE contest_problem_defaults ADD COLUMN total_problems integer"
        )
    if "total_sets" not in columns:
        db.execute(
            "ALTER TABLE contest_problem_defaults ADD COLUMN total_sets integer"
        )
    if "problems_per_set" not in columns:
        db.execute(
            "ALTER TABLE contest_problem_defaults ADD COLUMN problems_per_set integer"
        )
    if "guts_enforce_naming" not in columns:
        db.execute(
            "ALTER TABLE contest_problem_defaults ADD COLUMN guts_enforce_naming boolean NOT NULL DEFAULT(1)"
        )
    if "guts_problem_id_regex" not in columns:
        db.execute(
            "ALTER TABLE contest_problem_defaults ADD COLUMN guts_problem_id_regex varchar(128)"
        )
    if "guts_category_regex" not in columns:
        db.execute(
            "ALTER TABLE contest_problem_defaults ADD COLUMN guts_category_regex varchar(128)"
        )


def get_contest_problem_defaults(contest_id):
    ensure_contest_problem_defaults_table()
    defaults = db.execute(
        "SELECT * FROM contest_problem_defaults WHERE contest_id=:cid",
        cid=contest_id,
    )
    return defaults[0] if defaults else None


@api.route("/<contest_id>")
@login_required
def contest(contest_id):
    # Ensure contest exists
    contest_info = db.execute("SELECT * FROM contests WHERE id=:cid", cid=contest_id)
    if len(contest_info) != 1:
        return render_template("contest/contest_noexist.html"), 404

    # Team contests are entered as a member of an approved team, not by logging
    # in as one. The old gate tested users.team_account, which the self-service
    # migration disabled everywhere -- leaving team contests unenterable by
    # anyone at all. Authorization is now: an administrator linked your team to
    # this contest's tournament, and you are on its roster.
    team_contest = contest_info[0]["team_contest"]
    entry_team_id = None
    if team_contest and not check_perm(
            ["ADMIN", "SUPERADMIN", "CONTENT_MANAGER", "SITE_TESTER"]):
        entry_team_id = approved_team_for(db, contest_id, session["user_id"])
        if entry_team_id is None:
            # Registering is the act that says "I am competing", so paperwork
            # alone must not lock a registered contestant out of two of the
            # three rounds: give them a team of one if they never made a team,
            # or confirm the team whose captain never pressed the button.
            entry_team_id = registration.autoenrol_contestant(
                db, contest_id, session["user_id"])
        if entry_team_id is None:
            # Still nothing: say what to actually do, rather than stating a
            # requirement and leaving the contestant at a dead end.
            flash(
                "This is a team contest, so you need to be on a team that is "
                "entered in the tournament. Register at /summer/register and "
                "have your captain confirm the team — a team of one is fine.",
                "danger")
            return redirect("/contests")

    # Ensure contest started or user is admin
    started = datetime.now(timezone.utc) > datetime.strptime(contest_info[0]["start"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    if not started and not check_perm(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER", "SITE_TESTER"]):
        flash('The contest has not started yet!', 'danger')
        return redirect("/contests")
    
    group_id = db.execute("SELECT * FROM contest_users WHERE contest_id IN (SELECT id FROM contests WHERE group_id=:gid) AND user_id=:uid", gid=contest_info[0]["group_id"], uid=session["user_id"])
    if len(group_id) != 0 and contest_info[0]["group_id"]  and not check_perm(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER", "SITE_TESTER"]):
        if group_id[0]['contest_id'] != contest_id:
            flash(f"You are already participating in the contest with id {group_id[0]['contest_id']}, so you are not allowed to participate in this contest.", "danger")
            return redirect("/contests")
    
    from_contest_page = request.args.get("fcp", default=False, type=bool)
    if not from_contest_page:
        # Look the entry up by the team's scoring principal: a member who is not
        # the principal owns no row of their own and would otherwise be bounced
        # back to the landing page forever.
        seen_uid, _ = scoring_principal(db, contest_id, session["user_id"])
        in_contest = db.execute("SELECT * FROM contest_users WHERE contest_id=:cid AND user_id=:uid", cid=contest_id, uid=seen_uid)
        if not check_perm(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER"]) and len(in_contest) == 0:
            return redirect(f"/contest/{contest_id}/contestpage")

    if not can_view_private_entity(contest_info[0]["private"], contest_info[0]["private_org"]):
        return redirect("/contests")

    title = contest_info[0]["name"]
    scoreboard_key = contest_info[0]["scoreboard_key"]
    style = normalize_style(contest_info[0]['style'])
    contest_info[0]['style'] = style

    ended = contest_ended(contest_info)
    can_see_verdicts = (
        ended
        or bool(contest_info[0]["show_verdict"])
        or check_perm(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER"])
        or has_contest_perms(contest_id)
    )
    # A team's solves and submissions are recorded against the team's scoring
    # principal, not against whichever member pressed the button. Keying these
    # on session["user_id"] shows every member who is not the principal an
    # empty history -- and, on a guts paper, leaves them staring at a Set 2
    # that their own team has already unlocked.
    view_uid, _view_team = scoring_principal(db, contest_id, session["user_id"])
    solved_info = []
    if can_see_verdicts:
        solved_info = db.execute(
            "SELECT problem_id FROM contest_solved WHERE contest_id=:cid AND user_id=:uid",
            cid=contest_id, uid=view_uid)

    solved_data = set()
    for row in solved_info:
        solved_data.add(row["problem_id"])

    data = []
    info = db.execute(
        ("SELECT * FROM contest_problems WHERE contest_id=:cid AND draft=0 "
         "GROUP BY problem_id ORDER BY problem_id ASC, category ASC;"),
        cid=contest_id)

    solve_count = dict()
    for row in db.execute(("SELECT problem_id, COUNT(user_id) AS solves FROM "
                           "contest_solved WHERE contest_id=:cid AND user_id NOT IN ("
                           "SELECT user_id FROM contest_users WHERE contest_id=:cid AND "
                           "hidden=1) GROUP BY problem_id"), cid=contest_id):
        # Unreachable: contest_solved.problem_id is NOT NULL, so grouping by
        # it cannot produce a NULL key. Defensive guard.
        if row["problem_id"] is None:  # pragma: no cover
            continue
        solve_count[row["problem_id"]] = row["solves"]
    
    # Fetch required data outside the loop
    contest_lock_data = db.execute("SELECT DISTINCT problem_id, required_id FROM contest_lock WHERE contest_id=:cid",
                                cid=contest_id)
    contest_user_submissions = set(val["problem_id"] for val in db.execute("SELECT DISTINCT problem_id FROM submissions WHERE user_id=:uid AND contest_id=:cid", uid=view_uid, cid=contest_id))
    requirements_by_problem = {}
    for req in contest_lock_data:
        requirements_by_problem.setdefault(req['problem_id'], []).append(req['required_id'])

    for row in info:
        problem_id = row["problem_id"]
        requirements = requirements_by_problem.get(problem_id, [])
        required_subs = sum(1 for req in requirements if req in contest_user_submissions)
        keys = {
            "name": row["name"],
            "category": row["category"],
            "problem_id": problem_id,
            "solved": 1 if problem_id in solved_data else 0,
            "submitted": 1 if problem_id in contest_user_submissions else 0,
            "viewable": 1 if required_subs >= len(requirements) or style != 'guts' else 0,
            "required": sorted(requirements),
            "point_value": row["point_value"],
            "sols": solve_count[problem_id] if problem_id in solve_count else 0,
            "dynamic": 0 if row["score_users"] == -1 else 1,
        }
        data.append(keys)
    if style == 'guts':
        problems_per_set = db.execute(
            ("SELECT COUNT(category) as cnt FROM contest_problems "
             "WHERE category='Set 1' AND contest_id=:cid"),
            cid=contest_id,
        )[0]['cnt']
        viewable_categories = sorted([val['category'] for val in data if val['submitted'] and val['viewable']])
        set_numbers = [int(m.group(1)) for val in viewable_categories if 'Set' in val and (m := search(r"^Set (\d+)$", val))]
        highest_set = max((num for num in set_numbers if set_numbers.count(num) >= problems_per_set), default=None)
        if highest_set:
            highest_set += 1
            for row in data:
                if row['category'] == "Basic":
                    continue
                if int(row['category'].split(' ')[-1]) == highest_set:
                    break
                row['viewable'] = 2
    end_time_contest = contest_info[0]['end']
    scoreboard = contest_info[0]["scoreboard_visible"] or check_perm(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER"]) or has_contest_perms(contest_id)
    limit = contest_info[0]["default_submission_limit"]
    show_verdict = bool(contest_info[0]['show_verdict'])
    id_to_names = {row['problem_id']: row['name'] for row in data}
    submitted = {row['problem_id']: row['submitted'] for row in data}

    # A team plays through one shared entry, so a member joins the team's row
    # rather than acquiring an individual one. scoring_principal resolves to the
    # member unchanged outside team contests.
    entry_uid, _entry_team = scoring_principal(db, contest_id, session["user_id"])
    user_info = db.execute(
        "SELECT * FROM contest_users WHERE contest_id=:cid AND user_id=:uid",
        cid=contest_id, uid=entry_uid)
    time_left = 0
    first_time = False
    if len(user_info) == 0 and not ended:
        duration_seconds = 0
        if contest_info[0]["use_window_timer"]:
            duration_seconds = contest_info[0]['window_time_seconds']
            time_left = duration_seconds
        end_time = datetime.now(timezone.utc)+timedelta(seconds=duration_seconds) if started else datetime.strptime(contest_info[0]["start"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)+timedelta(seconds=duration_seconds)
        rating = db.execute("SELECT rating FROM users WHERE id=:uid", uid=session["user_id"])[0]["rating"]
        if entry_team_id is not None:
            # First member through the door freezes the roster and opens the
            # team's entry; everyone else finds it already there.
            lock_roster(db, contest_id, entry_team_id)
            ensure_entry(db, contest_id, entry_team_id, end_time=end_time, rating=rating)
            user_info = db.execute(
                "SELECT * FROM contest_users WHERE contest_id=:cid AND team_id=:tid",
                cid=contest_id, tid=entry_team_id)
        else:
            db.execute("INSERT INTO contest_users (contest_id, user_id, end_time, rating) VALUES(:cid, :uid, :end_time, :rating)",
                    cid=contest_id, uid=session["user_id"], end_time=end_time, rating=rating)
        db.execute("UPDATE users SET contests_completed=contests_completed+1 WHERE id=?",
                session["user_id"])
        if contest_info[0]["use_window_timer"] and started:
            record_window_start(contest_id, user_info[0]["user_id"]
                                if user_info else session["user_id"])
        first_time = True
    elif contest_info[0]["use_window_timer"] and not ended:
        win = contest_window.state(contest_info[0], user_info[0])
        if win.expired and not check_perm(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER"]):
            flash("Your timed window for this contest has expired. You may no longer view this contest until it ends.", "danger")
            return redirect("/contests")
        time_left = win.remaining
    if len(user_info) != 0 and user_info[0]["submitted"] and not check_perm(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER"]):
        flash("You have already submitted to this contest. You may no longer view this contest until it ends.", "danger")
        return redirect("/contests")
    ended = contest_ended(contest_info)
    if (not ended and started) or check_perm(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER","SITE_TESTER"]):
        end_time = db.execute("SELECT end_time FROM contest_users WHERE contest_id=:cid AND user_id=:uid", cid=contest_id, uid=session['user_id']) if contest_info[0]["use_window_timer"] else None
        if end_time:
            end_time = end_time[0]['end_time']
        # Format unconditionally. The old `if time_left:` skipped this when the
        # remaining time was exactly zero and leaked a raw float into the
        # countdown widget; remaining is now clamped at zero, so that is
        # reachable. No sign check is needed for the same reason.
        if time_left != "":
            time_left = format_hms(time_left)
    else:
        time_left = ""
        end_time = ""

    has_perm=check_perm(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER"])
    if bool(contest_info[0]['private']):
        orgid=contest_info[0]['private_org']
        has_perm=has_perm or has_org_perms(orgid)
        
    return render_template("contest/contest.html",
                           title=title, scoreboard_key=scoreboard_key, data=data, ended=ended,
                           username=session['username'], scoreboard=scoreboard, style=style,
                           your_solved=len(solved_data), your_total=len(data),
                           your_points=(user_info[0]['points'] if user_info else 0),
                           default_limit=limit, id_to_names=id_to_names, submitted=submitted,
                           show_verdict=show_verdict, time_left=time_left, end_time=end_time,
                           first_time=first_time, end_time_contest=end_time_contest,
                           private=bool(contest_info[0]['private']), private_org=contest_info[0]['private_org'], org_name=db.execute("SELECT name FROM organizations WHERE id=:id", id=contest_info[0]["private_org"])[0]["name"] if bool(contest_info[0]['private']) else "",
                           problem_cnt=db.execute("SELECT COUNT(*) as cnt FROM contest_problems WHERE contest_id=:cid", cid=contest_id)[0]['cnt'],
                           contest_id=contest_id, rated=contest_info[0]['rated'], scoreboard_visible=contest_info[0]['scoreboard_visible'], has_perm=has_perm)

@api.route('/<contest_id>/contestpage')
def contestpage(contest_id):
    contest_info = db.execute("SELECT * FROM contests WHERE id=:cid", cid=contest_id)
    if len(contest_info) != 1:
        return render_template("contest/contest_noexist.html"), 404
    
    if not can_view_private_entity(contest_info[0]["private"], contest_info[0]["private_org"]):
        return redirect("/contests")
    
    # Same reasoning as in contest(): resolve through the team's entry so the
    # landing page offers "continue" rather than "join" to every member.
    if session.get("user_id"):
        seen_uid, _ = scoring_principal(db, contest_id, session["user_id"])
        in_contest = len(db.execute("SELECT * FROM contest_users WHERE contest_id=:cid AND user_id=:uid", cid=contest_id, uid=seen_uid)) == 1
    else:
        in_contest = False
    logged_in = session.get("user_id") is not None
    
    group_contests = db.execute("SELECT * FROM contests WHERE group_id=:gid AND id!=:cid", gid=contest_info[0]["group_id"], cid=contest_id)
    
    return render_template("contest/contestpage.html", contest_info=contest_info[0], in_contest=in_contest, logged_in=logged_in, group_contests=group_contests)

@api.route('/<contest_id>/edit', methods=["GET", "POST"])
@perm_required(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER"])
def editcontest(contest_id):
    ensure_contest_freeze_column()
    data = db.execute("SELECT * FROM contests WHERE id=:cid", cid=contest_id)

    # Ensure contest exists
    if len(data) == 0:
        flash('That contest does not exist', 'danger')
        return redirect("/contests")

    if request.method == "GET":
        return render_template('contest/edit.html', data=data[0])

    # Reached via POST
    new_name = request.form.get("name")
    new_description_md = str(request.form.get("description_md")).replace('\r', '')
    new_description_html = str(sanitize_html(request.form.get("description_html"))).replace('\r', '')
    start = str(request.form.get("start"))
    end = str(request.form.get("end"))
    scoreboard_visible = bool(request.form.get("scoreboard_visible"))
    show_verdict = bool(request.form.get("show_verdict"))
    team = bool(request.form.get("team"))
    new_rated = bool(request.form.get("rated"))
    new_export_category = request.form.get("export_category")
    new_weight = float(request.form.get("weight") or 0)
    # Scoreboard freeze, entered in minutes before the end; stored as seconds.
    try:
        freeze_minutes = max(0, int(request.form.get("freeze_minutes") or 0))
    except ValueError:
        freeze_minutes = 0
    freeze_seconds = freeze_minutes * 60

    if not new_name:
        flash('Name cannot be empty', 'danger')
        return render_template('contest/edit.html', data=data[0]), 400
    if not new_description_md or not new_description_html:
        flash('Description cannot be empty', 'danger')
        return render_template('contest/edit.html', data=data[0]), 400

    # Ensure start and end dates are valid
    check_start = datetime.strptime(start, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=timezone.utc)
    check_end = datetime.strptime(end, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=timezone.utc)
    if check_end < check_start:
        flash('Contest cannot end before it starts!', 'danger')
        return render_template("contest/edit.html", data=data[0]), 400
    if not (0 <= new_weight <= 1):
        flash('Contest weight must be between 0 and 1, inclusive.', 'danger')
        return render_template("contest/edit.html", data=data[0]), 400

    ensure_contest_freeze_column()
    db.execute(("UPDATE contests SET name=?, start=datetime(?), end=datetime(?), "
                "scoreboard_visible=?, team_contest=?, show_verdict=?, export_category=?, rated=?, weight=?, freeze_seconds=? WHERE id=?"),
               new_name, start, end, scoreboard_visible, team, show_verdict, new_export_category, new_rated, new_weight, freeze_seconds, contest_id)

    write_file(f'metadata/contests/{contest_id}/description.md', new_description_md)
    write_file(f'metadata/contests/{contest_id}/description.html', new_description_html)

    logger.info((f"User #{session['user_id']} ({session['username']}) updated "
                 f"contest {contest_id}"), extra={"section": "contest"})
    flash('Contest successfully edited', 'success')
    return redirect("/contests")


@api.route("/<contest_id>/delete", methods=["GET", "POST"])
@perm_required(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER"])
def delete_contest(contest_id):
    # Ensure contest exists
    if not contest_exists(contest_id):
        return render_template("contest/contest_noexist.html")

    if request.method == "GET":
        return render_template("contest/delete_confirm.html", data=contest_id)

    # Reached using POST

    db.execute("BEGIN")
    db.execute("DELETE FROM contests WHERE id=:cid", cid=contest_id)
    db.execute("DELETE FROM contest_users WHERE contest_id=:cid", cid=contest_id)
    db.execute("DELETE FROM contest_solved WHERE contest_id=:cid", cid=contest_id)
    db.execute("DELETE FROM contest_problems WHERE contest_id=:cid", cid=contest_id)
    db.execute("COMMIT")

    # The DELETEs above are already committed; a metadata directory that is
    # missing (or partly removed) must not turn a completed delete into a 500.
    shutil.rmtree('metadata/contests/' + contest_id, ignore_errors=True)

    logger.info((f"User #{session['user_id']} ({session['username']}) deleted "
                 f"contest {contest_id}"), extra={"section": "contest"})
    flash('Contest successfully deleted', 'success')
    return redirect("/contests")


@api.route("/<contest_id>/notify", methods=['GET', 'POST'])
@admin_required
def contest_notify(contest_id):
    if request.method == "GET":
        return render_template('contest/notify.html')

    subject = request.form.get("subject")
    if not subject:
        flash('Must provide subject', 'danger')
        return render_template('contest/notify.html'), 400
    message = request.form.get("message")
    if not message:
        flash('Must provide message', 'danger')
        return render_template('contest/notify.html'), 400

    data = db.execute(("SELECT email FROM contest_users JOIN users on user_id=users.id "
                       "WHERE contest_users.contest_id=:cid"),
                      cid=contest_id)
    emails = [participant["email"] for participant in data]
    if not app.config['TESTING']:
        if not send_email(subject, app.config['MAIL_DEFAULT_SENDER'], [], message, emails):
            flash('Unable to send contest notification emails. Please try again later.', 'danger')
            return render_template('contest/notify.html'), 503

    logger.info((f"User #{session['user_id']} ({session['username']}) sent a "
                 f"notification email to participants of contest {contest_id}"),
                extra={"section": "problem"})
    flash('Participants successfully notified', 'success')
    return redirect("/contest/" + contest_id)


@api.route("/<contest_id>/drafts")
@perm_required(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER"])
def contest_drafts(contest_id):
    # Ensure contest exists
    contest_info = db.execute("SELECT * FROM contests WHERE id=:cid", cid=contest_id)
    if len(contest_info) != 1:
        return render_template("contest/contest_noexist.html"), 404

    data = db.execute("SELECT * FROM contest_problems WHERE contest_id=:cid AND draft=1",
                      cid=contest_id)

    return render_template("contest/draft_problems.html",
                           title=contest_info[0]["name"], data=data)

@api.route("/<contest_id>/gradepage/<problem_id>")
@cadmin_perm_required(["ADMIN","SUPERADMIN","CONTENT_MANAGER","PROBLEM_MANAGER"])
def gradepage(contest_id, problem_id):
    # Ensure contest exists
    contest_info = db.execute("SELECT * FROM contests WHERE id=:cid", cid=contest_id)
    if len(contest_info) != 1:
        return render_template("contest/contest_noexist.html"), 404

    style = normalize_style(contest_info[0]['style'])
    contest_info[0]['style'] = style
    if style != 'full_solution':
        flash("You can only grade a Full Solution style contest","danger")
        return redirect("/contests")

    #ensure problem exists
    problem_info = db.execute(("SELECT * FROM contest_problems WHERE contest_id=:cid AND "
                        "problem_id=:pid"),
                        cid=contest_id, pid=problem_id)
    if len(problem_info) != 1:
        flash("Problem no exists","danger")
        return redirect("/contests")
        
    ungraded_sub = db.execute("SELECT submissions.*, users.username AS username FROM submissions JOIN users ON submissions.user_id = users.id WHERE contest_id=? AND problem_id=? AND graded=0", contest_id, problem_id)
    graded_sub = db.execute("SELECT submissions.*, users.username AS username FROM submissions JOIN users ON submissions.user_id = users.id WHERE contest_id=? AND problem_id=? AND graded=1", contest_id, problem_id)

    eastern = ZoneInfo('US/Eastern')
    for sub in ungraded_sub:
        sub['date'] = datetime.strptime(sub['date'], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).astimezone(eastern)
    for sub in graded_sub:
        sub['date'] = datetime.strptime(sub['date'], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).astimezone(eastern)

    return render_template("/contest/gradepage.html",ungraded_sub=ungraded_sub, graded_sub=graded_sub, contest_info=contest_info[0], problem_info=problem_info[0])
    
@api.route("/<contest_id>/grade/<problem_id>/<user_id>", methods=['GET', 'POST'])
@cadmin_perm_required(["ADMIN","SUPERADMIN","CONTENT_MANAGER","PROBLEM_MANAGER"])
def grading(contest_id, problem_id, user_id):
    # Ensure contest exists
    contest_info = db.execute("SELECT * FROM contests WHERE id=:cid", cid=contest_id)
    if len(contest_info) != 1:
        return render_template("contest/contest_noexist.html"), 404

    user_window = db.execute("SELECT end_time FROM contest_users WHERE contest_id=:cid AND user_id=:uid", cid=contest_id, uid=user_id)
    if not user_window:
        flash("That user is not a participant in this contest.", "danger")
        return redirect(f'/contest/{contest_id}/gradepage/{problem_id}')
    user_end_time = user_window[0]['end_time']
    # Non-windowed contests have no end_time; treat that as "window over" so
    # grading is allowed rather than crashing on strptime(None).
    window_ended = (user_end_time is None
                    or datetime.now(timezone.utc) > datetime.strptime(user_end_time, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc))

    if not window_ended:
        flash("You can only grade this user if their window has ended.","danger")
        return redirect(f'/contest/{contest_id}/gradepage/{problem_id}')
    style = normalize_style(contest_info[0]['style'])
    contest_info[0]['style'] = style
    if style != 'full_solution':
        flash("You can only grade a Full Solution style contest","danger")
        return redirect("/contests")

    #ensure problem exists
    problem_info = db.execute(("SELECT * FROM contest_problems WHERE contest_id=:cid AND "
                        "problem_id=:pid"),
                        cid=contest_id, pid=problem_id)
    if len(problem_info) != 1:
        flash("Problem does not exist.","danger")
        return redirect(f'/contest/{contest_id}')

    if str(session.get('user_id')) == user_id:
        flash("You cannot grade your own submission","danger")
        return redirect(f'/contest/{contest_id}/gradepage/{problem_id}')

    #Ensure submission exists
    submissions=db.execute("SELECT * FROM submissions WHERE contest_id=:cid AND problem_id=:pid AND user_id=:uid", cid=contest_id, pid=problem_id, uid=user_id)

    if len(submissions)==0:
        flash("This submission doesn't exist","danger")
        return redirect(f'/contest/{contest_id}')
    
    already_graded = db.execute("SELECT * FROM submissions WHERE contest_id=:cid AND problem_id=:pid AND user_id=:uid AND graded=1", cid=contest_id, pid=problem_id, uid=user_id)

    if request.method=="GET":
        #construct folder name
        filepath = f"dl/{contest_id}/{user_id}/{problem_id}"

        if not os.path.exists(filepath):
            flash("This submission has no file attached. This is abnormal. Please report to development team","danger")
            return redirect(f'/contest/{contest_id}/gradepage/{problem_id}')

        files=os.listdir(filepath)
        quicksort.quicksort(files,0,len(files)-1)

        if len(os.listdir(filepath))>=1 and os.path.isfile(os.path.join(filepath,os.listdir(filepath)[-1])):
            filepath=os.path.join(filepath,os.listdir(filepath)[-1])

            encoded_string=f"/subfile/{contest_id}/{problem_id}/{user_id}"

            ext = os.path.splitext(filepath)[1].lower()
            username = db.execute("SELECT username FROM users WHERE id=:uid", uid=user_id)[0]['username']
            
            curr_points = -1 if len(already_graded) == 0 else db.execute("SELECT point_gained FROM submissions WHERE contest_id=:cid AND problem_id=:pid AND user_id=:uid", cid=contest_id, pid=problem_id, uid=user_id)[0]['point_gained']
            
            feedback = ""
            if os.path.exists(f"dl/{contest_id}/{user_id}/{problem_id}feedback.txt"):
                with open(f"dl/{contest_id}/{user_id}/{problem_id}feedback.txt","r") as fo:
                    feedback=fo.read()
                    fo.close()
            
            #debug(str(feedback)+"\n"+str(os.path.exists(f"dl/{contest_id}/{user_id}/{problem_id}feedback.txt"))+"\n"+f"dl/{contest_id}/{user_id}/{problem_id}feedback.txt")

            return render_template("/contest/grading.html",contest_info=contest_info[0], problem_info=problem_info[0], user_id=user_id,
                               encoded=encoded_string, ext=ext, username=username, curr_points=curr_points, feedback=feedback)
        else:
            flash("This submission has no file attached. This is abnormal. Please report to development team","danger")
            return redirect(f'/contest/{contest_id}/gradepage/{problem_id}')

    #reached via post
    point = str(request.form.get('point'))
    feedback = str(request.form.get('feedback'))

    #construct folder name
    filepath = f"dl/{contest_id}/{user_id}/{problem_id}"

    BASE_DIR = os.path.abspath("dl")
    if not os.path.commonpath([BASE_DIR, os.path.abspath(filepath)]) == BASE_DIR:
        flash("Bad file location")
        return redirect('/')#no files outside "dl"

    if not os.path.exists(filepath):
        flash("This submission has no file attached. This is abnormal. Please report to development team")
        return redirect('/')
    
    with open(filepath+"feedback.txt","w") as fo:
        fo.write(feedback)
        fo.close()

    if not point.isdigit():
        flash("Bad point value","danger")
        return redirect(f'/contest/{contest_id}/grade/{problem_id}/{user_id}')
    point = int(point)
    if point < 0 or point > problem_info[0]['point_value']:
        flash("Bad point value","danger")
        return redirect(f'/contest/{contest_id}/grade/{problem_id}/{user_id}')
    
    if len(already_graded) != 0:
        prev_points_gained = db.execute("SELECT point_gained FROM submissions WHERE contest_id=:cid AND problem_id=:pid AND user_id=:uid", cid=contest_id, pid=problem_id, uid=user_id)[0]['point_gained']
        db.execute("UPDATE contest_users SET points=points-:point WHERE contest_id=:cid AND user_id=:uid",
                   cid=contest_id, uid=user_id, point=prev_points_gained)
    
    db.execute("UPDATE contest_users SET points=points+:point WHERE contest_id=:cid AND user_id=:uid",
               cid=contest_id, uid=user_id, point=point)
    
    db.execute("UPDATE submissions SET graded=1, point_gained=:point WHERE contest_id=:cid AND problem_id=:pid AND user_id=:uid",
                cid=contest_id, pid=problem_id, uid=user_id, point=point)
    
    submission_time = db.execute("SELECT date FROM submissions WHERE contest_id=:cid AND problem_id=:pid AND user_id=:uid", cid=contest_id, pid=problem_id, uid=user_id)[0]['date']
    db.execute("UPDATE contest_users SET lastAC=:time WHERE contest_id=:cid AND user_id=:uid",
                time=submission_time, cid=contest_id, uid=user_id)
    
    flash("Successfully graded this submission.","success")
    return redirect(f'/contest/{contest_id}/gradepage/{problem_id}')

@api.route("/<contest_id>/problem/<problem_id>", methods=["GET", "POST"])
@login_required
def contest_problem(contest_id, problem_id):
    # Ensure contest and problem exist
    if not contest_exists(contest_id):
        return render_template("contest/contest_noexist.html"), 404
    
    # In a team contest every member's work scores to the team's one entry,
    # so `uid` below is the team's scoring principal: a shared submission
    # limit, and a problem solved by one member solved for the team.
    # `submitter_id` keeps the human who actually pressed submit. Outside
    # team contests the two are the same value and nothing changes.
    submitter_id = session["user_id"]
    uid, entry_team_id = scoring_principal(db, contest_id, submitter_id)
    
    contest_info = db.execute("SELECT * FROM contests WHERE id=:cid", cid=contest_id)
    contest_info[0]["style"] = normalize_style(contest_info[0]["style"])
    if not can_view_private_entity(contest_info[0]["private"], contest_info[0]["private_org"]):
        return redirect("/contests")

    privileged = check_perm(
        ["ADMIN", "SUPERADMIN", "CONTENT_MANAGER", "SITE_TESTER"])
    participant = db.execute(
        "SELECT submitted, points, end_time FROM contest_users "
        "WHERE contest_id=? AND user_id=?", contest_id, uid)
    # Entering a contest is an explicit action through its landing/start flow.
    # A guessed deep link must never silently enroll a user or bypass team,
    # group, and acknowledgement restrictions.
    if not privileged and not contest_ended(contest_info) and not participant:
        flash("Join the contest before opening its problems.", "danger")
        return redirect(f"/contest/{contest_id}/contestpage")
    if (request.method == "POST" and not privileged
            and contest_ended(db.execute("SELECT * FROM contests WHERE id=?", contest_id))):
        flash("This contest has ended; submissions are closed.", "danger")
        return redirect(f"/contest/{contest_id}")

    # blitz answers every problem on the one page; there is no per-problem view
    # to land on, and bouncing back keeps a stray deep link from costing time.
    if contest_info[0]["style"] in ["amc", "aime", "blitz"]:
        return redirect(f"/contest/{contest_id}")

    # check if problem is viewable if it is a guts contest
    style = contest_info[0]['style']  # already normalized (euclid -> full_solution) above
    if style == 'guts':
        # Count the submissions of the *scoring principal*, not of the human
        # browsing. In a team guts round every submission is stored against the
        # team's principal, so testing session["user_id"] meant a set unlocked
        # only for whichever member happened to be that principal -- everyone
        # else stayed locked out of sets 2+ for the whole round.
        raw = db.execute(("SELECT DISTINCT required_id FROM contest_lock "
                                      "WHERE problem_id=:pid AND contest_id=:cid"),
                                      pid=problem_id, cid=contest_id)
        requirements = set(req["required_id"] for req in raw)
        valid = db.execute(("SELECT COUNT(DISTINCT problem_id) AS cnt FROM submissions WHERE user_id=:uid "
                            "AND contest_id=:cid_query AND problem_id IN "
                            "(SELECT DISTINCT required_id FROM contest_lock WHERE "
                            "contest_id=:cid_req AND problem_id=:pid)"),
                            uid=uid, cid_query=contest_id, cid_req=contest_id, pid=problem_id)[0]["cnt"]
        if valid != len(requirements) and not check_perm(["ADMIN", "SUPERADMIN"]):
            flash('You have not solved the required problems to view this question!', 'danger')
            return redirect(f"/contest/{contest_id}")

    # Ensure contest started or user is admin
    start = datetime.strptime(contest_info[0]["start"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    started = datetime.now(timezone.utc) > start

    if datetime.now(timezone.utc) < start and not check_perm(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER", "SITE_TESTER"]):
        flash('The contest has not started yet!', 'danger')
        return redirect("/contests")

    check = db.execute(("SELECT * FROM contest_problems WHERE contest_id=:cid AND "
                        "problem_id=:pid"),
                        cid=contest_id, pid=problem_id)
    if len(check) != 1 or (check[0]["draft"] and not check_perm(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER"])):
        return render_template("contest/contest_problem_noexist.html"), 404

    ended = contest_ended(contest_info)
    show_verdict = bool(contest_info[0]['show_verdict'])

    # Check if problem is solved
    check[0]["solved"] = len(db.execute(("SELECT * FROM contest_solved WHERE contest_id=:cid AND "
                                         "problem_id=:pid AND user_id=:uid"),
                                         cid=contest_id, pid=problem_id, uid=uid)) == 1

    limit = db.execute(("SELECT submission_limit AS sub_lim FROM contest_problems "
                        "WHERE contest_id=:cid AND problem_id=:pid"),
                        cid=contest_id, pid=problem_id)[0]["sub_lim"]
    if limit == 0:
        limit = db.execute("SELECT default_submission_limit AS sub_lim FROM contests WHERE id=:cid", cid=contest_id)[0]["sub_lim"]

    # Submissions used / remaining for this problem so the page can show a
    # persistent counter (same window math as the post-submit flash). None means
    # unlimited (admins/content managers, or an unlimited -1 limit).
    if check_perm(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER"]) or limit == -1:
        check[0]["subs_left"] = None
    else:
        _used = db.execute(
            ("SELECT COUNT(*) AS cnt FROM submissions WHERE user_id=:uid "
             "AND contest_id=:cid AND problem_id=:pid AND date > :start"),
            uid=uid, cid=contest_id, pid=problem_id, start=start)[0]["cnt"]
        check[0]["subs_used"] = _used
        check[0]["subs_left"] = max(limit - _used, 0)

    total_problems = db.execute("SELECT COUNT(problem_id) AS cnt FROM contest_problems WHERE contest_id=:cid", cid=contest_id)[0]["cnt"]
    nxt_id = prev_id = nxt_set_id = prev_set_id = None
    can_next, can_prev = False, False
    can_next_set, can_prev_set = False, False
    if style not in ['guts', 'full_solution']:
        if problem_id == "basic":
            can_next = True
            nxt_id = "p01"
        else:
            # Next/prev navigation assumes the "pNN" problem-id convention;
            # skip it gracefully for problems that don't follow it.
            try:
                problem_number = int(problem_id[1:])
            except ValueError:
                problem_number = None
            if problem_number is not None:
                can_next = problem_number < total_problems
                can_prev = problem_number > 1
                if can_next:
                    nxt_id = "p" + str(problem_number + 1).zfill(2)
                if can_prev:
                    prev_id = "p" + str(problem_number - 1).zfill(2)
    elif style == "full_solution":
        problem_rows = db.execute(
            "SELECT problem_id FROM contest_problems WHERE contest_id=:cid",
            cid=contest_id,
        )

        def sort_key(raw_id):
            pid = raw_id if isinstance(raw_id, str) else str(raw_id)
            try:
                return (0, int(pid))
            except (TypeError, ValueError):
                return (1, pid)

        problem_ids = sorted(
            (str(row["problem_id"]) for row in problem_rows if row["problem_id"] is not None),
            key=sort_key,
        )
        if problem_id in problem_ids:
            current_index = problem_ids.index(problem_id)
            if current_index < len(problem_ids) - 1:
                can_next = True
                nxt_id = problem_ids[current_index + 1]
            if current_index > 0:
                can_prev = True
                prev_id = problem_ids[current_index - 1]
    else:
        if problem_id == "basic":
            can_next_set = True
            can_next = False
            can_prev = False
            nxt_set_id = "s1p1"
        elif problem_id != "set_bonus":
            problems_per_set = db.execute(
                ("SELECT COUNT(*) as cnt FROM contest_problems "
                 "WHERE category='Set 1' AND contest_id=:cid"),
                cid=contest_id,
            )[0]['cnt']
            categories = db.execute(
                ("SELECT category FROM contest_problems "
                 "WHERE category LIKE 'Set%' AND contest_id=:cid"),
                cid=contest_id,
            )
            total_sets = max(
                (int(val['category'].split(' ')[-1]) for val in categories),
                default=0,
            )
            match_id = re.match(r"^s(\d+)p(\d+)$", problem_id)
            if not match_id:
                if check_perm(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER", "PROBLEM_MANAGER"]):
                    flash("Guts contest problem IDs should follow the format s1p1.", "warning")
            else:
                set_number, problem_number = map(int, match_id.groups())
                if set_number < total_sets:
                    can_next_set = True
                    nxt_set_id = f"s{set_number + 1}p1"
                if set_number > 1:
                    can_prev_set = True
                    prev_set_id = f"s{set_number - 1}p3"
                if problem_number < problems_per_set:
                    can_next = True
                    nxt_id = f"s{set_number}p{problem_number + 1}"
                if problem_number > 1:
                    can_prev = True
                    prev_id = f"s{set_number}p{problem_number - 1}"

    def build_problem_url(pid):
        return f"/contest/{contest_id}/problem/{pid}" if pid else ""

    nxt = build_problem_url(nxt_id)
    prev = build_problem_url(prev_id)
    nxt_set = build_problem_url(nxt_set_id)
    prev_set = build_problem_url(prev_set_id)
    # `ended` and `started` were already computed above and nothing here changes
    # the contest's start/end, so they're reused rather than recomputed.
    if not ended and started:
        _end_rows = db.execute(
            "SELECT end_time FROM contest_users WHERE contest_id=:cid AND user_id=:uid",
            cid=contest_id, uid=session["user_id"])
        time_left = 0
        if contest_info[0]["use_window_timer"]:
            win = contest_window.state(contest_info[0],
                                       _end_rows[0] if _end_rows else None)
            if win.expired and not check_perm(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER"]):
                flash("Your timed window for this contest has expired. You may no longer view this contest until it ends.", "danger")
                return redirect("/contests")
            time_left = win.remaining
        end_time = db.execute("SELECT end_time FROM contest_users WHERE contest_id=:cid AND user_id=:uid", cid=contest_id, uid=session['user_id'])[0]['end_time'] if contest_info[0]["use_window_timer"] else None

        # Format unconditionally; see the note in contest(). remaining is
        # clamped at zero, so an expired window renders 00:00:00 rather
        # than leaking a float or a negative duration.
        if time_left != "":
            time_left = format_hms(time_left)
    else:
        time_left = ""
        end_time = ""
    last_sub = db.execute("SELECT submitted AS ans FROM submissions WHERE user_id=:uid AND contest_id=:cid AND problem_id=:pid ORDER BY date DESC LIMIT 1", uid=uid, cid=contest_id, pid=problem_id)

    # Resolve the private-org name once instead of re-running this subquery in
    # each of the handler's render branches below.
    private = bool(contest_info[0]['private'])
    private_org = contest_info[0]['private_org']
    org_name = db.execute("SELECT name FROM organizations WHERE id=:id",
                          id=private_org)[0]["name"] if private else ""
    saved_answer = session.get('drafts', {}).get(contest_id, {}).get(problem_id, "")

    def render_problem(status=None, **extra):
        """Render the contest problem page with this handler's shared context.

        Every branch below differs only by a preceding flash and (rarely) a
        status code; the long, identical kwargs list previously appeared inline
        ~8 times. ``extra`` overrides any shared kwarg.
        """
        # Seconds until the round closes, computed here rather than from the
        # end timestamp in the browser: a contestant with a skewed clock would
        # otherwise auto-submit at the wrong moment. -1 means no deadline.
        try:
            _round_end = datetime.strptime(
                contest_info[0]['end'], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
            seconds_left_contest = max(0, int(
                (_round_end - datetime.now(timezone.utc)).total_seconds()))
        except (TypeError, ValueError):
            seconds_left_contest = -1
        kwargs = dict(
            has_contest_perms=has_contest_perms, data=check[0], ended=ended,
            username=session['username'], sub_lim=limit, show_verdict=show_verdict,
            can_next=can_next, can_prev=can_prev, nxt=nxt, prev=prev,
            can_next_set=can_next_set, can_prev_set=can_prev_set, nxt_set=nxt_set,
            prev_set=prev_set, time_left=time_left, end_time=end_time,
            last_sub=last_sub, saved_answer=saved_answer, private=private,
            style=contest_info[0]['style'], private_org=private_org, org_name=org_name,
            seconds_left_contest=seconds_left_contest)
        kwargs.update(extra)
        page = render_template("contest/contest_problem.html", **kwargs)
        return (page, status) if status else page

    # Check if user is disqualified and in the contest
    user = db.execute(
        "SELECT * FROM contest_users WHERE user_id=:uid AND contest_id=:cid",
        uid=uid, cid=contest_id)
    if len(user) > 0 and user[0]["points"] == -999999:
        flash('You are disqualified from this contest', 'danger')
        return render_problem()

    if uses_bulk_answer_flow(contest_info[0]['style']) and not check[0]['file_submit']:
        if request.method == "POST":
            ans = request.form.get("answer")
            if not ans or not verify_flag(ans):
                flash('Invalid answer', 'danger')
            else:
                session.setdefault('drafts', {}).setdefault(contest_id, {})[problem_id] = ans
                saved_answer = ans
                flash('Answer saved for preview. Use the preview page to submit all answers.', 'success')
        return render_problem()

    if request.method == "GET":
        return render_problem()

    ALLOWED_EXTENSIONS = {'png', 'jpg', 'jpeg', 'pdf'}
    MAX_SIZE_MB = {'png': 10, 'jpg': 10, 'jpeg': 10, 'pdf': 10}

    def allowed_file(filename):
        return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS

    def get_file_size(file):
        file.seek(0, os.SEEK_END)
        size = file.tell()
        file.seek(0)
        return size

    if check[0]['file_submit']:
        # Handle file upload.
        file = request.files.get("file")
        if not file or file.filename == '':
            flash('No file selected', 'danger')
            return render_problem()

        filename = secure_filename(str(file.filename))
        if not allowed_file(filename):
            flash("Invalid file type. Only PNG, JPEG, and PDF files are allowed.", 'danger')
            return render_problem()

        file_extension = filename.rsplit('.', 1)[1].lower()
        file_size = get_file_size(file)
        max_size = MAX_SIZE_MB[file_extension] * 1024 * 1024
        if file_size > max_size:
            flash(f"File is too large. Maximum size for {file_extension.upper()} files is {MAX_SIZE_MB[file_extension]} MB.", 'danger')
            return render_problem()

        # Ensure a single submission record per user per problem.
        submissions = db.execute(
            "SELECT * FROM submissions WHERE problem_id=:pid AND contest_id=:cid AND user_id=:uid",
            pid=problem_id, cid=contest_id, uid=uid
        )
        if len(submissions) == 0:
            db.execute(
                ("INSERT INTO submissions(user_id, problem_id, contest_id, correct, "
                 "submitted_by) VALUES(:uid, :pid, :cid, 1, :by)"),
                uid=uid, pid=problem_id, cid=contest_id, by=submitter_id
            )
        db.execute(
            "UPDATE submissions SET date=datetime('now') WHERE problem_id=:pid AND contest_id=:cid AND user_id=:uid",
            pid=problem_id, cid=contest_id, uid=uid
        )
        db.execute(
            "UPDATE submissions SET graded=0 WHERE problem_id=:pid AND contest_id=:cid AND user_id=:uid",
            pid=problem_id, cid=contest_id, uid=uid
        )

        timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        upload_dir = os.path.join("dl", str(contest_id), str(uid), str(problem_id))
        os.makedirs(upload_dir, exist_ok=True)
        new_filename = f"{timestamp}.{file_extension}"
        file_path = os.path.join(upload_dir, new_filename)
        file.save(file_path)

        flash('File uploaded successfully', 'success')
        return redirect(f"/contest/{contest_id}/problem/{problem_id}")
            
    else:
        ans = request.form.get("answer")
        if not ans or not verify_flag(ans):
            flash('Invalid answer', 'danger')
            return render_problem(status=400)

        # Ensure contest hasn't ended
        if ended:
            if ans != check[0]["flag"]:
                flash('Your answer is incorrect', 'danger')
                return redirect(f"/contest/{contest_id}/problem/{problem_id}")
            flash('Congratulations! You have solved this problem!', 'success')

            check1 = db.execute(("SELECT * FROM contest_solved WHERE contest_id=:cid "
                             "AND user_id=:uid AND problem_id=:pid"),
                            cid=contest_id, uid=uid, pid=problem_id)
            if len(check1) == 0:
                db.execute(("INSERT INTO contest_solved(contest_id, user_id, problem_id) "
                            "VALUES(:cid, :uid, :pid)"),
                           cid=contest_id, pid=problem_id, uid=uid)


            check[0]["solved"] = True
            return redirect(f"/contest/{contest_id}/problem/{problem_id}")

        sub_cnt = db.execute(("SELECT COUNT(*) AS cnt FROM submissions WHERE user_id=:uid "
                              "AND contest_id=:cid AND problem_id=:pid AND date > :start"),
                              uid=uid, cid=contest_id, pid=problem_id, start=start)[0]["cnt"]+1

        # if user is not admin or limit is infinite
        if (sub_cnt > limit and limit != -1 and started) and not check_perm(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER"]):
            flash(f'You have reached your submission limit of {limit} for this question. You may no longer submit.', 'warning')
            return render_problem()

        # Verdict and the recorded `correct` flag must use the SAME comparison,
        # or a normalized-but-not-identical answer is stored correct while the
        # user is told it's wrong (and gets no points). answers_match handles
        # whitespace/case/format normalization.
        is_correct = answers_match(ans, check[0]["flag"])
        db.execute(("INSERT INTO submissions(date, user_id, problem_id, contest_id, correct, "
             "submitted, submitted_by) "
             "VALUES(datetime('now'), :uid, :pid, :cid, :correct, :flag, :by)"),
            uid=uid, pid=problem_id, cid=contest_id,
            correct=is_correct, flag=ans, by=submitter_id)

        # Check if answer is correct
        if not is_correct:
            left = str(limit-sub_cnt)
            if check_perm(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER"]) or limit == -1:
                left = '\u221e' # infinity symbol
            if (show_verdict or not started) or check_perm(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER"]):
                flash(f'Your answer is incorrect. You have {left} submission(s) left.', 'danger')
            else:
                flash(f'Your submission has been successfully recorded into our database. You have {left} submission(s) left.', 'success')
            return redirect(f"/contest/{contest_id}/problem/{problem_id}")

        # Check if user has already found this flag
        check1 = db.execute(("SELECT * FROM contest_solved WHERE contest_id=:cid "
                             "AND user_id=:uid AND problem_id=:pid"),
                            cid=contest_id, uid=uid, pid=problem_id)
        if len(check1) == 0:
            if check[0]["score_users"] != -1:  # Dynamic scoring
                update_dyn_score(contest_id, problem_id)
            else:  # Static scoring
                db.execute(("INSERT INTO contest_solved(contest_id, user_id, problem_id) "
                            "VALUES(:cid, :uid, :pid)"),
                        cid=contest_id, pid=problem_id, uid=uid)
                points = check[0]["point_value"]
                db.execute(("UPDATE contest_users SET lastAC=datetime('now'), "
                            "points=points+:points WHERE contest_id=:cid AND user_id=:uid"),
                           cid=contest_id, points=points, uid=uid)

        check[0]["solved"] = True
        left = str(limit-sub_cnt)
        if check_perm(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER"]) or limit == -1:
            left = '\u221e'
        if (show_verdict or not started) or check_perm(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER"]):
            flash(f'Congratulations! You have solved this problem!\nYou have {left} submission(s) left.', 'success')
        else:
            flash(f'Your submission has been successfully recorded into our database. You have {left} submission(s) left.', 'success')
        return redirect(f"/contest/{contest_id}/problem/{problem_id}")


def _preview_seconds_left(contest, window):
    """Seconds left on the preview page, or -1 when nothing is timing it.

    The smaller of the round's own remaining time and, when one is running,
    the contestant's personal window: whichever closes first is what ends
    their paper. Computed here rather than from the end timestamp in the
    browser, because a contestant whose system clock is wrong would otherwise
    be shown the wrong time left and auto-submit at the wrong moment.
    """
    limits = []
    try:
        round_end = datetime.strptime(
            contest['end'], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
        limits.append((round_end - datetime.now(timezone.utc)).total_seconds())
    except (KeyError, TypeError, ValueError):
        pass
    if contest.get('use_window_timer') and window is not None:
        remaining = getattr(window, 'remaining', None)
        if remaining is not None:
            limits.append(remaining)
    if not limits:
        return -1
    return max(0, int(min(limits)))


@api.route('/<contest_id>/preview', methods=["GET", "POST"])
@login_required
def contest_preview(contest_id):
    contest_info = db.execute("SELECT * FROM contests WHERE id=:cid", cid=contest_id)
    if len(contest_info) != 1:
        return render_template("contest/contest_noexist.html"), 404

    if not uses_bulk_answer_flow(contest_info[0]['style']):
        return redirect(f"/contest/{contest_id}")

    if not can_view_private_entity(contest_info[0]["private"], contest_info[0]["private_org"],
                                   extra_perms=["CONTENT_MANAGER", "SITE_TESTER"]):
        return redirect("/contests")

    privileged = check_perm(
        ["ADMIN", "SUPERADMIN", "CONTENT_MANAGER", "SITE_TESTER"])
    entry_uid, _entry_team = scoring_principal(db, contest_id, session["user_id"])
    participant = db.execute(
        "SELECT submitted, points, end_time FROM contest_users "
        "WHERE contest_id=? AND user_id=?", contest_id, entry_uid)
    if not privileged and not participant:
        flash("Join the contest before previewing answers.", "danger")
        return redirect(f"/contest/{contest_id}/contestpage")
    if not privileged and participant and (
            participant[0]["submitted"] or participant[0]["points"] == -999999):
        flash("This contest submission is already final.", "danger")
        return redirect("/contests")

    # This page shows the entire paper, so it is the one that most needs the
    # window enforced -- and it was the one place that never checked. A
    # contestant whose window had closed could keep reading, and keep sharing,
    # every problem for as long as the contest stayed open.
    window = contest_window.state(contest_info[0],
                                  participant[0] if participant else None)
    # Reads only. A POST arriving just after the close is a finalize that was
    # already in flight, and it is handled by the `submittable` grace below --
    # bouncing it here would throw away the contestant's answers for being a
    # few hundred milliseconds late.
    if request.method == "GET" and window.expired and not privileged:
        flash("Your timed window for this contest has expired. You may no "
              "longer view this contest until it ends.", "danger")
        return redirect("/contests")

    problems = db.execute("SELECT problem_id FROM contest_problems WHERE contest_id=:cid AND draft=0 ORDER BY problem_id ASC", cid=contest_id)
    problem_ids = [row['problem_id'] for row in problems]
    answers = session.get('drafts', {}).get(contest_id, {})

    if request.method == "POST":
        if not privileged and contest_ended(contest_info):
            flash("This contest has ended; answers can no longer be submitted.",
                  "danger")
            return redirect(f"/contest/{contest_id}")
        # `submittable` allows a few seconds past the close, unlike `expired`
        # above. A client that auto-submits on the stroke of the deadline still
        # has to cross the network, and refusing it would discard everything
        # the contestant typed over a latency spike. The recorded finish time is
        # clamped to the window, so the grace cannot improve a placing.
        if not privileged and not window.submittable:
            flash("Your contest window has ended.", "danger")
            return redirect("/contests")
        session.setdefault('drafts', {}).setdefault(contest_id, {})
        for pid in problem_ids:
            session['drafts'][contest_id][pid] = request.form.get(pid, "").strip()
        if request.form.get('finalize'):
            # A team finalizes once, against its shared entry; submitter_id
            # keeps the human who pressed the button.
            submitter_id = session["user_id"]
            uid = entry_uid
            # Batch every problem's flag/scoring metadata up front (was one
            # query per problem inside the finalize loop).
            prob_meta = {row["problem_id"]: row for row in db.execute(
                "SELECT problem_id, flag, point_value, score_users FROM contest_problems WHERE contest_id=:cid",
                cid=contest_id)}
            for pid in problem_ids:
                ans = session['drafts'][contest_id].get(pid, "")
                if not ans or not verify_flag(ans):
                    continue
                flag_row = prob_meta.get(pid)
                # Unreachable: prob_meta is built from every contest_problems
                # row for this contest and problem_ids is a subset of that same
                # table, so the lookup always hits. Defensive guard.
                if not flag_row:  # pragma: no cover
                    continue
                correct = answers_match(ans, flag_row['flag'])
                db.execute(("INSERT INTO submissions(date, user_id, problem_id, contest_id, correct, submitted, submitted_by) "
                            "VALUES(datetime('now'), :uid, :pid, :cid, :correct, :flag, :by)"),
                           uid=uid, pid=pid, cid=contest_id, correct=correct, flag=ans,
                           by=submitter_id)
                if correct:
                    check1 = db.execute(("SELECT * FROM contest_solved WHERE contest_id=:cid AND user_id=:uid AND problem_id=:pid"),
                                        cid=contest_id, uid=uid, pid=pid)
                    if len(check1) == 0:
                        if flag_row['score_users'] != -1:  # dynamic scoring
                            update_dyn_score(contest_id, pid)
                        else:  # static scoring
                            db.execute(("INSERT INTO contest_solved(contest_id, user_id, problem_id) VALUES(:cid, :uid, :pid)"),
                                       cid=contest_id, uid=uid, pid=pid)
                            db.execute(("UPDATE contest_users SET lastAC=datetime('now'), points=points+:points WHERE contest_id=:cid AND user_id=:uid"),
                                       cid=contest_id, points=flag_row['point_value'], uid=uid)
            db.execute("UPDATE contest_users SET submitted=1 "
                       "WHERE contest_id=:cid AND user_id=:uid",
                       cid=contest_id, uid=uid)
            # Millisecond finish stamp, for contests ranked on speed. lastAC has
            # only second resolution, which ties a whole field together on a
            # ten-minute round.
            #
            # Written in its own statement, after the answers are safely graded
            # and the entry is marked submitted, and swallowed on failure: this
            # is a presentation detail for the scoreboard, and it must never be
            # able to cost somebody the run they just typed.
            if contest_info[0]["use_window_timer"]:
                record_finish_time(contest_id, uid)
            session['drafts'].pop(contest_id, None)
            flash('All answers submitted.', 'success')
            return redirect(f"/contest/{contest_id}")
        else:
            flash('Answers updated.', 'success')
            return redirect(f"/contest/{contest_id}/preview")

    if normalize_style(contest_info[0]['style']) != 'blitz':
        return render_template("contest/preview.html", contest_id=contest_id,
                               problems=problem_ids, answers=answers,
                               private=bool(contest_info[0]['private']),
                               style=contest_info[0]['style'],
                               seconds_left=_preview_seconds_left(
                                   contest_info[0], window),
                               team_contest=bool(contest_info[0]['team_contest']))

    # The blitz clock is derived server-side and re-derived on every load, so a
    # reload cannot reset it and no client/server clock sync is needed: the page
    # is handed the elapsed seconds and simply ticks forward from there.
    return render_template("contest/blitz.html", contest_id=contest_id,
                           problems=problem_ids, answers=answers,
                           private=bool(contest_info[0]['private']),
                           style=contest_info[0]['style'],
                           window_seconds=int(window.duration),
                           elapsed_seconds=round(window.elapsed, 2))

@api.route('/<contest_id>/viewsub/<problem_id>')
@login_required
def viewsub(contest_id, problem_id):
    # Ensure contest and problem exist
    if not contest_exists(contest_id):
        return render_template("contest/contest_noexist.html"), 404
    
    uid = session["user_id"]
    
    contest_info = db.execute("SELECT * FROM contests WHERE id=:cid", cid=contest_id)
    if not can_view_private_entity(contest_info[0]["private"], contest_info[0]["private_org"]):
        return redirect("/contests")

    check = db.execute(("SELECT * FROM contest_problems WHERE contest_id=:cid AND "
                        "problem_id=:pid"),
                        cid=contest_id, pid=problem_id)
    if len(check) != 1 or (check[0]["draft"] and not check_perm(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER"])):
        return render_template("contest/contest_problem_noexist.html"), 404

    #construct folder name
    filepath = f"dl/{contest_id}/{uid}/{problem_id}"

    if not os.path.exists(filepath):
        flash("You haven't submitted to this problem yet.","danger")
        return redirect(f'/contest/{contest_id}/problem/{problem_id}')

    files=os.listdir(filepath)
    quicksort.quicksort(files,0,len(files)-1)

    if len(os.listdir(filepath))>=1 and os.path.isfile(os.path.join(filepath,os.listdir(filepath)[-1])):
        file_path=os.path.join(filepath,os.listdir(filepath)[-1])

        encoded_string=f"/subfile/{contest_id}/{problem_id}/{uid}"

        ext = os.path.splitext(file_path)[1].lower()

        submission_info=db.execute("SELECT * FROM submissions WHERE contest_id=:cid AND problem_id=:pid AND user_id=:uid", cid=contest_id, pid=problem_id, uid=uid)

        if not os.path.exists(filepath+"feedback.txt"):
            with open(filepath+"feedback.txt","w") as fo:
                fo.write("NO FEEDBACK GIVEN")
                fo.close()
        with open(filepath+"feedback.txt","r") as fo:
            feedback=fo.read()
            fo.close()

        return render_template("contest/viewsub.html",encoded=encoded_string, ext=ext, problem_info=check[0], contest_info=contest_info[0], 
                               sub_info=submission_info[0], feedback=feedback)
    else:
        flash("You haven't submitted yet","danger")
        return redirect(f'/contest/{contest_id}')

@api.route('/<contest_id>/submit', methods=["POST"])
@login_required
def contest_submit(contest_id):
    # Ensure contest exists
    contest_info = db.execute("SELECT * FROM contests WHERE id=:cid", cid=contest_id)
    if len(contest_info) != 1:
        return render_template("contest/contest_noexist.html"), 404

    if not can_view_private_entity(contest_info[0]["private"], contest_info[0]["private_org"]):
        return redirect("/contests")
    
    if contest_info[0]['style'] not in ["amc", "aime"]:
        flash("This contest does not support submitting answers.", "danger")
        return redirect("/contest/" + contest_id)
    
    submitted = db.execute("SELECT submitted FROM contest_users WHERE contest_id=:cid AND user_id=:uid", cid=contest_id, uid=session["user_id"])[0]["submitted"]
    if submitted:
        flash("You have already submitted your answers.", "danger")
        return redirect("/contest/" + contest_id)
    
    problem_count = db.execute("SELECT COUNT(*) as cnt FROM contest_problems WHERE contest_id=:cid", cid=contest_id)[0]['cnt']

    # Pull every problem's flag in one query instead of one per problem (N+1).
    flags = {row["problem_id"]: row["flag"] for row in db.execute(
        "SELECT problem_id, flag FROM contest_problems WHERE contest_id=:cid", cid=contest_id)}

    problem_ids = [f"p{str(i).zfill(2)}" for i in range(1, problem_count + 1)]
    choices = [request.form.get(f"p{i}") or "blank" for i in range(1, problem_count + 1)]
    answer_key = [flags.get(pid) for pid in problem_ids]

    # Scoring (6 correct / 1.5 blank / 0 wrong) lives in the scoring service so
    # the formula is unit-tested and shared rather than inlined here.
    score, results = amc_score(choices, answer_key)

    for problem_id, choice, result in zip(problem_ids, choices, results):
        db.execute(("INSERT INTO submissions(date, user_id, problem_id, contest_id, correct, "
            "submitted) VALUES(datetime('now'), :uid, :pid, :cid, :correct, :flag)"),
            uid=session["user_id"], pid=problem_id, cid=contest_id,
            correct=(result == "correct"), flag=choice)
        if result == "correct":
            db.execute(("INSERT INTO contest_solved(contest_id, user_id, problem_id) "
                        "VALUES(:cid, :uid, :pid)"),
                       cid=contest_id, pid=problem_id, uid=session["user_id"])

    db.execute(("UPDATE contest_users SET lastAC=datetime('now'), "
            "points=:points, submitted=1 WHERE contest_id=:cid AND user_id=:uid"),
           cid=contest_id, points=score, uid=session["user_id"])
    
    message = "Your answers have been submitted into our database."
    if contest_info[0]['scoreboard_visible']:
        message += " You can view the scoreboard to see your results and ranking."
    flash(message, "success")
    return redirect("/contest/" + contest_id)
            
            
@api.route('/<contest_id>/problem/<problem_id>/delete', methods=["POST"])
@perm_required(["ADMIN", "SUPERADMIN", "PROBLEM_MANAGER", "CONTENT_MANAGER"])
def delete_contest_problem(contest_id, problem_id):
    data = db.execute(("SELECT * FROM contest_problems WHERE "
                      "problem_id=:pid AND contest_id=:cid"), pid=problem_id, cid=contest_id)

    # Ensure problem exists
    if not data:
        return render_template("contest/contest_problem_noexist.html"), 404

    db.execute("BEGIN")
    db.execute(("DELETE FROM contest_problems WHERE "
                "problem_id=:pid AND contest_id=:cid"), pid=problem_id, cid=contest_id)
    db.execute(
        ("UPDATE contest_users SET points=points-:pv WHERE user_id IN "
         "(SELECT user_id FROM contest_solved WHERE contest_id=:cid AND problem_id=:pid)"),
        pv=data[0]["point_value"], cid=contest_id, pid=problem_id
    )
    db.execute("DELETE FROM contest_solved WHERE contest_id=:cid AND problem_id=:pid", cid=contest_id, pid=problem_id)
    db.execute("DELETE FROM submissions WHERE contest_id=:cid AND problem_id=:pid", cid=contest_id, pid=problem_id)
    db.execute("COMMIT")
    shutil.rmtree(f"metadata/contests/{contest_id}/{problem_id}", ignore_errors=True)

    logger.info((f"User #{session['user_id']} ({session['username']}) deleted "
                 f"problem {problem_id} from contest {contest_id}"), extra={"section": "contest"})
    flash('Problem successfully deleted', 'success')
    return redirect("/contest/" + contest_id)

@api.route("/<contest_id>/problem/<problem_id>/publish", methods=["POST"])
@perm_required(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER"])
def publish_contest_problem(contest_id, problem_id):
    # Ensure contest and problem exist
    if not contest_exists(contest_id):
        return render_template("contest/contest_noexist.html"), 404

    check = db.execute(
        "SELECT * FROM contest_problems WHERE contest_id=:cid AND problem_id=:pid",
        cid=contest_id, pid=problem_id)

    if len(check) != 1:
        return render_template("contest/contest_problem_noexist.html"), 404

    db.execute(
        "UPDATE contest_problems SET draft=0 WHERE problem_id=:pid AND contest_id=:cid",
        pid=problem_id, cid=contest_id)

    logger.info((f"User #{session['user_id']} ({session['username']}) published "
                 f"{problem_id} from contest {contest_id}"), extra={"section": "contest"})
    flash('Problem successfully published', 'success')
    return redirect("/contest/" + contest_id + "/problem/" + problem_id)


@api.route('/<contest_id>/problem/<problem_id>/edit', methods=["GET", "POST"])
@perm_required(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER"])
def edit_contest_problem(contest_id, problem_id):
    # Ensure contest exists
    if not contest_exists(contest_id):
        return render_template("contest/contest_noexist.html"), 404

    # Ensure problem exists
    data = db.execute(
        "SELECT * FROM contest_problems WHERE contest_id=:cid AND problem_id=:pid",
        cid=contest_id, pid=problem_id)
    if len(data) != 1:
        return render_template("contest/contest_problem_noexist.html"), 404

    style = normalize_style(db.execute("SELECT style FROM contests WHERE id=:cid", cid=contest_id)[0]['style'])
    names = db.execute("SELECT name FROM contest_problems where contest_id=:cid", cid=contest_id)
    ids = db.execute("SELECT problem_id FROM contest_problems where contest_id=:cid", cid=contest_id)
    prob_list = [f"{name['name']} ({problem['problem_id']})" for name, problem in zip(names, ids)]
    req_raw = db.execute("SELECT DISTINCT required_id FROM contest_lock WHERE problem_id=:pid", pid=problem_id)
    requirements = [req['required_id'] for req in req_raw]

    if request.method == "GET":
        return render_template('contest/edit_problem.html', data=data[0], style=style, prob_list=prob_list, requirements=requirements)

    # Reached via POST

    new_name = request.form.get("name")
    new_description_md = str(request.form.get("description_md"))
    new_description_html = str(sanitize_html(request.form.get("description_html")))
    new_hint_md = request.form.get("hints_md")
    new_hint_html = sanitize_html(request.form.get("hints_html"))
    new_category = request.form.get("category")
    new_points = str(request.form.get("point_value"))
    new_flag = request.form.get("answer")
    new_instanced = bool(request.form.get("instanced"))
    # Preserve the existing flag hint when the edit form doesn't submit one
    # (the form has no flag_hint field today); respect an explicit value if set.
    new_flag_hint = request.form.get("flag_hint")
    if new_flag_hint is None:
        new_flag_hint = data[0]["flag_hint"]

    if (not new_name or not new_description_md or not new_category
            or (not new_points and data[0]["score_users"] == -1)):
        flash('You have not entered all required fields', 'danger')
        return render_template('contest/edit_problem.html', data=data[0]), 400

    if new_flag:
        if not verify_flag(new_flag):
            flash('Invalid answer', 'danger')
            return render_template('contest/edit_problem.html', data=data[0]), 400
        if request.form.get("rejudge"):
            rejudge_contest_problem(contest_id, problem_id, new_flag)
    else:
        new_flag = data[0]["flag"]

    new_description_md = new_description_md.replace('\r', '')
    new_description_html = new_description_html.replace('\r', '')
    if not new_hint_md:
        new_hint_md = ""
        new_hint_html = ""

    # Only edit score for statically scored problems whose value has changed
    if (data[0]["score_users"] == -1 and new_points not in (None, "", "None")
            and int(new_points) != data[0]["point_value"]):
        point_change = int(new_points) - data[0]["point_value"]
        db.execute(("UPDATE contest_users SET points=points+:point_change WHERE "
                    "contest_id=:cid AND user_id IN (SELECT user_id FROM contest_solved "
                    "WHERE contest_id=:cid AND problem_id=:pid)"),
                   point_change=point_change, cid=contest_id, pid=problem_id)
        db.execute(("UPDATE contest_problems SET point_value=:pv WHERE contest_id=:cid "
                    "AND problem_id=:pid"),
                   pv=int(new_points), cid=contest_id, pid=problem_id)

    db.execute(("UPDATE contest_problems SET name=:name, category=:category, flag=:flag, "
                "flag_hint=:fhint, instanced=:inst WHERE contest_id=:cid AND problem_id=:pid"),
               name=new_name, category=new_category, flag=new_flag, cid=contest_id,
               pid=problem_id, fhint=new_flag_hint, inst=new_instanced)

    if style == 'guts':
        required_problems = set(request.form.getlist("selected_problems[]"))
        existing_problems_raw = db.execute("SELECT DISTINCT problem_id FROM contest_lock WHERE contest_id=:cid AND problem_id=:pid", cid=contest_id, pid=problem_id)
        existing_problems = set([prob['problem_id'] for prob in existing_problems_raw])
        for existing_problem in existing_problems:
            if existing_problem not in required_problems:
                db.execute("DELETE FROM contest_lock WHERE contest_id=:cid AND problem_id=:pid",
                        cid=contest_id, pid=existing_problem)
        for requirement in required_problems:
            if requirement in existing_problems:
                continue
            db.execute(("INSERT INTO contest_lock(contest_id, problem_id, required_id) "
                    " VALUES(:cid, :pid, :rid)"),
                    cid=contest_id, pid=problem_id, rid=requirement)

    write_file(f'metadata/contests/{contest_id}/{problem_id}/description.md', new_description_md)
    write_file(f'metadata/contests/{contest_id}/{problem_id}/hints.md', new_hint_md)
    write_file(f'metadata/contests/{contest_id}/{problem_id}/description.html', new_description_html)
    write_file(f'metadata/contests/{contest_id}/{problem_id}/hints.html', new_hint_html)

    logger.info((f"User #{session['user_id']} ({session['username']}) edited problem "
                 f"{problem_id} in contest {contest_id}"),
                extra={"section": "contest"})
    flash('Problem successfully edited', 'success')
    return redirect("/contest/" + contest_id + "/problem/" + problem_id)


@api.route("/<contest_id>/scoreboard")
@login_required
def contest_scoreboard(contest_id):
    # Ensure contest exists
    ensure_contest_freeze_column()
    contest_info = db.execute("SELECT * FROM contests WHERE id=:cid", cid=contest_id)
    if len(contest_info) != 1:
        return render_template("contest/contest_noexist.html"), 404
    # Compute after the existence check; contest_ended([]) would IndexError.
    ended = contest_ended(contest_info)

    started = datetime.now(timezone.utc) > datetime.strptime(contest_info[0]["start"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)

    # Ensure proper permissions
    if not (contest_info[0]["scoreboard_visible"] or check_perm(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER"]) or has_contest_perms(contest_id)):
        flash('You are not allowed to view the scoreboard!', 'danger')
        return redirect(request.referrer)

    if not can_view_private_entity(contest_info[0]["private"], contest_info[0]["private_org"]):
        return redirect("/contests")

    # Scoreboard freeze: in the final freeze window, non-privileged viewers see
    # standings computed as of the freeze time (solves after it are hidden).
    can_see_live = (check_perm(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER"])
                    or has_contest_perms(contest_id))
    freeze_seconds = contest_info[0]["freeze_seconds"] or 0
    frozen = False
    if freeze_seconds and not ended and not can_see_live:
        contest_end = datetime.strptime(contest_info[0]["end"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
        freeze_time = contest_end - timedelta(seconds=freeze_seconds)
        if datetime.now(timezone.utc) >= freeze_time:
            frozen = True

    if frozen:
        freeze_str = freeze_time.strftime("%Y-%m-%d %H:%M:%S")
        # Recompute points (sum of current problem values for problems first
        # solved before the freeze) and lastAC as of the freeze.
        data = db.execute(
            ("SELECT cu.user_id, cu.team_id, COALESCE(SUM(cp.point_value), 0) AS points, "
             "MAX(fc.first_correct) AS lastAC, users.username, users.rating, "
             "(cu.admin OR users.admin) AS admin "
             "FROM contest_users cu JOIN users ON cu.user_id = users.id "
             "LEFT JOIN (SELECT s.user_id, s.problem_id, MIN(s.date) AS first_correct "
             "           FROM submissions s JOIN contest_problems fp "
             "             ON fp.contest_id=s.contest_id AND fp.problem_id=s.problem_id "
             "           WHERE s.contest_id = :cid AND s.correct = 1 "
             "           AND (fp.file_submit=0 OR s.graded=1) "
             "           AND s.date < :freeze GROUP BY s.user_id, s.problem_id) fc "
             "  ON fc.user_id = cu.user_id "
             "LEFT JOIN contest_problems cp "
             "  ON cp.contest_id = :cid AND cp.problem_id = fc.problem_id "
             "WHERE cu.contest_id = :cid AND cu.hidden = 0 "
             "GROUP BY cu.user_id, cu.team_id, users.username, users.rating, cu.admin, users.admin "
             "ORDER BY points DESC, lastAC ASC"),
            cid=contest_id, freeze=freeze_str)
    else:
        data = db.execute(
            ("SELECT contest_users.user_id, contest_users.team_id, contest_users.points, contest_users.lastAC, users.username, users.rating, "
            "(contest_users.admin OR users.admin) AS admin "
            "FROM contest_users "
            "JOIN users ON contest_users.user_id = users.id "
            "WHERE contest_users.contest_id = :cid AND contest_users.hidden = 0 "
            "ORDER BY contest_users.points DESC, contest_users.lastAC ASC"),
            cid=contest_id)

    # Two kinds of team row need a name that is not users.username:
    #  - legacy rows, whose shared [TEAM]-* login the migration released;
    #  - self-service rows, owned by the captain purely to satisfy the non-null
    #    user_id column, which would otherwise show the captain as the entrant.
    apply_legacy_names(db, data)
    apply_team_names(db, data)

    def custom_sort(row):
        return (-row['points'], row['time_taken'][0])

    end_time_contest = db.execute("SELECT end FROM contests WHERE id=:id", id=contest_id)
    ended = contest_ended(end_time_contest)

    if contest_info[0]['use_window_timer'] and started:
        window = contest_info[0]['window_time_seconds']
        # Entry rows, tolerantly: a database that predates finished_at, or one
        # whose schema this connection has a stale view of, simply ranks on
        # lastAC the way it always did rather than failing the whole scoreboard.
        try:
            rows = db.execute("SELECT user_id, end_time, started_at, finished_at "
                              "FROM contest_users WHERE contest_id=:cid", cid=contest_id)
        except Exception:
            rows = db.execute("SELECT user_id, end_time FROM contest_users "
                              "WHERE contest_id=:cid", cid=contest_id)
        entries = {row['user_id']: row for row in rows}

        for row in data:
            entry = entries.get(row['user_id'])
            win = contest_window.state(contest_info[0], entry)
            # Prefer the millisecond finish stamp; fall back to second-resolution
            # lastAC so contests that predate the column rank exactly as before.
            stamp = contest_window.parse(entry.get('finished_at')) if entry else None
            elapsed = contest_window.finish_elapsed(contest_info[0], entry, stamp)
            if elapsed is not None:
                row['time_taken'] = [round(elapsed, 2)]
                row['time_taken'].append(format_ms(row['time_taken'][0]))
            elif row['lastAC']:
                row['lastAC'] = contest_window.parse(row['lastAC'])
                legacy = contest_window.finish_elapsed(contest_info[0], entry, row['lastAC'])
                row['time_taken'] = [int(legacy if legacy is not None else 0)]
                row['time_taken'].append(format_hms(row['time_taken'][0]))
            else:
                row['time_taken'] = [0, "00:00:00"]
            row['window_ended'] = ended or win.expired
            row['start_time'] = win.started_at
        data.sort(key=custom_sort)
    if check_perm(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER"]):
        hidden = db.execute(
            ("SELECT user_id, points, lastAC, username FROM contest_users "
             "JOIN users on user_id=users.id WHERE contest_users.contest_id=:cid AND "
             "hidden=1 ORDER BY points DESC, lastAC ASC"),
            cid=contest_id)
    else:
        hidden = db.execute(
            ("SELECT user_id, points, lastAC, username FROM contest_users "
             "JOIN users on user_id=users.id WHERE contest_users.contest_id=:cid AND "
             "hidden=1 AND user_id=:uid ORDER BY points DESC, lastAC ASC"),
            cid=contest_id, uid=session["user_id"])

    user_data = db.execute("SELECT user_id FROM contest_users WHERE contest_id=:cid AND user_id=:uid", cid=contest_id, uid=session["user_id"])
    if not ended and started and len(user_data) == 1:
        end_t = db.execute(
            "SELECT end_time FROM contest_users WHERE contest_id=:cid AND user_id=:uid",
            cid=contest_id, uid=session["user_id"])[0]['end_time']
        time_left = 0
        if contest_info[0]["use_window_timer"]:
            end_time = datetime.strptime(end_t, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
            current_time = datetime.now(timezone.utc)
            time_remaining = (end_time-current_time).total_seconds()
            time_left = time_remaining
        end_time = db.execute("SELECT end_time FROM contest_users WHERE contest_id=:cid AND user_id=:uid", cid=contest_id, uid=session['user_id'])[0]['end_time'] if contest_info[0]["use_window_timer"] else None

        if time_left:
            time_left = format_hms(time_left)
            if time_left[0] == '-':
                time_left = "00:00:00"
    else:
        time_left = 0
        end_time = "00:00:00"
    in_contest = len(user_data) == 1
    return render_template("contest/scoreboard.html", contest_id=contest_id,
                           title=contest_info[0]["name"], data=data, window_time=contest_info[0]["use_window_timer"], hidden=hidden, ended=ended,
                           current_user_id=session.get("user_id"),
                           frozen=frozen,
                           time_left=time_left, end_time=end_time, started=started, style=contest_info[0]["style"], scoreboard=True, in_contest=in_contest)

@api.route("/<contest_id>/toggle_admin/<user_id>")
@perm_required(["ADMIN", "SUPERADMIN"])
def toggle_contest_admin(contest_id, user_id):
    user_info = db.execute("SELECT * FROM contest_users WHERE contest_id=:cid AND user_id=:uid", cid=contest_id, uid=user_id)
    if len(user_info)==0:
        flash("Contest or User not exists","danger")
        return redirect(f"/contest/{contest_id}/scoreboard")
    if str(user_info[0]['user_id'])==str(session['user_id']):
        flash("You cannot change your own status","danger")
        return redirect(f"/contest/{contest_id}/scoreboard")
    
    db.execute("UPDATE contest_users SET admin=? WHERE contest_id=? AND user_id=?", 1-int(user_info[0]['admin']), contest_id, user_id)
    flash("Successfully changed user admin status","success")
    return redirect(f"/contest/{contest_id}/scoreboard")


@api.route("/<contest_id>/scoreboard/ban", methods=["POST"])
@admin_required
def contest_dq(contest_id):
    # Ensure contest exists
    if not contest_exists(contest_id):
        return render_template("contest/contest_noexist.html"), 404

    user_id = request.form.get("user_id")
    if not user_id:
        flash("No user ID specified, please try again", "danger")
        return redirect("/contest/" + contest_id + "/scoreboard")

    db.execute(
        "UPDATE contest_users SET points=-999999 WHERE user_id=:uid AND contest_id=:cid",
        uid=user_id, cid=contest_id)
    
    flash("Successfully disqualified user", "success")

    logger.info((f"User #{user_id} banned from contest {contest_id} by "
                 f"user #{session['user_id']} ({session['username']})"),
                extra={"section": "contest"})
    return redirect("/contest/" + contest_id + "/scoreboard")


@api.route("/<contest_id>/scoreboard/hide", methods=["POST"])
@admin_required
def contest_hide(contest_id):
    # Ensure contest exists
    if not contest_exists(contest_id):
        return render_template("contest/contest_noexist.html"), 404

    user_id = request.form.get("user_id")
    if not user_id:
        flash("No user ID specified, please try again", "danger")
        return redirect("/contest/" + contest_id + "/scoreboard")

    db.execute(
        "UPDATE contest_users SET hidden=1 WHERE user_id=:uid AND contest_id=:cid",
        uid=user_id, cid=contest_id)
    
    flash("Successfully hidden user", "success")

    logger.info((f"User #{user_id} hidden from contest {contest_id} by "
                 f"user #{session['user_id']} ({session['username']})"),
                extra={"section": "contest"})
    return redirect("/contest/" + contest_id + "/scoreboard")


@api.route("/<contest_id>/scoreboard/unhide", methods=["POST"])
@admin_required
def contest_unhide(contest_id):
    # Ensure contest exists
    if not contest_exists(contest_id):
        return render_template("contest/contest_noexist.html"), 404

    user_id = request.form.get("user_id")
    if not user_id:
        flash("No user ID specified, please try again", "danger")
        return redirect("/contest/" + contest_id + "/scoreboard")

    db.execute(
        "UPDATE contest_users SET hidden=0 WHERE user_id=:uid AND contest_id=:cid",
        uid=user_id, cid=contest_id)
    
    flash("Successfully unhidden user", "success")

    logger.info((f"User #{user_id} unhidden from contest {contest_id} by "
                 f"user #{session['user_id']} ({session['username']})"),
                extra={"section": "contest"})
    return redirect("/contest/" + contest_id + "/scoreboard")

@api.route("/<contest_id>/scoreboard/reset_timer", methods=["POST"])
@admin_required
def contest_reset(contest_id):
    # Ensure contest exists
    if not contest_exists(contest_id):
        return render_template("contest/contest_noexist.html"), 404

    user_id = request.form.get("user_id")
    if not user_id:
        flash("No user ID specified, please try again", "danger")
        return redirect("/contest/" + contest_id + "/scoreboard")
    
    duration_seconds = db.execute("SELECT window_time_seconds as duration FROM contests WHERE id=:cid", cid=contest_id)[0]['duration']
    db.execute(
        "UPDATE contest_users SET end_time=:end_time WHERE user_id=:uid AND contest_id=:cid",
        uid=user_id, cid=contest_id, end_time=datetime.now(timezone.utc) + timedelta(seconds=duration_seconds))
    flash("Successfully reset user's time window", "success")

    logger.info((f"User #{user_id}'s time window has been reset from contest {contest_id} by "
                 f"user #{session['user_id']} ({session['username']})"),
                extra={"section": "contest"})
    return redirect("/contest/" + contest_id + "/scoreboard")

@api.route("/<contest_id>/problem-defaults", methods=["GET", "POST"])
@login_required
def contest_problem_defaults(contest_id):
    contest_info = db.execute("SELECT * FROM contests WHERE id=:cid", cid=contest_id)
    if len(contest_info) != 1:
        return render_template("contest/contest_noexist.html"), 404

    if not bool(contest_info[0]['private']):
        if not check_perm(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER"]) and not has_contest_perms(contest_id):
            flash("you do not have permission to edit problem defaults", "danger")
            return redirect('/contest/' + contest_id)
    else:
        orgid = contest_info[0]['private_org']
        hasperm = (check_perm(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER"])
                   or has_org_perms(orgid)
                   or has_contest_perms(contest_id))
        if not hasperm:
            flash("you do not have permission to edit problem defaults", "danger")
            return redirect('/contest/' + contest_id)

    if contest_ended(contest_info):
        flash('This contest has already ended', 'danger')
        return redirect('/contest/' + contest_id)

    style = normalize_style(contest_info[0]['style'])
    contest_info[0]['style'] = style

    defaults = get_contest_problem_defaults(contest_id)

    if request.method == "GET":
        return render_template(
            "contest/problem_defaults.html",
            contest_info=contest_info[0],
            style=style,
            defaults=defaults or {},
        )

    score_type = request.form.get("score_type")
    category = request.form.get("category")
    submission_limit = request.form.get("submission_limit") or ""
    total_problems = request.form.get("total_problems")
    total_sets = request.form.get("total_sets")
    problems_per_set = request.form.get("problems_per_set")
    guts_enforce_naming = 1 if request.form.get("guts_enforce_naming") else 0
    guts_problem_id_regex = request.form.get("guts_problem_id_regex") or None
    guts_category_regex = request.form.get("guts_category_regex") or None
    draft = 1 if request.form.get("draft") else 0
    file_submit = 1 if (style == "full_solution" and request.form.get("filesubmission")) else 0

    if submission_limit == "":
        submission_limit = 0
    else:
        submission_limit = int(submission_limit)

    if style == "guts":
        if total_sets or problems_per_set:
            if not total_sets or not problems_per_set:
                flash('Total sets and problems per set must be provided together', 'danger')
                return render_template(
                    "contest/problem_defaults.html",
                    contest_info=contest_info[0],
                    style=style,
                    defaults=defaults or {},
                ), 400
            try:
                total_sets = int(total_sets)
                problems_per_set = int(problems_per_set)
            except ValueError:
                total_sets = None
                problems_per_set = None
            if not total_sets or total_sets <= 0 or not problems_per_set or problems_per_set <= 0:
                flash('Total sets and problems per set must be positive integers', 'danger')
                return render_template(
                    "contest/problem_defaults.html",
                    contest_info=contest_info[0],
                    style=style,
                    defaults=defaults or {},
                ), 400
        else:
            total_sets = None
            problems_per_set = None
        total_problems = None
    else:
        if total_problems:
            try:
                total_problems = int(total_problems)
            except ValueError:
                total_problems = None
            if not total_problems or total_problems <= 0:
                flash('Total problems must be a positive integer', 'danger')
                return render_template(
                    "contest/problem_defaults.html",
                    contest_info=contest_info[0],
                    style=style,
                    defaults=defaults or {},
                ), 400
        else:
            total_problems = None
        total_sets = None
        problems_per_set = None

    if submission_limit < -1:
        flash('Submission limit must be -1, 0, or a positive integer', 'danger')
        return render_template(
            "contest/problem_defaults.html",
            contest_info=contest_info[0],
            style=style,
            defaults=defaults or {},
        ), 400

    if style == "guts":
        if guts_problem_id_regex:
            try:
                compile_safe_guts_regex(guts_problem_id_regex)
            except (re.error, ValueError):
                flash('Problem ID regex for guts contests is invalid', 'danger')
                return render_template(
                    "contest/problem_defaults.html",
                    contest_info=contest_info[0],
                    style=style,
                    defaults=defaults or {},
                ), 400
        if guts_category_regex:
            try:
                compile_safe_guts_regex(guts_category_regex)
            except (re.error, ValueError):
                flash('Category regex for guts contests is invalid', 'danger')
                return render_template(
                    "contest/problem_defaults.html",
                    contest_info=contest_info[0],
                    style=style,
                    defaults=defaults or {},
                ), 400

    if score_type not in ["static", "dynamic"]:
        flash('Invalid scoring type selected', 'danger')
        return render_template(
            "contest/problem_defaults.html",
            contest_info=contest_info[0],
            style=style,
            defaults=defaults or {},
        ), 400

    if not category:
        flash('You have not entered all required fields', 'danger')
        return render_template(
            "contest/problem_defaults.html",
            contest_info=contest_info[0],
            style=style,
            defaults=defaults or {},
        ), 400

    if score_type == "dynamic":
        min_points = request.form.get("min_point_value")
        max_points = request.form.get("max_point_value")
        users_decay = request.form.get("users_point_value")
        if not min_points or not max_points or not users_decay:
            flash('You have not entered all required fields', 'danger')
            return render_template(
                "contest/problem_defaults.html",
                contest_info=contest_info[0],
                style=style,
                defaults=defaults or {},
            ), 400
        point_value = int(max_points)
        score_min = int(min_points)
        score_max = int(max_points)
        score_users = int(users_decay)
    else:
        point_value = request.form.get("point_value")
        if not point_value:
            flash('You have not entered all required fields', 'danger')
            return render_template(
                "contest/problem_defaults.html",
                contest_info=contest_info[0],
                style=style,
                defaults=defaults or {},
            ), 400
        point_value = int(point_value)
        score_min = 0
        score_max = 0
        score_users = -1

    ensure_contest_problem_defaults_table()
    db.execute(
        ("INSERT INTO contest_problem_defaults (contest_id, score_type, point_value, score_min, "
         "score_max, score_users, category, submission_limit, total_problems, total_sets, "
         "problems_per_set, guts_enforce_naming, guts_problem_id_regex, guts_category_regex, "
         "draft, file_submit) "
         "VALUES (:cid, :stype, :pv, :smin, :smax, :susers, :category, :sub_lim, :total, :sets, "
         ":per_set, :guts_enforce, :guts_id_regex, :guts_cat_regex, :draft, :filesub) "
         "ON CONFLICT(contest_id) DO UPDATE SET score_type=excluded.score_type, "
         "point_value=excluded.point_value, score_min=excluded.score_min, "
         "score_max=excluded.score_max, score_users=excluded.score_users, "
         "category=excluded.category, submission_limit=excluded.submission_limit, "
         "total_problems=excluded.total_problems, total_sets=excluded.total_sets, "
         "problems_per_set=excluded.problems_per_set, "
         "guts_enforce_naming=excluded.guts_enforce_naming, "
         "guts_problem_id_regex=excluded.guts_problem_id_regex, "
         "guts_category_regex=excluded.guts_category_regex, "
         "draft=excluded.draft, "
         "file_submit=excluded.file_submit"),
        cid=contest_id, stype=score_type, pv=point_value, smin=score_min,
        smax=score_max, susers=score_users, category=category,
        sub_lim=submission_limit, total=total_problems, sets=total_sets,
        per_set=problems_per_set, guts_enforce=guts_enforce_naming,
        guts_id_regex=guts_problem_id_regex, guts_cat_regex=guts_category_regex,
        draft=draft, filesub=file_submit,
    )

    # Note: The following UPDATE statements modify ALL existing problems in this contest,
    # applying the saved defaults retroactively. This ensures consistency across all problems
    # when defaults are changed, but may overwrite individual problem settings.
    if score_type == "dynamic":
        db.execute(
            ("UPDATE contest_problems SET score_min=:smin, score_max=:smax, "
             "score_users=:susers, point_value=:pv WHERE contest_id=:cid"),
            smin=score_min, smax=score_max, susers=score_users,
            pv=point_value, cid=contest_id,
        )
    else:
        db.execute(
            ("UPDATE contest_problems SET score_min=0, score_max=0, "
             "score_users=-1, point_value=:pv WHERE contest_id=:cid"),
            pv=point_value, cid=contest_id,
        )

    # Draft status is a publication decision, not a scoring default. Applying
    # defaults must never turn every existing draft into a public problem.
    db.execute(
        ("UPDATE contest_problems SET category=:category, submission_limit=:sub_lim, "
         "file_submit=:filesub WHERE contest_id=:cid"),
        category=category, sub_lim=submission_limit,
        filesub=file_submit, cid=contest_id,
    )

    flash('Problem defaults successfully updated', 'success')
    logger.info((f"User #{session['user_id']} ({session['username']}) updated "
                 f"problem defaults for contest {contest_id}"),
                extra={"section": "contest"})
    return redirect("/contest/" + contest_id)

@api.route("/<contest_id>/addproblem", methods=["GET", "POST"])
@login_required
def contest_add_problem(contest_id):
    # Ensure contest exists
    contest_info = db.execute(
        "SELECT * FROM contests WHERE id=:cid", cid=contest_id)
    if len(contest_info) != 1:
        return render_template("contest/contest_noexist.html"), 404

    if not bool(contest_info[0]['private']):
        if not check_perm(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER"]) and not has_contest_perms(contest_id):
            flash("you do not have permission to add problem","danger")
            return redirect('/contest/'+ contest_id)
    else:
        orgid=contest_info[0]['private_org']
        hasperm=check_perm(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER"]) or has_org_perms(orgid) or has_contest_perms(contest_id)
        if not hasperm:
            flash("you do not have permission to add problem","danger")
            return redirect('/contest/'+ contest_id)

    # Ensure contest hasn't ended
    if contest_ended(contest_info):
        flash('This contest has already ended', 'danger')
        return redirect('/contest/' + contest_id)
    
    style = normalize_style(contest_info[0]['style'])
    contest_info[0]['style'] = style
    names = db.execute("SELECT name FROM contest_problems where contest_id=:cid", cid=contest_id)
    ids = db.execute("SELECT problem_id FROM contest_problems where contest_id=:cid", cid=contest_id)
    prob_list = [f"{name['name']} ({problem['problem_id']})" for name, problem in zip(names, ids)]
    defaults = get_contest_problem_defaults(contest_id)
    if style == "guts":
        enforce_naming, guts_problem_id_regex, _ = get_guts_rules(defaults)
        if enforce_naming:
            try:
                guts_problem_id_pattern = compile_safe_guts_regex(guts_problem_id_regex)
            except (re.error, ValueError):
                guts_problem_id_pattern = None
        else:
            guts_problem_id_pattern = None
        guts_problem_count = sum(
            1 for problem in ids
            if (guts_problem_id_pattern and guts_problem_id_pattern.match(problem["problem_id"]))
            or match(r"^s\d+p\d+$", problem["problem_id"])
        )
        next_problem_number = guts_problem_count + 1
    else:
        next_problem_number = len(prob_list) + 1

    def render_create_problem(status_code=200):
        return (
            render_template(
                "contest/create_problem.html",
                style=style,
                prob_list=prob_list,
                defaults=defaults or {},
                next_problem_number=next_problem_number,
            ),
            status_code,
        )
    
    if request.method == "GET":
        return render_create_problem()[0]

    # Reached via POST

    problem_id = request.form.get("id")
    name = request.form.get("name")
    description_md = request.form.get("description_md")
    description_html = sanitize_html(request.form.get("description_html"))
    hints_md = request.form.get("hints_md")
    hints_html = sanitize_html(request.form.get("hints_html"))
    category = request.form.get("category")
    answer = request.form.get("answer")
    draft = 1 if request.form.get("draft") else 0
    flag_hint = request.form.get("flag_hint")
    submission_limit = request.form.get("submission_limit") or ""
    filesubmission = False
    if style == "full_solution":
        filesubmission = request.form.get("filesubmission")
        if filesubmission is None:
            filesubmission=False

    if submission_limit == '':
        limit = db.execute(("SELECT default_submission_limit AS sub_lim FROM contests "
                        "WHERE id=:cid"),
                        cid=contest_id)[0]["sub_lim"]
        submission_limit=limit
    else:
        submission_limit=int(submission_limit)

    if not flag_hint:
        flag_hint = ""
    instanced = bool(request.form.get("instanced"))

    if not problem_id or not name or not description_md or not description_html or not category or not answer:
        flash('You have not entered all required fields', 'danger')
        return render_create_problem(400)

    # Check if problem ID is valid
    if not verify_text(problem_id):
        flash('Invalid problem ID', 'danger')
        return render_create_problem(400)

    # Check if flag is valid
    if not verify_flag(answer):
        flash('Invalid answer', 'danger')
        return render_create_problem(400)

    if submission_limit < -1:
        flash('Submission limit must be -1, 0, or a positive integer', 'danger')
        return render_create_problem(400)

    if style == "guts":
        enforce_naming, guts_problem_id_regex, guts_category_regex = get_guts_rules(defaults)
        if enforce_naming:
            try:
                if not compile_safe_guts_regex(guts_problem_id_regex).match(problem_id):
                    flash('Guts contest problem IDs must match the configured pattern.', 'danger')
                    return render_create_problem(400)
            except (re.error, ValueError):
                flash('Guts contest problem ID pattern is invalid. Update problem defaults first.', 'danger')
                return render_create_problem(400)
            try:
                if not compile_safe_guts_regex(guts_category_regex).match(category):
                    flash('Guts contest categories must match the configured pattern.', 'danger')
                    return render_create_problem(400)
            except (re.error, ValueError):
                flash('Guts contest category pattern is invalid. Update problem defaults first.', 'danger')
                return render_create_problem(400)

    # Ensure problem does not already exist
    problem_info = db.execute(("SELECT * FROM contest_problems WHERE contest_id=:cid AND "
                               "(problem_id=:pid OR name=:name)"),
                              cid=contest_id, pid=problem_id, name=name)
    if len(problem_info) != 0:
        flash('A problem with this name or ID already exists', 'danger')
        return render_create_problem(409)

    description_md = description_md.replace('\r', '')
    description_html = description_html.replace('\r', '')

    # Check for static vs dynamic scoring
    score_type = request.form.get("score_type")
    if score_type == "dynamic":
        min_points = request.form.get("min_point_value")
        max_points = request.form.get("max_point_value")
        users_decay = request.form.get("users_point_value")
        if not min_points or not max_points or not users_decay:
            flash('You have not entered all required fields', 'danger')
            return render_create_problem(400)

        # Modify problems table
        db.execute(("INSERT INTO contest_problems VALUES(:cid, :pid, :name, :pv, "
                    ":category, :flag, :draft, :min, :max, :users, :fhint, :inst, :sub_lim, :filesub)"),
                   cid=contest_id, pid=problem_id, name=name, pv=max_points,
                   category=category, flag=answer, draft=draft, min=min_points,
                   max=max_points, users=users_decay, fhint=flag_hint, inst=instanced, sub_lim=submission_limit, filesub=filesubmission)
    else:  # assume static
        point_value = request.form.get("point_value")
        if not point_value:
            flash('You have not entered all required fields', 'danger')
            return render_create_problem(400)

        # Modify problems table
        db.execute(("INSERT INTO contest_problems(contest_id, problem_id, name, "
                    "point_value, category, flag, draft, flag_hint, instanced, submission_limit, file_submit) "
                    "VALUES(:cid, :pid, :name, :pv, :category, :flag, :draft, "
                    ":fhint, :inst, :sub_lim, :filesub)"),
                   cid=contest_id, pid=problem_id, name=name, pv=point_value,
                   category=category, flag=answer, draft=draft, fhint=flag_hint,
                   inst=instanced, sub_lim=submission_limit, filesub=filesubmission)
    
    # if this problem is in a guts contest, add the requirements to contest_lock
    if style == "guts":
        required_problems = request.form.getlist("selected_problems[]")
        for requirement in required_problems:
            if requirement:
                db.execute(("INSERT INTO contest_lock(contest_id, problem_id, required_id) "
                            "VALUES(:cid, :pid, :rid)"),
                            cid=contest_id, pid=problem_id, rid=requirement)

    # Check if file exists & upload if it does
    file = request.files["file"]
    if file.filename:
        if not os.path.exists("dl/" + contest_id):
            os.makedirs("dl/" + contest_id)
        filename = problem_id + ".zip"
        filepath = "dl/" + contest_id + "/"
        file.save(filepath + filename)
        description_md += f'\n\n[{filename}](/{filepath + filename})'

    os.makedirs(f'metadata/contests/{contest_id}/{problem_id}', exist_ok=True)
    write_file(f'metadata/contests/{contest_id}/{problem_id}/description.md', description_md)
    write_file(f'metadata/contests/{contest_id}/{problem_id}/description.html', description_html)
    write_file(f'metadata/contests/{contest_id}/{problem_id}/hints.md', hints_md)
    write_file(f'metadata/contests/{contest_id}/{problem_id}/hints.html', hints_html)

    # Go to contest page on success
    flash('Problem successfully created', 'success')
    logger.info((f"User #{session['user_id']} ({session['username']}) added problem "
                 f"{problem_id} to contest {contest_id}"),
                extra={"section": "contest"})
    return redirect("/contest/" + contest_id + "/problem/" + problem_id)

@api.route('/<contest_id>/rate', methods=['POST'])
@admin_required
def rate_contest(contest_id):
    # Fetch contest information
    contest_info = db.execute("SELECT * FROM contests WHERE id=:cid", cid=contest_id)
    if len(contest_info) != 1:
        return render_template("contest/contest_noexist.html"), 404
    
    if not contest_ended(contest_info):
        flash("This contest has not yet ended.", "danger")
        return redirect(f"/contest/{contest_id}")
    
    contest_info = contest_info[0]

    if not contest_info['rated']:
        flash("This contest is not rated.", "danger")
        return redirect(f"/contest/{contest_id}")
    
    rating_update = db.execute("SELECT * FROM rating_updates WHERE contest_id=:cid", cid=contest_id)
    if len(rating_update) != 0:
        flash("This contest has already been rated.", "danger")
        return redirect(f"/contest/{contest_id}")

    def prob(ra, rb):
        return 1 / (1 + 10**((rb - ra) / 400))

    def getrankrating(contestants, rank):
        left, right = 1, 8000
        while right - left > 1:
            mid = (left + right) // 2
            seed_mid = 1 + sum(prob(u['rating'], mid) for u in contestants)
            if seed_mid < rank:
                right = mid
            else:
                left = mid
        return left

    # Fetch user data
    user_data = db.execute("SELECT * FROM contest_users WHERE contest_id=:cid AND hidden=0", cid=contest_id)
    
    # Fetch end times
    end_time_data = db.execute("SELECT user_id, end_time FROM contest_users WHERE contest_id=:cid AND hidden=0", cid=contest_id)
    end_times = {row['user_id']: datetime.strptime(row['end_time'], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc) for row in end_time_data if row['end_time']}
    
    # Process time taken for each user
    for row in user_data:
        if contest_info['use_window_timer']:
            if row['lastAC']:
                row['lastAC'] = datetime.strptime(row['lastAC'], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
                row['time_taken'] = [int(contest_info['window_time_seconds'] - (end_times[row['user_id']] - row['lastAC']).total_seconds())]
            else:
                row['time_taken'] = [0, "00:00:00"]
        else:
            if not row['lastAC']:
                row['time_taken'] = [0]
            else:
                lastAC_time = datetime.strptime(row['lastAC'], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
                contest_start = datetime.strptime(contest_info['start'], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
                row['time_taken'] = [int((lastAC_time - contest_start).total_seconds())]

    # Sort users by points and time_taken
    contest_users = sorted(user_data, key=lambda row: (-row['points'], row['time_taken'][0]))

    # Add necessary data
    for rank, row in enumerate(contest_users):
        row['rating'] = 1000 if not row['rating'] else db.execute("SELECT rating FROM users WHERE id=:uid", uid=row["user_id"])[0]['rating']
        row['rank'] = rank + 1
    
    for row in contest_users:
        row['seed'] = 1 + sum(prob(u['rating'], row['rating']) for u in contest_users if u != row)
    
    for row in contest_users:
        rank = sqrt(row['rank']*row['seed'])
        row['rating_needed'] = getrankrating(contest_users, rank)
        row['rating_delta'] = (row['rating_needed'] - row['rating']) // 2

    # Sort users by rating desc
    contest_users.sort(key=lambda row: row['rating'], reverse=True)
    
    # Ensure total rating delta does not exceed 0
    inc = (-sum(row['rating_delta'] for row in contest_users) / len(contest_users)) - 1
    for row in contest_users:
        row['rating_delta'] += inc
        
    # Prevent rating inflation
    zero_sum_cnt = min(4*sqrt(len(contest_users)), len(contest_users))
    inc = min(max((-sum(row['rating_delta'] for row in contest_users[:int(zero_sum_cnt)]) / zero_sum_cnt), -10), 0)
    for row in contest_users:
        row['rating_delta'] += inc
    
    # Validate the rating deltas
    contest_users.sort(key=lambda row: row['points'], reverse=True)
    for i in range(len(contest_users)):
        for j in range(i+1, len(contest_users)):
           # if contest_users[i]['rating'] > contest_users[j]['rating']:
           #     if contest_users[i]['rating'] + contest_users[i]['rating_delta'] >= contest_users[j]['rating'] + contest_users[j]['rating_delta']:
           #         raise RuntimeError(f"First rating invarient failed while comparing {contest_users[i]['user_id']} and {contest_users[j]['user_id']}")
           # if contest_users[i]['rating'] < contest_users[j]['rating']:
           #    if contest_users[i]['rating_delta'] >= contest_users[j]['rating_delta']:
           #         raise RuntimeError(f"Second rating invarient failed while comparing {contest_users[i]['user_id']} and {contest_users[j]['user_id']}")
           pass

    # Update user ratings in the database
    for row in contest_users:
        if row['rating_delta'] > 0:
            new_rating = int(row['rating'] + (1+float(contest_info["weight"]))*float(row['rating_delta']))
        else:
            new_rating = int(row['rating'] + float(row['rating_delta']))
        user_id = row['user_id']
        db.execute("UPDATE users SET rating=:rating WHERE id=:uid", rating=new_rating, uid=user_id)
        db.execute("INSERT INTO rating_updates(user_id, contest_id, rating, date) VALUES(:uid, :cid, :rating, :contest_end)", uid=user_id, cid=contest_id, rating=new_rating, contest_end=contest_info['end'])

    logger.info((f"User #{session['user_id']} ({session['username']}) rated contest {contest_id}"
                    f"{contest_id}"),
                    extra={"section": "problem"})
    flash("Contest successfully rated", "success")
    return redirect(f"/contest/{contest_id}")

@api.route('/<contest_id>/problem/<problem_id>/export', methods=["GET", "POST"])
@perm_required(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER"])
def export_contest_problem(contest_id, problem_id):
    # Ensure contest exists
    data1 = db.execute("SELECT * FROM contests WHERE id=:cid", cid=contest_id)
    if len(data1) != 1:
        return render_template("contest/contest_noexist.html"), 404
    
    if data1[0]['private']:
        return redirect('/contest/' + contest_id)

    # Ensure problem exists
    data = db.execute(
        "SELECT * FROM contest_problems WHERE contest_id=:cid AND problem_id=:pid",
        cid=contest_id, pid=problem_id)
    if len(data) != 1:
        return render_template("contest/contest_problem_noexist.html"), 404

    if request.method == "GET":
        if not contest_ended(data1):
            flash("Are you sure? The contest hasn't ended yet", 'warning')
        return render_template('contest/export_problem.html', data=data[0])

    # Reached via POST

    new_id = contest_id + "-" + problem_id  # this should be safe already

    check = db.execute("SELECT * FROM problems WHERE id=:id", id=new_id)
    if len(check) != 0:
        flash('This problem has already been exported', 'danger')
        return render_template('contest/export_problem.html', data=data[0])

    new_name = data1[0]["name"] + " - " + data[0]["name"]

    # change points value
    if request.form.get("point_value"):
        new_points = request.form.get("point_value")
    else:
        new_points = data[0]["point_value"]

    # Insert into problems databases
    db.execute(("INSERT INTO problems(id, name, point_value, category, flag) "
                "VALUES(:id, :name, :pv, :cat, :flag)"),
               id=new_id, name=new_name, pv=new_points,
               cat=data1[0]["export_category"] if data1[0]['style'] == "guts" else data[0]['category'], flag=data[0]["flag"])

    db.execute("INSERT INTO problem_solved(user_id, problem_id) SELECT user_id, :new_id "
               "FROM contest_solved WHERE contest_id=:cid AND problem_id=:pid",
               new_id=new_id, cid=contest_id, pid=problem_id)

    # Add duplicate submissions (allows rejudging and searching)
    db.execute(("INSERT INTO submissions(date, user_id, problem_id, correct, submitted) "
                "SELECT date, user_id, ?, correct, submitted FROM submissions WHERE "
                "contest_id=? AND problem_id=?"), new_id, contest_id, problem_id)

    # Update global user stats
    db.execute(("UPDATE users SET total_points=total_points+:nv, "
                "problems_solved=problems_solved+1 WHERE id IN (SELECT user_id FROM "
                "contest_solved WHERE contest_id=:cid AND problem_id=:pid)"),
                nv=new_points, cid=contest_id, pid=problem_id)

    os.makedirs(f'metadata/problems/{new_id}', exist_ok=True)
    # Everything above is already committed, including the points awarded to
    # solvers, so a contest problem whose metadata is missing must not 500 and
    # strand a half-exported problem. Copy what exists; write an empty file for
    # the rest so the exported problem still has a readable shape.
    for name in ('description.md', 'description.html', 'hints.md', 'hints.html'):
        source = f'metadata/contests/{contest_id}/{problem_id}/{name}'
        destination = f'metadata/problems/{new_id}/{name}'
        if os.path.exists(source):
            shutil.copy(source, destination)
        else:
            logger.warning("Exporting %s/%s: %s is missing", contest_id,
                           problem_id, name, extra={"section": "problem"})
            write_file(destination, '')
    open(f'metadata/problems/{new_id}/editorial.md', 'w').close()

    logger.info((f"User #{session['user_id']} ({session['username']}) exported problem "
                 f"{problem_id} from contest {contest_id} to {new_id}"),
                extra={"section": "problem"})
    flash('Problem successfully exported', 'success')
    return redirect("/problem/" + new_id)


@api.route('/<contest_id>/problem/<problem_id>/download')
@perm_required(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER"])
def download_contest_problem(contest_id, problem_id):
    temp_zipfile = BytesIO()
    zf = zipfile.ZipFile(temp_zipfile, 'w', zipfile.ZIP_DEFLATED)
    for file in os.listdir(f'metadata/contests/{contest_id}/{problem_id}'):
        zf.write(f'metadata/contests/{contest_id}/{problem_id}/' + file, file)
    if os.path.exists(f'dl/{contest_id}/{problem_id}.zip'):
        zf.write(f'dl/{contest_id}/{problem_id}.zip', f'{problem_id}.zip')
    zf.close()
    temp_zipfile.seek(0)
    return send_file(temp_zipfile, mimetype='zip',
                     download_name=f'{problem_id}.zip', as_attachment=True)
