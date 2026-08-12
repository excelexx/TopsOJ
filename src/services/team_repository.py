"""Transactional persistence for user-owned competition teams.

The rest of the application uses ``cs50.SQL`` for convenience. Team state
transitions need a real multi-statement transaction, so this module uses the
same handle's SQLAlchemy engine and begins every mutation with BEGIN IMMEDIATE.
"""

from contextlib import contextmanager

from sqlalchemy.exc import IntegrityError


class TeamRepositoryError(Exception):
    pass


class TeamCapacityError(TeamRepositoryError):
    pass


class AlreadyOnTeamError(TeamRepositoryError):
    pass


class CaptainConflictError(TeamRepositoryError):
    pass


class DuplicateTeamNameError(TeamRepositoryError):
    pass


class DuplicateInvitationError(TeamRepositoryError):
    pass


class ActiveJoinCodeError(TeamRepositoryError):
    pass


def _translate_integrity(exc):
    message = str(getattr(exc, "orig", exc)).lower()
    if "team_capacity" in message:
        return TeamCapacityError("The team already has four active members.")
    if "uq_active_team_per_user" in message or "team_memberships.user_id" in message:
        return AlreadyOnTeamError("The user already belongs to an active team.")
    if ("uq_one_captain_per_team" in message
            or "team_memberships.team_id" in message):
        return CaptainConflictError("The team already has an active captain.")
    if "uq_active_team_name" in message or "teams.normalized_name" in message:
        return DuplicateTeamNameError("That active team name is already in use.")
    if ("uq_pending_team_invitation" in message
            or ("team_invitations.team_id" in message
                and "team_invitations.target_user_id" in message)):
        return DuplicateInvitationError("That user already has a pending invitation.")
    if "uq_active_join_code" in message or "team_join_codes.team_id" in message:
        return ActiveJoinCodeError("The team already has an active join code.")
    return exc


class TeamRepository:
    def __init__(self, sql_handle):
        self.sql_handle = sql_handle

    @contextmanager
    def transaction(self):
        connection = self.sql_handle._engine.connect()
        try:
            connection.exec_driver_sql("BEGIN IMMEDIATE")
            yield TeamTransaction(connection)
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()


class TeamTransaction:
    def __init__(self, connection):
        self.connection = connection

    def _one(self, sql, params=None):
        row = self.connection.exec_driver_sql(sql, params or {}).mappings().first()
        return dict(row) if row is not None else None

    def _all(self, sql, params=None):
        return [dict(row) for row in self.connection.exec_driver_sql(
            sql, params or {}).mappings().all()]

    def _execute(self, sql, params=None):
        return self.connection.exec_driver_sql(sql, params or {})

    def get_user(self, user_id):
        return self._one("SELECT * FROM users WHERE id=:uid", {"uid": user_id})

    def get_user_by_username(self, username):
        return self._one(
            "SELECT * FROM users WHERE username=:username COLLATE NOCASE",
            {"username": username},
        )

    def get_team(self, team_id):
        return self._one("SELECT * FROM teams WHERE id=:tid", {"tid": team_id})

    def get_team_by_name(self, normalized_name):
        return self._one(
            "SELECT * FROM teams WHERE normalized_name=:name AND status!='archived'",
            {"name": normalized_name},
        )

    def user_permissions(self, user_id):
        return {
            row["perm_id"]
            for row in self._all(
                "SELECT perm_id FROM user_perms WHERE user_id=:uid", {"uid": user_id}
            )
        }

    def search_teams(self, query="", status="", limit=100):
        clauses = []
        params = {"limit": min(max(int(limit), 1), 200)}
        if status:
            clauses.append("t.status=:status")
            params["status"] = status
        if query:
            clauses.append(
                "(t.name LIKE :query OR CAST(t.id AS TEXT)=:exact OR EXISTS ("
                "SELECT 1 FROM team_memberships tm2 JOIN users u2 ON u2.id=tm2.user_id "
                "WHERE tm2.team_id=t.id AND tm2.status='active' "
                "AND u2.username LIKE :query))"
            )
            params["query"] = f"%{query}%"
            params["exact"] = query
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        return self._all(
            "SELECT t.*,captain.username AS captain_username,"
            "COUNT(tm.id) AS active_member_count FROM teams t "
            "LEFT JOIN users captain ON captain.id=t.captain_user_id "
            "LEFT JOIN team_memberships tm ON tm.team_id=t.id AND tm.status='active'"
            + where
            + " GROUP BY t.id ORDER BY t.updated_at DESC,t.id DESC LIMIT :limit",
            params,
        )

    def create_team(self, team_id, name, normalized_name, captain_user_id):
        params = {
            "id": team_id,
            "name": name,
            "normalized": normalized_name,
            "captain": captain_user_id,
        }
        sql = (
            "INSERT INTO teams (id,name,normalized_name,captain_user_id,created_by_user_id) "
            "VALUES (:id,:name,:normalized,:captain,:captain)"
            if team_id is not None else
            "INSERT INTO teams (name,normalized_name,captain_user_id,created_by_user_id) "
            "VALUES (:name,:normalized,:captain,:captain)"
        )
        try:
            result = self._execute(sql, params)
        except IntegrityError as exc:
            raise _translate_integrity(exc) from exc
        return team_id if team_id is not None else result.lastrowid

    def active_membership_for_user(self, user_id):
        return self._one(
            "SELECT * FROM team_memberships WHERE user_id=:uid AND status='active'",
            {"uid": user_id},
        )

    def active_membership(self, team_id, user_id):
        return self._one(
            "SELECT * FROM team_memberships "
            "WHERE team_id=:tid AND user_id=:uid AND status='active'",
            {"tid": team_id, "uid": user_id},
        )

    def active_members(self, team_id):
        return self._all(
            "SELECT tm.*,u.username,u.email,u.verified,u.account_status "
            "FROM team_memberships tm JOIN users u ON u.id=tm.user_id "
            "WHERE tm.team_id=:tid AND tm.status='active' "
            "ORDER BY CASE tm.role WHEN 'captain' THEN 0 WHEN 'co_captain' THEN 1 ELSE 2 END, "
            "lower(u.username),u.id",
            {"tid": team_id},
        )

    def active_member_count(self, team_id):
        row = self._one(
            "SELECT COUNT(*) AS count FROM team_memberships "
            "WHERE team_id=:tid AND status='active'",
            {"tid": team_id},
        )
        return row["count"]

    def membership_by_id(self, membership_id):
        return self._one(
            "SELECT * FROM team_memberships WHERE id=:mid",
            {"mid": membership_id},
        )

    def add_membership(self, team_id, user_id, role, actor_id):
        try:
            result = self._execute(
                "INSERT INTO team_memberships "
                "(team_id,user_id,role,added_by_user_id) "
                "VALUES (:tid,:uid,:role,:actor)",
                {"tid": team_id, "uid": user_id, "role": role, "actor": actor_id},
            )
        except IntegrityError as exc:
            raise _translate_integrity(exc) from exc
        return result.lastrowid

    def end_membership(self, membership_id, status):
        self._execute(
            "UPDATE team_memberships SET status=:status,ended_at=datetime('now') "
            "WHERE id=:mid AND status='active'",
            {"status": status, "mid": membership_id},
        )

    def change_role(self, membership_id, role):
        try:
            self._execute(
                "UPDATE team_memberships SET role=:role WHERE id=:mid AND status='active'",
                {"role": role, "mid": membership_id},
            )
        except IntegrityError as exc:
            raise _translate_integrity(exc) from exc

    def update_captain(self, team_id, captain_user_id):
        self._execute(
            "UPDATE teams SET captain_user_id=:uid,version=version+1,"
            "updated_at=datetime('now') WHERE id=:tid",
            {"uid": captain_user_id, "tid": team_id},
        )

    def update_team(self, team_id, **changes):
        allowed = {"name", "normalized_name", "status", "archived_at"}
        invalid = set(changes) - allowed
        if invalid:
            raise ValueError(f"Unsupported team fields: {sorted(invalid)}")
        if not changes:
            return
        assignments = ",".join(f"{column}=:{column}" for column in changes)
        params = dict(changes, tid=team_id)
        try:
            self._execute(
                f"UPDATE teams SET {assignments},version=version+1,"  # noqa: S608
                "updated_at=datetime('now') WHERE id=:tid",
                params,
            )
        except IntegrityError as exc:
            raise _translate_integrity(exc) from exc

    def touch_team(self, team_id):
        self._execute(
            "UPDATE teams SET version=version+1,updated_at=datetime('now') "
            "WHERE id=:tid",
            {"tid": team_id},
        )

    def increment_user_auth_version(self, user_id):
        self._execute(
            "UPDATE users SET auth_version=auth_version+1 WHERE id=:uid",
            {"uid": user_id},
        )

    def insert_audit(self, team_id, actor_id, subject_id, action, before_json,
                     after_json, reason, request_id, network_digest):
        result = self._execute(
            "INSERT INTO team_audit_events "
            "(team_id,actor_user_id,subject_user_id,action,before_json,after_json,"
            "reason,request_id,network_digest) VALUES "
            "(:tid,:actor,:subject,:action,:before,:after,:reason,:request,:network)",
            {"tid": team_id, "actor": actor_id, "subject": subject_id,
             "action": action, "before": before_json, "after": after_json,
             "reason": reason, "request": request_id, "network": network_digest},
        )
        return result.lastrowid

    def audit_events(self, team_id):
        return self._all(
            "SELECT * FROM team_audit_events WHERE team_id=:tid ORDER BY id",
            {"tid": team_id},
        )

    def legacy_account(self, legacy_user_id):
        return self._one(
            "SELECT * FROM legacy_team_accounts WHERE legacy_user_id=:uid",
            {"uid": legacy_user_id},
        )

    def legacy_accounts_for_team(self, team_id):
        return self._all(
            "SELECT * FROM legacy_team_accounts WHERE linked_team_id=:tid "
            "ORDER BY legacy_user_id",
            {"tid": team_id},
        )

    def link_legacy_account(self, legacy_user_id, team_id, actor_id, reason):
        result = self._execute(
            "UPDATE legacy_team_accounts SET linked_team_id=:tid,"
            "linked_by_user_id=:actor,linked_reason=:reason,"
            "linked_at=datetime('now') WHERE legacy_user_id=:uid",
            {
                "tid": team_id,
                "actor": actor_id,
                "reason": reason,
                "uid": legacy_user_id,
            },
        )
        return result.rowcount == 1

    def expire_invitations(self):
        self._execute(
            "UPDATE team_invitations SET status='expired',resolved_at=datetime('now') "
            "WHERE status='pending' AND expires_at<=datetime('now')"
        )

    def create_invitation(self, team_id, target_id, actor_id, digest, expires_at):
        try:
            result = self._execute(
                "INSERT INTO team_invitations "
                "(team_id,target_user_id,invited_by_user_id,token_digest,expires_at) "
                "VALUES (:tid,:target,:actor,:digest,:expires)",
                {"tid": team_id, "target": target_id, "actor": actor_id,
                 "digest": digest, "expires": expires_at},
            )
        except IntegrityError as exc:
            raise _translate_integrity(exc) from exc
        return result.lastrowid

    def invitation_by_digest(self, digest):
        return self._one(
            "SELECT * FROM team_invitations WHERE token_digest=:digest",
            {"digest": digest},
        )

    def invitation_by_id(self, invitation_id):
        return self._one(
            "SELECT * FROM team_invitations WHERE id=:iid",
            {"iid": invitation_id},
        )

    def pending_invitations_for_user(self, user_id):
        return self._all(
            "SELECT i.*,t.name AS team_name,u.username AS inviter_username "
            "FROM team_invitations i JOIN teams t ON t.id=i.team_id "
            "JOIN users u ON u.id=i.invited_by_user_id "
            "WHERE i.target_user_id=:uid AND i.status='pending' "
            "AND i.expires_at>datetime('now') ORDER BY i.created_at DESC",
            {"uid": user_id},
        )

    def pending_invitations_for_team(self, team_id):
        return self._all(
            "SELECT i.id,i.target_user_id,i.invited_by_user_id,i.expires_at,"
            "target.username AS target_username,inviter.username AS inviter_username "
            "FROM team_invitations i "
            "JOIN users target ON target.id=i.target_user_id "
            "JOIN users inviter ON inviter.id=i.invited_by_user_id "
            "WHERE i.team_id=:tid AND i.status='pending' "
            "AND i.expires_at>datetime('now') ORDER BY i.created_at DESC",
            {"tid": team_id},
        )

    def resolve_invitation(self, invitation_id, status):
        result = self._execute(
            "UPDATE team_invitations SET status=:status,resolved_at=datetime('now') "
            "WHERE id=:iid AND status='pending'",
            {"status": status, "iid": invitation_id},
        )
        return result.rowcount == 1

    def revoke_pending_invitations(self, *, team_id=None, target_user_id=None):
        clauses = ["status='pending'"]
        params = {}
        if team_id is not None:
            clauses.append("team_id=:tid")
            params["tid"] = team_id
        if target_user_id is not None:
            clauses.append("target_user_id=:uid")
            params["uid"] = target_user_id
        if len(clauses) == 1:
            raise ValueError("A team or target user is required.")
        result = self._execute(
            "UPDATE team_invitations SET status='revoked',"
            "resolved_at=datetime('now') WHERE " + " AND ".join(clauses),
            params,
        )
        return result.rowcount

    def revoke_live_join_codes(self, team_id):
        self._execute(
            "UPDATE team_join_codes SET revoked_at=datetime('now') "
            "WHERE team_id=:tid AND revoked_at IS NULL",
            {"tid": team_id},
        )

    def create_join_code(self, team_id, actor_id, digest, expires_at, uses):
        try:
            result = self._execute(
                "INSERT INTO team_join_codes "
                "(team_id,code_digest,created_by_user_id,expires_at,remaining_uses) "
                "VALUES (:tid,:digest,:actor,:expires,:uses)",
                {"tid": team_id, "digest": digest, "actor": actor_id,
                 "expires": expires_at, "uses": uses},
            )
        except IntegrityError as exc:
            raise _translate_integrity(exc) from exc
        return result.lastrowid

    def join_code_by_digest(self, digest):
        return self._one(
            "SELECT * FROM team_join_codes WHERE code_digest=:digest",
            {"digest": digest},
        )

    def active_join_code(self, team_id):
        return self._one(
            "SELECT * FROM team_join_codes WHERE team_id=:tid "
            "AND revoked_at IS NULL AND remaining_uses>0 "
            "AND expires_at>datetime('now') ORDER BY id DESC LIMIT 1",
            {"tid": team_id},
        )

    def consume_join_code(self, code_id):
        result = self._execute(
            "UPDATE team_join_codes SET remaining_uses=remaining_uses-1,"
            "revoked_at=CASE WHEN remaining_uses=1 THEN datetime('now') ELSE revoked_at END "
            "WHERE id=:cid AND revoked_at IS NULL AND remaining_uses>0 "
            "AND expires_at>datetime('now')",
            {"cid": code_id},
        )
        return result.rowcount == 1
