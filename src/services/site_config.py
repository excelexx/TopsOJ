"""Admin-editable configuration, stored as JSON documents in ``site_config``.

The contest promotion used to live only in ``contest_promo.py``, so changing a
date or closing registration meant editing a file and restarting the container.
Anything an organiser needs to change while a contest is running belongs here
instead.

The file remains the source of *defaults*. A stored document is merged over
them, so a key nobody has edited keeps its shipped value and a new key added in
code appears without anyone having to re-save the form.
"""

import json


def get(db, key, default=None):
    """The stored document for ``key``, or ``default`` when unset/corrupt."""
    rows = db.execute("SELECT value FROM site_config WHERE key=?", key)
    if not rows:
        return default
    try:
        return json.loads(rows[0]["value"])
    except (ValueError, TypeError):
        # A hand-edited row must not take the page down; fall back to defaults.
        return default


def set(db, key, value, user_id=None):
    """Store ``value`` (JSON-serialisable) under ``key``."""
    payload = json.dumps(value, ensure_ascii=False)
    if db.execute("SELECT key FROM site_config WHERE key=?", key):
        db.execute(
            "UPDATE site_config SET value=?, updated_at=datetime('now'), "
            "updated_by_user_id=? WHERE key=?", payload, user_id, key)
    else:
        db.execute(
            "INSERT INTO site_config (key, value, updated_by_user_id) "
            "VALUES (?, ?, ?)", key, payload, user_id)


def clear(db, key):
    """Drop the override so the shipped defaults apply again."""
    db.execute("DELETE FROM site_config WHERE key=?", key)


def merged(defaults, override):
    """``defaults`` with ``override``'s keys applied over them.

    A shallow merge on purpose: the promo's values are whole units (a list of
    facts is edited as a list), so a deep merge would let a half-saved list
    blend with the old one.
    """
    if not isinstance(override, dict):
        return dict(defaults)
    result = dict(defaults)
    result.update(override)
    return result


# ---------------------------------------------------------------------------
# Form <-> structure helpers
#
# The promo holds lists of small records (facts, schedule, steps, FAQ). A
# textarea of "left | right" lines is the plainest thing an organiser can edit
# without a JSON editor, and it round-trips exactly.
# ---------------------------------------------------------------------------
def pairs_to_text(items, left, right):
    """[{left: a, right: b}] -> "a | b" lines."""
    return "\n".join(
        f"{(item.get(left) or '').strip()} | {(item.get(right) or '').strip()}"
        for item in (items or [])
    )


def text_to_pairs(text, left, right):
    """"a | b" lines -> [{left: a, right: b}], skipping blank lines.

    A line with no separator becomes a left-only record rather than being
    dropped, so a half-typed row is visible on the page instead of vanishing.
    """
    items = []
    for line in (text or "").splitlines():
        line = line.strip()
        if not line:
            continue
        head, sep, tail = line.partition("|")
        items.append({left: head.strip(), right: tail.strip() if sep else ""})
    return items
