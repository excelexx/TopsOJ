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
