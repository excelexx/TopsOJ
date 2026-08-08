import pytest

import team_data


class TeamDB:
    def __init__(self, tables=None, columns=None, sections=None, members=None):
        self.tables = set(tables or [])
        self.columns = columns or {}
        self.sections = sections or []
        self.members = members or []
        self.calls = []

    def execute(self, query, *args):
        self.calls.append((query, args))
        if "sqlite_master" in query:
            return [{"name": args[0]}] if args[0] in self.tables else []
        if "pragma_table_info" in query:
            table = query.split("'")[1]
            return [{"name": name} for name in self.columns.get(table, set())]
        if query.startswith("SELECT * FROM team_sections"):
            return self.sections
        if query.startswith("SELECT * FROM team_members"):
            return [dict(row) for row in self.members]
        if query.startswith("SELECT * FROM team_flex_items"):
            return [{"id": 1, "member_id": args[0][0]}]
        return []


def test_safe_profile_url_rejects_parser_errors():
    assert team_data.safe_profile_url("http://[") is None


def test_team_schema_reports_missing_tables_and_columns():
    with pytest.raises(team_data.TeamSchemaError, match="Missing tables"):
        team_data.require_team_schema(TeamDB())

    tables = set(team_data.REQUIRED_TEAM_TABLES)
    columns = {name: set(required) for name, required in team_data.REQUIRED_TEAM_TABLES.items()}
    columns["team_members"].remove("bio")
    with pytest.raises(team_data.TeamSchemaError, match=r"team_members\(bio\)"):
        team_data.require_team_schema(TeamDB(tables=tables, columns=columns))

    valid = TeamDB(tables=tables, columns={
        name: set(required) for name, required in team_data.REQUIRED_TEAM_TABLES.items()
    })
    team_data.ensure_team_tables(valid)


def test_team_fetch_helpers_cover_defaults_filters_and_url_sanitization():
    db = TeamDB(members=[
        {"id": 1, "linkedin_url": "https://example.com/u"},
        {"id": 2, "linkedin_url": "javascript:alert(1)"},
    ])
    defaults = team_data.fetch_team_sections(db)
    assert defaults[0]["name"] == "Executive Directors"
    assert defaults[-1]["sort_order"] == 5

    db.sections = [{"id": 9, "name": "Custom"}]
    assert team_data.fetch_team_sections(db) == db.sections
    members = team_data.fetch_team_members(db)
    assert members[0]["linkedin_url"].startswith("https://")
    assert members[1]["linkedin_url"] is None
    filtered = team_data.fetch_team_members(db, [1, 2])
    assert filtered and db.calls[-1][1] == ([1, 2],)
    assert team_data.fetch_team_flex_items(db, None) == []
    assert team_data.fetch_team_flex_items(db, [1]) == [{"id": 1, "member_id": 1}]
