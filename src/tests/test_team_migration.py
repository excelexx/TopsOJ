import sqlite3

import migrate


EXPECTED_TEAM_OBJECTS = {
    "teams",
    "team_memberships",
    "team_invitations",
    "team_join_codes",
    "team_audit_events",
    "legacy_team_accounts",
    "uq_active_team_per_user",
    "uq_active_user_in_team",
    "uq_one_captain_per_team",
    "trg_team_capacity_insert",
    "trg_team_capacity_update",
}


def _partial_database(path):
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE users ("
        "id INTEGER PRIMARY KEY, username TEXT UNIQUE, email TEXT UNIQUE, "
        "team_account INTEGER NOT NULL DEFAULT 0)"
    )
    conn.commit()
    conn.close()


def _objects(conn):
    return {
        row[0]
        for row in conn.execute(
            "SELECT name FROM sqlite_master "
            "WHERE type IN ('table', 'index', 'trigger')"
        )
    }


def test_team_schema_is_idempotent_and_has_security_constraints(tmp_path):
    path = tmp_path / "database.db"
    _partial_database(path)

    conn = migrate.connect(path)
    first = migrate.plan_and_apply(conn, dry_run=False)
    conn.commit()
    second = migrate.plan_and_apply(conn, dry_run=False)
    conn.commit()

    assert first
    assert second == []
    assert EXPECTED_TEAM_OBJECTS <= _objects(conn)
    columns = {row[1] for row in conn.execute("PRAGMA table_info(users)")}
    assert {"account_status", "auth_version"} <= columns
    conn.close()


def test_team_schema_dry_run_does_not_mutate(tmp_path):
    path = tmp_path / "database.db"
    _partial_database(path)
    conn = migrate.connect(path)

    changes = migrate.plan_and_apply(conn, dry_run=True)

    assert any(change == "CREATE TABLE teams" for change in changes)
    assert "teams" not in _objects(conn)
    conn.close()


def test_database_rejects_fifth_member_and_second_active_team(tmp_path):
    path = tmp_path / "database.db"
    _partial_database(path)
    conn = migrate.connect(path)
    migrate.plan_and_apply(conn, dry_run=False)
    conn.execute(
        "INSERT INTO teams (id,name,normalized_name,captain_user_id,created_by_user_id) "
        "VALUES (1,'Alpha','alpha',1,1), (2,'Beta','beta',5,5)"
    )
    for user_id, role in ((1, "captain"), (2, "member"), (3, "member"), (4, "member")):
        conn.execute(
            "INSERT INTO team_memberships (team_id,user_id,role,added_by_user_id) "
            "VALUES (1,?,?,1)",
            (user_id, role),
        )

    try:
        conn.execute(
            "INSERT INTO team_memberships (team_id,user_id,role,added_by_user_id) "
            "VALUES (1,5,'member',1)"
        )
        assert False, "a fifth active member must be rejected"
    except sqlite3.IntegrityError as exc:
        assert "team_capacity" in str(exc)

    try:
        conn.execute(
            "INSERT INTO team_memberships (team_id,user_id,role,added_by_user_id) "
            "VALUES (2,2,'member',5)"
        )
        assert False, "one user must not join two active teams"
    except sqlite3.IntegrityError:
        pass
    conn.close()


def test_join_code_and_invitation_constraints(tmp_path):
    path = tmp_path / "database.db"
    _partial_database(path)
    conn = migrate.connect(path)
    migrate.plan_and_apply(conn, dry_run=False)
    conn.execute(
        "INSERT INTO teams (id,name,normalized_name,captain_user_id,created_by_user_id) "
        "VALUES (1,'Alpha','alpha',1,1)"
    )
    conn.execute(
        "INSERT INTO team_join_codes "
        "(team_id,code_digest,created_by_user_id,expires_at,remaining_uses) "
        "VALUES (1,'digest-a',1,datetime('now','+1 day'),1)"
    )
    conn.execute(
        "INSERT INTO team_invitations "
        "(team_id,target_user_id,invited_by_user_id,token_digest,expires_at) "
        "VALUES (1,2,1,'invite-a',datetime('now','+1 day'))"
    )

    with_duplicate_code = (
        "INSERT INTO team_join_codes "
        "(team_id,code_digest,created_by_user_id,expires_at,remaining_uses) "
        "VALUES (1,'digest-b',1,datetime('now','+1 day'),1)"
    )
    try:
        conn.execute(with_duplicate_code)
        assert False, "only one live join code is allowed"
    except sqlite3.IntegrityError:
        pass

    try:
        conn.execute(
            "INSERT INTO team_invitations "
            "(team_id,target_user_id,invited_by_user_id,token_digest,expires_at) "
            "VALUES (1,2,1,'invite-b',datetime('now','+1 day'))"
        )
        assert False, "duplicate pending invitation must be rejected"
    except sqlite3.IntegrityError:
        pass
    conn.close()
