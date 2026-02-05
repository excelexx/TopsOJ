from db import db

TEAM_SECTION_DEFAULTS = [
    {"slug": "executive-directors", "name": "Executive Directors", "position": 1},
    {"slug": "directors", "name": "Directors", "position": 2},
    {"slug": "devs", "name": "Developers", "position": 3},
    {"slug": "psetters", "name": "Problem Setters", "position": 4},
    {"slug": "ptesters", "name": "Problem Testers", "position": 5},
    {"slug": "marketers", "name": "Marketers+", "position": 6},
]


def ensure_team_tables():
    db.execute(
        ("CREATE TABLE IF NOT EXISTS team_sections ("
         "id INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL, "
         "slug TEXT NOT NULL UNIQUE, "
         "name TEXT NOT NULL, "
         "position INTEGER NOT NULL DEFAULT 0)")
    )
    db.execute(
        ("CREATE TABLE IF NOT EXISTS team_members ("
         "id INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL, "
         "section_id INTEGER NOT NULL, "
         "full_name TEXT NOT NULL, "
         "linkedin_url TEXT, "
         "roles_text TEXT, "
         "position INTEGER NOT NULL DEFAULT 0, "
         "active INTEGER NOT NULL DEFAULT 1)")
    )
    db.execute(
        ("CREATE TABLE IF NOT EXISTS team_member_details ("
         "id INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL, "
         "member_id INTEGER NOT NULL, "
         "label TEXT NOT NULL, "
         "value TEXT NOT NULL DEFAULT '', "
         "position INTEGER NOT NULL DEFAULT 0)")
    )
    db.execute(
        ("CREATE TABLE IF NOT EXISTS team_member_additional_info ("
         "id INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL, "
         "member_id INTEGER NOT NULL, "
         "content TEXT NOT NULL, "
         "position INTEGER NOT NULL DEFAULT 0)")
    )
    db.execute(
        ("CREATE TABLE IF NOT EXISTS team_member_flex_items ("
         "id INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL, "
         "member_id INTEGER NOT NULL, "
         "content TEXT NOT NULL, "
         "position INTEGER NOT NULL DEFAULT 0)")
    )
    seed_team_sections()


def seed_team_sections():
    count = db.execute("SELECT COUNT(*) AS cnt FROM team_sections")[0]["cnt"]
    if count:
        return
    for section in TEAM_SECTION_DEFAULTS:
        db.execute(
            ("INSERT INTO team_sections (slug, name, position) "
             "VALUES (:slug, :name, :position)"),
            slug=section["slug"],
            name=section["name"],
            position=section["position"],
        )


def fetch_team_sections(include_inactive=False):
    ensure_team_tables()
    sections = db.execute(
        "SELECT id, slug, name FROM team_sections ORDER BY position ASC, id ASC"
    )
    active_filter = "" if include_inactive else "WHERE active=1"
    members = db.execute(
        f"SELECT * FROM team_members {active_filter} ORDER BY position ASC, id ASC"
    )
    details = db.execute(
        "SELECT * FROM team_member_details ORDER BY position ASC, id ASC"
    )
    additional_info = db.execute(
        "SELECT * FROM team_member_additional_info ORDER BY position ASC, id ASC"
    )
    flex_items = db.execute(
        "SELECT * FROM team_member_flex_items ORDER BY position ASC, id ASC"
    )

    details_by_member = {}
    for detail in details:
        details_by_member.setdefault(detail["member_id"], []).append(detail)

    additional_by_member = {}
    for info in additional_info:
        additional_by_member.setdefault(info["member_id"], []).append(info)

    flex_by_member = {}
    for item in flex_items:
        flex_by_member.setdefault(item["member_id"], []).append(item)

    for member in members:
        member_id = member["id"]
        member_details = details_by_member.get(member_id, [])
        has_name = any(
            detail["label"].strip().lower() == "name"
            for detail in member_details
        )
        if not has_name:
            member_details.insert(0, {
                "label": "Name",
                "value": member["full_name"],
            })
        member["details"] = member_details
        member["additional_info"] = additional_by_member.get(member_id, [])
        member["flex_items"] = flex_by_member.get(member_id, [])

    members_by_section = {}
    for member in members:
        members_by_section.setdefault(member["section_id"], []).append(member)

    for section in sections:
        section["members"] = members_by_section.get(section["id"], [])

    return sections


def fetch_team_member(member_id):
    ensure_team_tables()
    member_rows = db.execute("SELECT * FROM team_members WHERE id=?", member_id)
    if not member_rows:
        return None
    member = member_rows[0]
    member["details"] = db.execute(
        ("SELECT * FROM team_member_details WHERE member_id=? "
         "ORDER BY position ASC, id ASC"),
        member_id
    )
    member["additional_info"] = db.execute(
        ("SELECT * FROM team_member_additional_info WHERE member_id=? "
         "ORDER BY position ASC, id ASC"),
        member_id
    )
    member["flex_items"] = db.execute(
        ("SELECT * FROM team_member_flex_items WHERE member_id=? "
         "ORDER BY position ASC, id ASC"),
        member_id
    )
    return member


def list_team_sections():
    ensure_team_tables()
    return db.execute(
        "SELECT id, slug, name FROM team_sections ORDER BY position ASC, id ASC"
    )
