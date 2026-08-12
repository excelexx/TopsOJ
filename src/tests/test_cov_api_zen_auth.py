"""Behavioural coverage for the zen, API-auth and contest-problem endpoints.

Groups covered here:

* the ``/api/zen`` selection helpers (``_zen_pool_path``, ``_zen_select_payload``,
  ``_zen_statement_payload``, ``_zen_tags_for_item``, ``_zen_response``) and the
  two routes built on top of them;
* API-key issuing/inspection (``/api/login``, ``/api/confirmlogin``), the
  rate-limit key function and the documentation redirect;
* the public/private contest problem endpoints and ``/api/contestpublic/user/endtime``.
"""

import json
import os
from datetime import datetime, timedelta, timezone

import pytest
from werkzeug.security import generate_password_hash

import zen
import views.api as api_views
from helpers import USER_PERM, sha256sum


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _body(response):
    return json.loads(response.data)


def _session(client, uid=1, perms=()):
    """Log a user in by hand.

    ``enforce_session_authorization_version`` re-reads the account on every
    request, so ``uid`` must name a live, active, verified, non-team row or the
    session is cleared and the request is treated as anonymous.
    """
    with client.session_transaction() as sess:
        sess["user_id"] = uid
        sess["perms"] = set(perms)


def _user(
    database, uid=1, username="alice", password="hunter22", *, verified=1, banned=0
):
    database.execute(
        (
            "INSERT INTO users (id, username, password, email, join_date, banned, "
            "verified) VALUES (?, ?, ?, ?, datetime('now'), ?, ?)"
        ),
        uid,
        username,
        generate_password_hash(password),
        f"{username}@example.test",
        banned,
        verified,
    )


def _api_key(database, key, uid=1, platform="Mobile", age_days=0):
    database.execute(
        (
            "INSERT INTO api_keys (apikey, apikeycreationdate, id, platform) "
            "VALUES (?, datetime('now', ?), ?, ?)"
        ),
        sha256sum(key),
        f"-{age_days} days",
        uid,
        platform,
    )


def _zen_sandbox(monkeypatch, tmp_path):
    """chdir into a private tree so zen pool files never touch the repo."""
    (tmp_path / "metadata" / "problems").mkdir(parents=True)
    (tmp_path / "metadata" / "contests").mkdir(parents=True)
    monkeypatch.chdir(tmp_path)
    # The pool cache is keyed by (relative path, mtime); force a cold read so a
    # pool written by another test at the same relative path can't be reused.
    for key in ("path", "mtime", "pool"):
        monkeypatch.setitem(zen._POOL_CACHE, key, None)
    return tmp_path


def _write_pool(path, items):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(items), encoding="utf-8")


def _contest(database, cid="c1", *, starts_in=-3600, private=0, private_org=None):
    now = datetime.now(timezone.utc)
    database.execute(
        (
            "INSERT INTO contests (id, name, start, end, private, private_org) "
            "VALUES (?, ?, ?, ?, ?, ?)"
        ),
        cid,
        cid.upper(),
        (now + timedelta(seconds=starts_in)).strftime("%Y-%m-%d %H:%M:%S"),
        (now + timedelta(days=30)).strftime("%Y-%m-%d %H:%M:%S"),
        private,
        private_org,
    )


def _contest_problem(database, cid="c1", pid="p1", *, draft=0, flag_hint="starts with T"):
    database.execute(
        (
            "INSERT INTO contest_problems (contest_id, problem_id, name, flag, draft, "
            "flag_hint) VALUES (?, ?, ?, 'TOPS{f}', ?, ?)"
        ),
        cid,
        pid,
        pid.upper(),
        draft,
        flag_hint,
    )


def _contest_problem_files(cid="c1", pid="p1"):
    directory = os.path.join("metadata", "contests", cid, pid)
    os.makedirs(directory, exist_ok=True)
    for name, text in (
        ("description.md", "# desc"),
        ("description.html", "<h1>desc</h1>"),
        ("hints.md", "* hint"),
        ("hints.html", "<li>hint</li>"),
    ):
        with open(os.path.join(directory, name), "w", encoding="utf-8") as handle:
            handle.write(text)


# ---------------------------------------------------------------------------
# zen helpers (pure units)
# ---------------------------------------------------------------------------


def test_zen_pool_path_switches_between_global_and_contest_pools():
    assert api_views._zen_pool_path() == os.path.join("metadata", "zen_pool.json")
    assert api_views._zen_pool_path("winter24") == os.path.join(
        "metadata", "contests", "winter24", "zen_pool.json"
    )


def test_zen_tags_for_item_only_trusts_dicts_with_list_tags():
    assert api_views._zen_tags_for_item({"id": "p", "tags": ["dp", "greedy"]}) == [
        "dp",
        "greedy",
    ]
    # A dict whose "tags" is not a list is malformed metadata, not an error.
    assert api_views._zen_tags_for_item({"id": "p", "tags": "dp"}) == []
    assert api_views._zen_tags_for_item({"id": "p"}) == []
    # Bare-string pool entries carry no tags at all.
    assert api_views._zen_tags_for_item("p1") == []
    assert api_views._zen_tags_for_item(None) == []


def test_zen_statement_payload_resolution(monkeypatch, tmp_path):
    _zen_sandbox(monkeypatch, tmp_path)
    (tmp_path / "metadata" / "problems" / "p1").mkdir()
    (tmp_path / "metadata" / "problems" / "p1" / "description.html").write_text(
        "<p>global statement</p>", encoding="utf-8"
    )
    (tmp_path / "metadata" / "contests" / "c1" / "p1").mkdir(parents=True)
    (tmp_path / "metadata" / "contests" / "c1" / "p1" / "description.html").write_text(
        "<p>contest statement</p>", encoding="utf-8"
    )

    html, path = api_views._zen_statement_payload({"id": "p1"})
    assert path == os.path.join("metadata", "problems", "p1", "description.html")
    assert html == "<p>global statement</p>"

    html, path = api_views._zen_statement_payload({"id": "p1"}, contest_id="c1")
    assert path == os.path.join("metadata", "contests", "c1", "p1", "description.html")
    assert html == "<p>contest statement</p>"

    # An explicit statement_path wins over the derived one.
    (tmp_path / "custom.html").write_text("<p>custom</p>", encoding="utf-8")
    html, path = api_views._zen_statement_payload(
        {"id": "p1", "statement_path": "custom.html"}
    )
    assert (html, path) == ("<p>custom</p>", "custom.html")

    # Missing file -> empty body, path still reported so the caller can debug.
    html, path = api_views._zen_statement_payload({"id": "nope"})
    assert html == ""
    assert path.endswith(os.path.join("nope", "description.html"))

    # An unidentifiable entry resolves to no path at all.
    assert api_views._zen_statement_payload(42) == ("", None)


def test_zen_select_payload_reports_empty_pool_and_marks_seen():
    selection, state, anti_repeat = api_views._zen_select_payload([], {})
    assert selection is None
    assert anti_repeat is True
    assert state == {}

    selection, state, anti_repeat = api_views._zen_select_payload([{"id": "only"}], {})
    assert selection == {"id": "only"}
    assert state["seen_ids"] == ["only"]
    assert anti_repeat is True


def test_zen_response_serialises_item_statement_and_tags(client, monkeypatch, tmp_path):
    _zen_sandbox(monkeypatch, tmp_path)
    (tmp_path / "metadata" / "problems" / "p9").mkdir()
    (tmp_path / "metadata" / "problems" / "p9" / "description.html").write_text(
        "<p>hello</p>", encoding="utf-8"
    )

    with client.application.test_request_context("/api/zen"):
        response = api_views._zen_response({"id": "p9", "tags": ["nt"]}, anti_repeat=True)
    payload = json.loads(response.get_data(as_text=True))
    assert payload["status"] == "success"
    assert payload["data"]["item"] == {"id": "p9", "tags": ["nt"]}
    assert payload["data"]["statement_html"] == "<p>hello</p>"
    assert payload["data"]["tags"] == ["nt"]
    assert payload["data"]["anti_repeat"] is True


# ---------------------------------------------------------------------------
# zen routes
# ---------------------------------------------------------------------------


def test_zen_session_requires_authentication(client, monkeypatch, tmp_path):
    _zen_sandbox(monkeypatch, tmp_path)
    response = client.get("/api/zen")
    assert response.status_code == 401
    assert _body(response)["message"] == "Unauthorized"


def test_zen_session_rejects_a_session_whose_account_is_gone(
    client, database, monkeypatch, tmp_path
):
    """A cookie alone is not authentication: the account row must still exist."""
    root = _zen_sandbox(monkeypatch, tmp_path)
    _write_pool(root / "metadata" / "zen_pool.json", [{"problem_id": "p1"}])
    _session(client, uid=404)

    response = client.get("/api/zen")

    assert response.status_code == 401
    assert _body(response)["message"] == "Unauthorized"
    # The stale session is discarded rather than merely ignored.
    with client.session_transaction() as sess:
        assert "user_id" not in sess


def test_zen_session_rejects_a_session_with_a_stale_auth_version(
    client, database, monkeypatch, tmp_path
):
    root = _zen_sandbox(monkeypatch, tmp_path)
    _write_pool(root / "metadata" / "zen_pool.json", [{"problem_id": "p1"}])
    _user(database)
    database.execute("UPDATE users SET auth_version=4 WHERE id=1")
    with client.session_transaction() as sess:
        sess["user_id"] = 1
        sess["perms"] = set()
        sess["auth_version"] = 3

    response = client.get("/api/zen")

    assert response.status_code == 401
    assert _body(response)["message"] == "Unauthorized"
    with client.session_transaction() as sess:
        assert "user_id" not in sess


def test_zen_session_returns_statement_and_avoids_repeats(
    client, database, monkeypatch, tmp_path
):
    root = _zen_sandbox(monkeypatch, tmp_path)
    _user(database)
    for pid in ("p1", "p2"):
        (root / "metadata" / "problems" / pid).mkdir()
        (root / "metadata" / "problems" / pid / "description.html").write_text(
            f"<p>{pid} statement</p>", encoding="utf-8"
        )
    _write_pool(
        root / "metadata" / "zen_pool.json",
        [{"problem_id": "p1", "tags": ["dp"]}, {"problem_id": "p2", "tags": []}],
    )
    _session(client)

    first = client.get("/api/zen")
    assert first.status_code == 200
    first_data = _body(first)["data"]
    first_id = first_data["item"]["problem_id"]
    assert first_id in {"p1", "p2"}
    assert first_data["statement_html"] == f"<p>{first_id} statement</p>"
    assert first_data["statement_path"] == os.path.join(
        "metadata", "problems", first_id, "description.html"
    )
    assert first_data["tags"] == (["dp"] if first_id == "p1" else [])
    assert first_data["anti_repeat"] is True
    with client.session_transaction() as sess:
        assert sess["zen_session_state"]["seen_ids"] == [first_id]

    # Anti-repeat: the second draw must be the item we have not seen yet.
    second = client.get("/api/zen")
    assert second.status_code == 200
    assert _body(second)["data"]["item"]["problem_id"] != first_id

    # Once everything has been seen the pool wraps around instead of 404ing.
    third = client.get("/api/zen")
    assert third.status_code == 200
    assert _body(third)["data"]["item"]["problem_id"] in {"p1", "p2"}


def test_zen_session_without_pool_returns_404(client, database, monkeypatch, tmp_path):
    _zen_sandbox(monkeypatch, tmp_path)
    _user(database)
    _session(client)
    response = client.get("/api/zen")
    assert response.status_code == 404
    assert _body(response)["message"] == "No eligible zen items found"
    with client.session_transaction() as sess:
        assert sess["zen_session_state"] == {}


def test_zen_contest_session_rejects_non_word_contest_ids(
    client, database, monkeypatch, tmp_path
):
    root = _zen_sandbox(monkeypatch, tmp_path)
    # A pool exists for the escaped target; the guard must fire before it is read.
    _write_pool(root / "metadata" / "zen_pool.json", [{"id": "secret"}])
    _user(database)
    _session(client)

    response = client.get("/api/zen/a.b")
    assert response.status_code == 400
    assert _body(response)["message"] == "Invalid contest"


def test_zen_contest_session_reads_the_contest_pool(
    client, database, monkeypatch, tmp_path
):
    root = _zen_sandbox(monkeypatch, tmp_path)
    _write_pool(
        root / "metadata" / "contests" / "c1" / "zen_pool.json",
        [{"problem_id": "cp1", "tags": ["geo"]}],
    )
    _user(database)
    _session(client)

    response = client.get("/api/zen/c1")
    assert response.status_code == 200
    data = _body(response)["data"]
    assert data["item"]["problem_id"] == "cp1"
    assert data["tags"] == ["geo"]
    # No statement file on disk -> empty html, but the contest-scoped path.
    assert data["statement_html"] == ""
    assert data["statement_path"] == os.path.join(
        "metadata", "contests", "c1", "cp1", "description.html"
    )
    with client.session_transaction() as sess:
        assert sess["zen_session_state"]["seen_ids"] == ["cp1"]


def test_zen_contest_session_without_pool_returns_404(
    client, database, monkeypatch, tmp_path
):
    _zen_sandbox(monkeypatch, tmp_path)
    _user(database)
    _session(client)
    response = client.get("/api/zen/emptycontest")
    assert response.status_code == 404
    assert _body(response)["message"] == "No eligible zen items found"


# ---------------------------------------------------------------------------
# /api/ documentation redirect and the rate-limit key function
# ---------------------------------------------------------------------------


def test_api_root_redirects_to_the_wiki(client):
    response = client.get("/api/")
    assert response.status_code == 302
    assert (
        response.headers["Location"]
        == "https://github.com/jdabtieu/TOPSOJ/wiki/TOPSOJ-API"
    )


def test_not_count_limit_exempts_authenticated_callers(client):
    app = client.application
    # Anonymous callers are bucketed by IP.
    with app.test_request_context(
        "/api/confirmlogin", environ_base={"REMOTE_ADDR": "203.0.113.9"}
    ):
        assert api_views.not_count_limit() == "203.0.113.9"
    # Logged-in callers return None, which exempts them from the limit.
    with app.test_request_context(
        "/api/confirmlogin", environ_base={"REMOTE_ADDR": "203.0.113.9"}
    ):
        from flask import session

        session["user_id"] = 1
        assert api_views.not_count_limit() is None


# ---------------------------------------------------------------------------
# /api/login
# ---------------------------------------------------------------------------


def test_api_login_requires_username_password_and_platform(client, database):
    _user(database)
    for data in (
        {},
        {"username": "alice"},
        {"username": "alice", "password": "hunter22"},
        {"password": "hunter22", "platform": "Mobile"},
    ):
        response = client.post("/api/login", data=data)
        assert response.status_code == 400
        assert (
            _body(response)["message"]
            == "Bad request: please fill in username & password & platform"
        )
    assert database.execute("SELECT * FROM api_keys") == []


def test_api_login_rejects_unknown_platform(client, database):
    _user(database)
    response = client.post(
        "/api/login",
        data={"username": "alice", "password": "hunter22", "platform": "Desktop"},
    )
    assert response.status_code == 400
    assert _body(response)["message"] == "Bad request: invalid platform"
    assert database.execute("SELECT * FROM api_keys") == []


def test_api_login_rejects_bad_credentials_and_unverified_accounts(client, database):
    _user(database)
    _user(database, uid=2, username="bob", password="pw", verified=0)

    wrong = client.post(
        "/api/login",
        data={"username": "alice", "password": "wrong", "platform": "Mobile"},
    )
    assert wrong.status_code == 401
    assert _body(wrong)["message"] == "Incorrect username/password"

    missing = client.post(
        "/api/login",
        data={"username": "nobody", "password": "hunter22", "platform": "Mobile"},
    )
    assert missing.status_code == 401

    unverified = client.post(
        "/api/login", data={"username": "bob", "password": "pw", "platform": "Extension"}
    )
    assert unverified.status_code == 403
    assert "confirmed" in _body(unverified)["message"]

    assert database.execute("SELECT * FROM api_keys") == []


def test_api_login_issues_a_hashed_key(client, database):
    _user(database)
    response = client.post(
        "/api/login",
        data={"username": "alice", "password": "hunter22", "platform": "Extension"},
    )
    assert response.status_code == 200
    data = _body(response)["data"]
    assert data["username"] == "alice"

    rows = database.execute("SELECT * FROM api_keys")
    assert len(rows) == 1
    # Only the hash is persisted; the plaintext key is returned once.
    assert rows[0]["apikey"] == sha256sum(data["key"])
    assert data["key"] != rows[0]["apikey"]
    assert rows[0]["id"] == 1
    assert rows[0]["platform"] == "Extension"


def test_api_login_retries_when_a_generated_key_already_exists(
    client, database, monkeypatch
):
    _user(database)
    # The first candidate ("aa") is already taken, so the route must retry.
    _api_key(database, "aa", uid=99)
    values = iter(["a", "a", "b", "b"])
    monkeypatch.setattr(api_views.uuid, "uuid4", lambda: next(values))

    response = client.post(
        "/api/login",
        data={"username": "alice", "password": "hunter22", "platform": "Mobile"},
    )
    assert response.status_code == 200
    assert _body(response)["data"]["key"] == "bb"
    assert len(database.execute("SELECT * FROM api_keys WHERE id=1")) == 1
    assert database.execute("SELECT * FROM api_keys WHERE id=1")[0][
        "apikey"
    ] == sha256sum("bb")


def test_api_login_gives_up_after_five_key_collisions(client, database, monkeypatch):
    _user(database)
    _api_key(database, "aa", uid=99)
    monkeypatch.setattr(api_views.uuid, "uuid4", lambda: "a")

    with pytest.raises(RuntimeError, match="failed to generate unique key"):
        client.post(
            "/api/login",
            data={"username": "alice", "password": "hunter22", "platform": "Mobile"},
        )
    # No key was handed out for the account.
    assert database.execute("SELECT * FROM api_keys WHERE id=1") == []


# ---------------------------------------------------------------------------
# /api/confirmlogin
# ---------------------------------------------------------------------------

KEY = "11111111-1111-1111-1111-111111111111"


def test_confirm_login_requires_a_key_even_for_session_users(client, database):
    _user(database)
    _session(client)
    # Authenticated by cookie, but this endpoint speaks only bearer tokens.
    response = client.get("/api/confirmlogin")
    assert response.status_code == 401
    assert _body(response)["message"] == "Unauthorized"


def test_confirm_login_rejects_an_unknown_bearer_key(client, database):
    _user(database)
    _session(client)
    response = client.get(
        "/api/confirmlogin", headers={"Authorization": "Bearer not-a-real-key"}
    )
    assert response.status_code == 401
    assert _body(response)["message"] == "Unauthorized"


def test_confirm_login_returns_the_user_without_the_password(client, database):
    _user(database)
    _api_key(database, KEY, uid=1, platform="Mobile")

    response = client.get("/api/confirmlogin", headers={"Authorization": f"Bearer {KEY}"})
    assert response.status_code == 200
    data = _body(response)["data"]
    assert data["key"] == KEY
    assert len(data["username"]) == 1
    assert data["username"][0]["username"] == "alice"
    assert data["username"][0]["password"] is None


def test_confirm_login_rejects_a_key_whose_owner_is_gone(client, database):
    """Bearer keys are only honoured while they join to a live, active account."""
    _api_key(database, KEY, uid=777)

    response = client.get("/api/confirmlogin", headers={"Authorization": f"Bearer {KEY}"})

    assert response.status_code == 401
    assert _body(response)["message"] == "Unauthorized"


def test_confirm_login_rejects_a_key_belonging_to_a_banned_account(client, database):
    _user(database, uid=2, username="banned_bob", banned=1)
    _api_key(database, KEY, uid=2)

    response = client.get("/api/confirmlogin", headers={"Authorization": f"Bearer {KEY}"})

    assert response.status_code == 401
    assert _body(response)["message"] == "Unauthorized"


def test_confirm_login_404s_when_the_presented_key_names_a_missing_user(client, database):
    """Session-authenticated caller, but the bearer key's owner no longer exists.

    ``api_login_required`` is satisfied by the cookie, so the handler runs and
    reports that the key it was handed has no profile behind it.
    """
    _user(database)
    _session(client)
    _api_key(database, KEY, uid=777)

    response = client.get("/api/confirmlogin", headers={"Authorization": f"Bearer {KEY}"})

    assert response.status_code == 404
    assert _body(response)["message"] == "User not found"


# ---------------------------------------------------------------------------
# /api/contestpublic/problem
# ---------------------------------------------------------------------------


def test_public_contest_problem_validates_arguments(client, database):
    _user(database)
    _session(client)

    missing_cid = client.get("/api/contestpublic/problem")
    assert missing_cid.status_code == 400
    assert _body(missing_cid)["message"] == "Must provide contest ID"

    missing_pid = client.get("/api/contestpublic/problem?cid=c1")
    assert missing_pid.status_code == 400
    assert _body(missing_pid)["message"] == "Must provide problem ID"

    unknown = client.get("/api/contestpublic/problem?cid=nope&pid=p1")
    assert unknown.status_code == 404
    assert _body(unknown)["message"] == "Contest not found"


def test_public_contest_problem_hides_unstarted_contests(client, database):
    _user(database)
    _contest(database, starts_in=3600)
    _contest_problem(database)
    _contest_problem_files()
    _session(client)

    blocked = client.get("/api/contestpublic/problem?cid=c1&pid=p1")
    assert blocked.status_code == 403
    assert _body(blocked)["message"] == "The contest has not started"

    # Site testers preview contests before they open.
    _session(client, perms=(USER_PERM["SITE_TESTER"],))
    allowed = client.get("/api/contestpublic/problem?cid=c1&pid=p1")
    assert allowed.status_code == 200
    assert _body(allowed)["data"]["description_md"] == "# desc"


def test_public_contest_problem_returns_statement_and_hides_drafts(client, database):
    _user(database)
    _contest(database)
    _contest_problem(database, pid="p1")
    _contest_problem(database, pid="draft1", draft=1)
    _contest_problem_files(pid="p1")
    _session(client)

    ok = client.get("/api/contestpublic/problem?cid=c1&pid=p1")
    assert ok.status_code == 200
    data = _body(ok)["data"]
    assert data["description_md"] == "# desc"
    assert data["description_html"] == "<h1>desc</h1>"
    assert data["hints_md"] == "* hint"
    assert data["hints_html"] == "<li>hint</li>"
    assert data["flag_hint"] == "starts with T"

    assert client.get("/api/contestpublic/problem?cid=c1&pid=draft1").status_code == 404
    assert client.get("/api/contestpublic/problem?cid=c1&pid=ghost").status_code == 404

    # Missing metadata files degrade to empty strings rather than a 500.
    _contest_problem(database, pid="p2")
    blank = client.get("/api/contestpublic/problem?cid=c1&pid=p2")
    assert blank.status_code == 200
    assert _body(blank)["data"]["description_md"] == ""


# ---------------------------------------------------------------------------
# /api/contestprivate/problem
# ---------------------------------------------------------------------------


def _private_org_contest(database, cid="c1", org_id=5, *, starts_in=-3600):
    database.execute(
        "INSERT INTO organizations (id, name, owner_id, private) VALUES (?, ?, 1, 1)",
        org_id,
        f"Org{org_id}",
    )
    _contest(database, cid, starts_in=starts_in, private=1, private_org=org_id)


def test_private_contest_problem_validates_arguments(client, database):
    _user(database)
    _session(client)

    missing_cid = client.get("/api/contestprivate/problem")
    assert missing_cid.status_code == 400
    assert _body(missing_cid)["message"] == "Must provide contest ID"

    missing_pid = client.get("/api/contestprivate/problem?cid=c1")
    assert missing_pid.status_code == 400
    assert _body(missing_pid)["message"] == "Must provide problem ID"

    unknown = client.get("/api/contestprivate/problem?cid=nope&pid=p1")
    assert unknown.status_code == 404
    assert _body(unknown)["message"] == "Contest not found"


def test_private_contest_problem_rejects_public_contests(client, database):
    _user(database)
    _contest(database)
    _contest_problem(database)
    _session(client)

    response = client.get("/api/contestprivate/problem?cid=c1&pid=p1")
    assert response.status_code == 403
    assert (
        _body(response)["message"]
        == "Contest is public, please use /contestpublic/problem path"
    )


def test_private_contest_problem_hides_missing_and_draft_problems(client, database):
    _user(database)
    _private_org_contest(database)
    _contest_problem(database, pid="draft1", draft=1)
    database.execute("INSERT INTO organization_members (org_id, user_id) VALUES (5, 1)")
    _session(client)

    ghost = client.get("/api/contestprivate/problem?cid=c1&pid=ghost")
    assert ghost.status_code == 404
    assert _body(ghost)["message"] == "Problem not found"

    assert client.get("/api/contestprivate/problem?cid=c1&pid=draft1").status_code == 404

    # A content manager who is also a member of the owning org sees the draft.
    _user(database, uid=2, username="bob")
    database.execute("INSERT INTO organization_members (org_id, user_id) VALUES (5, 2)")
    _session(client, uid=2, perms=(USER_PERM["CONTENT_MANAGER"],))
    assert client.get("/api/contestprivate/problem?cid=c1&pid=draft1").status_code == 200


def test_private_contest_problem_requires_org_membership(client, database):
    _user(database)
    _private_org_contest(database)
    _contest_problem(database)
    _contest_problem_files()
    _session(client)

    denied = client.get("/api/contestprivate/problem?cid=c1&pid=p1")
    assert denied.status_code == 403
    assert _body(denied)["message"] == "You do not have permission to view this contest"

    # Site admins bypass the membership check entirely.
    _session(client, perms=(USER_PERM["ADMIN"],))
    assert client.get("/api/contestprivate/problem?cid=c1&pid=p1").status_code == 200

    # Joining the organization grants access too.
    database.execute("INSERT INTO organization_members (org_id, user_id) VALUES (5, 1)")
    _session(client)
    granted = client.get("/api/contestprivate/problem?cid=c1&pid=p1")
    assert granted.status_code == 200
    data = _body(granted)["data"]
    assert data["description_html"] == "<h1>desc</h1>"
    assert data["hints_md"] == "* hint"
    assert data["flag_hint"] == "starts with T"


def test_private_contest_problem_hides_unstarted_contests_from_members(client, database):
    _user(database)
    _private_org_contest(database, starts_in=3600)
    _contest_problem(database)
    _contest_problem_files()
    database.execute("INSERT INTO organization_members (org_id, user_id) VALUES (5, 1)")
    _session(client)

    blocked = client.get("/api/contestprivate/problem?cid=c1&pid=p1")
    assert blocked.status_code == 403
    assert _body(blocked)["message"] == "The contest has not started"


def test_find_org_given_contest_id_returns_the_owning_org(client, database):
    _private_org_contest(database, cid="c9", org_id=12)
    _contest(database, cid="open1")
    with client.application.test_request_context("/"):
        assert api_views.find_org_given_contest_id("c9") == 12
        assert api_views.find_org_given_contest_id("open1") is None


# ---------------------------------------------------------------------------
# /api/contestpublic/user/endtime
# ---------------------------------------------------------------------------


def test_public_contest_user_endtime_validates_arguments(client, database):
    missing_cid = client.get("/api/contestpublic/user/endtime")
    assert missing_cid.status_code == 400
    assert _body(missing_cid)["message"] == "Must provide contest ID"

    missing_username = client.get("/api/contestpublic/user/endtime?cid=c1")
    assert missing_username.status_code == 400
    assert _body(missing_username)["message"] == "Must provide username"


def test_public_contest_user_endtime_404s_for_unknown_user_or_registration(
    client, database
):
    _user(database)
    _contest(database)

    unknown_user = client.get("/api/contestpublic/user/endtime?cid=c1&username=ghost")
    assert unknown_user.status_code == 404
    assert _body(unknown_user)["message"] == "User not found"

    not_registered = client.get("/api/contestpublic/user/endtime?cid=c1&username=alice")
    assert not_registered.status_code == 404
    assert _body(not_registered)["message"] == "User not found"


def test_public_contest_user_endtime_returns_the_stored_window(client, database):
    _user(database)
    _contest(database)
    database.execute(
        (
            "INSERT INTO contest_users (contest_id, user_id, end_time) "
            "VALUES ('c1', 1, '2030-01-01 12:00:00')"
        )
    )

    response = client.get("/api/contestpublic/user/endtime?cid=c1&username=alice")
    assert response.status_code == 200
    assert _body(response)["data"] == "2030-01-01 12:00:00"

    # A registration with no window reports null rather than 404ing.
    _user(database, uid=2, username="bob")
    database.execute("INSERT INTO contest_users (contest_id, user_id) VALUES ('c1', 2)")
    nulled = client.get("/api/contestpublic/user/endtime?cid=c1&username=bob")
    assert nulled.status_code == 200
    assert _body(nulled)["data"] is None
