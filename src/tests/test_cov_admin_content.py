"""Behavioural coverage for the content/administration half of ``views.admin``.

Covers the admin console button logic, the problem-todo queue, the global
submission log and its filters, the user search, the issue-report triage
endpoint, the announcement create/edit/delete validation paths, the homepage
editor + preview fallbacks, and the TopsOJ Year in Review release toggle.

Every test asserts on observable behaviour: status codes, redirect targets,
rendered page content, JSON payloads, or the on-disk/database state the route
is supposed to change.
"""

import json
import os

from helpers import USER_PERM

# 'CTFOJadmin', pre-hashed so login stays cheap (same constant the other
# suites use).
PW = "CTFOJadmin"
PW_HASH = (
    "pbkdf2:sha256:150000$XoLKRd3I$2dbdacb6a37de2168298e419c6c54e768d2"
    "42aee475aadf1fa9e6c30aa02997f"
)


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _add_user(database, uid, username, perms=(), **cols):
    cols.setdefault("verified", 1)
    columns = ", ".join(cols)
    holes = ", ".join("?" for _ in cols)
    database.execute(
        f"INSERT INTO users (id, username, password, email, {columns}) "
        f"VALUES (?, ?, ?, ?, {holes})",
        uid,
        username,
        PW_HASH,
        f"{username}@example.com",
        *list(cols.values()),
    )
    for perm in perms:
        database.execute(
            "INSERT INTO user_perms (user_id, perm_id) VALUES (?, ?)",
            uid,
            USER_PERM[perm],
        )


def _login(client, username):
    resp = client.post("/login", data={"username": username, "password": PW})
    assert resp.status_code == 302, "login failed for " + username
    return resp


def _login_admin(client, database, uid=1, username="admin", perms=("ADMIN",)):
    _add_user(database, uid, username, perms=perms, admin=1)
    _login(client, username)


# ---------------------------------------------------------------------------
# /admin/console -- tournament button label
# ---------------------------------------------------------------------------


def test_console_offers_tournament_creation_when_none_exist(client, database):
    _login_admin(client, database)

    resp = client.get("/admin/console")

    assert resp.status_code == 200
    assert b">Create Tournament<" in resp.data
    assert b">Edit Tournament<" not in resp.data


def test_console_offers_editing_while_a_tournament_is_running(client, database):
    _login_admin(client, database)
    # status 0 == currently running.
    database.execute(
        "INSERT INTO tournaments (id, name, status, score) VALUES (1, 'Live', 0, 0)"
    )

    resp = client.get("/admin/console")

    assert resp.status_code == 200
    assert b">Edit Tournament<" in resp.data
    assert b">Create Tournament<" not in resp.data


def test_console_offers_editing_when_a_tournament_is_pending(client, database):
    """No running tournament, but one that has not started yet -> edit it."""
    _login_admin(client, database)
    # status 2 == created but not started.
    database.execute(
        "INSERT INTO tournaments (id, name, status, score) VALUES (1, 'Soon', 2, 0)"
    )
    database.execute(
        "INSERT INTO tournaments (id, name, status, score) VALUES (2, 'Later', 2, 0)"
    )

    resp = client.get("/admin/console")

    assert resp.status_code == 200
    assert b">Edit Tournament<" in resp.data
    assert b">Create Tournament<" not in resp.data


def test_console_reflects_wrapped_release_state(client, database, tmp_path, monkeypatch):
    # The Wrapped control room is only rendered for super-admins.
    _login_admin(client, database, username="root", perms=("SUPERADMIN",))
    release_file = tmp_path / "release" / "wrapped.txt"
    monkeypatch.setitem(
        client.application.config, "ANNUAL_REPORT_RELEASE_FILE", str(release_file)
    )

    resp = client.get("/admin/console")
    assert b"Release TopsOJ Year in Review" in resp.data

    release_file.parent.mkdir(parents=True, exist_ok=True)
    release_file.write_text("2026-01-01T00:00:00")

    resp = client.get("/admin/console")
    assert b"Hide TopsOJ Year in Review" in resp.data


# ---------------------------------------------------------------------------
# /admin/problemtodo and /admin/addtodo
# ---------------------------------------------------------------------------


def _add_todo_rows(database, rows):
    for pid, name in rows:
        database.execute("INSERT INTO problem_todo (id, name) VALUES (?, ?)", pid, name)


def test_problem_todo_lists_every_queued_problem(client, database):
    _login_admin(client, database)
    _add_todo_rows(
        database, [("amc-2020-p1", "Counting Coins"), ("aime-2019-p5", "Lattice Walks")]
    )

    resp = client.get("/admin/problemtodo")

    assert resp.status_code == 200
    assert b"amc-2020-p1" in resp.data
    assert b"Counting Coins" in resp.data
    assert b"aime-2019-p5" in resp.data
    # 2 rows -> int(2/50) == 0 pages of overflow.
    assert b'data-pages="0"' in resp.data


def test_problem_todo_keyword_filter_narrows_the_queue(client, database):
    _login_admin(client, database)
    _add_todo_rows(
        database, [("amc-2020-p1", "Counting Coins"), ("aime-2019-p5", "Lattice Walks")]
    )

    resp = client.get("/admin/problemtodo?keywords=lattice")

    assert resp.status_code == 200
    assert b"aime-2019-p5" in resp.data
    assert b"amc-2020-p1" not in resp.data
    # The search term is echoed back into the form.
    assert b"lattice" in resp.data


def test_problem_todo_keyword_with_colon_is_not_read_as_a_bind_param(client, database):
    """A ':' in the search string must not be re-parsed as a bind parameter."""
    _login_admin(client, database)
    _add_todo_rows(database, [("misc", "ratio a:b problem")])

    resp = client.get("/admin/problemtodo?keywords=a:b")

    assert resp.status_code == 200
    assert b"ratio a:b problem" in resp.data


def test_problem_todo_empty_result_redirects_with_a_warning(client, database):
    _login_admin(client, database)
    _add_todo_rows(database, [("amc-2020-p1", "Counting Coins")])

    resp = client.get("/admin/problemtodo?keywords=nothingmatchesthis")

    # Redirects back to the unfiltered queue rather than rendering an empty
    # table. Not followed: the queue itself would be non-empty, but the flash
    # is what proves which branch ran.
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/admin/problemtodo")
    with client.session_transaction() as sess:
        assert any("No such problems exist." in msg for _, msg in sess["_flashes"])


def test_add_todo_page_renders_the_import_form(client, database):
    _login_admin(client, database)

    resp = client.get("/admin/addtodo")

    assert resp.status_code == 200
    assert b"Add Problem Todo" in resp.data
    assert b"/admin/problemtodo" in resp.data


def test_problem_todo_requires_permissions(client, database):
    _add_user(database, 5, "plain")
    _login(client, "plain")

    resp = client.get("/admin/problemtodo")

    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/")


# ---------------------------------------------------------------------------
# /admin/submissions
# ---------------------------------------------------------------------------


def _add_submission(database, sid, uid, pid, correct, contest_id=None):
    database.execute(
        (
            "INSERT INTO submissions (id, user_id, problem_id, contest_id, correct) "
            "VALUES (?, ?, ?, ?, ?)"
        ),
        sid,
        uid,
        pid,
        contest_id,
        correct,
    )


def test_admin_submissions_lists_everything_by_default(client, database):
    _login_admin(client, database)
    _add_user(database, 2, "alice")
    _add_user(database, 3, "bob")
    _add_submission(database, 1, 2, "prob-a", 1)
    _add_submission(database, 2, 3, "prob-b", 0)

    resp = client.get("/admin/submissions")

    assert resp.status_code == 200
    assert b"prob-a" in resp.data
    assert b"prob-b" in resp.data


def test_admin_submissions_filters_by_username_problem_and_verdict(client, database):
    _login_admin(client, database)
    _add_user(database, 2, "alice")
    _add_user(database, 3, "bob")
    _add_submission(database, 1, 2, "prob-a", 1)
    _add_submission(database, 2, 2, "prob-a", 0)
    _add_submission(database, 3, 3, "prob-b", 1)

    resp = client.get("/admin/submissions?username=alice&problem_id=prob-a&correct=AC")

    assert resp.status_code == 200
    body = resp.data.decode()
    # Only submission #1 (alice, prob-a, accepted) survives all three filters.
    assert ">1<" in body
    assert "bob" not in body
    assert "prob-b" not in body


def test_admin_submissions_wrong_verdict_filter_excludes_accepted(client, database):
    _login_admin(client, database)
    _add_user(database, 2, "alice")
    _add_submission(database, 1, 2, "accepted-prob", 1)
    _add_submission(database, 2, 2, "rejected-prob", 0)

    resp = client.get("/admin/submissions?correct=WA")

    assert resp.status_code == 200
    assert b"rejected-prob" in resp.data
    assert b"accepted-prob" not in resp.data


def test_admin_submissions_filters_by_contest_for_content_managers(client, database):
    _login_admin(client, database, perms=("ADMIN",))
    _add_user(database, 2, "alice")
    _add_submission(database, 1, 2, "in-contest", 1, contest_id="cA")
    _add_submission(database, 2, 2, "other-contest", 1, contest_id="cB")
    _add_submission(database, 3, 2, "practice-only", 1)

    resp = client.get("/admin/submissions?contest_id=cA")

    assert resp.status_code == 200
    assert b"in-contest" in resp.data
    assert b"other-contest" not in resp.data
    assert b"practice-only" not in resp.data


def test_admin_submissions_none_contest_selects_practice_submissions(client, database):
    _login_admin(client, database)
    _add_user(database, 2, "alice")
    _add_submission(database, 1, 2, "in-contest", 1, contest_id="cA")
    _add_submission(database, 2, 2, "practice-only", 1)

    resp = client.get("/admin/submissions?contest_id=None")

    assert resp.status_code == 200
    assert b"practice-only" in resp.data
    assert b"in-contest" not in resp.data


def test_admin_submissions_problem_manager_cannot_see_contest_submissions(
    client, database
):
    """A PROBLEM_MANAGER lacks contest visibility, so any contest_id filter is
    forced to 'contest_id IS NULL'."""
    _add_user(database, 1, "pm", perms=("PROBLEM_MANAGER",))
    _login(client, "pm")
    _add_user(database, 2, "alice")
    _add_submission(database, 1, 2, "in-contest", 1, contest_id="cA")
    _add_submission(database, 2, 2, "practice-only", 1)

    resp = client.get("/admin/submissions?contest_id=cA")

    assert resp.status_code == 200
    assert b"practice-only" in resp.data
    assert b"in-contest" not in resp.data


def test_admin_submissions_pagination_count(client, database):
    _login_admin(client, database)
    _add_user(database, 2, "alice")
    for sid in range(1, 61):
        _add_submission(database, sid, 2, f"p{sid}", sid % 2)

    resp = client.get("/admin/submissions?page=2")

    assert resp.status_code == 200
    # 60 submissions -> 2 pages; page 2 starts at offset 50.
    assert b'data-pages="2"' in resp.data
    assert b">60<" in resp.data
    assert b">1<" not in resp.data


# ---------------------------------------------------------------------------
# /admin/users
# ---------------------------------------------------------------------------


def test_admin_users_search_finds_matching_accounts(client, database):
    _login_admin(client, database)
    _add_user(database, 2, "alice")
    _add_user(database, 3, "bob")

    resp = client.get("/admin/users?q=alic")

    assert resp.status_code == 200
    assert b"alice" in resp.data
    assert b"bob" not in resp.data


def test_admin_users_no_match_redirects_with_a_warning(client, database):
    _login_admin(client, database)
    _add_user(database, 2, "alice")

    resp = client.get("/admin/users?q=nobodyhasthisname")

    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/admin/users")

    followed = client.get("/admin/users?q=nobodyhasthisname", follow_redirects=True)
    assert followed.status_code == 200
    assert b"No such users exist." in followed.data
    # The redirect target is the unfiltered list, which does have users.
    assert b"alice" in followed.data


# ---------------------------------------------------------------------------
# /admin/problemreports
# ---------------------------------------------------------------------------


def _seed_reports(database):
    from services.problem_feedback import ensure_issue_reports_table

    ensure_issue_reports_table(database)
    database.execute(
        (
            "INSERT INTO problem_issue_reports (problem_id, user_id, message, status) "
            "VALUES ('prob-a', 2, 'typo in statement', 'open')"
        )
    )
    database.execute(
        (
            "INSERT INTO problem_issue_reports (problem_id, user_id, message, status) "
            "VALUES ('prob-b', 2, 'already handled', 'resolved')"
        )
    )


def test_problem_reports_defaults_to_the_open_queue(client, database):
    _login_admin(client, database)
    _add_user(database, 2, "alice")
    _seed_reports(database)

    resp = client.get("/admin/problemreports")

    assert resp.status_code == 200
    payload = json.loads(resp.data)
    assert payload["status"] == "success"
    assert payload["data"]["status"] == "open"
    assert [r["problem_id"] for r in payload["data"]["reports"]] == ["prob-a"]
    assert payload["data"]["reports"][0]["username"] == "alice"


def test_problem_reports_unknown_status_falls_back_to_open(client, database):
    _login_admin(client, database)
    _add_user(database, 2, "alice")
    _seed_reports(database)

    resp = client.get("/admin/problemreports?status=deleted")

    assert resp.status_code == 200
    payload = json.loads(resp.data)
    # 'deleted' is not a real status, so the route serves the open queue.
    assert payload["data"]["status"] == "open"
    assert [r["problem_id"] for r in payload["data"]["reports"]] == ["prob-a"]


def test_problem_reports_resolved_status_is_honoured(client, database):
    _login_admin(client, database)
    _add_user(database, 2, "alice")
    _seed_reports(database)

    resp = client.get("/admin/problemreports?status=resolved")

    payload = json.loads(resp.data)
    assert payload["data"]["status"] == "resolved"
    assert [r["problem_id"] for r in payload["data"]["reports"]] == ["prob-b"]


# ---------------------------------------------------------------------------
# announcements: create / delete / edit validation
# ---------------------------------------------------------------------------


def test_createannouncement_rejects_missing_fields(client, database):
    _login_admin(client, database)

    resp = client.post("/admin/createannouncement", data={"name": "Only a title"})

    assert resp.status_code == 400
    assert b"You have not entered all required fields" in resp.data
    assert database.execute("SELECT COUNT(*) AS c FROM announcements")[0]["c"] == 0


def test_createannouncement_rejects_missing_name(client, database):
    _login_admin(client, database)

    resp = client.post(
        "/admin/createannouncement", data={"name": "", "description_md": "body"}
    )

    assert resp.status_code == 400
    assert database.execute("SELECT COUNT(*) AS c FROM announcements")[0]["c"] == 0


def test_createannouncement_writes_content_under_the_inserted_id(client, database):
    """The new announcement's body lands on *its* id, not the newest-dated row.

    The id used to come from ``ORDER BY date DESC``, so an existing row dated
    ahead of ``datetime('now')`` won the sort: the new announcement got no
    content files at all (a blank card on the homepage) and the older one had
    its body overwritten.
    """
    _login_admin(client, database)
    database.execute(
        "INSERT INTO announcements (id, name, date) "
        "VALUES (1, 'Older', datetime('now', '+1 day'))"
    )
    os.makedirs("metadata/announcements", exist_ok=True)
    with open("metadata/announcements/1.html", "w") as file:
        file.write("<p>original</p>")
    created = ["metadata/announcements/1.html"]

    try:
        resp = client.post(
            "/admin/createannouncement",
            data={
                "name": "Newer",
                "description_md": "new body",
                "description_html": "<p>new body</p>",
            },
        )
        assert resp.status_code == 302

        aid = database.execute("SELECT id FROM announcements WHERE name='Newer'")[0]["id"]
        created += [
            f"metadata/announcements/{aid}.md",
            f"metadata/announcements/{aid}.html",
        ]

        with open(f"metadata/announcements/{aid}.html") as file:
            assert file.read() == "<p>new body</p>"
        # The future-dated announcement keeps its own body.
        with open("metadata/announcements/1.html") as file:
            assert file.read() == "<p>original</p>"
    finally:
        for path in created:
            if os.path.exists(path):
                os.remove(path)


def test_announcements_api_serves_empty_content_when_the_file_is_gone(client, database):
    """A row whose content file is missing must not break the whole payload."""
    database.execute(
        "INSERT INTO announcements (id, name, date) "
        "VALUES (4242, 'Bodyless', datetime('now'))"
    )

    resp = client.get("/api/announcements?id=4242")

    assert resp.status_code == 200
    payload = json.loads(resp.data)
    assert payload["status"] == "success"
    assert payload["data"]["4242_md"] == ""
    assert payload["data"]["4242_html"] == ""


def test_delete_announcement_requires_an_id(client, database):
    _login_admin(client, database)

    resp = client.post("/admin/deleteannouncement", data={})
    assert resp.status_code == 400
    assert b"Must provide announcement ID" in resp.data

    resp = client.post("/admin/deleteannouncement", data={"aid": "not-a-number"})
    assert resp.status_code == 400


def test_delete_announcement_unknown_id_is_a_404(client, database):
    _login_admin(client, database)
    database.execute(
        "INSERT INTO announcements (id, name, date) VALUES (7, 'Real', datetime('now'))"
    )

    resp = client.post("/admin/deleteannouncement", data={"aid": "999"})

    assert resp.status_code == 404
    assert b"Announcement not found" in resp.data
    # The genuine announcement is untouched.
    assert database.execute("SELECT COUNT(*) AS c FROM announcements")[0]["c"] == 1


def test_editannouncement_missing_announcement_redirects_home(client, database):
    _login_admin(client, database)

    resp = client.get("/admin/editannouncement/404")

    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/")
    with client.session_transaction() as sess:
        assert any(
            "That announcement does not exist" in msg for _, msg in sess["_flashes"]
        )


def test_editannouncement_post_to_missing_announcement_redirects_home(client, database):
    _login_admin(client, database)

    resp = client.post(
        "/admin/editannouncement/404", data={"name": "x", "description_md": "y"}
    )

    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/")


def test_editannouncement_rejects_an_empty_name(client, database):
    _login_admin(client, database)
    database.execute(
        (
            "INSERT INTO announcements (id, name, date) "
            "VALUES (3, 'Original', datetime('now'))"
        )
    )

    resp = client.post(
        "/admin/editannouncement/3",
        data={
            "name": "",
            "description_md": "still here",
            "description_html": "<p>still here</p>",
        },
    )

    assert resp.status_code == 400
    assert b"Name cannot be empty" in resp.data
    assert (
        database.execute("SELECT name FROM announcements WHERE id=3")[0]["name"]
        == "Original"
    )


def test_editannouncement_rejects_an_empty_description(client, database):
    _login_admin(client, database)
    database.execute(
        (
            "INSERT INTO announcements (id, name, date) "
            "VALUES (3, 'Original', datetime('now'))"
        )
    )

    resp = client.post(
        "/admin/editannouncement/3",
        data={
            "name": "Renamed",
            "description_md": "",
            "description_html": "",
        },
    )

    assert resp.status_code == 400
    assert b"Description cannot be empty" in resp.data
    # Rejected before the UPDATE, so the name is unchanged.
    assert (
        database.execute("SELECT name FROM announcements WHERE id=3")[0]["name"]
        == "Original"
    )


def test_editannouncement_get_renders_the_existing_announcement(client, database):
    _login_admin(client, database)
    database.execute(
        (
            "INSERT INTO announcements (id, name, date) "
            "VALUES (3, 'Weekly Digest', datetime('now'))"
        )
    )

    resp = client.get("/admin/editannouncement/3")

    assert resp.status_code == 200
    assert b"Weekly Digest" in resp.data


# ---------------------------------------------------------------------------
# homepage editor + preview
# ---------------------------------------------------------------------------


def test_edit_homepage_unknown_layout_falls_back_to_layout_one(
    client, database, tmp_path, monkeypatch
):
    _login_admin(client, database)
    homepage = tmp_path / "homepage.html"
    monkeypatch.setitem(client.application.config, "HOMEPAGE_FILE", str(homepage))
    monkeypatch.chdir(tmp_path)
    os.makedirs("metadata", exist_ok=True)

    resp = client.post(
        "/admin/edithomepage",
        data={
            "method": "42",  # not one of the two supported layouts
            "md": "# Hi",
            "html": "<h1>Hi</h1>",
        },
    )

    assert resp.status_code == 302
    assert "/admin/previewhomepage" in resp.headers["Location"]
    # The unsupported digit is coerced to the default layout "1".
    assert homepage.read_text().startswith("1\n")
    assert "<h1>Hi</h1>" in homepage.read_text()
    with open("metadata/homepage.md") as f:
        assert f.read().startswith("1\n")


def test_edit_homepage_missing_layout_falls_back_to_layout_one(
    client, database, tmp_path, monkeypatch
):
    _login_admin(client, database)
    homepage = tmp_path / "homepage.html"
    monkeypatch.setitem(client.application.config, "HOMEPAGE_FILE", str(homepage))
    monkeypatch.chdir(tmp_path)
    os.makedirs("metadata", exist_ok=True)

    resp = client.post("/admin/edithomepage", data={"md": "body", "html": "<p>body</p>"})

    assert resp.status_code == 302
    assert homepage.read_text().startswith("1\n")


def test_edit_homepage_keeps_a_valid_layout_choice(
    client, database, tmp_path, monkeypatch
):
    _login_admin(client, database)
    homepage = tmp_path / "homepage.html"
    monkeypatch.setitem(client.application.config, "HOMEPAGE_FILE", str(homepage))
    monkeypatch.chdir(tmp_path)
    os.makedirs("metadata", exist_ok=True)

    resp = client.post(
        "/admin/edithomepage", data={"method": "2", "md": "body", "html": "<p>body</p>"}
    )

    assert resp.status_code == 302
    assert homepage.read_text().startswith("2\n")


def test_edit_homepage_requires_html(client, database):
    _login_admin(client, database)

    resp = client.post("/admin/edithomepage", data={"method": "1", "md": "body"})

    assert resp.status_code == 400
    assert b"You have not entered all required fields" in resp.data


def test_preview_homepage_corrupt_layout_digit_falls_back_to_layout_one(
    client, database, tmp_path, monkeypatch
):
    _login_admin(client, database)
    homepage = tmp_path / "homepage.html"
    # A layout digit that no longer maps to a template (hand-edited file).
    homepage.write_text("7\n<p>orphaned layout</p>")
    monkeypatch.setitem(client.application.config, "HOMEPAGE_FILE", str(homepage))

    resp = client.get("/admin/previewhomepage")

    assert resp.status_code == 200
    # home1.html is the fallback fragment; home2.html has a different shell.
    assert b'class="card home1"' in resp.data


def test_preview_homepage_uses_the_saved_layout(client, database, tmp_path, monkeypatch):
    _login_admin(client, database)
    homepage = tmp_path / "homepage.html"
    homepage.write_text("2\n<p>hello</p>")
    monkeypatch.setitem(client.application.config, "HOMEPAGE_FILE", str(homepage))
    database.execute(
        (
            "INSERT INTO announcements (id, name, date) "
            "VALUES (1, 'Preview Me', datetime('now'))"
        )
    )

    resp = client.get("/admin/previewhomepage")

    assert resp.status_code == 200
    assert b'class="card home1"' not in resp.data
    assert b"Preview Me" in resp.data


def test_preview_homepage_without_a_saved_file_still_renders(
    client, database, tmp_path, monkeypatch
):
    _login_admin(client, database)
    monkeypatch.setitem(
        client.application.config, "HOMEPAGE_FILE", str(tmp_path / "never-written.html")
    )

    resp = client.get("/admin/previewhomepage")

    assert resp.status_code == 200
    assert b'class="card home1"' in resp.data


# ---------------------------------------------------------------------------
# /admin/wrapped/release
# ---------------------------------------------------------------------------


def test_release_wrapped_toggles_the_flag_file(client, database, tmp_path, monkeypatch):
    _add_user(database, 1, "root", perms=("SUPERADMIN",))
    _login(client, "root")
    release_file = tmp_path / "wrapped" / "release.txt"
    monkeypatch.setitem(
        client.application.config, "ANNUAL_REPORT_RELEASE_FILE", str(release_file)
    )

    # First POST releases: the flag file is created with a timestamp.
    resp = client.post("/admin/wrapped/release")
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/admin/console")
    assert release_file.exists()
    assert release_file.read_text().startswith("20")

    followed = client.post("/admin/wrapped/release", follow_redirects=True)
    # Second POST hides it again.
    assert followed.status_code == 200
    assert b"TopsOJ Year in Review has been hidden from users." in followed.data
    assert not release_file.exists()
    # The console now offers the release button again.
    assert b"Release TopsOJ Year in Review" in followed.data


def test_release_wrapped_flashes_success_on_enable(
    client, database, tmp_path, monkeypatch
):
    _add_user(database, 1, "root", perms=("SUPERADMIN",))
    _login(client, "root")
    release_file = tmp_path / "wrapped" / "release.txt"
    monkeypatch.setitem(
        client.application.config, "ANNUAL_REPORT_RELEASE_FILE", str(release_file)
    )

    resp = client.post("/admin/wrapped/release", follow_redirects=True)

    assert resp.status_code == 200
    assert b"TopsOJ Year in Review is now live for users." in resp.data
    assert b"Hide TopsOJ Year in Review" in resp.data


def test_release_wrapped_is_superadmin_only(client, database, tmp_path, monkeypatch):
    _add_user(database, 1, "admin", perms=("ADMIN",), admin=1)
    _login(client, "admin")
    release_file = tmp_path / "wrapped" / "release.txt"
    monkeypatch.setitem(
        client.application.config, "ANNUAL_REPORT_RELEASE_FILE", str(release_file)
    )

    resp = client.post("/admin/wrapped/release")

    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/")
    assert not release_file.exists()
