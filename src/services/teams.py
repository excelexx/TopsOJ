"""Audited domain service for user-owned competition teams.

Every mutation is serialized by ``TeamRepository.transaction`` and writes its
audit event before commit. Flask routes are intentionally kept out of here so
authorization cannot drift between HTML and API surfaces.
"""

from datetime import datetime, timedelta, timezone
import json
import uuid

from services.team_repository import (
    ActiveJoinCodeError,
    AlreadyOnTeamError,
    DuplicateInvitationError,
    DuplicateTeamNameError,
    TeamCapacityError,
)
from services.team_security import (
    digest_team_token,
    new_team_token,
    normalize_team_name,
)


class TeamError(Exception):
    """Base class for expected, user-safe team failures."""


class TeamNotFoundError(TeamError):
    pass


class UserNotEligibleError(TeamError):
    pass


class ForbiddenTeamAction(TeamError):
    pass


class TeamStateError(TeamError):
    pass


class InvalidCredentialError(TeamError):
    pass


class StaleTeamVersionError(TeamError):
    pass


ROSTER_LIMIT = 4
MAX_CODE_LIFETIME = 7 * 24 * 60 * 60


def _utc_timestamp(seconds=0):
    value = datetime.now(timezone.utc) + timedelta(seconds=seconds)
    return value.strftime("%Y-%m-%d %H:%M:%S")


class TeamService:
    def __init__(
        self,
        repository,
        *,
        token_pepper,
        request_id_factory=None,
        network_digest_factory=None,
        invite_lifetime=7 * 24 * 60 * 60,
        code_lifetime=24 * 60 * 60,
        max_code_uses=4,
    ):
        if not isinstance(token_pepper, str) or len(token_pepper) < 16:
            raise ValueError("A strong TOPSOJ_TEAM_TOKEN_PEPPER is required.")
        self.repository = repository
        self.token_pepper = token_pepper
        self.request_id_factory = request_id_factory or (lambda: uuid.uuid4().hex)
        self.network_digest_factory = network_digest_factory or (lambda: None)
        self.invite_lifetime = invite_lifetime
        self.code_lifetime = code_lifetime
        self.max_code_uses = max_code_uses

    def digest_token(self, token):
        return digest_team_token(token, self.token_pepper)

    @staticmethod
    def _eligible(user):
        return bool(
            user
            and user.get("verified")
            and not user.get("banned")
            and user.get("account_status", "active") == "active"
            and not user.get("team_account")
        )

    def _require_eligible(self, tx, user_id):
        user = tx.get_user(user_id)
        if not self._eligible(user):
            raise UserNotEligibleError(
                "A verified, enabled individual account is required."
            )
        return user

    def _require_admin(self, tx, user_id):
        user = self._require_eligible(tx, user_id)
        if not ({0, 1} & tx.user_permissions(user_id)):
            raise ForbiddenTeamAction("Administrator permission is required.")
        return user

    @staticmethod
    def _admin_reason(reason):
        value = " ".join((reason or "").split())
        if not 3 <= len(value) <= 500:
            raise TeamStateError("An administrator reason of 3-500 characters is required.")
        return value

    @staticmethod
    def _require_team(tx, team_id, *, active=True):
        team = tx.get_team(team_id)
        if team is None:
            raise TeamNotFoundError("Team not found.")
        if active and team["status"] != "active":
            raise TeamStateError("This team is not active.")
        return team

    @staticmethod
    def _require_version(team, expected_version):
        if expected_version is not None and int(expected_version) != team["version"]:
            raise StaleTeamVersionError("The team changed; reload and try again.")

    @staticmethod
    def _require_role(tx, actor_id, team_id, allowed):
        membership = tx.active_membership(team_id, actor_id)
        if membership is None or membership["role"] not in allowed:
            raise ForbiddenTeamAction("You do not have permission for that action.")
        return membership

    def _audit(
        self,
        tx,
        team_id,
        actor_id,
        action,
        *,
        subject_id=None,
        before=None,
        after=None,
        reason=None,
    ):
        def encoded(value):
            return None if value is None else json.dumps(
                value, sort_keys=True, separators=(",", ":")
            )

        request_id = str(self.request_id_factory() or "")[:128]
        if not request_id:
            request_id = uuid.uuid4().hex
        network_digest = self.network_digest_factory()
        tx.insert_audit(
            team_id,
            actor_id,
            subject_id,
            action,
            encoded(before),
            encoded(after),
            reason,
            request_id,
            str(network_digest)[:128] if network_digest else None,
        )

    def _issue_join_code(self, tx, team_id, actor_id, token, uses, expires_in=None):
        """Replace the team's live code with a fresh one inside the caller's tx.

        Callers validate ``uses`` against the open roster slots first; the
        bounds here are the invariant the table itself relies on, repeated so a
        new caller cannot write a code the join path would refuse to honour.
        """
        expires_in = self.code_lifetime if expires_in is None else int(expires_in)
        if not 60 <= expires_in <= MAX_CODE_LIFETIME:
            raise TeamStateError("Join-code expiry must be between 1 minute and 7 days.")
        uses = int(uses)
        if not 1 <= uses <= self.max_code_uses:
            raise TeamStateError("Invalid join-code use count.")
        tx.revoke_live_join_codes(team_id)
        code_id = tx.create_join_code(
            team_id,
            actor_id,
            self.digest_token(token),
            _utc_timestamp(expires_in),
            uses,
        )
        self._audit(
            tx,
            team_id,
            actor_id,
            "join_code.created",
            after={"code_id": code_id, "uses": uses, "expires_in": expires_in},
        )
        return code_id

    @staticmethod
    def _result(team, role=None):
        result = dict(team)
        if role is not None:
            result["role"] = role
        return result

    def create_team(self, actor_id, name):
        """Create a team and hand its captain a code that already works.

        A team is useless until the captain can get their teammates onto it,
        and the join code is the only thing they can paste into a Discord
        thread. Minting it here -- same transaction, sized to fill the roster
        -- means being handed a team and being able to use it are the same
        step. Captains used to have to discover a separate control behind a
        password prompt, and the evidence says most never did.
        """
        display, normalized = normalize_team_name(name)
        token = new_team_token()
        try:
            with self.repository.transaction() as tx:
                self._require_eligible(tx, actor_id)
                if tx.active_membership_for_user(actor_id):
                    raise TeamStateError("You already belong to an active team.")
                team_id = tx.create_team(None, display, normalized, actor_id)
                tx.add_membership(team_id, actor_id, "captain", actor_id)
                tx.increment_user_auth_version(actor_id)
                self._audit(
                    tx,
                    team_id,
                    actor_id,
                    "team.created",
                    subject_id=actor_id,
                    after={"name": display, "role": "captain"},
                )
                # Clamped, not validated: a team must still be creatable if
                # an operator configures a use ceiling or a lifetime the code
                # rules would otherwise reject. The team is the thing being
                # asked for; the code rides along with it.
                self._issue_join_code(
                    tx,
                    team_id,
                    actor_id,
                    token,
                    uses=max(1, min(ROSTER_LIMIT - 1, self.max_code_uses)),
                    expires_in=min(max(int(self.code_lifetime), 60), MAX_CODE_LIFETIME),
                )
                result = self._result(tx.get_team(team_id), "captain")
                # The only moment this plaintext exists. Storage keeps a
                # digest, so an unread value here is gone for good.
                result["join_code"] = token
                return result
        except (AlreadyOnTeamError, DuplicateTeamNameError) as exc:
            raise TeamStateError(str(exc)) from exc

    def invite_user(self, actor_id, team_id, username, *, expected_version=None):
        token = new_team_token()
        digest = self.digest_token(token)
        try:
            with self.repository.transaction() as tx:
                team = self._require_team(tx, team_id)
                self._require_version(team, expected_version)
                self._require_role(tx, actor_id, team_id, {"captain", "co_captain"})
                if tx.active_member_count(team_id) >= 4:
                    raise TeamStateError("The team already has four members.")
                target = tx.get_user_by_username((username or "").strip())
                if not self._eligible(target) or target["id"] == actor_id:
                    raise UserNotEligibleError("That account cannot be invited.")
                if tx.active_membership_for_user(target["id"]):
                    raise TeamStateError("That user already belongs to a team.")
                tx.expire_invitations()
                invitation_id = tx.create_invitation(
                    team_id,
                    target["id"],
                    actor_id,
                    digest,
                    _utc_timestamp(self.invite_lifetime),
                )
                self._audit(
                    tx,
                    team_id,
                    actor_id,
                    "invitation.created",
                    subject_id=target["id"],
                    after={"invitation_id": invitation_id},
                )
                return {
                    "id": invitation_id,
                    "token": token,
                    "team_id": team_id,
                    "target_user_id": target["id"],
                }
        except DuplicateInvitationError as exc:
            raise TeamStateError(str(exc)) from exc

    def accept_invitation(self, actor_id, token):
        try:
            digest = self.digest_token(token)
        except ValueError as exc:
            raise InvalidCredentialError("Invalid or expired invitation.") from exc
        try:
            with self.repository.transaction() as tx:
                tx.expire_invitations()
                invitation = tx.invitation_by_digest(digest)
                if invitation is None or invitation["status"] != "pending":
                    raise InvalidCredentialError("Invalid or expired invitation.")
                if invitation["target_user_id"] != actor_id:
                    raise ForbiddenTeamAction("This invitation belongs to another user.")
                self._require_eligible(tx, actor_id)
                team = self._require_team(tx, invitation["team_id"])
                if tx.active_membership_for_user(actor_id):
                    raise TeamStateError("You already belong to an active team.")
                tx.add_membership(team["id"], actor_id, "member", invitation["invited_by_user_id"])
                if not tx.resolve_invitation(invitation["id"], "accepted"):
                    raise InvalidCredentialError("Invalid or expired invitation.")
                tx.revoke_pending_invitations(target_user_id=actor_id)
                tx.touch_team(team["id"])
                tx.increment_user_auth_version(actor_id)
                self._audit(
                    tx,
                    team["id"],
                    actor_id,
                    "invitation.accepted",
                    subject_id=actor_id,
                    after={"role": "member"},
                )
                return self._result(tx.get_team(team["id"]), "member")
        except (AlreadyOnTeamError, TeamCapacityError) as exc:
            raise TeamStateError(str(exc)) from exc

    def accept_invitation_by_id(self, actor_id, invitation_id):
        try:
            with self.repository.transaction() as tx:
                tx.expire_invitations()
                invitation = tx.invitation_by_id(invitation_id)
                if invitation is None or invitation["status"] != "pending":
                    raise InvalidCredentialError("Invalid or expired invitation.")
                if invitation["target_user_id"] != actor_id:
                    raise ForbiddenTeamAction("This invitation belongs to another user.")
                self._require_eligible(tx, actor_id)
                team = self._require_team(tx, invitation["team_id"])
                if tx.active_membership_for_user(actor_id):
                    raise TeamStateError("You already belong to an active team.")
                tx.add_membership(
                    team["id"], actor_id, "member", invitation["invited_by_user_id"]
                )
                if not tx.resolve_invitation(invitation["id"], "accepted"):
                    raise InvalidCredentialError("Invalid or expired invitation.")
                tx.revoke_pending_invitations(target_user_id=actor_id)
                tx.touch_team(team["id"])
                tx.increment_user_auth_version(actor_id)
                self._audit(
                    tx,
                    team["id"],
                    actor_id,
                    "invitation.accepted",
                    subject_id=actor_id,
                    after={"role": "member"},
                )
                return self._result(tx.get_team(team["id"]), "member")
        except (AlreadyOnTeamError, TeamCapacityError) as exc:
            raise TeamStateError(str(exc)) from exc

    def dashboard(self, actor_id):
        with self.repository.transaction() as tx:
            self._require_eligible(tx, actor_id)
            tx.expire_invitations()
            membership = tx.active_membership_for_user(actor_id)
            if membership is None:
                return {
                    "team": None,
                    "membership": None,
                    "members": [],
                    "invitations": tx.pending_invitations_for_user(actor_id),
                    "audit_events": [],
                }
            team = self._require_team(tx, membership["team_id"], active=False)
            events = (
                tx.audit_events(team["id"])
                if membership["role"] in {"captain", "co_captain"}
                else []
            )
            manager = membership["role"] in {"captain", "co_captain"}
            members = tx.active_members(team["id"])
            return {
                "team": dict(team),
                "membership": dict(membership),
                "members": members,
                "invitations": (
                    tx.pending_invitations_for_team(team["id"]) if manager else []
                ),
                "join_code": tx.active_join_code(team["id"]) if manager else None,
                "open_slots": max(0, ROSTER_LIMIT - len(members)),
                "roster_limit": ROSTER_LIMIT,
                "audit_events": events,
            }

    def authorize(self, actor_id, team_id, allowed_roles):
        """Authorize a sensitive route before asking for a password again.

        The mutation repeats this check in its own transaction. This first pass
        prevents outsiders from using the reauthentication response as an IDOR
        oracle while keeping the final state transition race-safe.
        """
        with self.repository.transaction() as tx:
            self._require_team(tx, team_id)
            membership = self._require_role(tx, actor_id, team_id, set(allowed_roles))
            return dict(membership)

    def admin_search(self, actor_id, query="", status=""):
        if status not in {"", "active", "suspended", "archived"}:
            raise TeamStateError("Invalid team status filter.")
        with self.repository.transaction() as tx:
            self._require_admin(tx, actor_id)
            return tx.search_teams((query or "").strip(), status)

    def admin_team_detail(self, actor_id, team_id):
        with self.repository.transaction() as tx:
            self._require_admin(tx, actor_id)
            team = self._require_team(tx, team_id, active=False)
            return {
                "team": dict(team),
                "members": tx.active_members(team_id),
                "audit_events": tx.audit_events(team_id),
                "legacy_accounts": tx.legacy_accounts_for_team(team_id),
            }

    def admin_set_status(
        self, actor_id, team_id, status, reason, *, expected_version=None
    ):
        if status not in {"active", "suspended", "archived"}:
            raise TeamStateError("Invalid team status.")
        reason = self._admin_reason(reason)
        with self.repository.transaction() as tx:
            self._require_admin(tx, actor_id)
            team = self._require_team(tx, team_id, active=False)
            self._require_version(team, expected_version)
            if team["status"] == "archived" and status != "archived":
                raise TeamStateError("Archived teams cannot be restored.")
            if team["status"] == status:
                raise TeamStateError("The team already has that status.")
            members = tx.active_members(team_id)
            if status in {"suspended", "archived"}:
                tx.revoke_live_join_codes(team_id)
                tx.revoke_pending_invitations(team_id=team_id)
            if status == "archived":
                for member in members:
                    tx.end_membership(member["id"], "removed")
            tx.update_team(
                team_id,
                status=status,
                archived_at=_utc_timestamp() if status == "archived" else None,
            )
            for member in members:
                tx.increment_user_auth_version(member["user_id"])
            self._audit(
                tx,
                team_id,
                actor_id,
                f"admin.team_{status}",
                before={"status": team["status"]},
                after={"status": status},
                reason=reason,
            )
            return dict(tx.get_team(team_id))

    def admin_rename(self, actor_id, team_id, name, reason, *, expected_version=None):
        display, normalized = normalize_team_name(name)
        reason = self._admin_reason(reason)
        try:
            with self.repository.transaction() as tx:
                self._require_admin(tx, actor_id)
                team = self._require_team(tx, team_id, active=False)
                self._require_version(team, expected_version)
                tx.update_team(team_id, name=display, normalized_name=normalized)
                self._audit(
                    tx,
                    team_id,
                    actor_id,
                    "admin.team_renamed",
                    before={"name": team["name"]},
                    after={"name": display},
                    reason=reason,
                )
                return dict(tx.get_team(team_id))
        except DuplicateTeamNameError as exc:
            raise TeamStateError(str(exc)) from exc

    def admin_transfer_captaincy(
        self, actor_id, team_id, target_user_id, reason, *, expected_version=None
    ):
        reason = self._admin_reason(reason)
        with self.repository.transaction() as tx:
            self._require_admin(tx, actor_id)
            team = self._require_team(tx, team_id, active=False)
            self._require_version(team, expected_version)
            current = tx.active_membership(team_id, team["captain_user_id"])
            target = tx.active_membership(team_id, target_user_id)
            if current is None or target is None or current["id"] == target["id"]:
                raise TeamStateError("Choose another active member as captain.")
            tx.change_role(current["id"], "co_captain")
            tx.change_role(target["id"], "captain")
            tx.update_captain(team_id, target_user_id)
            tx.increment_user_auth_version(current["user_id"])
            tx.increment_user_auth_version(target_user_id)
            self._audit(
                tx,
                team_id,
                actor_id,
                "admin.captain_transferred",
                subject_id=target_user_id,
                before={"captain_user_id": current["user_id"]},
                after={"captain_user_id": target_user_id},
                reason=reason,
            )
            return dict(tx.get_team(team_id))

    def admin_remove_member(self, actor_id, team_id, target_user_id, reason):
        reason = self._admin_reason(reason)
        with self.repository.transaction() as tx:
            self._require_admin(tx, actor_id)
            team = self._require_team(tx, team_id, active=False)
            target = tx.active_membership(team_id, target_user_id)
            if target is None:
                raise TeamStateError("That user is not an active member.")
            if target["role"] == "captain":
                raise TeamStateError("Transfer captaincy before removing the captain.")
            tx.end_membership(target["id"], "removed")
            tx.touch_team(team_id)
            tx.increment_user_auth_version(target_user_id)
            self._audit(
                tx,
                team_id,
                actor_id,
                "admin.member_removed",
                subject_id=target_user_id,
                before={"role": target["role"]},
                reason=reason,
            )

    def admin_add_member(self, actor_id, team_id, target_user_id, reason):
        reason = self._admin_reason(reason)
        try:
            with self.repository.transaction() as tx:
                self._require_admin(tx, actor_id)
                self._require_team(tx, team_id)
                self._require_eligible(tx, target_user_id)
                if tx.active_membership_for_user(target_user_id):
                    raise TeamStateError("That user already belongs to a team.")
                tx.add_membership(team_id, target_user_id, "member", actor_id)
                tx.revoke_pending_invitations(target_user_id=target_user_id)
                tx.touch_team(team_id)
                tx.increment_user_auth_version(target_user_id)
                self._audit(
                    tx,
                    team_id,
                    actor_id,
                    "admin.member_added",
                    subject_id=target_user_id,
                    after={"role": "member"},
                    reason=reason,
                )
        except (AlreadyOnTeamError, TeamCapacityError) as exc:
            raise TeamStateError(str(exc)) from exc

    def admin_link_legacy_history(
        self, actor_id, team_id, legacy_user_id, reason
    ):
        reason = self._admin_reason(reason)
        with self.repository.transaction() as tx:
            self._require_admin(tx, actor_id)
            self._require_team(tx, team_id, active=False)
            legacy = tx.legacy_account(legacy_user_id)
            if legacy is None:
                raise TeamStateError("That legacy team identity does not exist.")
            before = legacy.get("linked_team_id")
            if not tx.link_legacy_account(legacy_user_id, team_id, actor_id, reason):
                raise TeamStateError("Legacy history could not be linked.")
            self._audit(
                tx,
                team_id,
                actor_id,
                "admin.legacy_history_linked",
                subject_id=legacy_user_id,
                before={"linked_team_id": before},
                after={"linked_team_id": team_id},
                reason=reason,
            )

    def decline_invitation(self, actor_id, token):
        try:
            digest = self.digest_token(token)
        except ValueError as exc:
            raise InvalidCredentialError("Invalid or expired invitation.") from exc
        with self.repository.transaction() as tx:
            tx.expire_invitations()
            invitation = tx.invitation_by_digest(digest)
            if invitation is None or invitation["status"] != "pending":
                raise InvalidCredentialError("Invalid or expired invitation.")
            if invitation["target_user_id"] != actor_id:
                raise ForbiddenTeamAction("This invitation belongs to another user.")
            if not tx.resolve_invitation(invitation["id"], "declined"):
                raise InvalidCredentialError("Invalid or expired invitation.")
            self._audit(
                tx,
                invitation["team_id"],
                actor_id,
                "invitation.declined",
                subject_id=actor_id,
            )

    def decline_invitation_by_id(self, actor_id, invitation_id):
        with self.repository.transaction() as tx:
            tx.expire_invitations()
            invitation = tx.invitation_by_id(invitation_id)
            if invitation is None or invitation["status"] != "pending":
                raise InvalidCredentialError("Invalid or expired invitation.")
            if invitation["target_user_id"] != actor_id:
                raise ForbiddenTeamAction("This invitation belongs to another user.")
            if not tx.resolve_invitation(invitation_id, "declined"):
                raise InvalidCredentialError("Invalid or expired invitation.")
            self._audit(
                tx,
                invitation["team_id"],
                actor_id,
                "invitation.declined",
                subject_id=actor_id,
            )

    def create_join_code(
        self,
        actor_id,
        team_id,
        *,
        expires_in=None,
        uses=None,
        expected_version=None,
    ):
        """Issue a code for a team that already exists.

        ``uses`` defaults to every open roster slot. A one-use default made a
        captain mint a fresh code per teammate, and each new code silently
        killed the one already sitting in their group chat.
        """
        expires_in = self.code_lifetime if expires_in is None else int(expires_in)
        if not 60 <= expires_in <= MAX_CODE_LIFETIME:
            raise TeamStateError("Join-code expiry must be between 1 minute and 7 days.")
        if uses is not None:
            uses = int(uses)
            if not 1 <= uses <= self.max_code_uses:
                raise TeamStateError("Invalid join-code use count.")
        token = new_team_token()
        try:
            with self.repository.transaction() as tx:
                team = self._require_team(tx, team_id)
                self._require_version(team, expected_version)
                self._require_role(tx, actor_id, team_id, {"captain", "co_captain"})
                open_slots = ROSTER_LIMIT - tx.active_member_count(team_id)
                wanted = open_slots if uses is None else uses
                if open_slots <= 0 or wanted > open_slots:
                    raise TeamStateError("The code exceeds the team's open roster slots.")
                code_id = self._issue_join_code(
                    tx, team_id, actor_id, token, uses=wanted, expires_in=expires_in
                )
                tx.touch_team(team_id)
                return {"id": code_id, "code": token, "team_id": team_id}
        except ActiveJoinCodeError as exc:
            raise TeamStateError(str(exc)) from exc

    def revoke_join_code(self, actor_id, team_id, *, expected_version=None):
        with self.repository.transaction() as tx:
            team = self._require_team(tx, team_id)
            self._require_version(team, expected_version)
            self._require_role(tx, actor_id, team_id, {"captain", "co_captain"})
            tx.revoke_live_join_codes(team_id)
            tx.touch_team(team_id)
            self._audit(tx, team_id, actor_id, "join_code.revoked")

    def join_with_code(self, actor_id, token):
        try:
            digest = self.digest_token(token)
        except ValueError as exc:
            raise InvalidCredentialError("Invalid or expired join code.") from exc
        try:
            with self.repository.transaction() as tx:
                code = tx.join_code_by_digest(digest)
                if (
                    code is None
                    or code["revoked_at"] is not None
                    or code["remaining_uses"] <= 0
                    or code["expires_at"] <= _utc_timestamp()
                ):
                    raise InvalidCredentialError("Invalid or expired join code.")
                self._require_eligible(tx, actor_id)
                team = self._require_team(tx, code["team_id"])
                if tx.active_membership_for_user(actor_id):
                    raise TeamStateError("You already belong to an active team.")
                tx.add_membership(team["id"], actor_id, "member", code["created_by_user_id"])
                if not tx.consume_join_code(code["id"]):
                    raise InvalidCredentialError("Invalid or expired join code.")
                tx.revoke_pending_invitations(target_user_id=actor_id)
                tx.touch_team(team["id"])
                tx.increment_user_auth_version(actor_id)
                self._audit(
                    tx,
                    team["id"],
                    actor_id,
                    "join_code.used",
                    subject_id=actor_id,
                    after={"role": "member", "code_id": code["id"]},
                )
                return self._result(tx.get_team(team["id"]), "member")
        except (AlreadyOnTeamError, TeamCapacityError) as exc:
            raise TeamStateError(str(exc)) from exc

    def change_member_role(
        self, actor_id, team_id, target_user_id, role, *, expected_version=None
    ):
        if role not in {"member", "co_captain"}:
            raise TeamStateError("Only member and co-captain roles may be assigned here.")
        with self.repository.transaction() as tx:
            team = self._require_team(tx, team_id)
            self._require_version(team, expected_version)
            self._require_role(tx, actor_id, team_id, {"captain"})
            target = tx.active_membership(team_id, target_user_id)
            if target is None or target["role"] == "captain":
                raise TeamStateError("That membership cannot be changed.")
            before = target["role"]
            tx.change_role(target["id"], role)
            tx.touch_team(team_id)
            tx.increment_user_auth_version(target_user_id)
            self._audit(
                tx,
                team_id,
                actor_id,
                "member.role_changed",
                subject_id=target_user_id,
                before={"role": before},
                after={"role": role},
            )
            return dict(tx.active_membership(team_id, target_user_id))

    def remove_member(
        self, actor_id, team_id, target_user_id, *, expected_version=None
    ):
        with self.repository.transaction() as tx:
            team = self._require_team(tx, team_id)
            self._require_version(team, expected_version)
            actor = self._require_role(
                tx, actor_id, team_id, {"captain", "co_captain"}
            )
            target = tx.active_membership(team_id, target_user_id)
            if target is None or target["role"] == "captain" or target_user_id == actor_id:
                raise ForbiddenTeamAction("That member cannot be removed.")
            if actor["role"] == "co_captain" and target["role"] != "member":
                raise ForbiddenTeamAction("Co-captains may remove ordinary members only.")
            tx.end_membership(target["id"], "removed")
            tx.touch_team(team_id)
            tx.increment_user_auth_version(target_user_id)
            self._audit(
                tx,
                team_id,
                actor_id,
                "member.removed",
                subject_id=target_user_id,
                before={"role": target["role"]},
            )

    def transfer_captaincy(
        self, actor_id, team_id, target_user_id, *, expected_version=None
    ):
        with self.repository.transaction() as tx:
            team = self._require_team(tx, team_id)
            self._require_version(team, expected_version)
            current = self._require_role(tx, actor_id, team_id, {"captain"})
            if actor_id == target_user_id:
                raise TeamStateError("Choose another active member.")
            target = tx.active_membership(team_id, target_user_id)
            if target is None:
                raise TeamStateError("The new captain must be an active member.")
            tx.change_role(current["id"], "co_captain")
            tx.change_role(target["id"], "captain")
            tx.update_captain(team_id, target_user_id)
            tx.increment_user_auth_version(actor_id)
            tx.increment_user_auth_version(target_user_id)
            self._audit(
                tx,
                team_id,
                actor_id,
                "captain.transferred",
                subject_id=target_user_id,
                before={"captain_user_id": actor_id},
                after={"captain_user_id": target_user_id},
            )
            return dict(tx.get_team(team_id))

    def leave_team(self, actor_id):
        with self.repository.transaction() as tx:
            membership = tx.active_membership_for_user(actor_id)
            if membership is None:
                raise TeamStateError("You do not belong to an active team.")
            if membership["role"] == "captain":
                raise TeamStateError("Transfer captaincy before leaving the team.")
            self._require_team(tx, membership["team_id"])
            tx.end_membership(membership["id"], "left")
            tx.touch_team(membership["team_id"])
            tx.increment_user_auth_version(actor_id)
            self._audit(
                tx,
                membership["team_id"],
                actor_id,
                "member.left",
                subject_id=actor_id,
                before={"role": membership["role"]},
            )

    def rename_team(self, actor_id, team_id, name, *, expected_version=None):
        display, normalized = normalize_team_name(name)
        try:
            with self.repository.transaction() as tx:
                team = self._require_team(tx, team_id)
                self._require_version(team, expected_version)
                self._require_role(tx, actor_id, team_id, {"captain"})
                tx.update_team(team_id, name=display, normalized_name=normalized)
                self._audit(
                    tx,
                    team_id,
                    actor_id,
                    "team.renamed",
                    before={"name": team["name"]},
                    after={"name": display},
                )
                return dict(tx.get_team(team_id))
        except DuplicateTeamNameError as exc:
            raise TeamStateError(str(exc)) from exc

    def archive_team(self, actor_id, team_id, *, expected_version=None):
        with self.repository.transaction() as tx:
            team = self._require_team(tx, team_id)
            self._require_version(team, expected_version)
            self._require_role(tx, actor_id, team_id, {"captain"})
            tx.revoke_live_join_codes(team_id)
            tx.revoke_pending_invitations(team_id=team_id)
            tx.update_team(team_id, status="archived", archived_at=_utc_timestamp())
            members = tx.active_members(team_id)
            for member in members:
                tx.end_membership(member["id"], "removed")
                tx.increment_user_auth_version(member["user_id"])
            self._audit(
                tx,
                team_id,
                actor_id,
                "team.archived",
                before={"status": team["status"]},
                after={"status": "archived"},
            )
            return dict(tx.get_team(team_id))
