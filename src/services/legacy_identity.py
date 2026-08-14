"""Display names for user rows that may be tombstoned legacy team identities.

The self-service team migration deliberately *releases* a legacy shared-login
team's username and email so they can be registered again, rewriting the row to
a reserved ``__legacy_team_<id>`` placeholder and disabling the account. See
docs/superpowers/specs/2026-08-12-self-service-teams-design.md.

Historical records -- tournament rows, contest scoreboards, submission lists --
still reference those user ids. Rendering ``users.username`` directly therefore
shows an internal placeholder in place of the name the team actually competed
under. ``legacy_team_accounts`` snapshots the original identity precisely so
that history stays readable, and this module is the single place that reads it.

Anything rendering a username for a *historical* record should resolve through
here. Anything rendering a *current* identity (profiles, login, mentions) should
not: those names have been released and may now belong to someone else.
"""


def _has_snapshot_table(db):
    """Whether the migration that creates the snapshot table has been applied.

    A pre-migration database still holds the original usernames on the user rows
    themselves, so there is nothing to recover and the caller's values stand.
    """
    return bool(
        db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name='legacy_team_accounts'"
        )
    )


def legacy_display_names(db, user_ids):
    """Return ``{user_id: original_username}`` for tombstoned ids only.

    Ids that were never tombstoned are absent from the result, so callers can
    use it as an overlay on whatever names they already fetched.
    """
    user_ids = [uid for uid in dict.fromkeys(user_ids) if uid is not None]
    if not user_ids or not _has_snapshot_table(db):
        return {}
    return {
        row["legacy_user_id"]: row["original_username"]
        for row in db.execute(
            "SELECT legacy_user_id, original_username FROM legacy_team_accounts "
            "WHERE legacy_user_id IN (?)",
            user_ids,
        )
        if row["original_username"]
    }


def apply_legacy_names(db, rows, id_key="user_id", name_key="username"):
    """Overlay original team names onto already-fetched rows, in place.

    ``rows`` is any sequence of mutable mappings that carry a user id and a
    username (a cs50 result set, or plain dicts). Returns ``rows`` so it can be
    used inline. Rows whose id was never tombstoned are left untouched.
    """
    names = legacy_display_names(db, [row.get(id_key) for row in rows])
    if names:
        for row in rows:
            original = names.get(row.get(id_key))
            if original:
                row[name_key] = original
    return rows
