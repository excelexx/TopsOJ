def _create_canonical_team_schema(database):
    """The schema team_data.py requires (and that INSTALL.sh now creates)."""
    database.execute(
        "CREATE TABLE team_sections (id integer PRIMARY KEY AUTOINCREMENT, "
        "name varchar(128) NOT NULL, slug varchar(128) NOT NULL, "
        "sort_order integer NOT NULL DEFAULT(0))")
    database.execute(
        "CREATE TABLE team_members (id integer PRIMARY KEY AUTOINCREMENT, "
        "section_id integer NOT NULL, user_id integer, display_name varchar(128) NOT NULL, "
        "birth_year integer, tops_username varchar(64), discord_username varchar(64), "
        "linkedin_url text, bio text, roles text, sort_order integer NOT NULL DEFAULT(0))")
    database.execute(
        "CREATE TABLE team_flex_items (id integer PRIMARY KEY AUTOINCREMENT, "
        "member_id integer NOT NULL, content text NOT NULL, "
        "sort_order integer NOT NULL DEFAULT(0))")


def test_team_page_renders_with_canonical_schema(client, database):
    """/team must render (not 500) on a database built from the canonical schema.

    Regression: INSTALL.sh used to create an incompatible team schema with no
    team_sections table, so require_team_schema raised and /team 500'd on fresh
    installs.
    """
    _create_canonical_team_schema(database)
    database.execute(
        "INSERT INTO team_sections (name, slug, sort_order) VALUES "
        "('Executive Directors', 'executive-directors', 0)")

    result = client.get('/team')
    assert result.status_code == 200
    assert b'Executive Directors' in result.data


def test_team_page_drops_unsafe_legacy_profile_links(client, database):
    _create_canonical_team_schema(database)
    database.execute(
        "INSERT INTO team_sections (id, name, slug, sort_order) VALUES "
        "(1, 'Directors', 'directors', 0)")
    database.execute(
        "INSERT INTO team_members (section_id, display_name, linkedin_url) "
        "VALUES (1, 'Unsafe Person', 'javascript:alert(1)')")

    body = client.get('/team').data.decode()
    assert 'Unsafe Person' in body
    assert 'javascript:alert(1)' not in body
