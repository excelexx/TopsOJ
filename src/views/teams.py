"""Self-service competition-team routes.

Route handlers parse forms and translate errors; the domain service owns every
authorization decision and state transition.
"""

import uuid
import logging

from flask import (
    Blueprint,
    current_app,
    flash,
    has_request_context,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from db import db
from application import limiter
from flask_limiter.util import get_remote_address
from helpers import (
    confirm_password_for_session,
    is_safe_next_url,
    login_required,
    password_confirmation_is_recent,
    pop_new_join_code,
    reauth_required_response,
    stash_new_join_code,
)
from services.team_repository import TeamRepository
from services.team_security import InvalidTeamNameError, digest_network_value
from services.teams import (
    ForbiddenTeamAction,
    InvalidCredentialError,
    StaleTeamVersionError,
    TeamError,
    TeamNotFoundError,
    TeamService,
    TeamStateError,
    UserNotEligibleError,
)
from services.notifications import (
    mark_read as mark_notifications_read,
    record as record_notification,
    unread_for as unread_notifications,
)


teams = Blueprint("teams", __name__)
logger = logging.getLogger("TOPSOJ")


def _rate_key():
    user_id = session.get("user_id")
    return f"team-user:{user_id}" if user_id else f"team-ip:{get_remote_address()}"


def _service():
    pepper = current_app.config["TEAM_TOKEN_PEPPER"]
    return TeamService(
        TeamRepository(db),
        token_pepper=pepper,
        request_id_factory=lambda: uuid.uuid4().hex,
        network_digest_factory=lambda: digest_network_value(
            request.remote_addr or "", pepper
        ),
        invite_lifetime=current_app.config["TEAM_INVITE_LIFETIME_SECONDS"],
        code_lifetime=current_app.config["TEAM_JOIN_CODE_LIFETIME_SECONDS"],
        max_code_uses=current_app.config["TEAM_MAX_JOIN_CODE_USES"],
    )


def _version():
    raw = request.form.get("version")
    if raw in (None, ""):
        return None
    try:
        return int(raw)
    except (TypeError, ValueError) as error:
        raise StaleTeamVersionError("Reload the team page and try again.") from error


def _sync_session_authorization():
    rows = db.execute(
        "SELECT auth_version FROM users WHERE id=?", session["user_id"]
    )
    if rows:
        session["auth_version"] = rows[0]["auth_version"]
        current_app.session_interface.regenerate(session)


def _notify_user(user_id, team_id, event, subject, message):
    """Notify only after the domain transaction has committed.

    In-app, never email. Production SMTP is unreliable, and roster building is
    precisely the flow that must not depend on it: an invited member who never
    receives mail has no way to learn they were invited. The recipient sees
    this the next time they open the Teams page.

    Never raises. The team transition has already committed, so a delivery
    problem must not surface to the actor as a failed request.
    """
    rows = db.execute("SELECT account_status FROM users WHERE id=?", user_id)
    if len(rows) != 1 or rows[0]["account_status"] != "active":
        return False
    try:
        return record_notification(db, user_id, team_id, event, subject, message)
    except Exception:
        logger.error(
            "Team notification failed: team=%s event=%s recipient_user=%s",
            team_id,
            event,
            user_id,
            extra={"section": "team"},
        )
        return False


def _error_response(error):
    """Turn a domain error into a response.

    A form that told us where it came from gets the message flashed and the
    user sent back to it -- mistyping a join code should return you to the
    page with the box on it, not strand you on a bare error string. Callers
    that named no origin (API clients, direct posts, the tests) keep the plain
    status-and-message contract.
    """
    if isinstance(error, TeamNotFoundError):
        status = 404
    elif isinstance(error, (ForbiddenTeamAction, UserNotEligibleError)):
        status = 403
    elif isinstance(error, (TeamStateError, StaleTeamVersionError)):
        status = 409
    elif isinstance(error, (InvalidCredentialError, InvalidTeamNameError, ValueError)):
        status = 400
    else:
        status = 400
    # The status mapping above is pure, and callers outside a request rely on
    # that; only the redirect half needs a live request.
    origin = (
        (request.form.get("next") or "").strip() if has_request_context() else ""
    )
    if is_safe_next_url(origin):
        flash(str(error), "danger")
        return redirect(origin)
    return str(error), status


def _sensitive_gate(team_id, roles):
    """Authorize a sensitive action, or hand back a response explaining why not.

    Authorization runs before the password check so that a stranger poking at
    another team's id cannot use the reauthentication prompt to learn the team
    exists.
    """
    try:
        _service().authorize(session["user_id"], team_id, roles)
    except TeamError as error:
        return _error_response(error)
    if not password_confirmation_is_recent():
        return reauth_required_response(_return_to())
    return None


def _return_to(default_endpoint="teams.dashboard"):
    """Where to send the user after a team action.

    The contest registration page hosts the create/join forms too, so it can
    ask to be returned to it rather than dumping the user on /teams part-way
    through signing up. Only same-site absolute paths are honoured -- never an
    absolute URL and never "//host", which would be an open redirect.
    """
    target = (request.form.get("next") or "").strip()
    if is_safe_next_url(target):
        return target
    return url_for(default_endpoint)


@teams.route("", methods=["GET", "POST"])
@teams.route("/", methods=["GET", "POST"])
@limiter.limit("3 per day", methods=["POST"], key_func=_rate_key)
@login_required
def dashboard():
    service = _service()
    if request.method == "POST":
        try:
            created = service.create_team(session["user_id"], request.form.get("name"))
            _sync_session_authorization()
        except (TeamError, InvalidTeamNameError, ValueError) as error:
            return _error_response(error)
        # _sync_session_authorization regenerates the session, so the code has
        # to be stashed after it or it is written into the session that was
        # just thrown away.
        stash_new_join_code(created.get("join_code"))
        flash("Team created. Share the join code below with your teammates.", "success")
        return redirect(_return_to())

    try:
        context = service.dashboard(session["user_id"])
    except TeamError as error:
        return _error_response(error)
    new_code = pop_new_join_code()
    template = "teams/dashboard.html" if context["team"] else "teams/no_team.html"
    if context["team"]:
        context["competition_team"] = context.pop("team")
    # This page is the only delivery channel for team events, so reading it is
    # what marks them seen. Render the rows fetched *before* marking, otherwise
    # the notification that brought the user here would never be shown.
    notifications = unread_notifications(db, session["user_id"])
    if notifications:
        mark_notifications_read(
            db, session["user_id"], [row["id"] for row in notifications])
    return render_template(
        template,
        new_join_code=new_code,
        notifications=notifications,
        sensitive_unlocked=password_confirmation_is_recent(),
        **context)


@teams.post("/<int:team_id>/invitations")
@limiter.limit("20 per hour", key_func=_rate_key)
@login_required
def invite(team_id):
    try:
        invitation = _service().invite_user(
            session["user_id"], team_id, request.form.get("username"),
            expected_version=_version(),
        )
    except (TeamError, ValueError) as error:
        return _error_response(error)
    _notify_user(
        invitation["target_user_id"], team_id, "invitation.created",
        "You were invited to a TopsOJ team",
        "You have a new team invitation. Sign in to accept or decline it.",
    )
    flash("Invitation sent. The user can also accept it from their team inbox.", "success")
    return redirect(url_for("teams.dashboard"))


@teams.post("/invitations/<int:invitation_id>/accept")
@limiter.limit("30 per hour", key_func=_rate_key)
@login_required
def accept_invitation(invitation_id):
    try:
        joined = _service().accept_invitation_by_id(session["user_id"], invitation_id)
        _sync_session_authorization()
    except TeamError as error:
        return _error_response(error)
    _notify_user(
        joined["captain_user_id"], joined["id"], "invitation.accepted",
        "A member joined your TopsOJ team",
        f"{session['username']} accepted an invitation and joined your team.",
    )
    flash("You joined the team.", "success")
    return redirect(url_for("teams.dashboard"))


@teams.post("/invitations/<int:invitation_id>/decline")
@limiter.limit("30 per hour", key_func=_rate_key)
@login_required
def decline_invitation(invitation_id):
    try:
        _service().decline_invitation_by_id(session["user_id"], invitation_id)
    except TeamError as error:
        return _error_response(error)
    flash("Invitation declined.", "success")
    return redirect(url_for("teams.dashboard"))


@teams.post("/join")
@limiter.limit("10 per minute;50 per hour", key_func=_rate_key)
@login_required
def join():
    try:
        joined = _service().join_with_code(session["user_id"], request.form.get("code"))
        _sync_session_authorization()
    except (TeamError, ValueError) as error:
        return _error_response(error)
    _notify_user(
        joined["captain_user_id"], joined["id"], "join_code.used",
        "A member joined your TopsOJ team",
        f"{session['username']} joined your team with a join code.",
    )
    flash("You joined the team.", "success")
    return redirect(_return_to())


@teams.post("/<int:team_id>/join-code")
@limiter.limit("30 per hour", key_func=_rate_key)
@login_required
def create_join_code(team_id):
    gate = _sensitive_gate(team_id, {"captain", "co_captain"})
    if gate:
        return gate
    try:
        issued = _service().create_join_code(
            session["user_id"],
            team_id,
            expires_in=request.form.get("expires_in") or None,
            uses=request.form.get("uses") or None,
            expected_version=_version(),
        )
    except (TeamError, ValueError) as error:
        return _error_response(error)
    stash_new_join_code(issued["code"])
    return redirect(_return_to())


@teams.post("/<int:team_id>/join-code/revoke")
@limiter.limit("30 per hour", key_func=_rate_key)
@login_required
def revoke_join_code(team_id):
    gate = _sensitive_gate(team_id, {"captain", "co_captain"})
    if gate:
        return gate
    try:
        _service().revoke_join_code(
            session["user_id"], team_id, expected_version=_version()
        )
    except TeamError as error:
        return _error_response(error)
    flash("Join code revoked. Anyone still holding it can no longer join.", "success")
    return redirect(_return_to())


@teams.post("/<int:team_id>/members/<int:user_id>/role")
@limiter.limit("30 per hour", key_func=_rate_key)
@login_required
def change_role(team_id, user_id):
    gate = _sensitive_gate(team_id, {"captain"})
    if gate:
        return gate
    try:
        _service().change_member_role(
            session["user_id"], team_id, user_id, request.form.get("role"),
            expected_version=_version(),
        )
    except TeamError as error:
        return _error_response(error)
    _notify_user(
        user_id, team_id, "member.role_changed", "Your TopsOJ team role changed",
        "Your captain changed your role. Open the dashboard to review it.",
    )
    flash("Member role updated.", "success")
    return redirect(url_for("teams.dashboard"))


@teams.post("/<int:team_id>/members/<int:user_id>/remove")
@limiter.limit("30 per hour", key_func=_rate_key)
@login_required
def remove_member(team_id, user_id):
    gate = _sensitive_gate(team_id, {"captain", "co_captain"})
    if gate:
        return gate
    try:
        _service().remove_member(
            session["user_id"], team_id, user_id, expected_version=_version()
        )
    except TeamError as error:
        return _error_response(error)
    _notify_user(
        user_id, team_id, "member.removed", "You were removed from a TopsOJ team",
        "A team captain removed you from the roster.",
    )
    flash("Member removed.", "success")
    return redirect(url_for("teams.dashboard"))


@teams.post("/<int:team_id>/transfer")
@limiter.limit("30 per hour", key_func=_rate_key)
@login_required
def transfer(team_id):
    gate = _sensitive_gate(team_id, {"captain"})
    if gate:
        return gate
    try:
        target_user_id = int(request.form.get("user_id"))
        _service().transfer_captaincy(
            session["user_id"], team_id, target_user_id,
            expected_version=_version(),
        )
        _sync_session_authorization()
    except (TeamError, TypeError, ValueError) as error:
        return _error_response(error)
    _notify_user(
        target_user_id, team_id, "captain.transferred",
        "You are now a TopsOJ team captain",
        "Captaincy was transferred to you. Open the dashboard to review your controls.",
    )
    flash("Captaincy transferred.", "success")
    return redirect(url_for("teams.dashboard"))


@teams.post("/<int:team_id>/rename")
@limiter.limit("30 per hour", key_func=_rate_key)
@login_required
def rename(team_id):
    gate = _sensitive_gate(team_id, {"captain"})
    if gate:
        return gate
    try:
        _service().rename_team(
            session["user_id"], team_id, request.form.get("name"),
            expected_version=_version(),
        )
    except (TeamError, InvalidTeamNameError, ValueError) as error:
        return _error_response(error)
    flash("Team renamed.", "success")
    return redirect(url_for("teams.dashboard"))


@teams.post("/<int:team_id>/archive")
@limiter.limit("10 per hour", key_func=_rate_key)
@login_required
def archive(team_id):
    gate = _sensitive_gate(team_id, {"captain"})
    if gate:
        return gate
    try:
        before = _service().dashboard(session["user_id"])
        _service().archive_team(
            session["user_id"], team_id, expected_version=_version()
        )
        _sync_session_authorization()
    except TeamError as error:
        return _error_response(error)
    for member in before["members"]:
        if member["user_id"] != session["user_id"]:
            _notify_user(
                member["user_id"], team_id, "team.archived",
                "Your TopsOJ team was archived",
                "The captain archived your team. Your individual account and history are unchanged.",
            )
    flash("Team archived.", "success")
    return redirect(url_for("teams.dashboard"))


@teams.post("/leave")
@limiter.limit("10 per hour", key_func=_rate_key)
@login_required
def leave():
    try:
        _service().leave_team(session["user_id"])
        _sync_session_authorization()
    except TeamError as error:
        return _error_response(error)
    flash("You left the team.", "success")
    return redirect(url_for("teams.dashboard"))


@teams.route("/confirm-password", methods=["GET", "POST"])
@limiter.limit("10 per hour", methods=["POST"], key_func=_rate_key)
@login_required
def confirm_password():
    next_url = request.values.get("next") or url_for("teams.dashboard")
    if not is_safe_next_url(next_url):
        next_url = url_for("teams.dashboard")
    if request.method == "POST":
        if not confirm_password_for_session(request.form.get("password") or ""):
            return render_template(
                "teams/confirm_password.html", next_url=next_url, error="Incorrect password."
            ), 401
        return redirect(next_url)
    return render_template("teams/confirm_password.html", next_url=next_url)
