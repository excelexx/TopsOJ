from flask import Blueprint, flash, redirect, render_template, request, send_file, session
import logging
import os
import shutil
import zipfile
from io import BytesIO
from datetime import timezone
import quicksort

UTC = timezone.utc

from helpers import *  # noqa
from db import *
from services.problem_feedback import (
    ensure_difficulty_votes_table,
    validate_difficulty,
    difficulty_summary,
    ensure_issue_reports_table,
    validate_report_message,
    ensure_problem_notes_table,
    validate_note,
    ensure_problem_upvotes_table,
)
from services.search import index_problem_keywords
from services.answers import submission_is_correct

api = Blueprint("problem", __name__)

logger = logging.getLogger("TOPSOJ")


def add_problem_into_pdatabase(pid):
    """Index a problem's description words for keyword search (see
    services.search.index_problem_keywords). Thin wrapper kept for the existing
    call sites and so the module-global ``problem_db`` is supplied here."""
    index_problem_keywords(problem_db, pid)


@api.route('<problem_id>', methods=["GET", "POST"])
def problem(problem_id):
    data = (
        db.execute(
            "SELECT * FROM bookmarks WHERE pid=:pid AND uid=:uid",
            pid=problem_id,
            uid=session["user_id"],
        )
        if session.get("user_id")
        else []
    )
    bookmarked = len(data) != 0

    data = db.execute(
        "SELECT * FROM problems WHERE id=:problem_id", problem_id=problem_id
    )
    team_account = (
        db.execute(
            "SELECT team_account AS team FROM users WHERE id=:id", id=session["user_id"]
        )[0]['team']
        if session.get("user_id")
        else False
    )
    timed_mode = (
        db.execute("SELECT timed_mode FROM users WHERE id=:uid", uid=session["user_id"])[
            0
        ]['timed_mode']
        if session.get("user_id")
        else False
    )

    # Ensure problem exists
    if len(data) != 1 or (
        data[0]["draft"] == 1
        and not check_perm(["ADMIN", "SUPERADMIN", "PROBLEM_MANAGER"])
    ):
        return render_template("problem/problem_noexist.html"), 404

    # Ensure user has perms to view the problem (if private)
    if not can_view_private_entity(data[0]["private"], data[0]["private_org"]):
        return redirect("/problems")

    # Resolve the private org name once; it was re-queried in every render
    # branch below (6-7 identical queries per request).
    private_org_name = (
        db.execute(
            "SELECT name FROM organizations WHERE id=:oid", oid=data[0]["private_org"]
        )[0]['name']
        if data[0]["private"]
        else None
    )

    # determine next problem in chosen problem list

    plist = request.args.get("plist", default=-1)

    plist_can_prev = False
    plist_can_next = False
    plist_prev = None
    plist_next = None

    if plist != -1:
        plist_data = db.execute("SELECT * FROM problem_list WHERE id=:id", id=plist)
        if len(plist_data) == 0:
            plist = -1
        else:
            plist_data = plist_data[0]
            org_data = db.execute(
                "SELECT * FROM organizations WHERE id=:id", id=plist_data['org_id']
            )
            # see if user is in the org
            in_org = (
                db.execute(
                    "SELECT * FROM organization_members WHERE user_id=:uid AND org_id=:org_id",
                    uid=session["user_id"],
                    org_id=plist_data['org_id'],
                )
                if session.get('user_id')
                else []
            )
            # see if problem is in the plist
            in_plist = db.execute(
                "SELECT * FROM problem_in_list WHERE list_id=:lid AND pid=:pid",
                lid=plist,
                pid=problem_id,
            )
            if not org_data or (
                len(in_org) == 0
                and org_data[0]['private']
                and not check_perm(["ADMIN", "SUPERADMIN"])
            ):
                plist = -1
            elif len(in_plist) == 0:
                plist = -1
            else:
                problems = db.execute(
                    """
                    SELECT problems.name, list.* FROM problem_in_list AS list LEFT JOIN problems ON list.pid=problems.id WHERE list.list_id=:lid ORDER BY problems.name ASC""",
                    lid=plist,
                )
                quicksort.quicksort(problems, 0, len(problems) - 1, 'name')
                # print(problems)

                current = -1

                for i in range(len(problems)):
                    if problems[i]['pid'] == problem_id:
                        current = i
                        break
                if current != len(problems) - 1 and current != -1:
                    plist_can_next = True
                    plist_next = problems[current + 1]['pid']
                if current != 0 and current != -1:
                    plist_can_prev = True
                    plist_prev = problems[current - 1]['pid']

    data[0]["editorial"] = read_file(
        f"metadata/problems/{problem_id}/editorial.md", default=""
    )
    # Rendered inline by the template. Fetching these over the API meant the
    # statement could not appear until a CDN script and a second round trip
    # had both finished, so the problem area sat blank for a beat on every
    # page load. Both files are sanitized on write; sanitizing again on read
    # keeps anything hand-edited on disk from reaching the page unchecked.
    data[0]["description_html"] = sanitize_html(
        read_file(f"metadata/problems/{problem_id}/description.html", default="")
    )
    data[0]["hints_html"] = sanitize_html(
        read_file(f"metadata/problems/{problem_id}/hints.html", default="")
    )
    data[0]["solved"] = (
        len(
            db.execute(
                "SELECT 1 FROM problem_solved WHERE user_id=? AND problem_id=? LIMIT 1",
                session["user_id"],
                problem_id,
            )
        )
        == 1
        if session.get("user_id")
        else False
    )

    # Single JOIN instead of one query per tag (was N+1).
    tags = [
        row['name']
        for row in db.execute(
            (
                "SELECT t.name FROM tags t JOIN problem_tags pt ON t.id=pt.tag_id "
                "WHERE pt.problem_id=:pid"
            ),
            pid=problem_id,
        )
    ]

    sorted_tags = sorted(tags)

    can_next, can_prev, nxt, prev = get_nxt_prev(
        data, problem_id
    )  # this function is defined in helpers.py

    if request.method == "GET":
        return render_template(
            'problem/problem.html',
            data=data[0],
            username=session['username'] if session.get("user_id") else "",
            tags=sorted_tags,
            can_next=can_next,
            can_prev=can_prev,
            nxt=nxt,
            prev=prev,
            team_account=team_account,
            timed_mode=timed_mode,
            bookmarked=bookmarked,
            plist_can_prev=plist_can_prev,
            plist_can_next=plist_can_next,
            plist_prev=plist_prev,
            plist_next=plist_next,
            plist=plist,
            private_org_name=private_org_name,
        )

    if team_account:
        flash(
            "You are using a team account, so you aren't allowed to submit to problems!",
            "danger",
        )
        return render_template(
            'problem/problem.html',
            data=data[0],
            tags=sorted_tags,
            timed_mode=timed_mode,
            private_org_name=private_org_name,
        ), 400

    # Reached via POST
    ans = request.form.get("answer")

    if not session.get("user_id"):
        flash('You must be logged in to submit an answer', 'warning')
        return render_template(
            'problem/problem.html', data=data[0], tags=sorted_tags
        ), 400

    if not ans:
        flash('Cannot submit an empty answer', 'danger')
        return render_template(
            'problem/problem.html',
            data=data[0],
            tags=sorted_tags,
            timed_mode=timed_mode,
            private_org_name=private_org_name,
        ), 400

    if not verify_flag(ans):
        flash('Invalid answer', 'danger')
        return render_template(
            'problem/problem.html',
            data=data[0],
            tags=sorted_tags,
            timed_mode=timed_mode,
            private_org_name=private_org_name,
        ), 400

    check, locked, returned = record_problem_submission(
        data, session['user_id'], problem_id, ans
    )  # this function is defined in helpers.py

    if locked:
        flash(get_submission_lock_message(returned), 'danger')

    if not check:
        flash('The answer you submitted was incorrect', 'danger')
        return render_template(
            'problem/problem.html',
            data=data[0],
            tags=sorted_tags,
            timed_mode=timed_mode,
            bookmarked=bookmarked,
            private_org_name=private_org_name,
        )

    data[0]["solved"] = True
    flash('Congratulations! You have solved this problem!', 'success')

    return render_template(
        'problem/problem.html',
        data=data[0],
        username=session['username'],
        tags=sorted_tags,
        can_next=can_next,
        can_prev=can_prev,
        nxt=nxt,
        prev=prev,
        **returned,
        bookmarked=bookmarked,
        timed_mode=timed_mode,
        plist_can_prev=plist_can_prev,
        plist_can_next=plist_can_next,
        plist_prev=plist_prev,
        plist_next=plist_next,
        plist=plist,
        private_org_name=private_org_name,
    )


@api.route('<problem_id>/publish', methods=["POST"])
@perm_required(["ADMIN", "SUPERADMIN", "PROBLEM_MANAGER", "CONTENT_MANAGER"])
def publish_problem(problem_id):
    data = db.execute(
        "SELECT * FROM problems WHERE id=:problem_id", problem_id=problem_id
    )

    # Ensure problem exists
    if len(data) != 1:
        return render_template("problem/problem_noexist.html"), 404

    # Ensure user has perms to view the problem (if private)
    if not can_view_private_entity(data[0]["private"], data[0]["private_org"]):
        return redirect("/problems")

    db.execute("UPDATE problems SET draft=0 WHERE id=:problem_id", problem_id=problem_id)

    logger.info(
        f"User #{session['user_id']} ({session['username']}) published {problem_id}",  # noqa
        extra={"section": "problem"},
    )
    flash('Problem successfully published', 'success')

    add_problem_into_pdatabase(problem_id)

    return redirect("/problem/" + problem_id)


@api.route('<problem_id>/bookmark', methods=["POST"])
@login_required
def bookmark_problem(problem_id):
    data = db.execute(
        "SELECT * FROM problems WHERE id=:problem_id", problem_id=problem_id
    )

    if len(data) == 0:
        flash("Problem not exists", "danger")
        return redirect("/")

    data = db.execute(
        "SELECT * FROM bookmarks WHERE pid=:problem_id AND uid=:uid",
        problem_id=problem_id,
        uid=session['user_id'],
    )

    if len(data) == 0:
        db.execute(
            "INSERT INTO bookmarks (uid, pid) VALUES (:uid, :pid)",
            uid=session['user_id'],
            pid=problem_id,
        )
        flash("Problem successfully bookmarked", "success")
        return redirect("/problem/" + problem_id)
    else:
        db.execute(
            "DELETE FROM bookmarks WHERE uid=:uid AND pid=:pid",
            uid=session['user_id'],
            pid=problem_id,
        )
        flash("Problem successfully unbookmarked", "success")
        return redirect("/problem/" + problem_id)


def _difficulty_payload(problem_id, your_vote=None):
    votes = [
        row['difficulty']
        for row in db.execute(
            "SELECT difficulty FROM problem_difficulty_votes WHERE problem_id=?",
            problem_id,
        )
    ]
    return difficulty_summary(votes, your_vote)


def _feedback_problem_visible(problem_id):
    rows = db.execute(
        "SELECT private, private_org, draft FROM problems WHERE id=?", problem_id
    )
    if not rows:
        return False
    problem = rows[0]
    if problem["draft"] and not check_perm(
        ["ADMIN", "SUPERADMIN", "CONTENT_MANAGER", "PROBLEM_MANAGER"]
    ):
        return False
    return can_view_private_entity(problem["private"], problem["private_org"])


@api.route('<problem_id>/difficulty', methods=['GET'])
def get_problem_difficulty(problem_id):
    """Community difficulty rating for a problem (avg, count, the caller's vote)."""
    if not _feedback_problem_visible(problem_id):
        return json_fail("Problem not found", 404)
    ensure_difficulty_votes_table(db)
    your_vote = None
    if session.get('user_id'):
        mine = db.execute(
            "SELECT difficulty FROM problem_difficulty_votes WHERE problem_id=? AND user_id=?",
            problem_id,
            session['user_id'],
        )
        your_vote = mine[0]['difficulty'] if mine else None
    return json_success(_difficulty_payload(problem_id, your_vote))


@api.route('<problem_id>/difficulty', methods=['POST'])
@login_required
def vote_problem_difficulty(problem_id):
    """Record (or update) the logged-in user's 1-5 difficulty vote."""
    if not _feedback_problem_visible(problem_id):
        return json_fail("Problem not found", 404)
    payload = request.get_json(silent=True) or request.form
    difficulty = validate_difficulty(payload.get("difficulty"))
    if difficulty is None:
        return json_fail("Difficulty must be an integer from 1 to 5", 400)
    ensure_difficulty_votes_table(db)
    db.execute(
        "INSERT INTO problem_difficulty_votes (problem_id, user_id, difficulty) "
        "VALUES (?, ?, ?)",
        problem_id,
        session['user_id'],
        difficulty,
    )
    return json_success(_difficulty_payload(problem_id, difficulty))


@api.route('<problem_id>/report', methods=['POST'])
@login_required
def report_problem_issue(problem_id):
    """Let a user flag an issue (wrong answer, typo, broken image) on a problem.

    At most one open report per user per problem, to avoid duplicate spam.
    """
    if not _feedback_problem_visible(problem_id):
        return json_fail("Problem not found", 404)
    payload = request.get_json(silent=True) or request.form
    message = validate_report_message(payload.get("message"))
    if message is None:
        return json_fail("A report message is required (max 2000 characters)", 400)
    ensure_issue_reports_table(db)
    if db.execute(
        (
            "SELECT 1 FROM problem_issue_reports WHERE problem_id=? AND "
            "user_id=? AND status='open'"
        ),
        problem_id,
        session['user_id'],
    ):
        return json_success({"status": "already_reported"})
    db.execute(
        (
            "INSERT INTO problem_issue_reports (problem_id, user_id, message) "
            "VALUES (?, ?, ?)"
        ),
        problem_id,
        session['user_id'],
        message,
    )
    return json_success({"status": "reported"})


@api.route('<problem_id>/note', methods=['GET'])
@login_required
def get_problem_note(problem_id):
    """Return the caller's private note for a problem (empty string if none)."""
    ensure_problem_notes_table(db)
    rows = db.execute(
        "SELECT content FROM problem_notes WHERE problem_id=? AND user_id=?",
        problem_id,
        session['user_id'],
    )
    return json_success({"content": rows[0]['content'] if rows else ""})


@api.route('<problem_id>/note', methods=['POST'])
@login_required
def save_problem_note(problem_id):
    """Save (or clear) the caller's private note for a problem."""
    if len(db.execute("SELECT 1 FROM problems WHERE id=?", problem_id)) == 0:
        return json_fail("Problem not found", 404)
    payload = request.get_json(silent=True) or request.form
    content = validate_note(payload.get("content"))
    if content is None:
        return json_fail("Note is too long (max 10000 characters)", 400)
    ensure_problem_notes_table(db)
    if content.strip() == "":
        db.execute(
            "DELETE FROM problem_notes WHERE problem_id=? AND user_id=?",
            problem_id,
            session['user_id'],
        )
        return json_success({"content": "", "saved": False})
    db.execute(
        ("INSERT INTO problem_notes (problem_id, user_id, content) VALUES (?, ?, ?)"),
        problem_id,
        session['user_id'],
        content,
    )
    return json_success({"content": content, "saved": True})


def _upvote_payload(problem_id, user_id=None):
    count = db.execute(
        "SELECT COUNT(*) AS c FROM problem_upvotes WHERE problem_id=?", problem_id
    )[0]['c']
    upvoted = (
        bool(user_id)
        and len(
            db.execute(
                "SELECT 1 FROM problem_upvotes WHERE problem_id=? AND user_id=?",
                problem_id,
                user_id,
            )
        )
        > 0
    )
    return {"count": count, "upvoted": upvoted}


@api.route('<problem_id>/upvote', methods=['GET'])
def get_problem_upvotes(problem_id):
    """Upvote count for a problem, plus whether the caller has upvoted."""
    if not _feedback_problem_visible(problem_id):
        return json_fail("Problem not found", 404)
    ensure_problem_upvotes_table(db)
    return json_success(_upvote_payload(problem_id, session.get('user_id')))


@api.route('<problem_id>/upvote', methods=['POST'])
@login_required
def toggle_problem_upvote(problem_id):
    """Toggle the logged-in user's upvote on a problem."""
    if not _feedback_problem_visible(problem_id):
        return json_fail("Problem not found", 404)
    ensure_problem_upvotes_table(db)
    uid = session['user_id']
    if db.execute(
        "SELECT 1 FROM problem_upvotes WHERE problem_id=? AND user_id=?", problem_id, uid
    ):
        db.execute(
            "DELETE FROM problem_upvotes WHERE problem_id=? AND user_id=?",
            problem_id,
            uid,
        )
    else:
        db.execute(
            "INSERT INTO problem_upvotes (problem_id, user_id) VALUES (?, ?)",
            problem_id,
            uid,
        )
    return json_success(_upvote_payload(problem_id, uid))


@api.route('<problem_id>/stats', methods=['GET'])
def get_problem_stats(problem_id):
    """One call for a problem's engagement data: difficulty, upvotes, solves,
    and (for a logged-in caller) whether they've noted it. Drives the problem
    page's feedback panel without four separate requests."""
    if not _feedback_problem_visible(problem_id):
        return json_fail("Problem not found", 404)
    ensure_difficulty_votes_table(db)
    ensure_problem_upvotes_table(db)
    ensure_problem_notes_table(db)
    uid = session.get('user_id')

    your_vote = None
    if uid:
        mine = db.execute(
            "SELECT difficulty FROM problem_difficulty_votes WHERE problem_id=? AND user_id=?",
            problem_id,
            uid,
        )
        your_vote = mine[0]['difficulty'] if mine else None
    solves = db.execute(
        "SELECT COUNT(*) AS c FROM problem_solved WHERE problem_id=?", problem_id
    )[0]['c']
    has_note = (
        bool(uid)
        and len(
            db.execute(
                "SELECT 1 FROM problem_notes WHERE problem_id=? AND user_id=?",
                problem_id,
                uid,
            )
        )
        > 0
    )
    return json_success(
        {
            "difficulty": _difficulty_payload(problem_id, your_vote),
            "upvotes": _upvote_payload(problem_id, uid),
            "solves": solves,
            "has_note": has_note,
        }
    )


@api.route('notes/mine', methods=['GET'])
@login_required
def my_problem_notes():
    """The caller's personal study index: every problem they've noted."""
    ensure_problem_notes_table(db)
    rows = db.execute(
        (
            "SELECT n.problem_id, p.name AS problem_name, n.content, n.updated_at "
            "FROM problem_notes n JOIN problems p ON n.problem_id = p.id "
            "WHERE n.user_id=? AND p.draft=0 ORDER BY n.updated_at DESC"
        ),
        session['user_id'],
    )
    rows = [row for row in rows if _feedback_problem_visible(row["problem_id"])]
    notes = [
        {
            "problem_id": r["problem_id"],
            "problem_name": r["problem_name"],
            "snippet": (r["content"] or "")[:200],
            "updated_at": r["updated_at"],
        }
        for r in rows
    ]
    return json_success({"notes": notes})


@api.route('<problem_id>/editorial')
@login_required
def problem_editorial(problem_id):
    data = db.execute(
        "SELECT * FROM problems WHERE id=:problem_id", problem_id=problem_id
    )

    # Ensure problem exists
    if len(data) == 0:
        return render_template("problem/problem_noexist.html"), 404

    if data[0]["draft"] == 1 and not check_perm(
        ["ADMIN", "SUPERADMIN", "PROBLEM_MANAGER", "CONTENT_MANAGER"]
    ):
        return render_template("problem/problem_noexist.html"), 404

    # Ensure user has perms to view the problem (if private)
    if not can_view_private_entity(data[0]["private"], data[0]["private_org"]):
        return redirect("/problems")

    return render_template('problem/problemeditorial.html', data=data[0])


@api.route('<problem_id>/edit', methods=["GET", "POST"])
@perm_required(["ADMIN", "SUPERADMIN", "PROBLEM_MANAGER", "CONTENT_MANAGER"])
def editproblem(problem_id):
    data = db.execute(
        "SELECT * FROM problems WHERE id=:problem_id", problem_id=problem_id
    )

    # Ensure problem exists (before touching data[0], which previously raised
    # an IndexError -> 500 for a nonexistent id instead of returning 404).
    if len(data) == 0:
        return render_template("problem/problem_noexist.html"), 404

    tags = db.execute(
        (
            "SELECT t.name FROM tags t JOIN "
            "problem_tags pt ON t.id=pt.tag_id "
            "WHERE pt.problem_id=:pid"
        ),
        pid=problem_id,
    )

    # Extract tag names from the result
    tag_names = [tag['name'] for tag in tags]

    # Ensure user has perms to view the problem (if private)
    if not can_view_private_entity(data[0]["private"], data[0]["private_org"]):
        return redirect("/problems")

    if request.method == "GET":
        return render_template(
            'problem/edit_problem.html', data=data[0], tags=sorted(tag_names)
        )

    # Reached via POST

    new_name = request.form.get("name")
    new_description_md = request.form.get("description_md")
    new_description_html = sanitize_html(request.form.get("description_html"))
    new_hint_md = request.form.get("hints_md")
    new_hint_html = sanitize_html(request.form.get("hints_html"))
    new_category = (
        data[0]["category"] if data[0]["private"] else request.form.get("category")
    )
    new_points = int(request.form.get("point_value"))
    new_answer = request.form.get("answer")
    new_instanced = bool(request.form.get("instanced"))
    new_taglist_raw = request.form.getlist("taglist[]")
    new_taglist = set(json.loads(new_taglist_raw[0])) if new_taglist_raw else []

    if not new_name or not new_description_md or not new_category or not new_points:
        flash(
            'You have not entered all required fields. To submit the hints or the description, you must open the markdown editor at least once.',
            'danger',
        )
        return render_template('problem/edit_problem.html', data=data[0]), 400

    if new_answer:
        if not verify_flag(new_answer):
            flash('Invalid answer', 'danger')
            return render_template('problem/edit_problem.html', data=data[0]), 400
        if request.form.get("rejudge"):
            db.execute(
                "UPDATE submissions SET correct=0 WHERE problem_id=:pid", pid=problem_id
            )
            db.execute(
                (
                    "UPDATE users SET total_points=total_points-:pv, "
                    "problems_solved=problems_solved-1 WHERE id IN "
                    "(SELECT user_id FROM problem_solved WHERE problem_id=:pid)"
                ),
                pv=data[0]["point_value"],
                pid=problem_id,
            )
            db.execute("DELETE FROM problem_solved WHERE problem_id=:pid", pid=problem_id)
            # Regrade with the same comparison live submission uses. A raw SQL
            # `submitted = flag` is byte-exact, so every correct solver of a
            # value-graded category (HMMT, Náboj, MIT Integration Bee) was
            # marked wrong here and permanently lost their points. Grade
            # against the problem as it is being saved -- the new answer and
            # the new category, both of which may be changing in this request.
            rejudged_problem = dict(data[0])
            rejudged_problem["flag"] = new_answer
            rejudged_problem["category"] = new_category
            submitted_values = [
                row["submitted"]
                for row in db.execute(
                    "SELECT DISTINCT submitted FROM submissions WHERE problem_id=:pid",
                    pid=problem_id,
                )
            ]
            correct_values = [
                value
                for value in submitted_values
                if submission_is_correct(value, rejudged_problem)
            ]
            if correct_values:
                db.execute(
                    (
                        "UPDATE submissions SET correct=1 WHERE "
                        "problem_id=? AND submitted IN (?)"
                    ),
                    problem_id,
                    correct_values,
                )
            db.execute(
                (
                    "INSERT INTO problem_solved (user_id, problem_id) "
                    "SELECT DISTINCT user_id, problem_id FROM submissions WHERE "
                    "problem_id=:pid AND correct=1"
                ),
                pid=problem_id,
            )
            db.execute(
                (
                    "UPDATE users SET total_points=total_points+:pv, "
                    "problems_solved=problems_solved+1 WHERE id IN "
                    "(SELECT user_id FROM problem_solved WHERE problem_id=:pid)"
                ),
                pv=data[0]["point_value"],
                pid=problem_id,
            )
    else:
        new_answer = data[0]["flag"]

    new_description_md = new_description_md.replace('\r', '')
    if not new_hint_md:
        new_hint_md = ""
    new_flag_hint = request.form.get("flag_hint") or ""

    db.execute(
        (
            "UPDATE problems SET name=:name, category=:category, point_value=:pv, "
            "flag=:flag, flag_hint=:fhint, instanced=:inst WHERE id=:problem_id"
        ),
        name=new_name,
        category=new_category,
        pv=new_points,
        problem_id=problem_id,
        flag=new_answer,
        fhint=new_flag_hint,
        inst=new_instanced,
    )
    db.execute(
        (
            "UPDATE users SET total_points=total_points+:dpv WHERE id IN "
            "(SELECT user_id FROM problem_solved WHERE problem_id=:pid)"
        ),
        dpv=new_points - data[0]["point_value"],
        pid=problem_id,
    )

    # update tags
    tags_raw = db.execute("SELECT id, name FROM tags")
    tag_name_to_id = {tag['name']: tag['id'] for tag in tags_raw}
    tag_id_to_name = {tag['id']: tag['name'] for tag in tags_raw}
    old_tags = {
        val["tag_id"]
        for val in db.execute(
            "SELECT tag_id FROM problem_tags WHERE problem_id=:pid", pid=problem_id
        )
    }
    available_tags = set(tag_name_to_id.keys())
    to_delete = [tag for tag in old_tags if tag_id_to_name[tag] not in new_taglist]
    if to_delete:
        db.execute(
            "DELETE FROM problem_tags WHERE tag_id IN (:tids) AND problem_id=:pid",
            tids=to_delete,
            pid=problem_id,
        )
    already_there = {
        val["tag_id"]
        for val in db.execute(
            "SELECT tag_id FROM problem_tags WHERE problem_id=:pid", pid=problem_id
        )
    }
    for tag in new_taglist:
        if tag not in available_tags:
            db.execute("INSERT INTO tags (name) VALUES (:name)", name=tag)
            tag_id = db.execute("SELECT id FROM tags WHERE name=:name", name=tag)[0]['id']
            tag_name_to_id[tag] = tag_id
        else:
            tag_id = tag_name_to_id[tag]
        if tag_id not in already_there:
            db.execute(
                "INSERT INTO problem_tags (tag_id, problem_id) VALUES (:tid, :pid)",
                tid=tag_id,
                pid=problem_id,
            )

    write_file('metadata/problems/' + problem_id + '/description.md', new_description_md)
    write_file('metadata/problems/' + problem_id + '/hints.md', new_hint_md)
    write_file(
        'metadata/problems/' + problem_id + '/description.html', new_description_html
    )
    write_file('metadata/problems/' + problem_id + '/hints.html', new_hint_html)

    problem_db.execute("DELETE FROM problems WHERE problem_id=:pid", pid=problem_id)
    add_problem_into_pdatabase(problem_id)

    logger.info(
        (
            f"User #{session['user_id']} ({session['username']}) updated problem "
            f"{problem_id}"
        ),
        extra={"section": "problem"},
    )
    flash('Problem successfully edited', 'success')
    return redirect("/problem/" + problem_id)


@api.route('<problem_id>/editeditorial', methods=["GET", "POST"])
@perm_required(["ADMIN", "SUPERADMIN", "PROBLEM_MANAGER", "CONTENT_MANAGER"])
def problem_editeditorial(problem_id):
    data = db.execute(
        "SELECT * FROM problems WHERE id=:problem_id", problem_id=problem_id
    )

    # Ensure problem exists
    if len(data) == 0:
        return render_template("problem/problem_noexist.html"), 404

    # Ensure user has perms to view the problem (if private)
    if not can_view_private_entity(data[0]["private"], data[0]["private_org"]):
        return redirect("/problems")

    if request.method == "GET":
        return render_template('problem/edit_editorial.html', data=data[0])

    # Reached via POST

    new_editorial_md = request.form.get("editorial_md")
    new_editorial_md = new_editorial_md.replace('\r', '')

    new_editorial_html = sanitize_html(request.form.get("editorial_html"))
    new_editorial_html = new_editorial_html.replace('\r', '')

    if not new_editorial_md or not new_editorial_html:
        flash(
            'You have not entered all required fields. To submit the editorial, you must open the markdown editor at least once.',
            'danger',
        )
        return render_template('problem/edit_editorial.html', data=data[0]), 400

    write_file('metadata/problems/' + problem_id + '/editorial.md', new_editorial_md)
    write_file('metadata/problems/' + problem_id + '/editorial.html', new_editorial_html)

    logger.info(
        (
            f"User #{session['user_id']} ({session['username']}) updated the "
            f"editorial for problem {problem_id}"
        ),
        extra={"section": "problem"},
    )
    flash('Editorial successfully edited', 'success')
    return redirect("/problem/" + problem_id)


@api.route('<problem_id>/delete', methods=["POST"])
@perm_required(["ADMIN", "SUPERADMIN", "PROBLEM_MANAGER", "CONTENT_MANAGER"])
def delete_problem(problem_id):
    data = db.execute("SELECT * FROM problems WHERE id=:pid", pid=problem_id)

    # Ensure problem exists
    if len(data) == 0:
        return render_template("problem/problem_noexist.html"), 404

    # Ensure user has perms to view the problem (if private)
    if not can_view_private_entity(data[0]["private"], data[0]["private_org"]):
        return redirect("/problems")

    db.execute("BEGIN")
    db.execute("DELETE FROM problems WHERE id=:pid", pid=problem_id)
    db.execute(
        (
            "UPDATE users SET total_points=total_points-:pv, "
            "problems_solved=problems_solved-1 WHERE id IN "
            "(SELECT user_id FROM problem_solved WHERE problem_id=:pid)"
        ),
        pv=data[0]["point_value"],
        pid=problem_id,
    )
    db.execute("DELETE FROM problem_solved WHERE problem_id=:pid", pid=problem_id)
    db.execute("DELETE FROM problem_tags WHERE problem_id=:pid", pid=problem_id)
    db.execute("DELETE FROM submissions WHERE problem_id=:pid", pid=problem_id)
    db.execute("COMMIT")
    # Already-committed DELETEs above: never fail the request on cleanup.
    shutil.rmtree(f"metadata/problems/{problem_id}", ignore_errors=True)

    problem_db.execute("DELETE FROM problems WHERE problem_id=:pid", pid=problem_id)

    logger.info(
        (
            f"User #{session['user_id']} ({session['username']}) deleted "
            f"problem {problem_id}"
        ),
        extra={"section": "problem"},
    )
    flash('Problem successfully deleted', 'success')
    return redirect("/problems")


@api.route('<problem_id>/download')
@perm_required(["ADMIN", "SUPERADMIN", "PROBLEM_MANAGER", "CONTENT_MANAGER"])
def download_problem(problem_id):
    data = db.execute("SELECT * FROM problems WHERE id=:pid", pid=problem_id)

    # Ensure problem exists
    if len(data) == 0:
        return render_template("problem/problem_noexist.html"), 404

    # Ensure user has perms to view the problem (if private)
    if not can_view_private_entity(data[0]["private"], data[0]["private_org"]):
        return render_template("problem/problem_noexist.html"), 404

    temp_zipfile = BytesIO()
    zf = zipfile.ZipFile(temp_zipfile, 'w', zipfile.ZIP_DEFLATED)
    for file in os.listdir(f'metadata/problems/{problem_id}'):
        zf.write(f'metadata/problems/{problem_id}/' + file, file)
    if os.path.exists(f'dl/{problem_id}.zip'):
        zf.write(f'dl/{problem_id}.zip', f'{problem_id}.zip')
    zf.close()
    temp_zipfile.seek(0)
    return send_file(
        temp_zipfile,
        mimetype='zip',
        download_name=f'{problem_id}.zip',
        as_attachment=True,
    )
