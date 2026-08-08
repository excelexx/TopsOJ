"""Team-member admin form parsing (pure, unit-testable).

Lifted out of admin._handle_team_member_form so the field normalization and
required-field validation can be tested without a request/DB, and reused by any
future importer.
"""

from team_data import safe_profile_url


def parse_lines(text):
    """Non-empty, stripped lines from a textarea."""
    if not text:
        return []
    return [line.strip() for line in text.splitlines() if line.strip()]


def parse_detail_lines(text):
    """Parse 'label: value' lines into {label, value} dicts.

    A line with no ':' keeps an empty value; lines whose label is blank are
    dropped.
    """
    details = []
    for line in parse_lines(text):
        label, separator, value = line.partition(":")
        if not label.strip():
            continue
        details.append({
            "label": label.strip(),
            "value": value.strip() if separator else "",
        })
    return details


def parse_team_member_form(form):
    """Parse + validate a team-member form (request.form or a plain dict).

    Returns ``(data, error)``: ``data`` holds the normalized fields; ``error``
    is a user-facing message when a required field (name or section) is missing,
    else ``None``. Callers persist ``data`` only when ``error`` is ``None``.
    """
    full_name = (form.get("full_name") or "").strip()
    section_id_raw = form.get("section_id")
    data = {
        "full_name": full_name,
        "section_id": int(section_id_raw) if section_id_raw else None,
        "linkedin_url": safe_profile_url(form.get("linkedin_url")),
        "roles_text": (form.get("roles_text") or "").strip() or None,
        "position": int(form.get("position") or 0),
        "active": bool(form.get("active")),
        "details": parse_detail_lines(form.get("details", "") or ""),
        "additional_info": parse_lines(form.get("additional_info", "") or ""),
        "flex_items": parse_lines(form.get("flex_items", "") or ""),
    }
    if not full_name or not section_id_raw:
        return data, "Name and section are required."
    return data, None
