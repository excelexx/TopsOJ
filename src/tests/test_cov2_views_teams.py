"""Behavioural coverage for the self-service competition-team routes.

Every test drives a real request through the blueprint and asserts on the
observable outcome: status code, redirect target, response body, session state,
database rows, audit events, or the notification side effect.
"""

from werkzeug.security import generate_password_hash

import views.teams as views_teams
from application import app, db
from services.team_security import InvalidTeamNameError
from services.teams import (
    ForbiddenTeamAction,
    InvalidCredentialError,
    StaleTeamVersionError,
    TeamError,
    TeamNotFoundError,
    TeamStateError,
    UserNotEligibleError,
)


PASSWORD = "correct horse battery staple"


# ---------------------------------------------------------------------------
# fixtures / helpers
# ---------------------------------------------------------------------------
def seed_user(user_id, username):
    db.execute(
        "INSERT INTO users (id,username,password,email,verified) VALUES (?,?,?,?,1)",
        user_id,
        username,
        generate_password_hash(PASSWORD),
        f"{username}@example.test",
    )


def login_as(client, user_id):
    """Sign in with the account's *current* auth version.

    ``enforce_session_authorization_version`` clears any session whose auth
    version drifted, so tests must re-read it after every team mutation.
    """
    row = db.execute("SELECT username,auth_version FROM users WHERE id=?", user_id)[0]
    with client.session_transaction() as state:
        state.clear()
        state["user_id"] = user_id
        state["username"] = row["username"]
        state["auth_version"] = row["auth_version"]
        state["perms"] = set()


def confirm_password(client):
    response = client.post("/teams/confirm-password", data={"password": PASSWORD})
    assert response.status_code == 302
    return response


def create_team(client, name="Alpha Team"):
    response = client.post("/teams", data={"name": name})
    assert response.status_code == 302
    return db.execute("SELECT id FROM teams WHERE name=?", name)[0]["id"]


def add_member(client, captain_id, team_id, member_id, member_username):
    """Invite and accept, which needs no password reconfirmation."""
    login_as(client, captain_id)
    assert (
        client.post(
            f"/teams/{team_id}/invitations", data={"username": member_username}
        ).status_code
        == 302
    )
    login_as(client, member_id)
    invitation_id = db.execute(
        "SELECT id FROM team_invitations WHERE target_user_id=? AND status='pending'",
        member_id,
    )[0]["id"]
    assert client.post(f"/teams/invitations/{invitation_id}/accept").status_code == 302


def team_version(team_id):
    return db.execute("SELECT version FROM teams WHERE id=?", team_id)[0]["version"]


def role_of(team_id, user_id):
    rows = db.execute(
        "SELECT role FROM team_memberships "
        "WHERE team_id=? AND user_id=? AND status='active'",
        team_id,
        user_id,
    )
    return rows[0]["role"] if rows else None


def audit_actions(team_id):
    return [
        row["action"]
        for row in db.execute(
            "SELECT action FROM team_audit_events WHERE team_id=?", team_id
        )
    ]


def flashes(client):
    with client.session_transaction() as state:
        return list(state.get("_flashes", []))


def record_notifications(monkeypatch):
    calls = []

    def fake_notify(user_id, team_id, event, subject, message):
        calls.append((user_id, team_id, event, subject, message))
        return True

    monkeypatch.setattr(views_teams, "_notify_user", fake_notify)
    return calls


def dashboard_target(response):
    return response.headers["Location"].rstrip("/").endswith("/teams")


# ---------------------------------------------------------------------------
# module-level helpers
# ---------------------------------------------------------------------------
def test_rate_key_uses_account_when_signed_in_and_ip_otherwise(client, database):
    with app.test_request_context("/teams/", environ_base={"REMOTE_ADDR": "203.0.113.9"}):
        assert views_teams._rate_key() == "team-ip:203.0.113.9"

    with app.test_request_context("/teams/", environ_base={"REMOTE_ADDR": "203.0.113.9"}):
        from flask import session

        session["user_id"] = 41
        assert views_teams._rate_key() == "team-user:41"


def test_error_response_maps_each_domain_error_to_its_status(client, database):
    assert views_teams._error_response(TeamNotFoundError("Team not found.")) == (
        "Team not found.",
        404,
    )
    assert views_teams._error_response(ForbiddenTeamAction("nope"))[1] == 403
    assert views_teams._error_response(UserNotEligibleError("nope"))[1] == 403
    assert views_teams._error_response(TeamStateError("conflict"))[1] == 409
    assert views_teams._error_response(StaleTeamVersionError("stale"))[1] == 409
    assert views_teams._error_response(InvalidCredentialError("bad"))[1] == 400
    assert views_teams._error_response(InvalidTeamNameError("bad name"))[1] == 400
    assert views_teams._error_response(ValueError("bad value"))[1] == 400
    # An unclassified TeamError still degrades to a safe client error.
    assert views_teams._error_response(TeamError("boom")) == ("boom", 400)


def test_notify_user_records_an_in_app_notification(client, database):
    seed_user(1, "captain")
    with app.test_request_context("/teams/"):
        delivered = views_teams._notify_user(
            1, 7, "member.removed", "Roster change", "You were removed."
        )
    assert delivered is True
    rows = db.execute("SELECT * FROM user_notifications WHERE user_id=1")
    assert len(rows) == 1
    assert rows[0]["team_id"] == 7
    assert rows[0]["event"] == "member.removed"
    assert rows[0]["subject"] == "Roster change"
    assert rows[0]["message"] == "You were removed."
    assert rows[0]["read_at"] is None


def test_notify_user_needs_no_email_address(client, database):
    """Delivery must not depend on mail at all.

    Production SMTP is unreliable, and an invited member who never receives
    mail would have no way to learn they were invited.
    """
    seed_user(1, "captain")
    db.execute("UPDATE users SET email=NULL, verified=0 WHERE id=1")
    with app.test_request_context("/teams/"):
        assert views_teams._notify_user(1, 7, "e", "s", "m") is True
    assert len(db.execute("SELECT id FROM user_notifications WHERE user_id=1")) == 1


def test_notify_user_skips_inactive_accounts(client, database):
    """A disabled principal cannot read the page, so storing rows is noise."""
    seed_user(3, "disabled")
    db.execute("UPDATE users SET account_status='disabled' WHERE id=3")
    with app.test_request_context("/teams/"):
        assert views_teams._notify_user(3, 7, "e", "s", "m") is False
        assert views_teams._notify_user(999, 7, "e", "s", "m") is False
    assert db.execute("SELECT COUNT(*) AS n FROM user_notifications")[0]["n"] == 0


def test_notify_user_never_raises_into_a_committed_transition(
    client, database, monkeypatch
):
    """The roster change already committed; delivery must not undo it."""
    seed_user(1, "captain")

    def boom(*args, **kwargs):
        raise RuntimeError("storage down")

    monkeypatch.setattr(views_teams, "record_notification", boom)
    with app.test_request_context("/teams/"):
        assert views_teams._notify_user(1, 7, "e", "s", "m") is False


def test_version_field_must_be_an_integer(client, database):
    seed_user(1, "captain")
    seed_user(2, "target")
    login_as(client, 1)
    team_id = create_team(client)

    response = client.post(
        f"/teams/{team_id}/invitations", data={"username": "target", "version": "abc"}
    )
    assert response.status_code == 409
    assert response.data == b"Reload the team page and try again."

    response = client.post(
        f"/teams/{team_id}/invitations", data={"username": "target", "version": "999"}
    )
    assert response.status_code == 409
    assert response.data == b"The team changed; reload and try again."
    assert db.execute("SELECT COUNT(*) AS c FROM team_invitations")[0]["c"] == 0


# ---------------------------------------------------------------------------
# dashboard
# ---------------------------------------------------------------------------
def test_dashboard_post_rejects_an_invalid_team_name(client, database):
    seed_user(1, "captain")
    login_as(client, 1)
    response = client.post("/teams", data={"name": "  "})
    assert response.status_code == 400
    assert b"Team names must be" in response.data
    assert db.execute("SELECT COUNT(*) AS c FROM teams")[0]["c"] == 0


def test_dashboard_post_rejects_a_second_team(client, database):
    seed_user(1, "captain")
    login_as(client, 1)
    create_team(client)
    response = client.post("/teams", data={"name": "Beta Team"})
    assert response.status_code == 409
    assert response.data == b"You already belong to an active team."
    assert db.execute("SELECT COUNT(*) AS c FROM teams")[0]["c"] == 1


def test_dashboard_get_renders_the_matching_template(client, database):
    seed_user(1, "captain")
    login_as(client, 1)
    response = client.get("/teams")
    assert response.status_code == 200
    assert b"Create a team" in response.data

    team_id = create_team(client)
    confirm_password(client)
    client.post(f"/teams/{team_id}/join-code", data={"expires_in": "3600", "uses": "1"})
    with client.session_transaction() as state:
        code = state["new_team_join_code"]

    response = client.get("/teams")
    assert response.status_code == 200
    assert b"Alpha Team" in response.data
    assert code.encode() in response.data
    # The one-time code is shown once and then dropped from the session.
    with client.session_transaction() as state:
        assert "new_team_join_code" not in state
    assert code.encode() not in client.get("/teams").data


def test_dashboard_get_surfaces_domain_errors(client, database):
    seed_user(1, "captain")
    login_as(client, 1)
    team_id = create_team(client)
    # An orphaned membership (team row lost) must not render a broken page.
    db.execute("DELETE FROM teams WHERE id=?", team_id)
    response = client.get("/teams")
    assert response.status_code == 404
    assert response.data == b"Team not found."


# ---------------------------------------------------------------------------
# invitations
# ---------------------------------------------------------------------------
def test_invite_rejects_an_unknown_username(client, database):
    seed_user(1, "captain")
    login_as(client, 1)
    team_id = create_team(client)
    response = client.post(f"/teams/{team_id}/invitations", data={"username": "ghost"})
    assert response.status_code == 403
    assert response.data == b"That account cannot be invited."
    assert db.execute("SELECT COUNT(*) AS c FROM team_invitations")[0]["c"] == 0


def test_invite_notifies_the_target_and_flashes(client, database, monkeypatch):
    notifications = record_notifications(monkeypatch)
    seed_user(1, "captain")
    seed_user(2, "target")
    login_as(client, 1)
    team_id = create_team(client)

    response = client.post(
        f"/teams/{team_id}/invitations",
        data={"username": "target", "version": team_version(team_id)},
    )
    assert response.status_code == 302
    assert dashboard_target(response)
    assert notifications[0][:3] == (2, team_id, "invitation.created")
    assert any("Invitation sent" in message for _, message in flashes(client))
    assert (
        db.execute("SELECT status FROM team_invitations WHERE target_user_id=2")[0][
            "status"
        ]
        == "pending"
    )


def test_accept_invitation_refuses_another_users_invitation(
    client, database, monkeypatch
):
    notifications = record_notifications(monkeypatch)
    seed_user(1, "captain")
    seed_user(2, "target")
    seed_user(3, "bystander")
    login_as(client, 1)
    team_id = create_team(client)
    client.post(f"/teams/{team_id}/invitations", data={"username": "target"})
    invitation_id = db.execute("SELECT id FROM team_invitations")[0]["id"]
    assert [call[2] for call in notifications] == ["invitation.created"]

    login_as(client, 3)
    response = client.post(f"/teams/invitations/{invitation_id}/accept")
    assert response.status_code == 403
    assert response.data == b"This invitation belongs to another user."
    assert role_of(team_id, 3) is None
    # A refused accept must not tell the captain anything happened.
    assert [call[2] for call in notifications] == ["invitation.created"]

    login_as(client, 2)
    response = client.post(f"/teams/invitations/{invitation_id}/accept")
    assert response.status_code == 302
    assert role_of(team_id, 2) == "member"
    assert notifications[-1][:3] == (1, team_id, "invitation.accepted")


def test_decline_invitation_resolves_only_the_owner_invitation(client, database):
    seed_user(1, "captain")
    seed_user(2, "target")
    seed_user(3, "bystander")
    login_as(client, 1)
    team_id = create_team(client)
    client.post(f"/teams/{team_id}/invitations", data={"username": "target"})
    invitation_id = db.execute("SELECT id FROM team_invitations")[0]["id"]

    login_as(client, 3)
    response = client.post(f"/teams/invitations/{invitation_id}/decline")
    assert response.status_code == 403
    assert response.data == b"This invitation belongs to another user."
    assert db.execute("SELECT status FROM team_invitations")[0]["status"] == "pending"

    login_as(client, 2)
    response = client.post("/teams/invitations/424242/decline")
    assert response.status_code == 400
    assert response.data == b"Invalid or expired invitation."

    response = client.post(f"/teams/invitations/{invitation_id}/decline")
    assert response.status_code == 302
    assert dashboard_target(response)
    assert db.execute("SELECT status FROM team_invitations")[0]["status"] == "declined"
    assert ("success", "Invitation declined.") in flashes(client)
    assert "invitation.declined" in audit_actions(team_id)


# ---------------------------------------------------------------------------
# join codes
# ---------------------------------------------------------------------------
def test_join_rejects_an_unusable_code(client, database):
    seed_user(1, "captain")
    seed_user(2, "joiner")
    login_as(client, 1)
    create_team(client)

    login_as(client, 2)
    response = client.post("/teams/join", data={"code": ""})
    assert response.status_code == 400
    assert response.data == b"Invalid or expired join code."
    response = client.post("/teams/join", data={"code": "not-a-real-code"})
    assert response.status_code == 400
    assert (
        db.execute("SELECT COUNT(*) AS c FROM team_memberships WHERE user_id=2")[0]["c"]
        == 0
    )


def test_join_with_a_valid_code_notifies_the_captain(client, database, monkeypatch):
    notifications = record_notifications(monkeypatch)
    seed_user(1, "captain")
    seed_user(2, "joiner")
    login_as(client, 1)
    team_id = create_team(client)
    confirm_password(client)
    assert (
        client.post(
            f"/teams/{team_id}/join-code", data={"expires_in": "3600", "uses": "1"}
        ).status_code
        == 302
    )
    with client.session_transaction() as state:
        code = state["new_team_join_code"]

    login_as(client, 2)
    response = client.post("/teams/join", data={"code": code})
    assert response.status_code == 302
    assert dashboard_target(response)
    assert role_of(team_id, 2) == "member"
    assert notifications[-1][:3] == (1, team_id, "join_code.used")
    assert ("success", "You joined the team.") in flashes(client)


def test_create_join_code_enforces_role_reauth_and_limits(client, database):
    seed_user(1, "captain")
    seed_user(2, "member")
    seed_user(3, "outsider")
    login_as(client, 1)
    team_id = create_team(client)
    add_member(client, 1, team_id, 2, "member")

    login_as(client, 3)
    assert client.post(f"/teams/{team_id}/join-code").status_code == 403
    response = client.post("/teams/9999/join-code")
    assert response.status_code == 404
    assert response.data == b"Team not found."

    login_as(client, 2)
    assert client.post(f"/teams/{team_id}/join-code").status_code == 403

    login_as(client, 1)
    response = client.post(f"/teams/{team_id}/join-code")
    assert response.status_code == 428
    body = response.get_data(as_text=True)
    assert "Recent password confirmation required" in body
    assert "/teams/confirm-password" in body

    confirm_password(client)
    response = client.post(
        f"/teams/{team_id}/join-code", data={"expires_in": "3600", "uses": "9"}
    )
    assert response.status_code == 409
    assert response.data == b"Invalid join-code use count."
    response = client.post(
        f"/teams/{team_id}/join-code", data={"expires_in": "5", "uses": "1"}
    )
    assert response.status_code == 409
    assert b"between 1 minute and 7 days" in response.data
    # Only the code the team was created with; both rejected calls wrote nothing.
    assert db.execute("SELECT COUNT(*) AS c FROM team_join_codes")[0]["c"] == 1
    with client.session_transaction() as state:
        assert "new_team_join_code" not in state


def test_revoke_join_code_requires_permission_and_current_version(client, database):
    seed_user(1, "captain")
    seed_user(2, "outsider")
    login_as(client, 1)
    team_id = create_team(client)
    confirm_password(client)
    client.post(f"/teams/{team_id}/join-code", data={"expires_in": "3600", "uses": "1"})

    login_as(client, 2)
    assert client.post(f"/teams/{team_id}/join-code/revoke").status_code == 403

    login_as(client, 1)
    assert client.post(f"/teams/{team_id}/join-code/revoke").status_code == 428

    confirm_password(client)
    response = client.post(f"/teams/{team_id}/join-code/revoke", data={"version": "999"})
    assert response.status_code == 409
    assert (
        db.execute("SELECT COUNT(*) AS c FROM team_join_codes WHERE revoked_at IS NULL")[
            0
        ]["c"]
        == 1
    )

    response = client.post(
        f"/teams/{team_id}/join-code/revoke", data={"version": team_version(team_id)}
    )
    assert response.status_code == 302
    assert dashboard_target(response)
    assert (
        db.execute("SELECT COUNT(*) AS c FROM team_join_codes WHERE revoked_at IS NULL")[
            0
        ]["c"]
        == 0
    )
    assert ("success", "Join code revoked. Anyone still holding it can no longer join.") in flashes(client)
    assert "join_code.revoked" in audit_actions(team_id)


# ---------------------------------------------------------------------------
# roster management
# ---------------------------------------------------------------------------
def test_change_role_promotes_a_member_and_notifies_them(client, database, monkeypatch):
    notifications = record_notifications(monkeypatch)
    seed_user(1, "captain")
    seed_user(2, "member")
    login_as(client, 1)
    team_id = create_team(client)
    add_member(client, 1, team_id, 2, "member")

    login_as(client, 1)
    assert (
        client.post(
            f"/teams/{team_id}/members/2/role", data={"role": "co_captain"}
        ).status_code
        == 428
    )
    confirm_password(client)

    response = client.post(
        f"/teams/{team_id}/members/2/role",
        data={"role": "captain", "version": team_version(team_id)},
    )
    assert response.status_code == 409
    assert b"Only member and co-captain roles" in response.data
    assert role_of(team_id, 2) == "member"

    response = client.post(
        f"/teams/{team_id}/members/2/role",
        data={"role": "co_captain", "version": team_version(team_id)},
    )
    assert response.status_code == 302
    assert dashboard_target(response)
    assert role_of(team_id, 2) == "co_captain"
    assert notifications[-1][:3] == (2, team_id, "member.role_changed")
    assert ("success", "Member role updated.") in flashes(client)
    assert "member.role_changed" in audit_actions(team_id)


def test_change_role_is_closed_to_co_captains(client, database):
    seed_user(1, "captain")
    seed_user(2, "deputy")
    seed_user(3, "member")
    login_as(client, 1)
    team_id = create_team(client)
    add_member(client, 1, team_id, 2, "deputy")
    add_member(client, 1, team_id, 3, "member")
    login_as(client, 1)
    confirm_password(client)
    client.post(f"/teams/{team_id}/members/2/role", data={"role": "co_captain"})

    login_as(client, 2)
    confirm_password(client)
    response = client.post(
        f"/teams/{team_id}/members/3/role", data={"role": "co_captain"}
    )
    assert response.status_code == 403
    assert response.data == b"You do not have permission for that action."
    assert role_of(team_id, 3) == "member"


def test_remove_member_ends_the_membership_and_notifies(client, database, monkeypatch):
    notifications = record_notifications(monkeypatch)
    seed_user(1, "captain")
    seed_user(2, "member")
    login_as(client, 1)
    team_id = create_team(client)
    add_member(client, 1, team_id, 2, "member")

    login_as(client, 1)
    confirm_password(client)
    response = client.post(f"/teams/{team_id}/members/1/remove")
    assert response.status_code == 403
    assert response.data == b"That member cannot be removed."
    assert role_of(team_id, 1) == "captain"

    response = client.post(
        f"/teams/{team_id}/members/2/remove", data={"version": team_version(team_id)}
    )
    assert response.status_code == 302
    assert dashboard_target(response)
    assert role_of(team_id, 2) is None
    assert (
        db.execute("SELECT status FROM team_memberships WHERE user_id=2")[0]["status"]
        == "removed"
    )
    assert notifications[-1][:3] == (2, team_id, "member.removed")
    assert ("success", "Member removed.") in flashes(client)
    assert "member.removed" in audit_actions(team_id)


def test_remove_member_rejects_outsiders_before_reauthentication(client, database):
    seed_user(1, "captain")
    seed_user(2, "member")
    seed_user(3, "outsider")
    login_as(client, 1)
    team_id = create_team(client)
    add_member(client, 1, team_id, 2, "member")

    login_as(client, 3)
    response = client.post(f"/teams/{team_id}/members/2/remove")
    assert response.status_code == 403
    assert role_of(team_id, 2) == "member"


def test_transfer_captaincy_swaps_roles_and_notifies(client, database, monkeypatch):
    notifications = record_notifications(monkeypatch)
    seed_user(1, "captain")
    seed_user(2, "member")
    login_as(client, 1)
    team_id = create_team(client)
    add_member(client, 1, team_id, 2, "member")

    login_as(client, 1)
    assert (
        client.post(f"/teams/{team_id}/transfer", data={"user_id": "2"}).status_code
        == 428
    )
    confirm_password(client)

    response = client.post(f"/teams/{team_id}/transfer", data={})
    assert response.status_code == 400
    assert role_of(team_id, 1) == "captain"

    response = client.post(f"/teams/{team_id}/transfer", data={"user_id": "999"})
    assert response.status_code == 409
    assert response.data == b"The new captain must be an active member."

    response = client.post(
        f"/teams/{team_id}/transfer",
        data={"user_id": "2", "version": team_version(team_id)},
    )
    assert response.status_code == 302
    assert dashboard_target(response)
    assert role_of(team_id, 2) == "captain"
    assert role_of(team_id, 1) == "co_captain"
    assert (
        db.execute("SELECT captain_user_id FROM teams WHERE id=?", team_id)[0][
            "captain_user_id"
        ]
        == 2
    )
    assert notifications[-1][:3] == (2, team_id, "captain.transferred")
    assert ("success", "Captaincy transferred.") in flashes(client)
    assert "captain.transferred" in audit_actions(team_id)


def test_rename_team_validates_the_new_name(client, database):
    seed_user(1, "captain")
    login_as(client, 1)
    team_id = create_team(client)
    assert (
        client.post(f"/teams/{team_id}/rename", data={"name": "Beta"}).status_code == 428
    )
    confirm_password(client)

    response = client.post(f"/teams/{team_id}/rename", data={"name": "no"})
    assert response.status_code == 400
    assert b"Team names must be" in response.data
    assert (
        db.execute("SELECT name FROM teams WHERE id=?", team_id)[0]["name"]
        == "Alpha Team"
    )

    response = client.post(
        f"/teams/{team_id}/rename",
        data={"name": "  Beta   Squad ", "version": team_version(team_id)},
    )
    assert response.status_code == 302
    assert dashboard_target(response)
    row = db.execute("SELECT name,normalized_name FROM teams WHERE id=?", team_id)[0]
    assert row["name"] == "Beta Squad"
    assert row["normalized_name"] == "beta squad"
    assert ("success", "Team renamed.") in flashes(client)
    assert "team.renamed" in audit_actions(team_id)


# ---------------------------------------------------------------------------
# archive / leave
# ---------------------------------------------------------------------------
def test_archive_team_notifies_every_other_member(client, database, monkeypatch):
    seed_user(1, "captain")
    seed_user(2, "member")
    login_as(client, 1)
    team_id = create_team(client)
    add_member(client, 1, team_id, 2, "member")

    notifications = record_notifications(monkeypatch)
    login_as(client, 1)
    assert client.post(f"/teams/{team_id}/archive").status_code == 428
    confirm_password(client)

    response = client.post(f"/teams/{team_id}/archive", data={"version": "999"})
    assert response.status_code == 409
    assert (
        db.execute("SELECT status FROM teams WHERE id=?", team_id)[0]["status"]
        == "active"
    )

    response = client.post(
        f"/teams/{team_id}/archive", data={"version": team_version(team_id)}
    )
    assert response.status_code == 302
    assert dashboard_target(response)
    assert (
        db.execute("SELECT status FROM teams WHERE id=?", team_id)[0]["status"]
        == "archived"
    )
    assert (
        db.execute("SELECT COUNT(*) AS c FROM team_memberships WHERE status='active'")[0][
            "c"
        ]
        == 0
    )
    # Only the other member is emailed; the acting captain is not.
    assert [call[0] for call in notifications] == [2]
    assert notifications[0][2] == "team.archived"
    assert ("success", "Team archived.") in flashes(client)
    assert "team.archived" in audit_actions(team_id)


def test_archive_is_refused_for_non_captains(client, database):
    seed_user(1, "captain")
    seed_user(2, "member")
    login_as(client, 1)
    team_id = create_team(client)
    add_member(client, 1, team_id, 2, "member")

    login_as(client, 2)
    confirm_password(client)
    response = client.post(f"/teams/{team_id}/archive")
    assert response.status_code == 403
    assert (
        db.execute("SELECT status FROM teams WHERE id=?", team_id)[0]["status"]
        == "active"
    )


def test_leave_team_releases_only_ordinary_members(client, database):
    seed_user(1, "captain")
    seed_user(2, "member")
    seed_user(3, "loner")
    login_as(client, 1)
    team_id = create_team(client)
    add_member(client, 1, team_id, 2, "member")

    login_as(client, 3)
    response = client.post("/teams/leave")
    assert response.status_code == 409
    assert response.data == b"You do not belong to an active team."

    login_as(client, 1)
    response = client.post("/teams/leave")
    assert response.status_code == 409
    assert response.data == b"Transfer captaincy before leaving the team."
    assert role_of(team_id, 1) == "captain"

    login_as(client, 2)
    response = client.post("/teams/leave")
    assert response.status_code == 302
    assert dashboard_target(response)
    assert role_of(team_id, 2) is None
    assert (
        db.execute("SELECT status FROM team_memberships WHERE user_id=2")[0]["status"]
        == "left"
    )
    assert ("success", "You left the team.") in flashes(client)
    assert "member.left" in audit_actions(team_id)


# ---------------------------------------------------------------------------
# password confirmation
# ---------------------------------------------------------------------------
def test_confirm_password_page_renders_and_rejects_open_redirects(client, database):
    seed_user(1, "captain")
    login_as(client, 1)

    response = client.get("/teams/confirm-password")
    assert response.status_code == 200
    assert b"Confirm your password" in response.data
    assert b'name="next" value="/teams' in response.data

    response = client.get("/teams/confirm-password?next=//evil.example")
    assert response.status_code == 200
    assert b"//evil.example" not in response.data
    assert b'name="next" value="/teams' in response.data


def test_confirm_password_rejects_a_wrong_password(client, database):
    seed_user(1, "captain")
    login_as(client, 1)
    team_id = create_team(client)

    response = client.post("/teams/confirm-password", data={"password": "wrong"})
    assert response.status_code == 401
    assert b"Incorrect password." in response.data
    with client.session_transaction() as state:
        assert "password_confirmed_at" not in state
    assert client.post(f"/teams/{team_id}/join-code").status_code == 428

    response = client.post(
        "/teams/confirm-password", data={"password": PASSWORD, "next": "//evil.example"}
    )
    assert response.status_code == 302
    assert dashboard_target(response)


# ---------------------------------------------------------------------------
# a captain can reach a working join code from where they actually stand
# ---------------------------------------------------------------------------
def test_creating_a_team_hands_the_captain_a_usable_join_code(client, database):
    """The bug this closes: teams were created with no code and no way to one.

    Four of the seven teams made in the days before this was fixed never
    issued a code at all, and their captains had no way to add anybody.
    """
    seed_user(1, "captain")
    seed_user(2, "teammate")
    login_as(client, 1)
    team_id = create_team(client)

    # The code exists in the database the moment the team does...
    live = db.execute(
        "SELECT remaining_uses FROM team_join_codes "
        "WHERE team_id=? AND revoked_at IS NULL AND remaining_uses>0",
        team_id,
    )
    assert len(live) == 1
    # ...and covers every empty seat, so one code fills the roster.
    assert live[0]["remaining_uses"] == 3
    assert audit_actions(team_id) == ["team.created", "join_code.created"]

    # The plaintext is shown once, on the page the captain is redirected to.
    response = client.get("/teams/")
    body = response.get_data(as_text=True)
    assert "Share this code with your teammates" in body
    code = body.split('class="join-code__value user-select-all d-block p-2 mb-2">')[1]
    code = code.split("</code>")[0].strip()

    # A second read does not repeat it -- storage keeps only a digest.
    assert "Share this code with your teammates" not in client.get(
        "/teams/"
    ).get_data(as_text=True)

    # And the code works.
    login_as(client, 2)
    assert client.post("/teams/join", data={"code": code}).status_code == 302
    assert role_of(team_id, 2) == "member"


def test_join_code_created_from_the_registration_page_returns_there(client, database):
    """Minting a code must not dump a registering captain onto /teams."""
    seed_user(1, "captain")
    login_as(client, 1)
    team_id = create_team(client)
    confirm_password(client)

    response = client.post(
        f"/teams/{team_id}/join-code", data={"next": "/summer/register"}
    )
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/summer/register")

    # An off-site next is ignored rather than followed.
    response = client.post(
        f"/teams/{team_id}/join-code", data={"next": "//evil.example"}
    )
    assert response.status_code == 302
    assert dashboard_target(response)


def test_join_code_defaults_to_filling_the_open_roster_slots(client, database):
    seed_user(1, "captain")
    seed_user(2, "second")
    login_as(client, 1)
    team_id = create_team(client)
    add_member(client, 1, team_id, 2, "second")

    login_as(client, 1)
    confirm_password(client)
    assert client.post(f"/teams/{team_id}/join-code").status_code == 302
    remaining = db.execute(
        "SELECT remaining_uses FROM team_join_codes "
        "WHERE team_id=? AND revoked_at IS NULL",
        team_id,
    )[0]["remaining_uses"]
    assert remaining == 2


def test_locked_sensitive_controls_offer_a_way_to_unlock_them(client, database):
    """A locked page shows the password link instead of a button that 428s."""
    seed_user(1, "captain")
    login_as(client, 1)
    create_team(client)

    body = client.get("/teams/").get_data(as_text=True)
    assert "Confirm your password to" in body
    assert "Generate a new code" not in body

    confirm_password(client)
    body = client.get("/teams/").get_data(as_text=True)
    assert "Generate a new code" in body
