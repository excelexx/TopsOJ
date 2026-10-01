from flask import (Blueprint, abort, flash, redirect, render_template, request, session,
                   current_app as app, url_for)
import logging
import os
import shutil
import json
import uuid
from datetime import datetime
from pathlib import Path
from werkzeug.security import generate_password_hash
from application import limiter

from helpers import *  # noqa
from db import db
from services.team import parse_team_member_form
from services.problem_feedback import ensure_issue_reports_table, REPORT_STATUSES
from services.team_repository import TeamRepository
from services.team_security import InvalidTeamNameError, digest_network_value
from services.teams import (
    ForbiddenTeamAction,
    TeamError,
    TeamNotFoundError,
    TeamService,
    TeamStateError,
    UserNotEligibleError,
)
from team_data import (
    TeamSchemaError,
    fetch_team_sections,
    fetch_team_members,
    fetch_team_flex_items,
    require_team_schema,
    safe_profile_url,
)

api = Blueprint("admin", __name__)

logger = logging.getLogger("TOPSOJ")


def _require_team_schema() -> None:
    try:
        require_team_schema(db)
    except TeamSchemaError as exc:
        abort(500, description=str(exc))


def _team_member_columns() -> set:
    return {row["name"] for row in db.execute("SELECT name FROM pragma_table_info('team_members')")}


def _legacy_section_value(section_id):
    rows = db.execute("SELECT slug, name FROM team_sections WHERE id=?", section_id)
    if not rows:
        return None
    section = rows[0]
    return section.get("slug") or section.get("name")


@api.route("/console")
@perm_required(["ADMIN", "SUPERADMIN", "PROBLEM_MANAGER", "CONTENT_MANAGER"])
def admin_console():
    tournaments_not_started=db.execute("""SELECT * FROM tournaments WHERE status=2""")
    tournaments_started=db.execute("SELECT * FROM tournaments WHERE status=0")

    if len(tournaments_started)==1:
        button="Edit Tournament"
    else:
        if len(tournaments_not_started)==0:
            button="Create Tournament"
        else:
            button="Edit Tournament"
    
    release_enabled = bool(app.config.get("ANNUAL_REPORT_RELEASE_FILE") and os.path.exists(app.config["ANNUAL_REPORT_RELEASE_FILE"]))
    return render_template("admin/console.html", ver="v24.1.1",button=button,
                           maintenance_mode=os.path.exists('maintenance_mode'),
                           release_enabled=release_enabled)


@api.route("/team")
@perm_required(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER"])
def team_dashboard():
    return _render_team_dashboard()


@api.route("/team/member/new", methods=["GET", "POST"])
@perm_required(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER"])
def team_member_new():
    return _handle_team_member_form()


@api.route("/team/member/<int:member_id>", methods=["GET", "POST"])
@perm_required(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER"])
def team_member_edit(member_id):
    return _handle_team_member_form(member_id)


def _handle_team_member_form(member_id=None):
    _require_team_schema()
    sections = list_team_sections()
    member = fetch_team_member(member_id) if member_id else None
    if request.method == "GET":
        return render_template(
            "admin/team_member_edit.html",
            sections=sections,
            member=member,
        )

    data, error = parse_team_member_form(request.form)
    if error:
        flash(error, "danger")
        return render_template(
            "admin/team_member_edit.html",
            sections=sections,
            member=member,
        ), 400

    full_name = data["full_name"]
    section_id = data["section_id"]
    linkedin_url = data["linkedin_url"]
    roles_text = data["roles_text"]
    position = data["position"]
    active = data["active"]
    details = data["details"]
    additional_info = data["additional_info"]
    flex_items = data["flex_items"]

    if member_id:
        db.execute(
            ("UPDATE team_members SET section_id=?, full_name=?, linkedin_url=?, "
             "roles_text=?, position=?, active=? WHERE id=?"),
            section_id,
            full_name,
            linkedin_url,
            roles_text,
            position,
            int(active),
            member_id,
        )
        db.execute("DELETE FROM team_member_details WHERE member_id=?", member_id)
        db.execute("DELETE FROM team_member_additional_info WHERE member_id=?", member_id)
        db.execute("DELETE FROM team_member_flex_items WHERE member_id=?", member_id)
    else:
        db.execute(
            ("INSERT INTO team_members (section_id, full_name, linkedin_url, roles_text, "
             "position, active) VALUES (?, ?, ?, ?, ?, ?)"),
            section_id,
            full_name,
            linkedin_url,
            roles_text,
            position,
            int(active),
        )
        member_id = db.execute("SELECT last_insert_rowid() AS id")[0]["id"]

    for index, detail in enumerate(details, start=1):
        db.execute(
            ("INSERT INTO team_member_details (member_id, label, value, position) "
             "VALUES (?, ?, ?, ?)"),
            member_id,
            detail["label"],
            detail["value"],
            index,
        )

    for index, info in enumerate(additional_info, start=1):
        db.execute(
            ("INSERT INTO team_member_additional_info (member_id, content, position) "
             "VALUES (?, ?, ?)"),
            member_id,
            info,
            index,
        )

    for index, item in enumerate(flex_items, start=1):
        db.execute(
            ("INSERT INTO team_member_flex_items (member_id, content, position) "
             "VALUES (?, ?, ?)"),
            member_id,
            item,
            index,
        )

    flash("Team profile saved.", "success")
    return redirect(url_for("admin.team_dashboard"))

@api.route("/problemtodo")
@perm_required(["ADMIN", "SUPERADMIN", "PROBLEM_MANAGER", "CONTENT_MANAGER"])
def problem_todo():
    modifier = ""
    args = []
    
    keywords=request.args.get("keywords",default="")
    if keywords != "":
        modifier = "WHERE LOWER(id) LIKE ? OR LOWER(name) LIKE ?"
        escaped = escape_bind_colons(keywords)
        args = [f'%{escaped}%', f'%{escaped}%']

    page = (parse_page(request.args.get("page")) - 1) * 50

    problems = db.execute(f"SELECT * FROM problem_todo {modifier} ORDER BY id ASC LIMIT 50 OFFSET ?", *args, page)
    length = int(db.execute(f"SELECT COUNT(*) AS cnt FROM problem_todo {modifier}", *args)[0]["cnt"]/50)
    
    if len(problems) == 0:
        flash('No such problems exist.', 'warning')
        return redirect(url_for("admin.problem_todo"))

    return render_template("admin/todo.html", problems=problems, length=length, default=keywords)


@api.route("/problemreports")
@perm_required(["ADMIN", "SUPERADMIN", "PROBLEM_MANAGER", "CONTENT_MANAGER"])
def problem_reports():
    """Triage queue of user-submitted problem issue reports (JSON)."""
    ensure_issue_reports_table(db)
    status = request.args.get("status", "open")
    if status not in REPORT_STATUSES:
        status = "open"
    reports = db.execute(
        ("SELECT r.id, r.problem_id, r.user_id, u.username, r.message, r.status, "
         "r.created_at FROM problem_issue_reports r "
         "LEFT JOIN users u ON r.user_id = u.id "
         "WHERE r.status=? ORDER BY r.created_at DESC"), status)
    return json_success({"status": status, "reports": reports})


@api.route("/problemreports/<int:report_id>/<new_status>", methods=["POST"])
@perm_required(["ADMIN", "SUPERADMIN", "PROBLEM_MANAGER", "CONTENT_MANAGER"])
def resolve_problem_report(report_id, new_status):
    """Mark a report resolved or dismissed (or reopen it)."""
    if new_status not in REPORT_STATUSES:
        return json_fail("Invalid status", 400)
    ensure_issue_reports_table(db)
    if len(db.execute("SELECT 1 FROM problem_issue_reports WHERE id=?", report_id)) == 0:
        return json_fail("Report not found", 404)
    db.execute("UPDATE problem_issue_reports SET status=? WHERE id=?",
               new_status, report_id)
    return json_success({"id": report_id, "status": new_status})


@api.route("/addtodo")
@perm_required(["ADMIN", "SUPERADMIN", "PROBLEM_MANAGER", "CONTENT_MANAGER"])
def add_todo():
    return render_template("admin/addtodo.html")

@api.route("/submissions")
@perm_required(["ADMIN", "SUPERADMIN", "PROBLEM_MANAGER", "CONTENT_MANAGER"])
def admin_submissions():
    # Intentional privileged bypass: this admin-only surface may inspect active
    # restricted-contest rows for moderation. Public pages and APIs must use
    # services.submission_visibility.public_submission_predicate instead.
    submissions = None
    query = request.args
    modifier = " WHERE"
    args = []

    # Construct query
    if query.get("username"):
        modifier += " username=? AND"
        args.append(escape_bind_colons(query.get("username")))

    if query.get("problem_id"):
        modifier += " problem_id=? AND"
        args.append(escape_bind_colons(query.get("problem_id")))

    if query.get("contest_id"):
        if (query.get("contest_id") == "None" or not check_perm(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER"])): 
            modifier += " contest_id IS NULL AND"
        else:
            modifier += " contest_id=? AND"
            args.append(query.get("contest_id"))

    if query.get("correct"):
        modifier += " correct=? AND"
        args.append(query.get("correct") == "AC")

    page = (parse_page(request.args.get("page")) - 1) * 50
    modifier += " 1=1"

    length = db.execute(("SELECT COUNT(*) AS cnt FROM submissions LEFT JOIN users ON "
                        "user_id=users.id") + modifier, *args)[0]["cnt"]

    args.append(page)
    submissions = db.execute(("SELECT submissions.*, users.username, users.rating, users.admin FROM submissions "
                              f"LEFT JOIN users ON user_id=users.id {modifier}"
                              " LIMIT 50 OFFSET ?"), *args)

    return render_template("admin/submissions.html",
                           data=submissions, length=-(-length // 50))

@api.route("/users")
@admin_required
def admin_users():
    query = request.args.get("q")
    modifier = ""
    args = []
    if query:
        modifier = "WHERE username LIKE ? OR email LIKE ?"
        query = '%' + escape_bind_colons(query) + '%'
        args = [query, query]
    page = (parse_page(request.args.get("page")) - 1) * 50

    data = db.execute((f"SELECT * FROM users {modifier} ORDER BY id ASC "
                       "LIMIT 50 OFFSET ?"), *args, page)
    length = db.execute(f"SELECT COUNT(*) AS cnt FROM users {modifier}", *args)[0]["cnt"]

    perms = db.execute("SELECT * FROM user_perms WHERE user_id IN (?)",
                       [u["id"] for u in data])
    disp_perms = {}
    for perm in perms:
        if perm["user_id"] not in disp_perms:
            disp_perms[perm["user_id"]] = {}
        disp_perms[perm["user_id"]][perm["perm_id"]] = True
    
    if length == 0:
        flash('No such users exist.', 'warning')
        return redirect(url_for("admin.admin_users"))

    return render_template("admin/users.html", data=data, length=-(-length // 50), perm_list=USER_PERM, disp_perms=disp_perms, page=page)

@api.route("/createteamaccount", methods=["GET", "POST"])
@admin_required
def create_team_account():
    return redirect(url_for("admin.competition_teams"))


def _competition_team_service():
    pepper = app.config["TEAM_TOKEN_PEPPER"]
    return TeamService(
        TeamRepository(db),
        token_pepper=pepper,
        request_id_factory=lambda: uuid.uuid4().hex,
        network_digest_factory=lambda: digest_network_value(
            request.remote_addr or "", pepper
        ),
        invite_lifetime=app.config["TEAM_INVITE_LIFETIME_SECONDS"],
        code_lifetime=app.config["TEAM_JOIN_CODE_LIFETIME_SECONDS"],
        max_code_uses=app.config["TEAM_MAX_JOIN_CODE_USES"],
    )


def _competition_team_error(error):
    if isinstance(error, TeamNotFoundError):
        status = 404
    elif isinstance(error, (ForbiddenTeamAction, UserNotEligibleError)):
        status = 403
    elif isinstance(error, TeamStateError):
        status = 409
    elif isinstance(error, (InvalidTeamNameError, ValueError)):
        status = 400
    else:
        status = 400
    return str(error), status


def _admin_team_reauth(team_id=None):
    """Gate an admin team mutation behind a recent password confirmation.

    Every one of these is posted from a plain form on the team detail page, so
    a bare error string would leave the administrator on a white page exactly
    the way it used to leave captains. Same 428, but with a way back.
    """
    if not password_confirmation_is_recent():
        target = (
            url_for("admin.competition_team_detail", team_id=team_id)
            if team_id is not None
            else "/admin/teams"
        )
        return reauth_required_response(target)
    return None


def _admin_team_rate_key():
    return f"team-admin:{session.get('user_id', request.remote_addr)}"


@api.get("/teams")
@admin_required
def competition_teams():
    try:
        rows = _competition_team_service().admin_search(
            session["user_id"], request.args.get("q", ""), request.args.get("status", "")
        )
    except TeamError as error:
        return _competition_team_error(error)
    return render_template("admin/teams.html", teams=rows)


@api.get("/teams/<int:team_id>")
@admin_required
def competition_team_detail(team_id):
    try:
        detail = _competition_team_service().admin_team_detail(
            session["user_id"], team_id
        )
    except TeamError as error:
        return _competition_team_error(error)
    detail["competition_team"] = detail.pop("team")
    return render_template("admin/team_detail.html", **detail)


@api.post("/teams/<int:team_id>/status")
@limiter.limit("30 per hour", key_func=_admin_team_rate_key)
@admin_required
def competition_team_status(team_id):
    gate = _admin_team_reauth(team_id)
    if gate:
        return gate
    try:
        _competition_team_service().admin_set_status(
            session["user_id"], team_id, request.form.get("status"),
            request.form.get("reason"), expected_version=request.form.get("version"),
        )
    except (TeamError, ValueError) as error:
        return _competition_team_error(error)
    flash("Team status updated.", "success")
    return redirect(url_for("admin.competition_team_detail", team_id=team_id))


@api.post("/teams/<int:team_id>/rename")
@limiter.limit("30 per hour", key_func=_admin_team_rate_key)
@admin_required
def competition_team_rename(team_id):
    gate = _admin_team_reauth(team_id)
    if gate:
        return gate
    try:
        _competition_team_service().admin_rename(
            session["user_id"], team_id, request.form.get("name"),
            request.form.get("reason"), expected_version=request.form.get("version"),
        )
    except (TeamError, InvalidTeamNameError, ValueError) as error:
        return _competition_team_error(error)
    flash("Team renamed.", "success")
    return redirect(url_for("admin.competition_team_detail", team_id=team_id))


@api.post("/teams/<int:team_id>/captain")
@limiter.limit("30 per hour", key_func=_admin_team_rate_key)
@admin_required
def competition_team_captain(team_id):
    gate = _admin_team_reauth(team_id)
    if gate:
        return gate
    try:
        _competition_team_service().admin_transfer_captaincy(
            session["user_id"], team_id, int(request.form.get("user_id")),
            request.form.get("reason"), expected_version=request.form.get("version"),
        )
    except (TeamError, TypeError, ValueError) as error:
        return _competition_team_error(error)
    flash("Captaincy transferred by administrator.", "success")
    return redirect(url_for("admin.competition_team_detail", team_id=team_id))


@api.post("/teams/<int:team_id>/members/add")
@limiter.limit("30 per hour", key_func=_admin_team_rate_key)
@admin_required
def competition_team_add_member(team_id):
    gate = _admin_team_reauth(team_id)
    if gate:
        return gate
    try:
        _competition_team_service().admin_add_member(
            session["user_id"], team_id, int(request.form.get("user_id")),
            request.form.get("reason"),
        )
    except (TeamError, TypeError, ValueError) as error:
        return _competition_team_error(error)
    flash("Member added by administrator.", "success")
    return redirect(url_for("admin.competition_team_detail", team_id=team_id))


@api.post("/teams/<int:team_id>/members/<int:user_id>/remove")
@limiter.limit("30 per hour", key_func=_admin_team_rate_key)
@admin_required
def competition_team_remove_member(team_id, user_id):
    gate = _admin_team_reauth(team_id)
    if gate:
        return gate
    try:
        _competition_team_service().admin_remove_member(
            session["user_id"], team_id, user_id, request.form.get("reason")
        )
    except TeamError as error:
        return _competition_team_error(error)
    flash("Member removed by administrator.", "success")
    return redirect(url_for("admin.competition_team_detail", team_id=team_id))


@api.post("/teams/<int:team_id>/legacy-link")
@limiter.limit("20 per hour", key_func=_admin_team_rate_key)
@admin_required
def competition_team_legacy_link(team_id):
    gate = _admin_team_reauth(team_id)
    if gate:
        return gate
    try:
        _competition_team_service().admin_link_legacy_history(
            session["user_id"], team_id, int(request.form.get("legacy_user_id")),
            request.form.get("reason"),
        )
    except (TeamError, TypeError, ValueError) as error:
        return _competition_team_error(error)
    flash("Legacy history linked without rewriting original records.", "success")
    return redirect(url_for("admin.competition_team_detail", team_id=team_id))


def resolve_user_identifier(value):
    if not value:
        return None, None
    value = value.strip()
    if not value:
        return None, None
    if value.isdigit():
        rows = db.execute("SELECT id, username FROM users WHERE id=?", int(value))
    else:
        rows = db.execute("SELECT id, username FROM users WHERE username=?", value)
    if not rows:
        return None, f"No user found for '{value}'."
    return rows[0]["id"], None


@api.route("/team")
@login_required
def admin_team():
    return _render_team_dashboard()


def _render_team_dashboard():
    _require_team_schema()
    is_admin = check_perm(["ADMIN", "SUPERADMIN"])

    sections = fetch_team_sections(db)
    members = fetch_team_members(db, [section["id"] for section in sections])

    if not is_admin:
        members = [member for member in members if member.get("user_id") == session.get("user_id")]
        if not members:
            flash("You do not have access to the team editor.", "danger")
            return redirect("/")

    flex_items = fetch_team_flex_items(db, [member["id"] for member in members])
    user_lookup = {}
    user_ids = [member["user_id"] for member in members if member.get("user_id")]
    if user_ids:
        users = db.execute("SELECT id, username FROM users WHERE id IN (?)", user_ids)
        user_lookup = {user["id"]: user["username"] for user in users}

    member_map = {}
    for member in members:
        member_map[member["id"]] = {
            **member,
            "flex_items": [],
            "linked_username": user_lookup.get(member.get("user_id")),
        }
    for item in flex_items:
        member = member_map.get(item["member_id"])
        if member is not None:
            member["flex_items"].append(item)

    section_map = {section["id"]: {**section, "members": []} for section in sections}
    for member in members:
        section = section_map.get(member["section_id"])
        if section is not None:
            section["members"].append(member_map[member["id"]])

    ordered_sections = []
    for section in sections:
        compiled = section_map.get(section["id"])
        if compiled and (is_admin or compiled["members"]):
            ordered_sections.append(compiled)

    return render_template(
        "admin/team.html",
        sections=ordered_sections,
        is_admin=is_admin,
    )


@api.route("/team/member/add", methods=["POST"])
@admin_required
def admin_team_add_member():
    _require_team_schema()
    section_id = request.form.get("section_id")
    display_name = request.form.get("display_name", "").strip()
    if not section_id or not display_name:
        flash("Section and display name are required.", "danger")
        return redirect(url_for("admin.admin_team"))

    section = db.execute("SELECT id FROM team_sections WHERE id=?", section_id)
    if not section:
        flash("Selected section does not exist.", "danger")
        return redirect(url_for("admin.admin_team"))

    user_input = request.form.get("linked_user")
    user_id, error = resolve_user_identifier(user_input)
    if error:
        flash(error, "danger")
        return redirect(url_for("admin.admin_team"))

    birth_year = request.form.get("birth_year") or None
    tops_username = request.form.get("tops_username") or None
    discord_username = request.form.get("discord_username") or None
    linkedin_url = safe_profile_url(request.form.get("linkedin_url"))
    bio = request.form.get("bio") or None
    roles = request.form.get("roles") or None

    next_sort = db.execute(
        "SELECT COALESCE(MAX(sort_order), -1) AS max_sort FROM team_members WHERE section_id=?",
        section_id,
    )[0]["max_sort"] + 1

    team_member_columns = _team_member_columns()
    insert_columns = [
        "section_id",
        "user_id",
        "display_name",
        "birth_year",
        "tops_username",
        "discord_username",
        "linkedin_url",
        "bio",
        "roles",
        "sort_order",
    ]
    insert_values = [
        section_id,
        user_id,
        display_name,
        birth_year,
        tops_username,
        discord_username,
        linkedin_url,
        bio,
        roles,
        next_sort,
    ]
    if "section" in team_member_columns:
        insert_columns.append("section")
        insert_values.append(_legacy_section_value(section_id))

    placeholders = ", ".join(["?"] * len(insert_columns))
    db.execute(
        f"INSERT INTO team_members ({', '.join(insert_columns)}) VALUES ({placeholders})",
        *insert_values,
    )
    member_id = db.execute("SELECT last_insert_rowid() AS id")[0]["id"]
    flex_items = [item.strip() for item in request.form.getlist("flex_items[]") if item.strip()]
    for idx, item in enumerate(flex_items):
        db.execute(
            ("INSERT INTO team_flex_items (member_id, content, sort_order) "
             "VALUES (?, ?, ?)"),
            member_id,
            item,
            idx,
        )

    flash("Team member added.", "success")
    return redirect(url_for("admin.admin_team"))


@api.route("/team/member/<int:member_id>/update", methods=["POST"])
@login_required
def admin_team_update_member(member_id):
    _require_team_schema()
    member_rows = db.execute("SELECT * FROM team_members WHERE id=?", member_id)
    if not member_rows:
        flash("Team member not found.", "danger")
        return redirect(url_for("admin.admin_team"))

    member = member_rows[0]
    is_admin = check_perm(["ADMIN", "SUPERADMIN"])
    if not is_admin and member.get("user_id") != session.get("user_id"):
        flash("You do not have access to update this profile.", "danger")
        return redirect("/")

    display_name = request.form.get("display_name", "").strip()
    if not display_name:
        flash("Display name is required.", "danger")
        return redirect(url_for("admin.admin_team"))

    birth_year = request.form.get("birth_year") or None
    tops_username = request.form.get("tops_username") or None
    discord_username = request.form.get("discord_username") or None
    linkedin_url = safe_profile_url(request.form.get("linkedin_url"))
    bio = request.form.get("bio") or None

    roles = member.get("roles")
    section_id = member.get("section_id")
    user_id = member.get("user_id")
    if is_admin:
        roles = request.form.get("roles") or None
        section_id = request.form.get("section_id") or section_id
        user_input = request.form.get("linked_user")
        if user_input and user_input.strip():
            user_id, error = resolve_user_identifier(user_input)
            if error:
                flash(error, "danger")
                return redirect(url_for("admin.admin_team"))
        else:
            # An intentionally blank linked-user field revokes the link.
            user_id = None

    update_parts = [
        "section_id=?",
        "user_id=?",
        "display_name=?",
        "birth_year=?",
        "tops_username=?",
        "discord_username=?",
        "linkedin_url=?",
        "bio=?",
        "roles=?",
    ]
    update_values = [
        section_id,
        user_id,
        display_name,
        birth_year,
        tops_username,
        discord_username,
        linkedin_url,
        bio,
        roles,
    ]
    if "section" in _team_member_columns():
        update_parts.append("section=?")
        update_values.append(_legacy_section_value(section_id))

    db.execute(
        f"UPDATE team_members SET {', '.join(update_parts)} WHERE id=?",
        *update_values,
        member_id,
    )

    flex_items = [item.strip() for item in request.form.getlist("flex_items[]") if item.strip()]
    db.execute("DELETE FROM team_flex_items WHERE member_id=?", member_id)
    for idx, item in enumerate(flex_items):
        db.execute(
            ("INSERT INTO team_flex_items (member_id, content, sort_order) "
             "VALUES (?, ?, ?)"),
            member_id,
            item,
            idx,
        )

    flash("Team member updated.", "success")
    return redirect(url_for("admin.admin_team"))


@api.route("/team/member/<int:member_id>/delete", methods=["POST"])
@admin_required
def admin_team_delete_member(member_id):
    _require_team_schema()
    db.execute("DELETE FROM team_flex_items WHERE member_id=?", member_id)
    db.execute("DELETE FROM team_members WHERE id=?", member_id)
    flash("Team member removed.", "success")
    return redirect(url_for("admin.admin_team"))


@api.route("/team/section/<int:section_id>/order", methods=["POST"])
@admin_required
def admin_team_reorder_section(section_id):
    _require_team_schema()
    order_raw = request.form.get("order", "[]")
    try:
        order = json.loads(order_raw)
    except json.JSONDecodeError:
        order = []

    existing = db.execute("SELECT id FROM team_members WHERE section_id=?", section_id)
    existing_ids = [row["id"] for row in existing]
    order_ids = [member_id for member_id in order if member_id in existing_ids]
    remaining = [member_id for member_id in existing_ids if member_id not in order_ids]
    combined = order_ids + remaining

    for idx, member_id in enumerate(combined):
        db.execute(
            "UPDATE team_members SET sort_order=? WHERE id=?",
            idx,
            member_id,
        )

    flash("Section order updated.", "success")
    return redirect(url_for("admin.admin_team"))


@api.route("/ban", methods=["POST"])
@admin_required
def ban():
    user_id = request.form.get("user_id")
    if not user_id:
        flash("Must provide user ID", "danger")
        return redirect("/admin/users")

    user = db.execute("SELECT * FROM users WHERE id=:id", id=user_id)

    if len(user) == 0:
        flash("That user doesn't exist", "danger")
        return redirect("/admin/users")

    user_id = int(user_id)
    user = user[0]

    if user_id == session["user_id"]:
        flash("Cannot ban yourself", "danger")
        return redirect("/admin/users")

    ban_perm = db.execute("SELECT * FROM user_perms WHERE user_id=?", user_id)
    ban_perm = set([x["perm_id"] for x in ban_perm])
    if check_perm(["ADMIN", "SUPERADMIN"], ban_perm) and not check_perm(["SUPERADMIN"]):
        flash("Only super-admins can ban admins", "danger")
        return redirect("/admin/users")

    db.execute("UPDATE users SET banned=:status WHERE id=:id",
               status=not user["banned"], id=user_id)

    msg = "unbanned" if user["banned"] else "banned"
    flash(f"Successfully {msg} {user['username']}", "success")
    logger.info((f"User #{user_id} ({user['username']}) {msg} by "
                 f"user #{session['user_id']} ({session['username']})"),
                extra={"section": "auth"})
    return redirect("/admin/users")


@api.route("/resetpass", methods=["POST"])
@admin_required
def reset_password():
    user_id = request.form.get("user_id")
    if not user_id:
        flash("Must provide user ID", "danger")
        return redirect("/admin/users")

    user = db.execute("SELECT * FROM users WHERE id=:id", id=user_id)

    if len(user) == 0:
        flash("That user doesn't exist", "danger")
        return redirect("/admin/users")

    perm = db.execute("SELECT * FROM user_perms WHERE user_id=?", user[0]["id"])
    perm = set([x["perm_id"] for x in perm])
    if check_perm(["SUPERADMIN"], perm):
        flash(("Cannot reset super-admin passwords. Super-admins must "
               "use the forgot password page instead."), "danger")
        return redirect("/admin/users")

    password = generate_password()
    db.execute("UPDATE users SET password=:p WHERE id=:id",
               p=generate_password_hash(password), id=user_id)

    flash(f"Password for {user[0]['username']} was reset! Their new password is {password}",  # noqa
          "success")
    logger.info((f"User #{user_id} ({user[0]['username']})'s password reset by "
                 f"user #{session['user_id']} ({session['username']})"),
                extra={"section": "auth"})
    return redirect("/admin/users")


@api.route("/toggleadmcolor", methods=["POST"])
@admin_required
def toggle_admin_color():
    user_id = request.form.get("user_id")
    if not user_id:
        flash("Must provide user ID", "danger")
        return redirect("/admin/users")

    user = db.execute("SELECT * FROM users WHERE id=:id", id=user_id)

    if len(user) == 0:
        flash("That user doesn't exist", "danger")
        return redirect("/admin/users")
    
    db.execute("UPDATE users SET admin=:adm WHERE id=:uid", adm = not user[0]["admin"], uid=user_id)
    
    msg = "Revoked" if user[0]["admin"] else "Granted"
    flash(f"{msg} admin colors to {user[0]['username']}.", "success")
    logger.info((f"User #{user_id} ({user[0]['username']})'s was granted "
                 f"admin colors by user #{session['user_id']} ({session['username']})"),
                extra={"section": "auth"})
    return redirect("/admin/users")


@api.route("/deleteuser", methods=["POST"])
@admin_required
def delete_user():
    user_id = request.form.get("user_id")
    if not user_id:
        flash("Must provide user ID", "danger")
        return redirect("/admin/users")

    user = db.execute("SELECT * FROM users WHERE id=:id", id=user_id)
    if len(user) == 0:
        flash("That user doesn't exist", "danger")
        return redirect("/admin/users")

    user_id = int(user_id)
    user = user[0]

    if user_id == session["user_id"]:
        flash("Cannot delete yourself", "danger")
        return redirect("/admin/users")

    perm = db.execute("SELECT * FROM user_perms WHERE user_id=?", user_id)
    perm = set([x["perm_id"] for x in perm])
    if check_perm(["SUPERADMIN"], perm) and not check_perm(["SUPERADMIN"]):
        flash("Only the super-admin can delete super-admins", "danger")
        return redirect("/admin/users")

    tables = {row["name"] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    owned_org_ids = []

    # Deleting an owner used to delete the organization and silently flip all
    # of its private problems/contests to public. Ownership must be resolved
    # explicitly instead of weakening the content's access control.
    if "organizations" in tables:
        owned_orgs = db.execute(
            "SELECT id FROM organizations WHERE owner_id=:uid", uid=user_id)
        if owned_orgs:
            flash(("Transfer or delete the user's organizations before "
                   "deleting this account."), "danger")
            return redirect("/admin/users")

    def delete_if_exists(table, clause, **params):
        if table in tables:
            db.execute(f"DELETE FROM {table} WHERE {clause}", **params)

    try:
        db.execute("BEGIN")
        if "organizations" in tables:
            owned_orgs = db.execute("SELECT id FROM organizations WHERE owner_id=:uid", uid=user_id)
            owned_org_ids = [row["id"] for row in owned_orgs]
            # Unreachable body: delete_user() returns early above when the user
            # owns any organization, so this re-query is always empty by the
            # time it runs. The cascade below was stranded by that guard and is
            # kept only as a backstop.
            for org_id in owned_org_ids:  # pragma: no cover
                db.execute("DELETE FROM organizations WHERE id=:oid", oid=org_id)
                if "organization_members" in tables:
                    db.execute("DELETE FROM organization_members WHERE org_id=:oid", oid=org_id)
                if "problem_list" in tables:
                    lists = db.execute("SELECT id FROM problem_list WHERE org_id=:oid", oid=org_id)
                    db.execute("DELETE FROM problem_list WHERE org_id=:oid", oid=org_id)
                    if "problem_in_list" in tables:
                        for entry in lists:
                            db.execute("DELETE FROM problem_in_list WHERE list_id=:lid", lid=entry["id"])
                if "problems" in tables:
                    db.execute("UPDATE problems SET private=0 WHERE private_org=:oid AND private=1", oid=org_id)
                    db.execute("UPDATE problems SET private_org=0 WHERE private_org=:oid", oid=org_id)
                if "contests" in tables:
                    db.execute("UPDATE contests SET private=0 WHERE private_org=:oid AND private=1", oid=org_id)
                    db.execute("UPDATE contests SET private_org=0 WHERE private_org=:oid", oid=org_id)

        delete_if_exists("organization_members", "user_id=:uid", uid=user_id)
        delete_if_exists("submissions", "user_id=:uid", uid=user_id)
        delete_if_exists("problem_solved", "user_id=:uid", uid=user_id)
        delete_if_exists("contest_users", "user_id=:uid", uid=user_id)
        delete_if_exists("contest_solved", "user_id=:uid", uid=user_id)
        delete_if_exists("user_perms", "user_id=:uid", uid=user_id)
        delete_if_exists("api_keys", "id=:uid", uid=user_id)
        delete_if_exists("rating_updates", "user_id=:uid", uid=user_id)
        delete_if_exists("game_times", "user_id=:uid", uid=user_id)
        delete_if_exists("game_leaderboard", "user_id=:uid", uid=user_id)
        delete_if_exists("bookmarks", "uid=:uid", uid=user_id)
        delete_if_exists("tournament_team_users", "user_id=:uid OR team_user_id=:uid", uid=user_id)
        delete_if_exists("tournament_teams", "team_user_id=:uid", uid=user_id)
        delete_if_exists("interest", "uid=:uid", uid=user_id)
        delete_if_exists("problem_notes", "user_id=:uid", uid=user_id)
        delete_if_exists("problem_upvotes", "user_id=:uid", uid=user_id)
        delete_if_exists("problem_difficulty_votes", "user_id=:uid", uid=user_id)
        delete_if_exists("problem_issue_reports", "user_id=:uid", uid=user_id)
        delete_if_exists("course_enrollments", "user_id=:uid", uid=user_id)
        delete_if_exists("course_progress", "user_id=:uid", uid=user_id)
        if "team_members" in tables:
            db.execute("UPDATE team_members SET user_id=NULL WHERE user_id=:uid",
                       uid=user_id)

        db.execute("DELETE FROM users WHERE id=:uid", uid=user_id)
        db.execute("COMMIT")
    except Exception:
        db.execute("ROLLBACK")
        logger.exception("Failed to delete user %s", user_id, extra={"section": "admin"})
        flash("Failed to delete user. Please check logs for details.", "danger")
        return redirect("/admin/users")

    user_path = Path("metadata/users") / str(user_id)
    if user_path.exists():
        shutil.rmtree(user_path, ignore_errors=True)

    for contest_dir in Path("dl").glob(f"*/{user_id}"):
        if contest_dir.is_dir():
            shutil.rmtree(contest_dir, ignore_errors=True)

    # Unreachable body: owned_org_ids is provably empty (see above).
    for org_id in owned_org_ids:  # pragma: no cover
        for suffix in ("md", "html"):
            org_file = Path("metadata/organizations") / f"{org_id}.{suffix}"
            if org_file.exists():
                org_file.unlink()

    flash(f"Deleted user {user['username']} and associated data.", "success")
    logger.info((f"User #{user_id} ({user['username']}) deleted by "
                 f"user #{session['user_id']} ({session['username']})"),
                extra={"section": "admin"})
    return redirect("/admin/users")


@api.route("/updateperms", methods=["POST"])
@admin_required
def update_perms():
    user_id = request.args.get("user_id")
    if not user_id:
        flash("Must provide user ID", "danger")
        return redirect("/admin/users")

    user = db.execute("SELECT * FROM users WHERE id=:id", id=user_id)
    if len(user) == 0:
        flash("That user doesn't exist", "danger")
        return redirect("/admin/users")
    if user[0]['team_account']:
        flash("Cannot give perms to a team account!")
        return redirect("/admin/users")
    user_id = int(user_id)

    cur_perms = db.execute("SELECT * FROM user_perms WHERE user_id=?", user_id)
    cur_perms = set([x["perm_id"] for x in cur_perms])
    new_perms = set([int(x) for x in request.form.getlist("perms")])

    # Calculate old/new perms
    perms_add = new_perms - cur_perms
    perms_remove = cur_perms - new_perms
    if not perms_add and not perms_remove:
        flash("No perms were updated", "warning")
        return redirect("/admin/users")

    # Get friendly names
    inv_perms = {v: k for k, v in USER_PERM.items()}
    friendly_perms_add = [inv_perms[x] for x in perms_add]
    friendly_perms_remove = [inv_perms[x] for x in perms_remove]

    # Permission checks for sensitive permissions
    if check_perm(["ADMIN", "SUPERADMIN"], perms_remove) and not check_perm(["SUPERADMIN"]):
        flash("Only the super-admin can revoke admin status", "danger")
        return redirect("/admin/users")

    if check_perm(["SUPERADMIN"], perms_add) and not check_perm(["SUPERADMIN"]):
        flash("Only the super-admin can create super-admins", "danger")
        return redirect("/admin/users")

    # Update permissions
    for perm in perms_add:
        db.execute("INSERT INTO user_perms(user_id, perm_id) VALUES(?, ?)", user_id, perm)
        if perm == 1:
            db.execute("UPDATE users SET admin=1 WHERE id=:uid", uid=user_id)
    for perm in perms_remove:
        db.execute("DELETE FROM user_perms WHERE user_id=? AND perm_id=?", user_id, perm)
    if 1 in perms_remove:
        db.execute("UPDATE users SET admin=0 WHERE id=:uid", uid=user_id)
    
    # Flash and log message
    msg = f"Permissions changed for user #{user_id} ({user[0]['username']}). "
    if friendly_perms_add:
        msg += f"Granted {friendly_perms_add}. "
    if friendly_perms_remove:
        msg += f"Revoked {friendly_perms_remove}. "
    flash(msg, "success")
    logger.info(msg + f" Performed by user #{session['user_id']} ({session['username']})",
                extra={"section": "auth"})
    return redirect("/admin/users")


@api.route("/createannouncement", methods=["GET", "POST"])
@perm_required(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER"])
def createannouncement():
    if request.method == "GET":
        return render_template("admin/createannouncement.html")

    # Reached via POST

    if not request.form.get("name") or not request.form.get("description_md"):
        flash('You have not entered all required fields', 'danger')
        return render_template("admin/createannouncement.html"), 400

    name = request.form.get("name")
    description_md = (request.form.get("description_md") or "").replace('\r', '')
    description_html = (sanitize_html(request.form.get("description_html")) or "").replace('\r', '')

    db.execute("INSERT INTO announcements (name, date) VALUES (:name, datetime('now'))",
               name=name)
    # Take the id from the insert itself. "ORDER BY date DESC" resolved ties
    # arbitrarily, so two announcements created in the same second (or any row
    # whose stored date is ahead of datetime('now')) made this pick the *wrong*
    # announcement: the new one got no content files and an existing one had its
    # content overwritten.
    aid = db.execute("SELECT last_insert_rowid() AS id")[0]["id"]

    write_file('metadata/announcements/' + str(aid) + '.md', description_md)
    write_file('metadata/announcements/' + str(aid) + '.html', description_html)

    logger.info((f"User #{session['user_id']} ({session['username']}) created "
                 f"announcement {aid}"), extra={"section": "announcement"})
    flash('Announcement successfully created', 'success')
    return redirect("/")


@api.route("/deleteannouncement", methods=["POST"])
@perm_required(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER"])
def delete_announcement():
    aid = request.form.get("aid")
    if not aid or not aid.isdecimal():
        return "Must provide announcement ID", 400
    if not db.execute("SELECT 1 FROM announcements WHERE id=?", int(aid)):
        return "Announcement not found", 404

    db.execute("DELETE FROM announcements WHERE id=:id", id=int(aid))
    # Announcements are stored as both .md and .html; remove both, and don't
    # 500 if a file is already missing.
    for ext in (".md", ".html"):
        path = 'metadata/announcements/' + aid + ext
        if os.path.exists(path):
            os.remove(path)

    logger.info((f"User #{session['user_id']} ({session['username']}) deleted "
                 f"announcement {aid}"), extra={"section": "announcement"})
    flash('Announcement successfully deleted', 'success')
    return redirect("/")


@api.route("/editannouncement/<aid>", methods=["GET", "POST"])
@perm_required(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER"])
def editannouncement(aid):
    data = db.execute("SELECT name FROM announcements WHERE id=:aid", aid=aid)

    # Ensure announcement exists
    if len(data) == 0:
        flash('That announcement does not exist', 'danger')
        return redirect("/")

    if request.method == "GET":
        return render_template('admin/editannouncement.html', data=data[0])

    # Reached via POST
    new_name = request.form.get("name")
    new_description_md = (request.form.get("description_md") or "").replace('\r', '')
    new_description_html = (sanitize_html(request.form.get("description_html")) or "").replace('\r', '')

    if not new_name:
        flash('Name cannot be empty', 'danger')
        return render_template('admin/editannouncement.html', data=data[0]), 400
    if not new_description_md:
        flash('Description cannot be empty', 'danger')
        return render_template('admin/editannouncement.html', data=data[0]), 400

    # Update database
    db.execute("UPDATE announcements SET name=:name WHERE id=:aid",
               name=new_name, aid=aid)

    write_file('metadata/announcements/' + aid + '.md', new_description_md)
    write_file('metadata/announcements/' + aid + '.html', new_description_html)

    logger.info((f"User #{session['user_id']} ({session['username']}) updated "
                 f"announcement {aid}"), extra={"section": "announcement"})
    flash('Announcement successfully edited', 'success')
    return redirect("/")


@api.route("/maintenance", methods=["POST"])
@admin_required
def maintenance():
    maintenance_mode = os.path.exists('maintenance_mode')

    msg = "Disabled" if maintenance_mode else "Enabled"
    if maintenance_mode:
        os.remove('maintenance_mode')
    else:
        write_file('maintenance_mode', '')
    flash(msg + " maintenance mode", "success")

    logger.info((f"{msg} maintenance mode by "
                 f"user #{session['user_id']} ({session['username']})"),
                extra={"section": "misc"})
    return redirect('/admin/console')


@api.route("/wrapped/release", methods=["POST"])
@perm_required(["SUPERADMIN"])
def release_wrapped():
    release_file = app.config.get("ANNUAL_REPORT_RELEASE_FILE", "metadata/annual_report_release.txt")
    os.makedirs(os.path.dirname(release_file), exist_ok=True)
    if os.path.exists(release_file):
        os.remove(release_file)
        flash("TopsOJ Year in Review has been hidden from users.", "warning")
        action = "disabled"
    else:
        write_file(release_file, datetime.utcnow().isoformat())
        flash("TopsOJ Year in Review is now live for users.", "success")
        action = "enabled"

    logger.info((f"TopsOJ Year in Review {action} by user #{session['user_id']} "
                 f"({session['username']})"), extra={"section": "admin"})
    return redirect("/admin/console")


@api.route("/edithomepage", methods=["GET", "POST"])
@perm_required(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER"])
def edit_homepage():
    if request.method == "GET":
        return render_template("admin/edithomepage.html")

    # Reached via POST. The editor posts the rendered HTML in "html" and the
    # raw markdown source in "md" (see admin/edithomepage.html); the chosen
    # layout is in "method".
    layout_method = request.form.get("method")
    md = request.form.get("md") or ""
    html = request.form.get("html")

    if not html:
        flash('You have not entered all required fields', 'danger')
        return render_template("admin/edithomepage.html"), 400
    if not layout_method or layout_method not in ["1", "2"]:
        layout_method = "1"

    # Both files are stored as "<layout-digit>\n<content>" so preview_homepage
    # can read the layout from the first character. /api/homepage strips the
    # prefix before serving the content for display.
    write_file(app.config['HOMEPAGE_FILE'],
               layout_method + "\n" + sanitize_html(html.replace('\r', '')))
    write_file("metadata/homepage.md",
               layout_method + "\n" + md.replace('\r', ''))

    logger.info(f"User #{session['user_id']} ({session['username']}) updated the homepage ",  # noqa
                extra={"section": "announcement"})
    flash("You have successfully edited the homepage!", "success")
    return redirect("/admin/previewhomepage")


@api.route("/previewhomepage")
@perm_required(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER"])
def preview_homepage():
    page = (parse_page(request.args.get("page")) - 1) * 10

    data = db.execute(
        "SELECT * FROM announcements ORDER BY id DESC LIMIT 10 OFFSET ?", page)
    length = db.execute("SELECT COUNT(*) AS cnt FROM announcements")[0]["cnt"]

    # The homepage file is written as "<layout_method>\n<content>" by
    # edit_homepage, so the layout method is the first character. It may not
    # exist yet (nothing has been saved), which is not a server error -- fall
    # back to the same default layout edit_homepage uses.
    template_type = (read_file(app.config['HOMEPAGE_FILE'], default="") or "1")[0]
    if template_type not in ("1", "2"):
        template_type = "1"
    return render_template(f"home_fragment/home{template_type}.html",
                           data=data,
                           length=-(-length // 10))
