"""In-app notifications for team events.

Team events used to be delivered by email. Production SMTP is unreliable — it
has been failing Gmail authentication since 2026-08-08 — and roster building is
exactly the flow that must not silently depend on it: an invited member who
never receives mail has no way to learn they were invited.

A notification is therefore a durable row the recipient sees the next time they
open the Teams page. Nothing here sends mail, and nothing here can fail in a way
that rolls back the team transition that produced it.
"""

# Bound what a single page render will read, so an account that accumulated
# thousands of events cannot turn its own dashboard into a slow query.
MAX_UNREAD_SHOWN = 50


def record(db, user_id, team_id, event, subject, message):
    """Persist a notification for ``user_id``. Returns True when stored.

    Callers invoke this *after* their domain transaction has committed, so a
    delivery problem can never undo a completed roster change. It is
    best-effort by the same logic: a failure here is reported, never raised.
    """
    if not user_id or not event:
        return False
    db.execute(
        "INSERT INTO user_notifications (user_id, team_id, event, subject, message) "
        "VALUES (?, ?, ?, ?, ?)",
        user_id,
        team_id,
        event,
        subject or "",
        message or "",
    )
    return True


def unread_for(db, user_id, limit=MAX_UNREAD_SHOWN):
    """Unread notifications for a user, newest first."""
    if not user_id:
        return []
    return db.execute(
        "SELECT id, team_id, event, subject, message, created_at "
        "FROM user_notifications WHERE user_id=? AND read_at IS NULL "
        "ORDER BY id DESC LIMIT ?",
        user_id,
        limit,
    )


def unread_count(db, user_id):
    """How many unread notifications a user has, for a nav badge."""
    if not user_id:
        return 0
    return db.execute(
        "SELECT COUNT(*) AS n FROM user_notifications "
        "WHERE user_id=? AND read_at IS NULL",
        user_id,
    )[0]["n"]


def mark_read(db, user_id, notification_ids=None):
    """Mark a user's notifications read; all of them when ids are omitted.

    Scoped to ``user_id`` on purpose: the id list arrives from a request, so
    without that scope one account could mark another's notifications read.
    """
    if not user_id:
        return 0
    if notification_ids is None:
        return db.execute(
            "UPDATE user_notifications SET read_at=datetime('now') "
            "WHERE user_id=? AND read_at IS NULL",
            user_id,
        )
    ids = [int(value) for value in notification_ids]
    if not ids:
        return 0
    return db.execute(
        "UPDATE user_notifications SET read_at=datetime('now') "
        "WHERE user_id=? AND read_at IS NULL AND id IN (?)",
        user_id,
        ids,
    )
