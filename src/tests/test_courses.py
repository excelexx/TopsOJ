"""Courses: viewing, enrollment, and progress tracking.

Course content lives in metadata/courses/<id>/structure.json (the editor's
authoritative model); per-user enrollment/progress live in DB tables. These
tests cover the end-to-end student flow that was previously missing entirely
(and the view layer that previously 500'd by querying non-existent columns).
"""
import json
import os
import shutil

import pytest
from views import course as course_view

PW_HASH = ("pbkdf2:sha256:150000$XoLKRd3I$2dbdacb6a37de2168298e419c6c54e768d2"
           "42aee475aadf1fa9e6c30aa02997f")  # 'CTFOJadmin'

COURSE_ID = "algebra101"
COURSE_DIR = os.path.join("metadata", "courses", COURSE_ID)


@pytest.fixture
def course(database):
    database.execute(
        "INSERT INTO courses (id, name, public, date_created) "
        "VALUES (?, 'Algebra 101', 1, datetime('now'))", COURSE_ID)
    os.makedirs(COURSE_DIR, exist_ok=True)
    structure = {"modules": [
        {"id": "m1", "title": "Basics", "order": 1, "published": True, "lessons": [
            {"id": "l1", "title": "Intro", "order": 1, "published": True,
             "content_html": "<p>Welcome</p>", "content_md": "Welcome",
             "resources": [{"label": "Docs", "url": "https://example.com"}]},
            {"id": "l2", "title": "Equations", "order": 2, "published": True,
             "content_html": "<p>Solve</p>", "content_md": "Solve", "resources": []},
        ]},
        {"id": "m2", "title": "Hidden", "order": 2, "published": False, "lessons": [
            {"id": "l3", "title": "Secret", "order": 1, "published": False,
             "content_html": "", "content_md": "", "resources": []},
        ]},
    ]}
    with open(os.path.join(COURSE_DIR, "structure.json"), "w") as f:
        json.dump(structure, f)
    yield
    shutil.rmtree(COURSE_DIR, ignore_errors=True)


def _login(client, database, uid=1, name="stu"):
    database.execute(
        "INSERT INTO users (id, username, password, email, verified) "
        "VALUES (?, ?, ?, ?, 1)", uid, name, PW_HASH, f"{name}@e.com")
    client.post('/login', data={'username': name, 'password': 'CTFOJadmin'})


def test_landing_renders_published_content_only(client, database, course):
    body = client.get(f"/course/{COURSE_ID}").data.decode()
    assert "Algebra 101" in body
    assert "Intro" in body and "Equations" in body
    # Unpublished module/lesson hidden from anonymous visitors.
    assert "Secret" not in body
    # Anonymous users are prompted to log in to enroll.
    assert "Log in" in body


def test_lesson_page_renders_content_and_resources(client, database, course):
    body = client.get(f"/course/{COURSE_ID}/lesson/l1").data.decode()
    assert "<p>Welcome</p>" in body
    assert "Docs" in body  # resource label mapped to title


def test_hidden_lesson_404_for_anonymous(client, database, course):
    assert client.get(f"/course/{COURSE_ID}/lesson/l3").status_code == 404


def test_enroll_then_progress_tracks(client, database, course):
    _login(client, database)
    # Enroll
    resp = client.post(f"/course/{COURSE_ID}/enroll")
    assert resp.status_code == 302
    assert database.execute(
        "SELECT COUNT(*) AS c FROM course_enrollments WHERE course_id=? AND user_id=1",
        COURSE_ID)[0]["c"] == 1

    # Landing now shows the progress bar at 0%
    body = client.get(f"/course/{COURSE_ID}").data.decode()
    assert "Your progress" in body
    assert "0 / 2 lessons" in body

    # Complete lesson 1 -> redirected to lesson 2, progress 50%
    resp = client.post(f"/course/{COURSE_ID}/lesson/l1/complete")
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/course/algebra101/lesson/l2")
    body = client.get(f"/course/{COURSE_ID}").data.decode()
    assert "1 / 2 lessons" in body

    # Complete lesson 2 -> end of course, progress 100%
    resp = client.post(f"/course/{COURSE_ID}/lesson/l2/complete")
    assert resp.headers["Location"].endswith("/course/algebra101")
    body = client.get(f"/course/{COURSE_ID}").data.decode()
    assert "2 / 2 lessons" in body
    assert "Review course" in body  # done -> button label flips


def test_continue_jumps_to_first_incomplete_lesson(client, database, course):
    _login(client, database)
    client.post(f"/course/{COURSE_ID}/enroll")
    client.post(f"/course/{COURSE_ID}/lesson/l1/complete")
    # l1 done, so continue should jump to l2
    resp = client.post(f"/course/{COURSE_ID}/continue")
    assert resp.headers["Location"].endswith("/course/algebra101/lesson/l2")


def test_my_courses_lists_enrollment_with_progress(client, database, course):
    _login(client, database)
    client.post(f"/course/{COURSE_ID}/enroll")
    client.post(f"/course/{COURSE_ID}/lesson/l1/complete")
    body = client.get("/my-courses").data.decode()
    assert "Algebra 101" in body
    assert "50%" in body


def test_completing_lesson_does_not_downgrade_on_revisit(client, database, course):
    _login(client, database)
    client.post(f"/course/{COURSE_ID}/enroll")
    client.post(f"/course/{COURSE_ID}/lesson/l1/complete")
    # Revisit l1 (GET marks in_progress) — must stay completed.
    client.get(f"/course/{COURSE_ID}/lesson/l1")
    rows = database.execute(
        "SELECT status FROM course_progress WHERE course_id=? AND user_id=1 AND lesson_id='l1'",
        COURSE_ID)
    assert rows[0]["status"] == "completed"


def test_enroll_requires_login(client, database, course):
    resp = client.post(f"/course/{COURSE_ID}/enroll")
    assert resp.status_code in (302, 401)  # redirected to login


def _login_admin(client, database):
    database.execute(
        "INSERT INTO users (id, username, password, email, verified, admin) "
        "VALUES (9, 'boss', ?, 'boss@e.com', 1, 1)", PW_HASH)
    database.execute("INSERT INTO user_perms (user_id, perm_id) VALUES (9, 1)")
    client.post('/login', data={'username': 'boss', 'password': 'CTFOJadmin'})


def test_create_course_inserts_and_redirects_to_edit(client, database):
    _login_admin(client, database)
    resp = client.post("/courses/create", data={
        "id": "newcourse", "name": "Brand New", "public": "on",
        "description_md": "intro", "description_html": "<p>intro</p>",
        "summary_md": "sum", "summary_html": "<p>sum</p>",
    })
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/course/newcourse/edit")
    row = database.execute("SELECT * FROM courses WHERE id='newcourse'")[0]
    assert row["name"] == "Brand New"
    assert row["public"] == 1
    assert "intro" in row["description_html"]
    try:
        os.remove(os.path.join("metadata", "courses", "newcourse", "structure.json"))
        os.rmdir(os.path.join("metadata", "courses", "newcourse"))
    except OSError:
        pass


def test_course_html_is_sanitized_on_write_and_legacy_render(client, database):
    _login_admin(client, database)
    payload = '<img src=x onerror="alert(1)"><script>alert(2)</script>'
    resp = client.post("/courses/create", data={
        "id": "safe-course", "name": "Safe", "public": "on",
        "summary_md": payload,
    })
    assert resp.status_code == 302
    stored = database.execute(
        "SELECT summary FROM courses WHERE id='safe-course'")[0]["summary"]
    assert "<script" not in stored and "onerror" not in stored

    database.execute(
        "UPDATE courses SET summary=? WHERE id='safe-course'", payload)
    body = client.get("/courses").data.decode()
    assert '<script>alert(2)</script>' not in body and "onerror" not in body

    shutil.rmtree(os.path.join("metadata", "courses", "safe-course"),
                  ignore_errors=True)


def test_lesson_html_is_sanitized_on_write_and_legacy_render(client, database, course):
    _login_admin(client, database)
    payload = '<p onclick="alert(1)">Lesson</p><script>alert(2)</script>'
    resp = client.put(
        f"/course/{COURSE_ID}/modules/m1/lessons/l1",
        json={"content_html": payload})
    assert resp.status_code == 200
    assert "onclick" not in resp.get_json()["data"]["lesson"]["content_html"]

    # A malicious legacy JSON file is also cleaned before trusted rendering.
    path = os.path.join(COURSE_DIR, "structure.json")
    with open(path, encoding="utf-8") as handle:
        structure = json.load(handle)
    structure["modules"][0]["lessons"][0]["content_html"] = payload
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(structure, handle)
    body = client.get(f"/course/{COURSE_ID}/lesson/l1").data.decode()
    assert '<script>alert(2)</script>' not in body and "onclick" not in body


def test_create_course_rejects_bad_id(client, database):
    _login_admin(client, database)
    resp = client.post("/courses/create", data={"id": "bad id!", "name": "X"})
    assert resp.status_code == 400
    assert database.execute("SELECT COUNT(*) AS c FROM courses WHERE name='X'")[0]["c"] == 0


def test_create_course_requires_permission(client, database):
    database.execute(
        "INSERT INTO users (id, username, password, email, verified) "
        "VALUES (5, 'plain', ?, 'p@e.com', 1)", PW_HASH)
    client.post('/login', data={'username': 'plain', 'password': 'CTFOJadmin'})
    resp = client.post("/courses/create", data={"id": "x", "name": "X"})
    assert resp.status_code in (302, 403)  # perm_required blocks
    assert database.execute("SELECT COUNT(*) AS c FROM courses WHERE id='x'")[0]["c"] == 0


def test_create_button_shown_to_admin_only(client, database):
    # Anonymous: no create button
    assert "/courses/create" not in client.get("/courses").data.decode()
    _login_admin(client, database)
    assert "/courses/create" in client.get("/courses").data.decode()


def test_courses_list_shows_enrolled_progress(client, database, course):
    _login(client, database)
    client.post(f"/course/{COURSE_ID}/enroll")
    client.post(f"/course/{COURSE_ID}/lesson/l1/complete")
    body = client.get("/courses").data.decode()
    assert "Enrolled" in body
    # 1 of 2 lessons complete -> 50% bar on the card.
    assert "width: 50%" in body


def test_lesson_practice_problems_render_with_solved_status(client, database, course):
    # Attach two problems to lesson l1 via the structure file.
    database.execute(
        "INSERT INTO problems (id, name, point_value, category, flag, draft, private) "
        "VALUES ('cp1', 'Course Prob 1', 4, 'algebra', 'f', 0, 0)")
    database.execute(
        "INSERT INTO problems (id, name, point_value, category, flag, draft, private) "
        "VALUES ('cp2', 'Course Prob 2', 6, 'algebra', 'f', 0, 0)")
    path = os.path.join(COURSE_DIR, "structure.json")
    with open(path) as f:
        struct = json.load(f)
    struct["modules"][0]["lessons"][0]["problems"] = ["cp1", "cp2"]
    with open(path, "w") as f:
        json.dump(struct, f)

    _login(client, database)
    database.execute("INSERT INTO problem_solved (user_id, problem_id) VALUES (1, 'cp1')")
    body = client.get(f"/course/{COURSE_ID}/lesson/l1").data.decode()
    assert "Practice problems" in body
    assert "Course Prob 1" in body and "Course Prob 2" in body
    assert "4 pts" in body and "6 pts" in body


def test_update_lesson_filters_unknown_problem_ids(client, database, course):
    database.execute(
        "INSERT INTO problems (id, name, point_value, flag, draft, private) "
        "VALUES ('real', 'Real', 5, 'f', 0, 0)")
    _login_admin(client, database)
    resp = client.put(
        f"/course/{COURSE_ID}/modules/m1/lessons/l1",
        json={"problems": ["real", "ghost", "real"]})
    assert resp.status_code == 200
    # Only the existing id survives, de-duplicated.
    assert resp.get_json()["data"]["lesson"]["problems"] == ["real"]


def test_course_helper_edge_cases(tmp_path, monkeypatch):
    monkeypatch.setattr(course_view, "check_perm", lambda perms: True)
    assert course_view._course_is_visible({"public": 0}) is True
    assert course_view._course_card_summary({}) is None
    assert "&lt;b&gt;" in str(course_view._course_card_summary({"short_description": "<b>x</b>"}))
    assert course_view._map_resources([{"url": "u"}, {"label": "x"}]) == [
        {"title": "Resource", "url": "u"}
    ]
    assert course_view._coerce_bool(True) is True
    assert course_view._coerce_bool(None) is False
    assert course_view._coerce_bool("YES") is True
    assert course_view._find_module({"modules": []}, "x") is None
    assert course_view._find_lesson({"lessons": []}, "x") is None

    monkeypatch.setattr(course_view, "COURSE_METADATA_ROOT", tmp_path)
    assert course_view._load_structure("new") == {"modules": []}
    assert (tmp_path / "new" / "structure.json").exists()
    class FakeDB:
        def execute(self, *args, **kwargs):
            return [{"public": 1, "summary": "<script>x</script>ok", "description_html": "<b>d</b>"}]
    monkeypatch.setattr(course_view, "db", FakeDB())
    visible = course_view._get_visible_course("x")
    assert "script" not in visible["summary"] and "<b>d</b>" in visible["description_html"]


def test_create_course_form_errors_and_get(client, database):
    _login_admin(client, database)
    assert client.get("/courses/create").status_code == 200
    assert client.post("/courses/create", data={}).status_code == 400
    database.execute(
        "INSERT INTO courses (id, name, public, date_created) VALUES ('dup', 'D', 1, datetime('now'))"
    )
    assert client.post("/courses/create", data={"id": "dup", "name": "D"}).status_code == 400


def test_private_course_and_missing_course_visibility(client, database, course):
    database.execute("UPDATE courses SET public=0 WHERE id=?", COURSE_ID)
    assert client.get(f"/course/{COURSE_ID}").status_code == 404
    assert client.get("/course/missing").status_code == 404
    _login_admin(client, database)
    assert client.get(f"/course/{COURSE_ID}").status_code == 200


def test_course_editor_full_mutation_flow(client, database, course):
    _login_admin(client, database)
    assert client.get(f"/course/{COURSE_ID}/edit").status_code == 200
    assert client.get("/course/missing/edit").status_code == 302

    response = client.put(f"/course/{COURSE_ID}/status", json={"public": "false"})
    assert response.status_code == 200

    edit = f"/course/{COURSE_ID}/edit"
    assert client.post(f"/course/{COURSE_ID}/modules", data={}).headers["Location"].endswith(edit)
    assert client.post(f"/course/{COURSE_ID}/modules", data={"module_id": "bad id", "title": "X"}).status_code == 302
    assert client.post(f"/course/{COURSE_ID}/modules", data={"module_id": "m1", "title": "X"}).status_code == 302
    assert client.post(f"/course/{COURSE_ID}/modules", data={"module_id": "m3", "title": "Third"}).status_code == 302

    module_url = f"/course/{COURSE_ID}/modules/m3"
    assert client.put(f"/course/{COURSE_ID}/modules/nope", json={}).status_code == 404
    assert client.put(module_url, json={"order": "bad"}).status_code == 400
    assert client.put(module_url, json={"title": "Three", "order": "3", "published": "on"}).status_code == 200
    lessons_url = f"{module_url}/lessons"
    assert client.post(lessons_url, data={}).status_code == 302
    assert client.post(lessons_url, data={"lesson_id": "bad id", "title": "X"}).status_code == 302
    assert client.post(f"/course/{COURSE_ID}/modules/nope/lessons", data={"lesson_id": "l", "title": "X"}).status_code == 302
    assert client.post(lessons_url, data={"lesson_id": "l4", "title": "Four"}).status_code == 302
    assert client.post(lessons_url, data={"lesson_id": "l4", "title": "Four"}).status_code == 302
    lesson_url = f"{lessons_url}/l4"
    assert client.put(f"/course/{COURSE_ID}/modules/nope/lessons/l4", json={}).status_code == 404
    assert client.put(f"{lessons_url}/nope", json={}).status_code == 404
    assert client.put(lesson_url, json={"order": "bad"}).status_code == 400
    assert client.put(lesson_url, json={"resources": "{"}).status_code == 400
    assert client.put(lesson_url, json={"resources": {"x": 1}}).status_code == 400
    assert client.put(lesson_url, json={"problems": {"x": 1}}).status_code == 400
    assert client.put(lesson_url, json={
        "title": "Lesson Four", "order": "4", "published": "yes",
        "content_md": "a\r\nb", "content_html": "<p>safe</p>",
        "resources": '[{"label":" Docs ","url":" /docs "},{"label":"","url":"x"}]',
        "problems": "missing-one, missing-two",
    }).status_code == 200


def test_student_course_error_and_auto_enrollment_paths(client, database, course):
    _login(client, database)
    assert client.get("/course/missing/lesson/l1").status_code == 404
    assert client.post("/course/missing/enroll").status_code == 404
    assert client.post("/course/missing/lesson/l1/complete").status_code == 404
    assert client.get("/course/missing/continue").status_code == 404

    # Viewing after enrollment marks a not-yet-completed lesson in progress.
    client.post(f"/course/{COURSE_ID}/enroll")
    assert client.get(f"/course/{COURSE_ID}/lesson/l1").status_code == 200
    client.post(f"/course/{COURSE_ID}/unenroll")

    # Completing or continuing automatically enrolls a signed-in student.
    assert client.post(f"/course/{COURSE_ID}/lesson/nope/complete").status_code == 404
    client.post(f"/course/{COURSE_ID}/lesson/l1/complete")
    client.post(f"/course/{COURSE_ID}/unenroll")
    assert client.get(f"/course/{COURSE_ID}/continue").status_code == 302

    # Missing authored problem ids are silently omitted.
    assert course_view._lesson_problems(["does-not-exist"], 1) == []


def test_continue_empty_course(client, database, course):
    _login(client, database)
    path = os.path.join(COURSE_DIR, "structure.json")
    with open(path, "w", encoding="utf-8") as handle:
        json.dump({"modules": []}, handle)
    response = client.get(f"/course/{COURSE_ID}/continue")
    assert response.status_code == 302
    assert response.headers["Location"].endswith(f"/course/{COURSE_ID}")
