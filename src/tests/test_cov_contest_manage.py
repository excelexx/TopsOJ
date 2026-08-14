"""Behavioural coverage for the contest management half of ``views.contest``.

Exercises the contest landing page (join/window-timer/guts/private branches),
the public contest page, the contest and contest-problem edit/delete/publish
routes, the answer preview + finalize flow, participant notification emails,
and the scoreboard moderation actions (disqualify / hide / unhide / reset
timer / toggle contest admin).

Every test asserts on observable behaviour: status codes, redirect targets,
rendered page content or the database rows the route is supposed to change.
"""

import os
import shutil

from datetime import datetime, timedelta, timezone

from helpers import USER_PERM

# 'CTFOJadmin', pre-hashed so login stays cheap (same constant the other
# suites use).
PW = "CTFOJadmin"
PW_HASH = (
    "pbkdf2:sha256:150000$XoLKRd3I$2dbdacb6a37de2168298e419c6c54e768d2"
    "42aee475aadf1fa9e6c30aa02997f"
)


# ---------------------------------------------------------------------------
# fixtures / helpers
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
    resp = client.post('/login', data={'username': username, 'password': PW})
    assert resp.status_code == 302, "login failed for " + username
    return resp


def _add_contest(database, cid="c1", start="-1 hour", end="+1 hour", **cols):
    cols.setdefault("name", "Test Contest")
    cols.setdefault("style", "standard")
    columns = ", ".join(cols)
    holes = ", ".join("?" for _ in cols)
    database.execute(
        f"INSERT INTO contests (id, start, end, {columns}) "
        f"VALUES (?, datetime('now', ?), datetime('now', ?), {holes})",
        cid,
        start,
        end,
        *list(cols.values()),
    )


def _add_problem(database, cid, pid, **cols):
    cols.setdefault("name", "Problem " + pid)
    cols.setdefault("flag", "42")
    columns = ", ".join(cols)
    holes = ", ".join("?" for _ in cols)
    database.execute(
        f"INSERT INTO contest_problems (contest_id, problem_id, {columns}) "
        f"VALUES (?, ?, {holes})",
        cid,
        pid,
        *list(cols.values()),
    )


def _join(database, cid, uid, **cols):
    columns = ", ".join(cols)
    holes = ", ".join("?" for _ in cols)
    if cols:
        database.execute(
            f"INSERT INTO contest_users (contest_id, user_id, {columns}) "
            f"VALUES (?, ?, {holes})",
            cid,
            uid,
            *list(cols.values()),
        )
    else:
        database.execute(
            "INSERT INTO contest_users (contest_id, user_id) VALUES (?, ?)", cid, uid
        )


def _meta(*parts):
    """Create (and return) a metadata directory; write_file() needs it to exist."""
    path = os.path.join("metadata", "contests", *parts)
    os.makedirs(path, exist_ok=True)
    return path


# ---------------------------------------------------------------------------
# contest() - the contest landing page
# ---------------------------------------------------------------------------


def test_contest_nonexistent_returns_404(client, database):
    _add_user(database, 1, "alice")
    _login(client, "alice")

    resp = client.get('/contest/nosuchcontest')

    assert resp.status_code == 404
    assert b'Nonexistent Contest' in resp.data


def test_team_account_cannot_reach_a_contest_at_all(client, database):
    """Legacy ``users.team_account`` identities lost their login entirely.

    The teams subsystem replaced them, so ``login_chk()`` refuses them with
    403 and no session is created; the contest routes are simply unreachable.
    """
    _add_user(database, 1, "teamacct", team_account=1)
    _add_contest(database, "c1", team_contest=0)

    login = client.post('/login', data={'username': 'teamacct', 'password': PW})
    assert login.status_code == 403
    assert b'This account is disabled' in login.data

    # No session, so the contest route bounces to the login-required page.
    resp = client.get('/contest/c1')
    assert resp.status_code == 302
    assert resp.headers['Location'].startswith('/login-required?next=')
    assert database.execute("SELECT * FROM contest_users WHERE contest_id='c1'") == []


def test_team_account_session_cannot_open_individual_contest(
    client, database, monkeypatch
):
    """``contest()``'s team gate is defence in depth behind the session guard.

    ``validate_session_account()`` (an app-wide before_request) discards any
    session belonging to a team account, so the gate inside the view can only
    be reached if that guard is bypassed. Neutralise just the guard and assert
    the view still refuses.
    """
    import application

    _add_user(database, 1, "teamacct", team_account=1)
    _add_contest(database, "c1", team_contest=0)
    monkeypatch.setattr(application, "validate_session_account", lambda: True)
    with client.session_transaction() as sess:
        sess["user_id"] = 1
        sess["username"] = "teamacct"

    resp = client.get('/contest/c1')

    assert resp.status_code == 302
    assert resp.headers['Location'].endswith('/contests')
    assert b"allowed to access non-team contests" in client.get('/contests').data
    # The blocked user must not have been silently enrolled.
    assert database.execute("SELECT * FROM contest_users WHERE contest_id='c1'") == []


def test_individual_account_cannot_open_team_contest(client, database):
    _add_user(database, 1, "solo", team_account=0)
    _add_contest(database, "c1", team_contest=1)
    _login(client, "solo")

    resp = client.get('/contest/c1', follow_redirects=True)

    assert b"using a non-team account" in resp.data
    assert database.execute("SELECT * FROM contest_users WHERE contest_id='c1'") == []


def test_contest_before_start_is_closed_to_participants(client, database):
    _add_user(database, 1, "alice")
    _add_contest(database, "c1", start="+1 hour", end="+2 hours")
    _join(database, "c1", 1)
    _login(client, "alice")

    resp = client.get('/contest/c1', follow_redirects=True)

    assert b'has not started yet' in resp.data


def test_participant_locked_into_one_contest_of_a_group(client, database):
    _add_user(database, 1, "alice")
    _add_contest(database, "c1", group_id="g1")
    _add_contest(database, "c2", group_id="g1")
    _join(database, "c2", 1)
    _login(client, "alice")

    resp = client.get('/contest/c1', follow_redirects=True)

    assert b'already participating in the contest with id c2' in resp.data
    assert database.execute("SELECT * FROM contest_users WHERE contest_id='c1'") == []


def test_non_participant_is_sent_to_the_contest_page(client, database):
    _add_user(database, 1, "alice")
    _add_contest(database, "c1")
    _login(client, "alice")

    resp = client.get('/contest/c1')

    assert resp.status_code == 302
    assert resp.headers['Location'].endswith('/contest/c1/contestpage')


def test_private_contest_hidden_from_non_member(client, database):
    _add_user(database, 1, "alice")
    database.execute(
        "INSERT INTO organizations (id, name, owner_id) VALUES (7, 'Org', 99)"
    )
    _add_contest(database, "c1", private=1, private_org=7)
    _join(database, "c1", 1)
    _login(client, "alice")

    resp = client.get('/contest/c1')

    assert resp.status_code == 302
    assert resp.headers['Location'].endswith('/contests')


def test_contest_page_shows_problems_solves_and_progress(client, database):
    _add_user(database, 1, "alice")
    _add_user(database, 2, "bob")
    _add_contest(database, "c1", show_verdict=1, default_submission_limit=3)
    _add_problem(database, "c1", "p01", name="Alpha", category="Algebra", point_value=10)
    _add_problem(
        database,
        "c1",
        "p02",
        name="Beta",
        category="Geometry",
        point_value=20,
        score_users=5,
        score_min=1,
        score_max=20,
    )
    _add_problem(database, "c1", "p03", name="Hidden Draft", draft=1)
    # p02 requires a submission on p01 (locks are read even for standard style).
    database.execute(
        "INSERT INTO contest_lock (contest_id, problem_id, required_id) "
        "VALUES ('c1', 'p02', 'p01')"
    )
    _join(database, "c1", 1, points=10)
    _join(database, "c1", 2, points=10)
    database.execute(
        "INSERT INTO contest_solved (contest_id, user_id, problem_id) "
        "VALUES ('c1', 1, 'p01')"
    )
    database.execute(
        "INSERT INTO contest_solved (contest_id, user_id, problem_id) "
        "VALUES ('c1', 2, 'p01')"
    )
    database.execute(
        "INSERT INTO submissions (user_id, problem_id, contest_id, correct, submitted) "
        "VALUES (1, 'p01', 'c1', 1, '42')"
    )
    _login(client, "alice")

    resp = client.get('/contest/c1')
    body = resp.data.decode()

    assert resp.status_code == 200
    assert 'Alpha' in body and 'Beta' in body
    # Draft problems are excluded from the published problem list.
    assert 'Hidden Draft' not in body
    # 1 of the 2 published problems solved, and 2 users solved p01.
    assert '1 / 2 problem' in body
    assert '20D' in body  # dynamically scored problem is flagged with a D


def test_first_visit_enrolls_user_and_starts_window_timer(client, database):
    _add_user(database, 1, "alice", rating=1500)
    _add_contest(database, "c1", use_window_timer=1, window_time_seconds=3600)
    _add_problem(database, "c1", "p01")
    _login(client, "alice")

    # fcp=1 marks the request as coming from the contest page, which is what
    # actually enrolls the user.
    resp = client.get('/contest/c1?fcp=1')

    assert resp.status_code == 200
    assert '01:00:00' in resp.data.decode()
    row = database.execute(
        "SELECT * FROM contest_users WHERE contest_id='c1' AND user_id=1"
    )
    assert len(row) == 1
    assert row[0]['rating'] == 1500
    assert (
        database.execute("SELECT contests_completed FROM users WHERE id=1")[0][
            'contests_completed'
        ]
        == 1
    )


def test_expired_window_blocks_contest_view(client, database):
    _add_user(database, 1, "alice")
    _add_contest(
        database,
        "c1",
        start="-5 hours",
        end="+5 hours",
        use_window_timer=1,
        window_time_seconds=3600,
    )
    database.execute(
        "INSERT INTO contest_users (contest_id, user_id, end_time) "
        "VALUES ('c1', 1, datetime('now', '-3 hours'))"
    )
    _login(client, "alice")

    resp = client.get('/contest/c1', follow_redirects=True)

    assert b'timed window for this contest has expired' in resp.data


def test_window_that_just_ran_out_renders_a_zeroed_timer(client, database):
    _add_user(database, 1, "alice")
    _add_contest(
        database,
        "c1",
        start="-5 hours",
        end="+5 hours",
        use_window_timer=1,
        window_time_seconds=3600,
    )
    # end_time already passed, but by less than the window length, so the
    # participant is still allowed in with a clamped 00:00:00 timer.
    database.execute(
        "INSERT INTO contest_users (contest_id, user_id, end_time) "
        "VALUES ('c1', 1, datetime('now', '-1 minute'))"
    )
    _add_problem(database, "c1", "p01")
    _login(client, "alice")

    resp = client.get('/contest/c1')

    assert resp.status_code == 200
    assert 'Your time window of 00:00:00 has started.' in resp.data.decode()


def test_finalized_participant_cannot_reopen_contest(client, database):
    _add_user(database, 1, "alice")
    _add_contest(database, "c1")
    _join(database, "c1", 1, submitted=1)
    _login(client, "alice")

    resp = client.get('/contest/c1', follow_redirects=True)

    assert b'already submitted to this contest' in resp.data


def test_ended_contest_renders_without_a_timer(client, database):
    _add_user(database, 1, "alice")
    _add_contest(
        database,
        "c1",
        start="-5 hours",
        end="-1 hour",
        use_window_timer=1,
        window_time_seconds=3600,
    )
    _add_problem(database, "c1", "p01", name="Alpha")
    _join(database, "c1", 1)
    _login(client, "alice")

    resp = client.get('/contest/c1')
    body = resp.data.decode()

    assert resp.status_code == 200
    assert 'Alpha' in body
    assert 'Your time window of  has started.' in body  # time_left blanked out


def test_guts_contest_locks_sets_beyond_the_current_one(client, database):
    _add_user(database, 1, "alice")
    _add_contest(database, "c1", style="guts")
    _add_problem(database, "c1", "p01", name="Warmup", category="Basic")
    _add_problem(database, "c1", "p02", name="SetOne", category="Set 1")
    _add_problem(database, "c1", "p03", name="SetTwo", category="Set 2")
    database.execute(
        "INSERT INTO contest_lock (contest_id, problem_id, required_id) "
        "VALUES ('c1', 'p03', 'p02')"
    )
    database.execute(
        "INSERT INTO submissions (user_id, problem_id, contest_id, correct, submitted) "
        "VALUES (1, 'p02', 'c1', 0, 'nope')"
    )
    _join(database, "c1", 1)
    _login(client, "alice")

    resp = client.get('/contest/c1')
    body = resp.data.decode()

    assert resp.status_code == 200
    # Having submitted to the whole of Set 1 closes it off (viewable == 2).
    assert 'Furthermore, you can no longer view this problem.' in body
    assert 'SetTwo' in body


def test_org_admin_gets_manage_perms_on_private_contest(client, database):
    _add_user(database, 1, "owner")
    database.execute(
        "INSERT INTO organizations (id, name, owner_id) VALUES (7, 'Org', 1)"
    )
    database.execute(
        "INSERT INTO organization_members (org_id, user_id, admin) VALUES (7, 1, 1)"
    )
    _add_contest(database, "c1", private=1, private_org=7)
    _add_problem(database, "c1", "p01", name="Alpha")
    _join(database, "c1", 1)
    _login(client, "owner")

    resp = client.get('/contest/c1')

    assert resp.status_code == 200
    # has_perm=True unlocks the management links on the contest page.
    assert b'/contest/c1/addproblem' in resp.data


# ---------------------------------------------------------------------------
# contestpage()
# ---------------------------------------------------------------------------


def test_contestpage_nonexistent_returns_404(client, database):
    resp = client.get('/contest/nosuchcontest/contestpage')

    assert resp.status_code == 404
    assert b'Nonexistent Contest' in resp.data


def test_contestpage_hidden_for_private_contest(client, database):
    _add_user(database, 1, "alice")
    database.execute(
        "INSERT INTO organizations (id, name, owner_id) VALUES (7, 'Org', 99)"
    )
    _add_contest(database, "c1", private=1, private_org=7)
    _login(client, "alice")

    resp = client.get('/contest/c1/contestpage')

    assert resp.status_code == 302
    assert resp.headers['Location'].endswith('/contests')


def test_contestpage_lists_sibling_contests_in_group(client, database):
    _add_user(database, 1, "alice")
    _add_contest(database, "c1", name="Division A", group_id="g1")
    _add_contest(database, "c2", name="Division B", group_id="g1")
    _add_contest(database, "c3", name="Unrelated")
    _join(database, "c1", 1)
    _login(client, "alice")

    body = client.get('/contest/c1/contestpage').data.decode()

    assert 'Division A' in body
    assert 'Division B' in body
    assert 'Unrelated' not in body


def test_contestpage_visible_when_logged_out(client, database):
    _add_contest(database, "c1", name="Open House")

    resp = client.get('/contest/c1/contestpage')

    assert resp.status_code == 200
    assert b'Open House' in resp.data


# ---------------------------------------------------------------------------
# editcontest()
# ---------------------------------------------------------------------------


def _edit_form(**overrides):
    now = datetime.now(timezone.utc)
    form = {
        'name': 'Renamed Contest',
        'description_md': 'a description',
        'description_html': '<p>a description</p>',
        'start': (now - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
        'end': (now + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
        'scoreboard_visible': 'on',
        'show_verdict': 'on',
        'weight': '0.5',
        'freeze_minutes': '10',
    }
    form.update(overrides)
    return form


def test_editcontest_unknown_contest_redirects(client, database):
    _add_user(database, 1, "admin", perms=["ADMIN"])
    _login(client, "admin")

    resp = client.get('/contest/nosuchcontest/edit', follow_redirects=True)

    assert b'That contest does not exist' in resp.data


def test_editcontest_get_renders_current_values(client, database):
    _add_user(database, 1, "admin", perms=["ADMIN"])
    _add_contest(database, "c1", name="Original Name")
    _login(client, "admin")

    resp = client.get('/contest/c1/edit')

    assert resp.status_code == 200
    assert b'Original Name' in resp.data


def test_editcontest_rejects_empty_name(client, database):
    _add_user(database, 1, "admin", perms=["ADMIN"])
    _add_contest(database, "c1", name="Original Name")
    _login(client, "admin")

    resp = client.post('/contest/c1/edit', data=_edit_form(name=''))

    assert resp.status_code == 400
    assert (
        database.execute("SELECT name FROM contests WHERE id='c1'")[0]['name']
        == 'Original Name'
    )


def test_editcontest_rejects_empty_description(client, database):
    _add_user(database, 1, "admin", perms=["ADMIN"])
    _add_contest(database, "c1", name="Original Name")
    _login(client, "admin")

    resp = client.post(
        '/contest/c1/edit', data=_edit_form(description_md='', description_html='')
    )

    assert resp.status_code == 400
    assert (
        database.execute("SELECT name FROM contests WHERE id='c1'")[0]['name']
        == 'Original Name'
    )


def test_editcontest_rejects_end_before_start(client, database):
    _add_user(database, 1, "admin", perms=["ADMIN"])
    _add_contest(database, "c1", name="Original Name")
    _login(client, "admin")
    now = datetime.now(timezone.utc)

    resp = client.post(
        '/contest/c1/edit',
        data=_edit_form(
            start=(now + timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
            end=now.strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
        ),
    )

    assert resp.status_code == 400
    assert b'cannot end before it starts' in resp.data


def test_editcontest_rejects_out_of_range_weight(client, database):
    _add_user(database, 1, "admin", perms=["ADMIN"])
    _add_contest(database, "c1", name="Original Name")
    _login(client, "admin")

    resp = client.post('/contest/c1/edit', data=_edit_form(weight='1.5'))

    assert resp.status_code == 400
    assert b'weight must be between 0 and 1' in resp.data


def test_editcontest_saves_new_values_and_description(client, database):
    _add_user(database, 1, "admin", perms=["ADMIN"])
    _add_contest(database, "c1", name="Original Name")
    _meta("c1")
    _login(client, "admin")

    resp = client.post(
        '/contest/c1/edit', data=_edit_form(rated='on', export_category='Algebra')
    )

    assert resp.status_code == 302
    assert resp.headers['Location'].endswith('/contests')
    row = database.execute("SELECT * FROM contests WHERE id='c1'")[0]
    assert row['name'] == 'Renamed Contest'
    assert row['rated'] == 1
    assert row['export_category'] == 'Algebra'
    assert row['weight'] == 0.5
    assert row['freeze_seconds'] == 600
    with open('metadata/contests/c1/description.md') as file:
        assert file.read() == 'a description'


def test_editcontest_ignores_unparsable_freeze_minutes(client, database):
    _add_user(database, 1, "admin", perms=["ADMIN"])
    _add_contest(database, "c1", freeze_seconds=900)
    _meta("c1")
    _login(client, "admin")

    resp = client.post('/contest/c1/edit', data=_edit_form(freeze_minutes='soon'))

    assert resp.status_code == 302
    assert (
        database.execute("SELECT freeze_seconds FROM contests WHERE id='c1'")[0][
            'freeze_seconds'
        ]
        == 0
    )


# ---------------------------------------------------------------------------
# delete_contest() / contest_drafts()
# ---------------------------------------------------------------------------


def test_delete_contest_get_shows_confirmation(client, database):
    _add_user(database, 1, "admin", perms=["ADMIN"])
    _add_contest(database, "c1")
    _login(client, "admin")

    resp = client.get('/contest/c1/delete')

    assert resp.status_code == 200
    assert b'irreversible' in resp.data
    # A GET must not delete anything.
    assert len(database.execute("SELECT * FROM contests WHERE id='c1'")) == 1


def test_contest_drafts_unknown_contest_returns_404(client, database):
    _add_user(database, 1, "admin", perms=["ADMIN"])
    _login(client, "admin")

    resp = client.get('/contest/nosuchcontest/drafts')

    assert resp.status_code == 404
    assert b'Nonexistent Contest' in resp.data


def test_contest_drafts_lists_only_drafts(client, database):
    _add_user(database, 1, "admin", perms=["ADMIN"])
    _add_contest(database, "c1")
    _add_problem(database, "c1", "p01", name="Published", draft=0)
    _add_problem(database, "c1", "p02", name="Unfinished", draft=1)
    _login(client, "admin")

    body = client.get('/contest/c1/drafts').data.decode()

    assert 'Unfinished' in body
    assert 'Published' not in body


# ---------------------------------------------------------------------------
# contest_notify()
# ---------------------------------------------------------------------------


def test_notify_get_renders_form(client, database):
    _add_user(database, 1, "admin", perms=["ADMIN"])
    _add_contest(database, "c1")
    _login(client, "admin")

    resp = client.get('/contest/c1/notify')

    assert resp.status_code == 200
    assert b'Notify Participants' in resp.data


def test_notify_requires_subject(client, database):
    _add_user(database, 1, "admin", perms=["ADMIN"])
    _add_contest(database, "c1")
    _login(client, "admin")

    resp = client.post('/contest/c1/notify', data={'message': 'hello'})

    assert resp.status_code == 400
    assert b'Must provide subject' in resp.data


def test_notify_requires_message(client, database):
    _add_user(database, 1, "admin", perms=["ADMIN"])
    _add_contest(database, "c1")
    _login(client, "admin")

    resp = client.post('/contest/c1/notify', data={'subject': 'hi'})

    assert resp.status_code == 400
    assert b'Must provide message' in resp.data


def test_notify_redirects_to_contest_on_success(client, database):
    _add_user(database, 1, "admin", perms=["ADMIN"])
    _add_user(database, 2, "bob")
    _add_contest(database, "c1")
    _join(database, "c1", 2)
    _login(client, "admin")

    resp = client.post(
        '/contest/c1/notify', data={'subject': 'hi', 'message': 'good luck'}
    )

    assert resp.status_code == 302
    assert resp.headers['Location'].endswith('/contest/c1')


def test_notify_reports_mail_failure(client, database, monkeypatch):
    import views.contest as contest_view

    _add_user(database, 1, "admin", perms=["ADMIN"])
    _add_user(database, 2, "bob")
    _add_contest(database, "c1")
    _join(database, "c1", 2)
    _login(client, "admin")

    sent = {}

    def _fail(subject, sender, recipients, message, bcc=None):
        sent['bcc'] = bcc
        return False

    # Mail delivery is skipped under TESTING; turn it back on for this route.
    monkeypatch.setitem(client.application.config, 'TESTING', False)
    monkeypatch.setitem(
        client.application.config, 'MAIL_DEFAULT_SENDER', 'noreply@example.com'
    )
    monkeypatch.setattr(contest_view, 'send_email', _fail)

    resp = client.post(
        '/contest/c1/notify', data={'subject': 'hi', 'message': 'good luck'}
    )

    assert resp.status_code == 503
    assert b'Unable to send contest notification emails' in resp.data
    assert sent['bcc'] == ['bob@example.com']


# ---------------------------------------------------------------------------
# contest_preview()
# ---------------------------------------------------------------------------


def test_preview_unknown_contest_returns_404(client, database):
    _add_user(database, 1, "alice")
    _login(client, "alice")

    resp = client.get('/contest/nosuchcontest/preview')

    assert resp.status_code == 404


def test_preview_only_supports_standard_contests(client, database):
    _add_user(database, 1, "alice")
    _add_contest(database, "c1", style="guts")
    _login(client, "alice")

    resp = client.get('/contest/c1/preview')

    assert resp.status_code == 302
    assert resp.headers['Location'].endswith('/contest/c1')


def test_preview_hidden_for_private_contest(client, database):
    _add_user(database, 1, "alice")
    database.execute(
        "INSERT INTO organizations (id, name, owner_id) VALUES (7, 'Org', 99)"
    )
    _add_contest(database, "c1", private=1, private_org=7)
    _login(client, "alice")

    resp = client.get('/contest/c1/preview')

    assert resp.status_code == 302
    assert resp.headers['Location'].endswith('/contests')


def test_preview_requires_joining_the_contest(client, database):
    _add_user(database, 1, "alice")
    _add_contest(database, "c1")
    _login(client, "alice")

    resp = client.get('/contest/c1/preview', follow_redirects=True)

    assert b'Join the contest before previewing' in resp.data


def test_preview_closed_after_finalization(client, database):
    _add_user(database, 1, "alice")
    _add_contest(database, "c1")
    _join(database, "c1", 1, submitted=1)
    _login(client, "alice")

    resp = client.get('/contest/c1/preview', follow_redirects=True)

    assert b'submission is already final' in resp.data


def test_preview_saves_drafts_without_submitting(client, database):
    _add_user(database, 1, "alice")
    _add_contest(database, "c1")
    _add_problem(database, "c1", "p01")
    _add_problem(database, "c1", "p02")
    _join(database, "c1", 1)
    _login(client, "alice")

    resp = client.post('/contest/c1/preview', data={'p01': ' 42 ', 'p02': ''})

    assert resp.status_code == 302
    assert resp.headers['Location'].endswith('/contest/c1/preview')
    # Nothing graded yet - the draft only lives in the session.
    assert database.execute("SELECT * FROM submissions") == []
    assert (
        database.execute("SELECT submitted FROM contest_users WHERE user_id=1")[0][
            'submitted'
        ]
        == 0
    )

    body = client.get('/contest/c1/preview').data.decode()
    assert 'value="42"' in body


def test_preview_finalize_grades_every_answer(client, database):
    _add_user(database, 1, "alice")
    _add_contest(database, "c1")
    _add_problem(database, "c1", "p01", flag="42", point_value=10)
    _add_problem(
        database,
        "c1",
        "p02",
        flag="abc",
        point_value=20,
        score_users=5,
        score_min=1,
        score_max=20,
    )
    _add_problem(database, "c1", "p03", flag="xyz", point_value=30)
    _add_problem(database, "c1", "p04", flag="qqq", point_value=40)
    _join(database, "c1", 1)
    _login(client, "alice")

    resp = client.post(
        '/contest/c1/preview',
        data={
            'p01': '42',  # correct, static scoring
            'p02': 'abc',  # correct, dynamic scoring
            'p03': 'wrong',  # graded, incorrect
            'p04': '',  # skipped entirely
            'finalize': '1',
        },
    )

    assert resp.status_code == 302
    assert resp.headers['Location'].endswith('/contest/c1')
    subs = database.execute("SELECT * FROM submissions ORDER BY problem_id")
    assert [s['problem_id'] for s in subs] == ['p01', 'p02', 'p03']
    assert [s['correct'] for s in subs] == [1, 1, 0]
    solved = database.execute("SELECT problem_id FROM contest_solved ORDER BY problem_id")
    assert [s['problem_id'] for s in solved] == ['p01', 'p02']
    user = database.execute("SELECT * FROM contest_users WHERE user_id=1")[0]
    assert user['submitted'] == 1
    assert user['points'] >= 10

    # The saved draft is cleared once the answers are final.
    assert (
        client.get('/contest/c1/preview', follow_redirects=True).request.path
        == '/contests'
    )


def test_preview_post_rejected_after_contest_ends(client, database):
    _add_user(database, 1, "alice")
    _add_contest(database, "c1", start="-5 hours", end="-1 hour")
    _add_problem(database, "c1", "p01")
    _join(database, "c1", 1)
    _login(client, "alice")

    resp = client.post(
        '/contest/c1/preview', data={'p01': '42', 'finalize': '1'}, follow_redirects=True
    )

    assert b'answers can no longer be submitted' in resp.data
    assert database.execute("SELECT * FROM submissions") == []


def test_preview_post_rejected_after_window_closes(client, database):
    _add_user(database, 1, "alice")
    _add_contest(
        database,
        "c1",
        start="-5 hours",
        end="+5 hours",
        use_window_timer=1,
        window_time_seconds=3600,
    )
    _add_problem(database, "c1", "p01")
    database.execute(
        "INSERT INTO contest_users (contest_id, user_id, end_time) "
        "VALUES ('c1', 1, datetime('now', '-1 minute'))"
    )
    _login(client, "alice")

    resp = client.post(
        '/contest/c1/preview', data={'p01': '42', 'finalize': '1'}, follow_redirects=True
    )

    assert b'contest window has ended' in resp.data
    assert database.execute("SELECT * FROM submissions") == []


def test_preview_renders_published_problems_for_admin(client, database):
    _add_user(database, 1, "admin", perms=["ADMIN"])
    _add_contest(database, "c1")
    _add_problem(database, "c1", "p01")
    _add_problem(database, "c1", "p02", draft=1)
    _login(client, "admin")

    body = client.get('/contest/c1/preview').data.decode()

    assert 'Answer for p01' in body
    assert 'Answer for p02' not in body


# ---------------------------------------------------------------------------
# delete_contest_problem() / publish_contest_problem()
# ---------------------------------------------------------------------------


def test_delete_contest_problem_unknown_problem_returns_404(client, database):
    _add_user(database, 1, "admin", perms=["ADMIN"])
    _add_contest(database, "c1")
    _login(client, "admin")

    resp = client.post('/contest/c1/problem/nope/delete')

    assert resp.status_code == 404
    assert b'Nonexistent problem' in resp.data


def test_delete_contest_problem_refunds_points_and_purges_rows(client, database):
    _add_user(database, 1, "admin", perms=["ADMIN"])
    _add_user(database, 2, "bob")
    _add_contest(database, "c1")
    _add_problem(database, "c1", "p01", point_value=10)
    _add_problem(database, "c1", "p02", point_value=5)
    _join(database, "c1", 2, points=15)
    database.execute(
        "INSERT INTO contest_solved (contest_id, user_id, problem_id) "
        "VALUES ('c1', 2, 'p01')"
    )
    database.execute(
        "INSERT INTO submissions (user_id, problem_id, contest_id, correct, submitted) "
        "VALUES (2, 'p01', 'c1', 1, '42')"
    )
    _meta("c1", "p01")
    _login(client, "admin")

    resp = client.post('/contest/c1/problem/p01/delete')

    assert resp.status_code == 302
    assert resp.headers['Location'].endswith('/contest/c1')
    assert database.execute("SELECT * FROM contest_problems WHERE problem_id='p01'") == []
    assert database.execute("SELECT * FROM contest_solved WHERE problem_id='p01'") == []
    assert database.execute("SELECT * FROM submissions WHERE problem_id='p01'") == []
    assert (
        database.execute("SELECT points FROM contest_users WHERE user_id=2")[0]['points']
        == 5
    )
    assert not os.path.exists('metadata/contests/c1/p01')


def test_publish_unknown_contest_returns_404(client, database):
    _add_user(database, 1, "admin", perms=["ADMIN"])
    _login(client, "admin")

    resp = client.post('/contest/nosuchcontest/problem/p01/publish')

    assert resp.status_code == 404
    assert b'Nonexistent Contest' in resp.data


def test_publish_unknown_problem_returns_404(client, database):
    _add_user(database, 1, "admin", perms=["ADMIN"])
    _add_contest(database, "c1")
    _login(client, "admin")

    resp = client.post('/contest/c1/problem/nope/publish')

    assert resp.status_code == 404
    assert b'Nonexistent problem' in resp.data


def test_publish_clears_the_draft_flag(client, database):
    _add_user(database, 1, "admin", perms=["ADMIN"])
    _add_contest(database, "c1")
    _add_problem(database, "c1", "p01", draft=1)
    _login(client, "admin")

    resp = client.post('/contest/c1/problem/p01/publish')

    assert resp.status_code == 302
    assert resp.headers['Location'].endswith('/contest/c1/problem/p01')
    assert (
        database.execute("SELECT draft FROM contest_problems WHERE problem_id='p01'")[0][
            'draft'
        ]
        == 0
    )


# ---------------------------------------------------------------------------
# edit_contest_problem()
# ---------------------------------------------------------------------------


def _problem_form(**overrides):
    form = {
        'name': 'Renamed Problem',
        'description_md': 'new statement',
        'description_html': '<p>new statement</p>',
        'hints_md': 'a hint',
        'hints_html': '<p>a hint</p>',
        'category': 'Algebra',
        'point_value': '10',
    }
    form.update(overrides)
    return form


def test_edit_problem_unknown_contest_returns_404(client, database):
    _add_user(database, 1, "admin", perms=["ADMIN"])
    _login(client, "admin")

    resp = client.get('/contest/nosuchcontest/problem/p01/edit')

    assert resp.status_code == 404
    assert b'Nonexistent Contest' in resp.data


def test_edit_problem_unknown_problem_returns_404(client, database):
    _add_user(database, 1, "admin", perms=["ADMIN"])
    _add_contest(database, "c1")
    _login(client, "admin")

    resp = client.get('/contest/c1/problem/nope/edit')

    assert resp.status_code == 404
    assert b'Nonexistent problem' in resp.data


def test_edit_problem_get_lists_siblings_and_requirements(client, database):
    _add_user(database, 1, "admin", perms=["ADMIN"])
    _add_contest(database, "c1", style="guts")
    _add_problem(database, "c1", "p01", name="Alpha")
    _add_problem(database, "c1", "p02", name="Beta")
    database.execute(
        "INSERT INTO contest_lock (contest_id, problem_id, required_id) "
        "VALUES ('c1', 'p02', 'p01')"
    )
    _login(client, "admin")

    body = client.get('/contest/c1/problem/p02/edit').data.decode()

    assert 'Alpha (p01)' in body
    assert 'Beta (p02)' in body


def test_edit_problem_requires_all_fields(client, database):
    _add_user(database, 1, "admin", perms=["ADMIN"])
    _add_contest(database, "c1")
    _add_problem(database, "c1", "p01", name="Alpha")
    _login(client, "admin")

    resp = client.post('/contest/c1/problem/p01/edit', data=_problem_form(category=''))

    assert resp.status_code == 400
    assert b'not entered all required fields' in resp.data
    assert (
        database.execute("SELECT name FROM contest_problems WHERE problem_id='p01'")[0][
            'name'
        ]
        == 'Alpha'
    )


def test_edit_problem_rejects_unprintable_answer(client, database):
    _add_user(database, 1, "admin", perms=["ADMIN"])
    _add_contest(database, "c1")
    _add_problem(database, "c1", "p01", name="Alpha", flag="42")
    _login(client, "admin")

    resp = client.post('/contest/c1/problem/p01/edit', data=_problem_form(answer='café'))

    assert resp.status_code == 400
    assert b'Invalid answer' in resp.data
    assert (
        database.execute("SELECT flag FROM contest_problems WHERE problem_id='p01'")[0][
            'flag'
        ]
        == '42'
    )


def test_edit_problem_keeps_answer_when_left_blank(client, database):
    _add_user(database, 1, "admin", perms=["ADMIN"])
    _add_contest(database, "c1")
    _add_problem(
        database,
        "c1",
        "p01",
        name="Alpha",
        flag="42",
        flag_hint="two digits",
        category="Old",
    )
    _meta("c1", "p01")
    _login(client, "admin")

    resp = client.post(
        '/contest/c1/problem/p01/edit', data=_problem_form(hints_md='', hints_html='')
    )

    assert resp.status_code == 302
    assert resp.headers['Location'].endswith('/contest/c1/problem/p01')
    row = database.execute("SELECT * FROM contest_problems WHERE problem_id='p01'")[0]
    assert row['flag'] == '42'
    assert row['name'] == 'Renamed Problem'
    assert row['category'] == 'Algebra'
    assert row['flag_hint'] == 'two digits'
    with open('metadata/contests/c1/p01/hints.md') as file:
        assert file.read() == ''


def test_edit_problem_point_change_adjusts_solver_scores(client, database):
    _add_user(database, 1, "admin", perms=["ADMIN"])
    _add_user(database, 2, "bob")
    _add_contest(database, "c1")
    _add_problem(database, "c1", "p01", name="Alpha", point_value=10)
    _join(database, "c1", 2, points=10)
    database.execute(
        "INSERT INTO contest_solved (contest_id, user_id, problem_id) "
        "VALUES ('c1', 2, 'p01')"
    )
    _meta("c1", "p01")
    _login(client, "admin")

    resp = client.post(
        '/contest/c1/problem/p01/edit', data=_problem_form(point_value='25')
    )

    assert resp.status_code == 302
    assert (
        database.execute(
            "SELECT point_value FROM contest_problems WHERE problem_id='p01'"
        )[0]['point_value']
        == 25
    )
    assert (
        database.execute("SELECT points FROM contest_users WHERE user_id=2")[0]['points']
        == 25
    )


def test_edit_problem_rejudge_regrades_submissions(client, database):
    _add_user(database, 1, "admin", perms=["ADMIN"])
    _add_user(database, 2, "bob")
    _add_contest(database, "c1")
    _add_problem(database, "c1", "p01", name="Alpha", point_value=10, flag="42")
    _join(database, "c1", 2, points=10)
    database.execute(
        "INSERT INTO contest_solved (contest_id, user_id, problem_id) "
        "VALUES ('c1', 2, 'p01')"
    )
    database.execute(
        "INSERT INTO submissions (user_id, problem_id, contest_id, correct, submitted) "
        "VALUES (2, 'p01', 'c1', 1, '42')"
    )
    database.execute(
        "INSERT INTO submissions (user_id, problem_id, contest_id, correct, submitted) "
        "VALUES (1, 'p01', 'c1', 0, '99')"
    )
    _meta("c1", "p01")
    _login(client, "admin")

    resp = client.post(
        '/contest/c1/problem/p01/edit', data=_problem_form(answer='99', rejudge='on')
    )

    assert resp.status_code == 302
    assert (
        database.execute("SELECT flag FROM contest_problems WHERE problem_id='p01'")[0][
            'flag'
        ]
        == '99'
    )
    # bob's stale solve is revoked, the admin's '99' submission now counts.
    solvers = [
        row['user_id']
        for row in database.execute(
            "SELECT user_id FROM contest_solved WHERE problem_id='p01'"
        )
    ]
    assert solvers == [1]
    assert (
        database.execute("SELECT points FROM contest_users WHERE user_id=2")[0]['points']
        == 0
    )


def test_edit_guts_problem_rewrites_requirements(client, database):
    _add_user(database, 1, "admin", perms=["ADMIN"])
    _add_contest(database, "c1", style="guts")
    _add_problem(database, "c1", "p01", name="Alpha", category="Set 1")
    _add_problem(database, "c1", "p02", name="Beta", category="Set 2")
    _add_problem(database, "c1", "p03", name="Gamma", category="Set 3")
    database.execute(
        "INSERT INTO contest_lock (contest_id, problem_id, required_id) "
        "VALUES ('c1', 'p02', 'p03')"
    )
    _meta("c1", "p02")
    _login(client, "admin")

    resp = client.post(
        '/contest/c1/problem/p02/edit',
        data=_problem_form(category='Set 2', **{'selected_problems[]': ['p01']}),
    )

    assert resp.status_code == 302
    reqs = [
        row['required_id']
        for row in database.execute(
            "SELECT required_id FROM contest_lock WHERE problem_id='p02'"
        )
    ]
    assert reqs == ['p01']


def test_edit_guts_problem_keeps_self_requirement(client, database):
    _add_user(database, 1, "admin", perms=["ADMIN"])
    _add_contest(database, "c1", style="guts")
    _add_problem(database, "c1", "p01", name="Alpha", category="Set 1")
    _add_problem(database, "c1", "p02", name="Beta", category="Set 2")
    _add_problem(database, "c1", "p03", name="Gamma", category="Set 3")
    database.execute(
        "INSERT INTO contest_lock (contest_id, problem_id, required_id) "
        "VALUES ('c1', 'p02', 'p03')"
    )
    _meta("c1", "p02")
    _login(client, "admin")

    # Selecting the problem itself keeps its existing requirements instead of
    # wiping them; only the genuinely new requirement is added.
    resp = client.post(
        '/contest/c1/problem/p02/edit',
        data=_problem_form(category='Set 2', **{'selected_problems[]': ['p02', 'p01']}),
    )

    assert resp.status_code == 302
    reqs = sorted(
        row['required_id']
        for row in database.execute(
            "SELECT required_id FROM contest_lock WHERE problem_id='p02'"
        )
    )
    assert reqs == ['p01', 'p03']


# ---------------------------------------------------------------------------
# scoreboard moderation: toggle admin / dq / hide / unhide / reset timer
# ---------------------------------------------------------------------------


def _moderation_setup(client, database, **contest_cols):
    _add_user(database, 1, "admin", perms=["ADMIN"])
    _add_user(database, 2, "bob")
    _add_contest(database, "c1", **contest_cols)
    _join(database, "c1", 1)
    _join(database, "c1", 2, points=10)
    _login(client, "admin")


def test_toggle_contest_admin_promotes_and_demotes(client, database):
    _moderation_setup(client, database)

    resp = client.get('/contest/c1/toggle_admin/2')
    assert resp.status_code == 302
    assert resp.headers['Location'].endswith('/contest/c1/scoreboard')
    assert (
        database.execute("SELECT admin FROM contest_users WHERE user_id=2")[0]['admin']
        == 1
    )

    client.get('/contest/c1/toggle_admin/2')
    assert (
        database.execute("SELECT admin FROM contest_users WHERE user_id=2")[0]['admin']
        == 0
    )


def test_dq_unknown_contest_returns_404(client, database):
    _add_user(database, 1, "admin", perms=["ADMIN"])
    _login(client, "admin")

    resp = client.post('/contest/nosuchcontest/scoreboard/ban', data={'user_id': '2'})

    assert resp.status_code == 404


def test_dq_requires_user_id(client, database):
    _moderation_setup(client, database)

    resp = client.post('/contest/c1/scoreboard/ban', data={}, follow_redirects=True)

    assert b'No user ID specified' in resp.data
    assert (
        database.execute("SELECT points FROM contest_users WHERE user_id=2")[0]['points']
        == 10
    )


def test_dq_zeroes_out_the_participant(client, database):
    _moderation_setup(client, database)

    resp = client.post('/contest/c1/scoreboard/ban', data={'user_id': '2'})

    assert resp.status_code == 302
    assert resp.headers['Location'].endswith('/contest/c1/scoreboard')
    assert (
        database.execute("SELECT points FROM contest_users WHERE user_id=2")[0]['points']
        == -999999
    )


def test_hide_unknown_contest_returns_404(client, database):
    _add_user(database, 1, "admin", perms=["ADMIN"])
    _login(client, "admin")

    resp = client.post('/contest/nosuchcontest/scoreboard/hide', data={'user_id': '2'})

    assert resp.status_code == 404


def test_hide_requires_user_id(client, database):
    _moderation_setup(client, database)

    resp = client.post('/contest/c1/scoreboard/hide', data={}, follow_redirects=True)

    assert b'No user ID specified' in resp.data
    assert (
        database.execute("SELECT hidden FROM contest_users WHERE user_id=2")[0]['hidden']
        == 0
    )


def test_hide_then_unhide_toggles_visibility(client, database):
    _moderation_setup(client, database)

    resp = client.post('/contest/c1/scoreboard/hide', data={'user_id': '2'})
    assert resp.status_code == 302
    assert (
        database.execute("SELECT hidden FROM contest_users WHERE user_id=2")[0]['hidden']
        == 1
    )

    resp = client.post('/contest/c1/scoreboard/unhide', data={'user_id': '2'})
    assert resp.status_code == 302
    assert resp.headers['Location'].endswith('/contest/c1/scoreboard')
    assert (
        database.execute("SELECT hidden FROM contest_users WHERE user_id=2")[0]['hidden']
        == 0
    )


def test_unhide_unknown_contest_returns_404(client, database):
    _add_user(database, 1, "admin", perms=["ADMIN"])
    _login(client, "admin")

    resp = client.post('/contest/nosuchcontest/scoreboard/unhide', data={'user_id': '2'})

    assert resp.status_code == 404


def test_unhide_requires_user_id(client, database):
    _moderation_setup(client, database)
    database.execute("UPDATE contest_users SET hidden=1 WHERE user_id=2")

    resp = client.post('/contest/c1/scoreboard/unhide', data={}, follow_redirects=True)

    assert b'No user ID specified' in resp.data
    assert (
        database.execute("SELECT hidden FROM contest_users WHERE user_id=2")[0]['hidden']
        == 1
    )


def test_reset_timer_unknown_contest_returns_404(client, database):
    _add_user(database, 1, "admin", perms=["ADMIN"])
    _login(client, "admin")

    resp = client.post(
        '/contest/nosuchcontest/scoreboard/reset_timer', data={'user_id': '2'}
    )

    assert resp.status_code == 404


def test_reset_timer_requires_user_id(client, database):
    _moderation_setup(client, database, use_window_timer=1, window_time_seconds=3600)
    # Window contests always stamp an end_time on every participant.
    database.execute("UPDATE contest_users SET end_time=datetime('now', '-1 hour')")

    resp = client.post(
        '/contest/c1/scoreboard/reset_timer', data={}, follow_redirects=True
    )

    assert b'No user ID specified' in resp.data
    end_time = database.execute("SELECT end_time FROM contest_users WHERE user_id=2")[0][
        'end_time'
    ]
    assert datetime.strptime(end_time, "%Y-%m-%d %H:%M:%S").replace(
        tzinfo=timezone.utc
    ) < datetime.now(timezone.utc)


def test_reset_timer_restarts_the_window(client, database):
    _moderation_setup(client, database, use_window_timer=1, window_time_seconds=3600)
    database.execute(
        "UPDATE contest_users SET end_time=datetime('now', '-1 hour') WHERE user_id=2"
    )

    resp = client.post('/contest/c1/scoreboard/reset_timer', data={'user_id': '2'})

    assert resp.status_code == 302
    assert resp.headers['Location'].endswith('/contest/c1/scoreboard')
    end_time = database.execute("SELECT end_time FROM contest_users WHERE user_id=2")[0][
        'end_time'
    ]
    new_end = datetime.strptime(end_time[:19], "%Y-%m-%d %H:%M:%S").replace(
        tzinfo=timezone.utc
    )
    expected = datetime.now(timezone.utc) + timedelta(seconds=3600)
    assert abs((new_end - expected).total_seconds()) < 60
# ---------------------------------------------------------------------------
# metadata / database consistency
# ---------------------------------------------------------------------------


def test_delete_contest_completes_when_its_metadata_is_already_gone(client, database):
    """Cleanup runs after the DELETEs commit, so it must never fail the request.

    shutil.rmtree() raised FileNotFoundError for a contest whose metadata
    directory was missing -- after the rows were gone. The admin saw a 500 and
    read it as "the delete failed", while the contest had in fact been deleted.
    """
    _add_user(database, 1, "admin", perms=["ADMIN"])
    _add_contest(database, "c1")
    _add_problem(database, "c1", "p01")
    _login(client, "admin")
    shutil.rmtree(os.path.join("metadata", "contests", "c1"), ignore_errors=True)

    resp = client.post("/contest/c1/delete")

    assert resp.status_code == 302
    assert database.execute("SELECT * FROM contests WHERE id='c1'") == []
    assert database.execute("SELECT * FROM contest_problems WHERE contest_id='c1'") == []


def test_create_contest_writes_its_description_over_a_leftover_directory(
    client, database
):
    """A stale metadata directory must not strand a contest with no description.

    os.makedirs() ran after the INSERT, so a directory left behind by an earlier
    failed delete raised FileExistsError: the contest row survived with its
    description never written, rendering as a title with an empty body.
    """
    _add_user(database, 1, "admin", perms=["ADMIN"])
    _login(client, "admin")
    _meta("leftovercontest")  # simulate the directory an earlier delete left behind

    resp = client.post(
        "/contests/create",
        data={
            "contest_id": "leftovercontest",
            "contest_name": "Leftover Contest",
            "start": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
            "end": (datetime.now(timezone.utc) + timedelta(days=1)).strftime(
                "%Y-%m-%dT%H:%M:%S.%fZ"
            ),
            "description_md": "the description",
            "description_html": "<p>the description</p>",
            "style": "standard",
            "scoreboard_visible": True,
        },
    )

    assert resp.status_code == 302
    assert len(database.execute("SELECT * FROM contests WHERE id='leftovercontest'")) == 1
    with open("metadata/contests/leftovercontest/description.md") as file:
        assert file.read() == "the description"


def test_export_contest_problem_survives_missing_contest_metadata(client, database):
    """Export must not 500 once it has already awarded points to solvers.

    The DB writes -- including UPDATE users SET total_points -- are committed
    before the metadata is copied, so a contest problem whose description files
    are missing used to leave a half-exported problem behind.
    """
    _add_user(database, 1, "admin", perms=["ADMIN"])
    _add_contest(database, "c1", start="-2 hour", end="-1 hour")
    _add_problem(database, "c1", "p01", point_value=3)
    _login(client, "admin")
    shutil.rmtree(os.path.join("metadata", "contests", "c1"), ignore_errors=True)

    resp = client.post("/contest/c1/problem/p01/export")

    assert resp.status_code == 302
    assert len(database.execute("SELECT * FROM problems WHERE id='c1-p01'")) == 1
    # The exported problem still has the files the problem page reads.
    for name in ("description.md", "description.html", "hints.md", "hints.html"):
        assert os.path.exists(f"metadata/problems/c1-p01/{name}")
