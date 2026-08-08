"""Unit tests for services.team form parsing (extracted from admin.py)."""

from services.team import parse_lines, parse_detail_lines, parse_team_member_form


def test_parse_lines_strips_and_drops_blanks():
    assert parse_lines("  a \n\n b \n") == ["a", "b"]
    assert parse_lines("") == []
    assert parse_lines(None) == []


def test_parse_detail_lines_label_value():
    assert parse_detail_lines("Role: Captain\nGrade: 12") == [
        {"label": "Role", "value": "Captain"},
        {"label": "Grade", "value": "12"},
    ]


def test_parse_detail_lines_missing_colon_keeps_empty_value():
    assert parse_detail_lines("JustALabel") == [
        {"label": "JustALabel", "value": ""}]


def test_parse_detail_lines_drops_blank_label():
    assert parse_detail_lines(":  value\n  : x") == []


def test_parse_team_member_form_valid():
    form = {
        "full_name": "  Ada Lovelace ",
        "section_id": "3",
        "linkedin_url": " https://x ",
        "roles_text": " Lead ",
        "position": "5",
        "active": "on",
        "details": "Role: Captain",
        "additional_info": "note1\nnote2",
        "flex_items": "item1",
    }
    data, error = parse_team_member_form(form)
    assert error is None
    assert data["full_name"] == "Ada Lovelace"
    assert data["section_id"] == 3
    assert data["linkedin_url"] == "https://x"
    assert data["roles_text"] == "Lead"
    assert data["position"] == 5
    assert data["active"] is True
    assert data["details"] == [{"label": "Role", "value": "Captain"}]
    assert data["additional_info"] == ["note1", "note2"]
    assert data["flex_items"] == ["item1"]


def test_parse_team_member_form_requires_name_and_section():
    data, error = parse_team_member_form({"full_name": "", "section_id": "1"})
    assert error == "Name and section are required."
    data, error = parse_team_member_form({"full_name": "X", "section_id": ""})
    assert error == "Name and section are required."


def test_parse_team_member_form_defaults():
    data, error = parse_team_member_form({"full_name": "X", "section_id": "2"})
    assert error is None
    assert data["position"] == 0
    assert data["active"] is False
    assert data["linkedin_url"] is None
    assert data["roles_text"] is None
    assert data["details"] == []
    assert data["additional_info"] == []
    assert data["flex_items"] == []


def test_parse_team_member_form_rejects_executable_url_schemes():
    data, error = parse_team_member_form({
        "full_name": "X", "section_id": "2",
        "linkedin_url": "javascript:alert(1)",
    })
    assert error is None
    assert data["linkedin_url"] is None
