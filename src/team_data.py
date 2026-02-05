from typing import Iterable, List, Optional


DEFAULT_TEAM_SECTIONS = [
    ("Executive Directors", "executive-directors", 0),
    ("Directors", "directors", 1),
    ("Developers", "developers", 2),
    ("Problem Setters", "problem-setters", 3),
    ("Problem Testers", "problem-testers", 4),
    ("Marketers+", "marketers", 5),
]


def _column_names(db, table: str) -> set:
    return {row["name"] for row in db.execute(f"SELECT name FROM pragma_table_info('{table}')")}


def ensure_team_tables(db) -> None:
    db.execute(
        ("CREATE TABLE IF NOT EXISTS team_sections ("
         "id integer PRIMARY KEY AUTOINCREMENT NOT NULL, "
         "name text NOT NULL, "
         "slug text NOT NULL UNIQUE, "
         "sort_order integer NOT NULL DEFAULT 0)")
    )
    db.execute(
        ("CREATE TABLE IF NOT EXISTS team_members ("
         "id integer PRIMARY KEY AUTOINCREMENT NOT NULL, "
         "section_id integer NOT NULL, "
         "user_id integer, "
         "display_name text NOT NULL, "
         "birth_year text, "
         "tops_username text, "
         "discord_username text, "
         "linkedin_url text, "
         "bio text, "
         "roles text, "
         "sort_order integer NOT NULL DEFAULT 0)")
    )
    db.execute(
        ("CREATE TABLE IF NOT EXISTS team_flex_items ("
         "id integer PRIMARY KEY AUTOINCREMENT NOT NULL, "
         "member_id integer NOT NULL, "
         "content text NOT NULL, "
         "sort_order integer NOT NULL DEFAULT 0)")
    )

    member_columns = _column_names(db, "team_members")
    if "user_id" not in member_columns:
        db.execute("ALTER TABLE team_members ADD COLUMN user_id integer")
    if "tops_username" not in member_columns:
        db.execute("ALTER TABLE team_members ADD COLUMN tops_username text")
    if "discord_username" not in member_columns:
        db.execute("ALTER TABLE team_members ADD COLUMN discord_username text")
    if "linkedin_url" not in member_columns:
        db.execute("ALTER TABLE team_members ADD COLUMN linkedin_url text")
    if "bio" not in member_columns:
        db.execute("ALTER TABLE team_members ADD COLUMN bio text")
    if "roles" not in member_columns:
        db.execute("ALTER TABLE team_members ADD COLUMN roles text")
    if "sort_order" not in member_columns:
        db.execute("ALTER TABLE team_members ADD COLUMN sort_order integer NOT NULL DEFAULT 0")

    section_columns = _column_names(db, "team_sections")
    if "sort_order" not in section_columns:
        db.execute("ALTER TABLE team_sections ADD COLUMN sort_order integer NOT NULL DEFAULT 0")

    flex_columns = _column_names(db, "team_flex_items")
    if "sort_order" not in flex_columns:
        db.execute("ALTER TABLE team_flex_items ADD COLUMN sort_order integer NOT NULL DEFAULT 0")

    _ensure_default_sections(db)


def _ensure_default_sections(db) -> None:
    existing = db.execute("SELECT id, slug FROM team_sections")
    if not existing:
        for name, slug, order in DEFAULT_TEAM_SECTIONS:
            db.execute(
                ("INSERT INTO team_sections (name, slug, sort_order) "
                 "VALUES (?, ?, ?)"),
                name,
                slug,
                order,
            )
        return
    existing_slugs = {row["slug"] for row in existing}
    for name, slug, order in DEFAULT_TEAM_SECTIONS:
        if slug not in existing_slugs:
            db.execute(
                ("INSERT INTO team_sections (name, slug, sort_order) "
                 "VALUES (?, ?, ?)"),
                name,
                slug,
                order,
            )


def fetch_team_sections(db) -> List[dict]:
    return db.execute("SELECT * FROM team_sections ORDER BY sort_order, id")


def fetch_team_members(db, section_ids: Optional[Iterable[int]] = None) -> List[dict]:
    if not section_ids:
        return db.execute("SELECT * FROM team_members ORDER BY sort_order, id")
    section_ids = list(section_ids)
    return db.execute(
        ("SELECT * FROM team_members WHERE section_id IN (?) "
         "ORDER BY sort_order, id"),
        section_ids,
    )


def fetch_team_flex_items(db, member_ids: Optional[Iterable[int]] = None) -> List[dict]:
    if not member_ids:
        return []
    member_ids = list(member_ids)
    return db.execute(
        ("SELECT * FROM team_flex_items WHERE member_id IN (?) "
         "ORDER BY sort_order, id"),
        member_ids,
    )
