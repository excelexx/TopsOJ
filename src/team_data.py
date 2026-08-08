from typing import Iterable, List, Optional
from urllib.parse import urlsplit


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


REQUIRED_TEAM_TABLES = {
    "team_sections": {"id", "name", "slug", "sort_order"},
    "team_members": {
        "id",
        "section_id",
        "user_id",
        "display_name",
        "birth_year",
        "tops_username",
        "discord_username",
        "linkedin_url",
        "bio",
        "roles",
        "sort_order",
    },
    "team_flex_items": {"id", "member_id", "content", "sort_order"},
}


class TeamSchemaError(RuntimeError):
    pass


def safe_profile_url(value: Optional[str]) -> Optional[str]:
    """Return only absolute HTTP(S) profile URLs.

    Browsers execute ``javascript:`` links even when Jinja escaped the
    attribute, so URL schemes need semantic validation rather than HTML
    escaping alone.
    """
    value = (value or "").strip()
    if not value:
        return None
    try:
        parsed = urlsplit(value)
    except ValueError:
        return None
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        return None
    return value


def _table_exists(db, table: str) -> bool:
    return bool(
        db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
            table,
        )
    )


def require_team_schema(db) -> None:
    missing_tables = [table for table in REQUIRED_TEAM_TABLES if not _table_exists(db, table)]
    if missing_tables:
        missing = ", ".join(sorted(missing_tables))
        raise TeamSchemaError(
            "Team tables are missing. Run `python src/migrate.py --yes` to apply migrations. "
            f"Missing tables: {missing}."
        )

    missing_columns = {}
    for table, required_columns in REQUIRED_TEAM_TABLES.items():
        existing = _column_names(db, table)
        diff = sorted(required_columns - existing)
        if diff:
            missing_columns[table] = diff

    if missing_columns:
        details = ", ".join(
            f"{table}({', '.join(columns)})" for table, columns in missing_columns.items()
        )
        raise TeamSchemaError(
            "Team table schema is out of date. Run `python src/migrate.py --yes` to apply "
            f"migrations. Missing columns: {details}."
        )


def ensure_team_tables(db) -> None:
    require_team_schema(db)


def _default_team_sections() -> List[dict]:
    return [
        {"id": -(index + 1), "name": name, "slug": slug, "sort_order": order}
        for index, (name, slug, order) in enumerate(DEFAULT_TEAM_SECTIONS)
    ]


def fetch_team_sections(db) -> List[dict]:
    rows = db.execute("SELECT * FROM team_sections ORDER BY sort_order, id")
    if rows:
        return rows
    return _default_team_sections()


def fetch_team_members(db, section_ids: Optional[Iterable[int]] = None) -> List[dict]:
    if not section_ids:
        rows = db.execute("SELECT * FROM team_members ORDER BY sort_order, id")
    else:
        section_ids = list(section_ids)
        rows = db.execute(
            ("SELECT * FROM team_members WHERE section_id IN (?) "
             "ORDER BY sort_order, id"), section_ids)
    for row in rows:
        row["linkedin_url"] = safe_profile_url(row.get("linkedin_url"))
    return rows


def fetch_team_flex_items(db, member_ids: Optional[Iterable[int]] = None) -> List[dict]:
    if not member_ids:
        return []
    member_ids = list(member_ids)
    return db.execute(
        ("SELECT * FROM team_flex_items WHERE member_id IN (?) "
         "ORDER BY sort_order, id"),
        member_ids,
    )
