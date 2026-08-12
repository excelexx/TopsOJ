"""Behavioural coverage for the organization/course/info routes in application.py.

Covers create_organization, create_course, import_courses, team and the family
of thin redirect/render routes (/organizations*, /changelog, /docs, ...).
"""

import io
import json
import zipfile
from pathlib import Path

import pytest
from werkzeug.security import check_password_hash, generate_password_hash

from flask import message_flashed, session

from application import app
from helpers import USER_PERM


# Hash of "CTFOJadmin"; precomputed so the fixture doesn't pay for KDF rounds.
PW_HASH = (
    "pbkdf2:sha256:150000$XoLKRd3I$2dbdacb6a37de2168298e419c6c54e768d2"
    "42aee475aadf1fa9e6c30aa02997f"
)
PASSWORD = "CTFOJadmin"


def _add_user(database, uid, username, perm=None):
    database.execute(
        (
            "INSERT INTO users (id, username, password, email, verified, admin) "
            "VALUES (?, ?, ?, ?, 1, ?)"
        ),
        uid,
        username,
        PW_HASH,
        f"{username}@example.com",
        1 if perm == USER_PERM["ADMIN"] else 0,
    )
    if perm is not None:
        database.execute(
            "INSERT INTO user_perms (user_id, perm_id) VALUES (?, ?)", uid, perm
        )


@pytest.fixture
def env(database, tmp_path, monkeypatch):
    """Admin/content-manager/plain users plus an isolated metadata/ tree."""
    _add_user(database, 1, "admin", USER_PERM["ADMIN"])
    _add_user(database, 2, "content", USER_PERM["CONTENT_MANAGER"])
    _add_user(database, 3, "normal")
    monkeypatch.chdir(tmp_path)
    (tmp_path / "metadata" / "organizations").mkdir(parents=True)
    (tmp_path / "metadata" / "courses").mkdir(parents=True)
    return tmp_path


def login(client, username="admin"):
    resp = client.post("/login", data={"username": username, "password": PASSWORD})
    assert resp.status_code == 302, f"login for {username} failed"
    return resp


# ---------------------------------------------------------------------------
# Thin redirect / render routes
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "path,expected",
    [
        ("/organizations", "/rankings?tab=organizations&org_tab=public"),
        ("/organizations/public", "/rankings?tab=organizations&org_tab=public"),
        ("/organizations/private", "/rankings?tab=organizations&org_tab=private"),
    ],
)
def test_organization_listing_routes_redirect_into_rankings(
    client, database, path, expected
):
    resp = client.get(path)
    assert resp.status_code == 302
    assert resp.headers["Location"] == expected


def test_docs_route_redirects_to_configured_docs_url(client, database):
    resp = client.get("/docs")
    assert resp.status_code == 302
    assert resp.headers["Location"] == app.config["DOCS_URL"]


@pytest.mark.parametrize(
    "path",
    [
        "/changelog",
        "/discordserver",
        "/uptime",
        "/tools/clock-tool",
        "/impostergame",
        "/about",
        "/privacy",
        "/terms",
    ],
)
def test_static_info_pages_render(client, database, path):
    resp = client.get(path)
    assert resp.status_code == 200
    assert b"<html" in resp.data.lower()


# ---------------------------------------------------------------------------
# /team
# ---------------------------------------------------------------------------


def _create_team_schema(database):
    database.execute(
        "CREATE TABLE team_sections (id integer PRIMARY KEY AUTOINCREMENT, "
        "name varchar(128) NOT NULL, slug varchar(128) NOT NULL, "
        "sort_order integer NOT NULL DEFAULT(0))"
    )
    database.execute(
        "CREATE TABLE team_members (id integer PRIMARY KEY AUTOINCREMENT, "
        "section_id integer NOT NULL, user_id integer, display_name varchar(128) NOT NULL, "
        "birth_year integer, tops_username varchar(64), discord_username varchar(64), "
        "linkedin_url text, bio text, roles text, sort_order integer NOT NULL DEFAULT(0))"
    )
    database.execute(
        "CREATE TABLE team_flex_items (id integer PRIMARY KEY AUTOINCREMENT, "
        "member_id integer NOT NULL, content text NOT NULL, "
        "sort_order integer NOT NULL DEFAULT(0))"
    )


def test_team_page_500s_when_team_tables_are_missing(client, database):
    """The database fixture builds no team_* tables, so require_team_schema raises."""
    resp = client.get("/team")
    assert resp.status_code == 500


def test_team_page_nests_flex_items_under_their_member(client, database):
    _create_team_schema(database)
    database.execute(
        "INSERT INTO team_sections (id, name, slug, sort_order) VALUES (1, 'Coaches', 'coaches', 0)"
    )
    database.execute(
        "INSERT INTO team_members (id, section_id, display_name, sort_order) "
        "VALUES (7, 1, 'Ada Lovelace', 0)"
    )
    database.execute(
        "INSERT INTO team_flex_items (member_id, content, sort_order) VALUES (7, ?, 0)",
        "Loves analytical engines",
    )
    database.execute(
        "INSERT INTO team_flex_items (member_id, content, sort_order) VALUES (7, ?, 1)",
        "Writes the first program",
    )

    body = client.get("/team").data.decode()
    assert "Coaches" in body
    assert "Ada Lovelace" in body
    assert "Loves analytical engines" in body
    assert "Writes the first program" in body


# ---------------------------------------------------------------------------
# /organizations/create
# ---------------------------------------------------------------------------


def test_create_organization_requires_admin_permissions(client, env):
    assert client.get("/organizations/create").status_code == 302  # anonymous
    login(client, "normal")
    resp = client.get("/organizations/create")
    assert resp.status_code == 302
    assert resp.headers["Location"] == "/"


def test_create_organization_get_renders_form(client, env):
    login(client)
    resp = client.get("/organizations/create")
    assert resp.status_code == 200
    assert b"name" in resp.data.lower()


@pytest.mark.parametrize(
    "form",
    [
        {"owner": "1", "description_md": "About us"},  # no name
        {"name": "Club", "description_md": "About us"},  # no owner
        {"name": "Club", "owner": "1"},  # no description
    ],
)
def test_create_organization_rejects_missing_required_fields(client, database, env, form):
    login(client)
    resp = client.post("/organizations/create", data=form)
    assert resp.status_code == 400
    assert b"You have not entered all required fields." in resp.data
    assert database.execute("SELECT * FROM organizations") == []


@pytest.mark.parametrize(
    "password,confirmation,message",
    [
        ("short", "short", b"Password must be at least 8 characters long."),
        ("12345678", "12345678", b"Please choose a password better than that."),
        ("longenoughpw", "different-pw", b"Passwords do not match."),
    ],
)
def test_create_private_organization_password_rules(
    client, database, env, password, confirmation, message
):
    login(client)
    resp = client.post(
        "/organizations/create",
        data={
            "name": "Secret Club",
            "owner": "1",
            "description_md": "md",
            "description_html": "<p>md</p>",
            "private_org": "on",
            "password": password,
            "password_confirmation": confirmation,
        },
    )
    assert resp.status_code == 400
    assert message in resp.data
    assert database.execute("SELECT * FROM organizations") == []


def test_create_private_organization_persists_row_membership_and_files(
    client, database, env
):
    login(client)
    resp = client.post(
        "/organizations/create",
        data={
            "name": "Secret Club",
            "owner": "2",
            "description_md": "Line one\r\nLine two",
            "description_html": "<p>Hi</p><script>alert(1)</script>",
            "private_org": "on",
            "password": "correct horse",
            "password_confirmation": "correct horse",
        },
    )
    assert resp.status_code == 302
    assert resp.headers["Location"] == "/organizations"

    org = database.execute("SELECT * FROM organizations WHERE name='Secret Club'")[0]
    assert org["private"] == 1
    assert org["owner_id"] == 2
    assert check_password_hash(org["join_code"], "correct horse")

    members = database.execute(
        "SELECT * FROM organization_members WHERE org_id=?", org["id"]
    )
    assert len(members) == 1
    assert members[0]["user_id"] == 2 and members[0]["admin"] == 1

    base = Path(env) / "metadata" / "organizations"
    assert (base / f"{org['id']}.md").read_text() == "Line one\nLine two"
    html = (base / f"{org['id']}.html").read_text()
    assert "<p>Hi</p>" in html
    assert "<script>" not in html  # sanitize_html stripped it


def test_create_public_organization_stores_no_join_code(client, database, env):
    login(client)
    resp = client.post(
        "/organizations/create",
        data={
            "name": "Open Club",
            "owner": "1",
            "description_md": "md",
            "description_html": "<p>md</p>",
        },
    )
    assert resp.status_code == 302
    org = database.execute("SELECT * FROM organizations WHERE name='Open Club'")[0]
    assert org["private"] == 0
    assert org["join_code"] is None


# ---------------------------------------------------------------------------
# /courses/create
# ---------------------------------------------------------------------------


def course_form(**overrides):
    form = {
        "id": "algebra-1",
        "name": "Algebra I",
        "summary_md": "Summary\r\ntext",
        "summary_html": "<p>Summary</p>",
        "description_md": "Description\r\ntext",
        "description_html": "<p>Description</p>",
    }
    form.update(overrides)
    return form


def call_create_course(
    method="POST",
    form=None,
    perms=(USER_PERM["CONTENT_MANAGER"],),
    user_id=2,
    username="content",
):
    """Invoke application.create_course directly.

    ``/courses/create`` is registered twice: views/course.py's blueprint claims
    the rule first (blueprints are registered near the top of application.py),
    so the module-level ``create_course`` endpoint below it is never dispatched
    by the URL map. Driving it through the test client therefore exercises the
    blueprint copy instead, so this calls the shadowed view function itself --
    decorator included -- inside a real request context.
    """
    flashes = []

    def record(sender, message, category, **extra):
        flashes.append(message)

    message_flashed.connect(record, app)
    try:
        with app.test_request_context("/courses/create", method=method, data=form or {}):
            if user_id is not None:
                session["user_id"] = user_id
                session["username"] = username
                session["perms"] = set(perms)
            response = app.make_response(app.view_functions["create_course"]())
    finally:
        message_flashed.disconnect(record, app)
    return response, flashes


def test_create_course_redirects_users_without_content_permissions(env):
    anonymous, _ = call_create_course(method="GET", user_id=None)
    assert anonymous.status_code == 302
    assert anonymous.headers["Location"].startswith("/login-required")

    unprivileged, _ = call_create_course(method="GET", perms=())
    assert unprivileged.status_code == 302
    assert unprivileged.headers["Location"] == "/"


def test_create_course_get_renders_form(env):
    response, _ = call_create_course(method="GET")
    assert response.status_code == 200
    assert b"<form" in response.data.lower()


@pytest.mark.parametrize(
    "missing",
    [
        "id",
        "name",
        "summary_md",
        "summary_html",
        "description_md",
        "description_html",
    ],
)
def test_create_course_rejects_missing_fields(database, env, missing):
    response, flashes = call_create_course(form=course_form(**{missing: ""}))
    assert response.status_code == 400
    assert "You have not entered all required fields" in flashes
    assert database.execute("SELECT * FROM courses") == []


def test_create_course_rejects_invalid_id(database, env):
    response, flashes = call_create_course(form=course_form(id="not a valid/id"))
    assert response.status_code == 400
    assert "Invalid course ID" in flashes
    assert database.execute("SELECT * FROM courses") == []
    assert not (Path(env) / "metadata" / "courses" / "not a valid").exists()


def test_create_course_writes_row_and_metadata_files(database, env):
    response, flashes = call_create_course(form=course_form(public="on"))
    assert response.status_code == 302
    assert response.headers["Location"] == "/course/algebra-1"
    assert "Course successfully created" in flashes

    course = database.execute("SELECT * FROM courses WHERE id='algebra-1'")[0]
    assert course["name"] == "Algebra I"
    assert course["public"] == 1

    folder = Path(env) / "metadata" / "courses" / "algebra-1"
    assert (folder / "summary.md").read_text() == "Summary\ntext"
    assert (folder / "summary.html").read_text() == "<p>Summary</p>"
    assert (folder / "description.md").read_text() == "Description\ntext"
    assert (folder / "description.html").read_text() == "<p>Description</p>"


def test_create_course_sanitizes_submitted_html(database, env):
    response, _ = call_create_course(
        form=course_form(summary_html="<p>Safe</p><script>alert(1)</script>")
    )
    assert response.status_code == 302
    summary = (
        Path(env) / "metadata" / "courses" / "algebra-1" / "summary.html"
    ).read_text()
    assert "<p>Safe</p>" in summary
    assert "<script>" not in summary


def test_create_course_rejects_duplicate_id_or_name(database, env):
    assert call_create_course(form=course_form())[0].status_code == 302

    duplicate_id, flashes = call_create_course(form=course_form(name="Other name"))
    assert duplicate_id.status_code == 409
    assert "A course with this name or ID already exists" in flashes

    duplicate_name, _ = call_create_course(form=course_form(id="algebra-2"))
    assert duplicate_name.status_code == 409
    assert len(database.execute("SELECT * FROM courses")) == 1


# ---------------------------------------------------------------------------
# /courses/import
# ---------------------------------------------------------------------------


def valid_package(course_id="imported-course", name="Imported Course"):
    return {
        "schema_version": 1,
        "course": {
            "id": course_id,
            "name": name,
            "summary_md": "Summary\r\n",
            "summary_html": "<p>Summary</p>",
            "description_md": "Description\r\n",
            "description_html": "<p>Description</p>",
            "public": True,
        },
        "modules": [
            {
                "id": "module-1",
                "title": "Module",
                "order": 1,
                "lessons": [
                    {
                        "id": "lesson-1",
                        "title": "Lesson",
                        "order": 1,
                        "summary_md": "S",
                        "content_md": "C",
                        "resources": [{"title": "Resource", "type": "link"}],
                        "problem_sets": [
                            {
                                "id": "set-1",
                                "title": "Set",
                                "problems": [
                                    {
                                        "id": "p1",
                                        "title": "Problem",
                                        "prompt_md": "Prompt",
                                        "solution_md": "Solution",
                                        "difficulty": 1,
                                    }
                                ],
                            }
                        ],
                    }
                ],
            }
        ],
    }


def upload(payload_bytes, filename, **extra):
    data = {"package_file": (io.BytesIO(payload_bytes), filename)}
    data.update(extra)
    return data


def json_upload(payload, filename="curriculum.json", **extra):
    return upload(json.dumps(payload).encode(), filename, **extra)


def zip_upload(payload, inner_name="curriculum.json", filename="package.zip", **extra):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        zf.writestr(inner_name, json.dumps(payload))
    return upload(buffer.getvalue(), filename, **extra)


def post_import(client, data):
    return client.post("/courses/import", data=data, content_type="multipart/form-data")


def test_import_courses_requires_content_permissions(client, env):
    assert client.get("/courses/import").status_code == 302  # anonymous
    login(client, "normal")
    assert client.get("/courses/import").headers["Location"] == "/"


def test_import_courses_get_renders_form(client, env):
    login(client, "content")
    resp = client.get("/courses/import")
    assert resp.status_code == 200
    assert b"<form" in resp.data.lower()


def test_import_courses_without_a_file_is_rejected(client, database, env):
    login(client, "content")
    resp = post_import(client, {"overwrite": "on"})
    assert resp.status_code == 400
    assert b"Please upload a curriculum package" in resp.data
    assert database.execute("SELECT * FROM courses") == []


def test_import_courses_rejects_empty_filename(client, env):
    login(client, "content")
    resp = post_import(client, upload(b"{}", ""))
    assert resp.status_code == 400
    assert b"Please upload a curriculum package" in resp.data


def test_import_courses_rejects_unsupported_extension(client, database, env):
    login(client, "content")
    resp = post_import(client, upload(b"whatever", "curriculum.txt"))
    assert resp.status_code == 400
    assert b"Unsupported file type" in resp.data
    assert database.execute("SELECT * FROM courses") == []


def test_import_courses_from_json_creates_course_and_content_file(client, database, env):
    login(client, "content")
    resp = post_import(client, json_upload(valid_package()))
    assert resp.status_code == 302
    assert resp.headers["Location"] == "/courses"

    course = database.execute("SELECT * FROM courses WHERE id='imported-course'")[0]
    assert course["name"] == "Imported Course"
    assert course["public"] == 1

    folder = Path(env) / "metadata" / "courses" / "imported-course"
    assert (folder / "summary.md").read_text() == "Summary\n"
    assert (
        json.loads((folder / "content.json").read_text())["course"]["id"]
        == "imported-course"
    )


def test_import_courses_accepts_a_multi_course_payload(client, database, env):
    login(client, "content")
    payload = {
        "courses": [
            valid_package("course-a", "Course A"),
            valid_package("course-b", "Course B"),
        ]
    }
    resp = post_import(client, json_upload(payload))
    assert resp.status_code == 302
    ids = {row["id"] for row in database.execute("SELECT id FROM courses")}
    assert ids == {"course-a", "course-b"}


def test_import_courses_rejects_invalid_json(client, database, env):
    login(client, "content")
    resp = post_import(client, upload(b"{not json", "curriculum.json"))
    assert resp.status_code == 400
    assert b"Curriculum import failed" in resp.data
    assert database.execute("SELECT * FROM courses") == []


def test_import_courses_rejects_a_package_failing_validation(client, database, env):
    login(client, "content")
    package = valid_package()
    package["schema_version"] = 99
    resp = post_import(client, json_upload(package))
    assert resp.status_code == 400
    assert b"Unsupported schema_version" in resp.data
    assert database.execute("SELECT * FROM courses") == []


def test_import_courses_from_zip(client, database, env):
    login(client, "content")
    resp = post_import(client, zip_upload(valid_package("zipped", "Zipped Course")))
    assert resp.status_code == 302
    assert resp.headers["Location"] == "/courses"
    assert (
        database.execute("SELECT name FROM courses WHERE id='zipped'")[0]["name"]
        == "Zipped Course"
    )


def test_import_courses_zip_without_curriculum_json_is_rejected(client, database, env):
    login(client, "content")
    resp = post_import(client, zip_upload(valid_package(), inner_name="other.json"))
    assert resp.status_code == 400
    assert b"ZIP must include curriculum.json" in resp.data
    assert database.execute("SELECT * FROM courses") == []


def test_import_courses_rejects_a_corrupt_zip(client, database, env):
    login(client, "content")
    resp = post_import(client, upload(b"definitely not a zip", "package.zip"))
    assert resp.status_code == 400
    assert b"Curriculum import failed" in resp.data
    assert database.execute("SELECT * FROM courses") == []


def test_import_courses_needs_overwrite_to_replace_an_existing_course(
    client, database, env
):
    login(client, "content")
    assert post_import(client, json_upload(valid_package())).status_code == 302

    again = post_import(client, json_upload(valid_package()))
    assert again.status_code == 400
    assert b"Course already exists" in again.data

    renamed = valid_package()
    renamed["course"]["name"] = "Renamed Course"
    forced = post_import(client, json_upload(renamed, overwrite="on"))
    assert forced.status_code == 302
    assert (
        database.execute("SELECT name FROM courses WHERE id='imported-course'")[0]["name"]
        == "Renamed Course"
    )
