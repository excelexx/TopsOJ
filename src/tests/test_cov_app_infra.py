"""Behavioural coverage for application-level infrastructure.

Covers the boot-time wiring (ProxyFix, Sentry, the __main__ entrypoint), the
background settings validator, the maintenance/site-tester before_request
hooks, the health probe, the API error handler, the homepage announcement
tagging, the admin-only /database and /updateproblemrecommend routes and the
whole "TopsOJ Wrapped" annual-report cluster.
"""

import json
import logging
import os
import shutil
import sys
import types
from datetime import datetime, timezone

import flask
import pytest
import requests
from werkzeug.exceptions import NotFound
from zoneinfo import ZoneInfo

import application
import default_settings
import problem_recommend
from helpers import USER_PERM
from middlewares import ProxyFix

APP_PATH = application.__file__
with open(APP_PATH, "r", encoding="utf-8") as _handle:
    APP_CODE = compile(_handle.read(), APP_PATH, "exec")

REPORT_YEAR = 2025


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def boot_application(monkeypatch, module_name="application_boot_check"):
    """Re-execute application.py's module body in a throwaway namespace.

    The real module is imported once per process, so import-time branches
    (ProxyFix, Sentry, the __main__ entrypoint) can only be exercised by
    running the body again. TESTING is forced on so the validation thread is
    not spawned, and every logging handler the body installs is closed and
    removed afterwards so the process-wide logging config is left untouched.
    """
    monkeypatch.setattr(default_settings, "TESTING", True, raising=False)
    root = logging.getLogger()
    topsoj = logging.getLogger("TOPSOJ")
    root_handlers, topsoj_handlers = root.handlers[:], topsoj.handlers[:]
    namespace = {"__name__": module_name, "__file__": APP_PATH}
    try:
        exec(APP_CODE, namespace)
    finally:
        for log, keep in ((root, root_handlers), (topsoj, topsoj_handlers)):
            for handler in log.handlers[:]:
                if handler not in keep:
                    handler.close()
            log.handlers[:] = keep
    return namespace


def make_user(database, uid, username, perms=(), team_account=0):
    database.execute(
        (
            "INSERT INTO users (id, username, password, email, join_date, verified, "
            "team_account) VALUES(?, ?, 'x', ?, datetime('now'), 1, ?)"
        ),
        uid,
        username,
        f"{username}@example.com",
        team_account,
    )
    for perm in perms:
        database.execute(
            "INSERT INTO user_perms (user_id, perm_id) VALUES(?, ?)", uid, USER_PERM[perm]
        )


def login_as(client, uid, username, perms=()):
    with client.session_transaction() as sess:
        sess["user_id"] = uid
        sess["username"] = username
        sess["perms"] = set(USER_PERM[p] for p in perms)


class BrokenDB:
    """Stands in for the cs50 handle when the database is unreachable."""

    def execute(self, *args, **kwargs):
        raise RuntimeError("database is down")


class RecordingThread:
    """Runs the thread target inline so the test can assert on its effect."""

    def __init__(self, target=None, daemon=False, **kwargs):
        self.target = target
        self.daemon = daemon
        self.started = False

    def start(self):
        self.started = True
        self.target()


class _ListHandler(logging.Handler):
    def __init__(self):
        super().__init__()
        self.messages = []

    def emit(self, record):
        self.messages.append(record.getMessage())

    @property
    def text(self):
        return "\n".join(self.messages)


@pytest.fixture
def topsoj_logs():
    """Capture the "TOPSOJ" logger, which does not propagate to the root."""
    logger = logging.getLogger("TOPSOJ")
    handler = _ListHandler()
    logger.addHandler(handler)
    try:
        yield handler
    finally:
        logger.removeHandler(handler)


@pytest.fixture
def wrapped_seen_cleanup():
    """Delete metadata/users/<uid> trees the routes create under test."""
    created = []
    yield created
    for uid in created:
        shutil.rmtree(os.path.join("metadata", "users", str(uid)), ignore_errors=True)
    users_dir = os.path.join("metadata", "users")
    if os.path.isdir(users_dir) and not os.listdir(users_dir):
        os.rmdir(users_dir)


# ---------------------------------------------------------------------------
# boot-time wiring (module-level statements)
# ---------------------------------------------------------------------------


def test_boot_installs_proxyfix_and_scrubbing_sentry_client(monkeypatch):
    monkeypatch.setattr(default_settings, "USE_X_FORWARDED_FOR", True)
    monkeypatch.setattr(default_settings, "NUM_PROXIES", 3)
    monkeypatch.setenv("SENTRY_DSN", "https://public@example.ingest.sentry.io/42")
    monkeypatch.setenv("SENTRY_ENVIRONMENT", "staging")
    monkeypatch.setenv("SENTRY_TRACES_SAMPLE_RATE", "0.25")

    init_kwargs = {}
    fake_sdk = types.ModuleType("sentry_sdk")
    fake_sdk.init = lambda **kwargs: init_kwargs.update(kwargs)
    fake_integrations = types.ModuleType("sentry_sdk.integrations")
    fake_flask = types.ModuleType("sentry_sdk.integrations.flask")
    fake_flask.FlaskIntegration = lambda: "flask-integration"
    monkeypatch.setitem(sys.modules, "sentry_sdk", fake_sdk)
    monkeypatch.setitem(sys.modules, "sentry_sdk.integrations", fake_integrations)
    monkeypatch.setitem(sys.modules, "sentry_sdk.integrations.flask", fake_flask)

    namespace = boot_application(monkeypatch)

    booted = namespace["app"]
    assert isinstance(booted.wsgi_app, ProxyFix)
    assert booted.wsgi_app.num_proxies == 3

    assert init_kwargs["dsn"] == "https://public@example.ingest.sentry.io/42"
    assert init_kwargs["environment"] == "staging"
    assert init_kwargs["traces_sample_rate"] == 0.25
    assert init_kwargs["send_default_pii"] is False

    # The before_send hook must strip every credential-bearing field before an
    # event leaves the process.
    scrubbed = init_kwargs["before_send"](
        {
            "request": {
                "data": {"password": "hunter2"},
                "cookies": {"session": "abc"},
                "query_string": "api_key=secret",
                "headers": {
                    "Authorization": "Bearer tok",
                    "Cookie": "session=abc",
                    "X-API-Key": "k",
                    "X-Zen-Session-Token": "z",
                    "User-Agent": "pytest",
                },
            },
            "user": {"id": 7, "email": "someone@example.com"},
            "message": "boom",
        },
        None,
    )

    assert "user" not in scrubbed
    assert scrubbed["message"] == "boom"
    request_data = scrubbed["request"]
    assert "data" not in request_data
    assert "cookies" not in request_data
    assert "query_string" not in request_data
    assert request_data["headers"]["Authorization"] == "[Filtered]"
    assert request_data["headers"]["Cookie"] == "[Filtered]"
    assert request_data["headers"]["X-API-Key"] == "[Filtered]"
    assert request_data["headers"]["X-Zen-Session-Token"] == "[Filtered]"
    assert request_data["headers"]["User-Agent"] == "pytest"

    # A non-dict request payload must be left alone rather than crashing.
    assert init_kwargs["before_send"]({"request": None}, None) == {"request": None}
    assert (
        init_kwargs["before_send"]({"request": {"headers": "raw"}}, None)["request"][
            "headers"
        ]
        == "raw"
    )


def test_boot_survives_missing_sentry_package(monkeypatch, capsys):
    monkeypatch.setenv("SENTRY_DSN", "https://public@example.ingest.sentry.io/42")
    monkeypatch.setitem(sys.modules, "sentry_sdk", None)

    namespace = boot_application(monkeypatch)

    # Boot must complete even though sentry_sdk could not be imported.
    assert namespace["app"].url_map is not None
    assert "Sentry not initialized" in capsys.readouterr().err


def test_main_entrypoint_starts_threaded_server(monkeypatch):
    run_kwargs = {}
    monkeypatch.setattr(
        flask.Flask, "run", lambda self, **kwargs: run_kwargs.update(kwargs)
    )
    monkeypatch.setenv("FLASK_DEBUG", "1")

    boot_application(monkeypatch, module_name="__main__")

    assert run_kwargs == {"threaded": True, "debug": True, "port": 5000}


def test_log_records_without_a_section_get_a_default(tmp_path):
    section_filter = application._SectionDefaultFilter()
    bare = logging.LogRecord("TOPSOJ", logging.INFO, __file__, 1, "msg", None, None)
    assert section_filter.filter(bare) is True
    assert bare.section == "general"
    # An explicit section must survive untouched.
    tagged = logging.LogRecord("TOPSOJ", logging.INFO, __file__, 1, "msg", None, None)
    tagged.section = "auth"
    assert section_filter.filter(tagged) is True
    assert tagged.section == "auth"
    # The handler's format string interpolates {section}, so the filter is what
    # keeps a section-less record from blowing up during formatting.
    assert "[general]" in application.LOG_HANDLER.formatter.format(bare)


# ---------------------------------------------------------------------------
# _validate_settings
# ---------------------------------------------------------------------------


def _quiet_settings(monkeypatch):
    monkeypatch.setattr(application, "send_email", lambda *a, **k: True)
    monkeypatch.setitem(application.app.config, "USE_CAPTCHA", False)
    monkeypatch.setitem(application.app.config, "USE_HOMEPAGE", False)


def test_validate_settings_reports_bad_mail_credentials(monkeypatch, caplog):
    _quiet_settings(monkeypatch)

    def explode(*args, **kwargs):
        raise RuntimeError("SMTP auth rejected")

    monkeypatch.setattr(application, "send_email", explode)
    with caplog.at_level(logging.DEBUG):
        application._validate_settings()
    assert "Settings validation: Email credentials invalid." in caplog.text
    assert "SMTP auth rejected" in caplog.text


def test_validate_settings_accepts_working_mail(monkeypatch, caplog):
    _quiet_settings(monkeypatch)
    sent = []
    monkeypatch.setattr(
        application, "send_email", lambda *args, **kwargs: sent.append(args) or True
    )
    with caplog.at_level(logging.DEBUG):
        application._validate_settings()
    assert sent, "the validator must send a probe email"
    assert "Settings validation: Email credentials valid." in caplog.text


def _fake_requests(monkeypatch, post):
    monkeypatch.setattr(
        application,
        "requests",
        types.SimpleNamespace(post=post, RequestException=requests.RequestException),
    )


class FakeResponse:
    def __init__(self, payload=None, error=None):
        self._payload = payload
        self._error = error

    def raise_for_status(self):
        if self._error:
            raise self._error

    def json(self):
        if self._payload is None:
            raise ValueError("not json")
        return self._payload


def test_validate_settings_handles_captcha_transport_failure(monkeypatch, caplog):
    _quiet_settings(monkeypatch)
    monkeypatch.setitem(application.app.config, "USE_CAPTCHA", True)
    _fake_requests(
        monkeypatch,
        lambda *a, **k: FakeResponse(
            error=requests.RequestException("hcaptcha unreachable")
        ),
    )
    with caplog.at_level(logging.DEBUG):
        application._validate_settings()
    assert "Settings validation: hCaptcha request failed." in caplog.text
    assert "hcaptcha unreachable" in caplog.text


def test_validate_settings_accepts_valid_captcha_credentials(monkeypatch, caplog):
    _quiet_settings(monkeypatch)
    monkeypatch.setitem(application.app.config, "USE_CAPTCHA", True)
    monkeypatch.setitem(application.app.config, "HCAPTCHA_SECRET", "s3cret")
    monkeypatch.setitem(application.app.config, "HCAPTCHA_SITE", "sitekey")
    calls = []

    def post(url, data=None, timeout=None):
        calls.append((url, data, timeout))
        # A single error code means only the placeholder response was rejected.
        return FakeResponse(payload={"error-codes": ["invalid-input-response"]})

    _fake_requests(monkeypatch, post)
    with caplog.at_level(logging.DEBUG):
        application._validate_settings()

    url, data, timeout = calls[0]
    assert url == "https://hcaptcha.com/siteverify"
    assert data == {"secret": "s3cret", "response": "placeholder", "sitekey": "sitekey"}
    assert timeout == application.app.config["EXTERNAL_REQUEST_TIMEOUT"]
    assert "Settings validation: hCaptcha credentials valid." in caplog.text


def test_validate_settings_rejects_bad_captcha_credentials(monkeypatch, caplog):
    _quiet_settings(monkeypatch)
    monkeypatch.setitem(application.app.config, "USE_CAPTCHA", True)
    _fake_requests(
        monkeypatch,
        lambda *a, **k: FakeResponse(
            payload={"error-codes": ["invalid-input-response", "invalid-input-secret"]}
        ),
    )
    with caplog.at_level(logging.DEBUG):
        application._validate_settings()
    assert "Settings validation: hCaptcha credentials invalid." in caplog.text


def test_validate_settings_checks_homepage_file(monkeypatch, caplog, tmp_path):
    _quiet_settings(monkeypatch)
    monkeypatch.setitem(application.app.config, "USE_HOMEPAGE", True)
    missing = tmp_path / "homepage.html"
    monkeypatch.setitem(application.app.config, "HOMEPAGE_FILE", str(missing))
    with caplog.at_level(logging.DEBUG):
        application._validate_settings()
    assert "Settings validation: Homepage file nonexistent." in caplog.text

    caplog.clear()
    missing.write_text("<h1>hi</h1>", encoding="utf-8")
    with caplog.at_level(logging.DEBUG):
        application._validate_settings()
    assert "Settings validation: Homepage file exists." in caplog.text


# ---------------------------------------------------------------------------
# before_request hooks
# ---------------------------------------------------------------------------


def test_maintenance_mode_blocks_api_for_non_staff(client, database):
    make_user(database, 1, "regular")
    login_as(client, 1, "regular")
    open("maintenance_mode", "w").close()
    try:
        resp = client.get("/api/")
        assert resp.status_code == 503
        body = json.loads(resp.data)
        assert body["status"] == "fail"
        assert body["message"] == "The site is currently undergoing maintenance"
    finally:
        os.remove("maintenance_mode")


def test_maintenance_mode_lets_admins_through_the_api(client, database):
    make_user(database, 1, "boss", perms=["ADMIN"])
    login_as(client, 1, "boss", perms=["ADMIN"])
    open("maintenance_mode", "w").close()
    try:
        resp = client.get("/api/")
        # The hook returns None, so the real /api/ handler runs and redirects.
        assert resp.status_code == 302
        assert "TOPSOJ-API" in resp.headers["Location"]
    finally:
        os.remove("maintenance_mode")


def test_maintenance_mode_never_blocks_anonymous_api_without_the_flag(client, database):
    resp = client.get("/api/")
    assert resp.status_code == 302


def test_site_testers_are_warned_on_every_page(client, database):
    make_user(database, 1, "tester", perms=["SITE_TESTER"])
    login_as(client, 1, "tester", perms=["SITE_TESTER"])
    resp = client.get("/")
    assert resp.status_code == 200
    assert b"You are in site testing mode, some features may be broken." in resp.data


def test_regular_users_get_no_site_testing_banner(client, database):
    make_user(database, 1, "regular")
    login_as(client, 1, "regular")
    resp = client.get("/")
    assert resp.status_code == 200
    assert b"site testing mode" not in resp.data


# ---------------------------------------------------------------------------
# homepage announcement tagging
# ---------------------------------------------------------------------------


def test_index_derives_tags_from_announcement_titles(client, database):
    make_user(database, 1, "reader")
    login_as(client, 1, "reader")
    titles = [
        (1, "Fall Contest signups"),
        (2, "Scheduled maintenance tonight"),
        (3, "Platform update v2"),
        (4, "New release notes"),
        (5, "Club meet on Friday"),
        (6, "Welcome to the event"),
        (7, "Just a note"),
    ]
    for announcement_id, name in titles:
        database.execute(
            "INSERT INTO announcements (id, name, date) VALUES(?, ?, datetime('now'))",
            announcement_id,
            name,
        )

    resp = client.get("/")
    assert resp.status_code == 200
    body = resp.data.decode()
    assert 'data-tags="contest,general"' in body
    assert 'data-tags="general,maintenance"' in body
    assert body.count('data-tags="general,update"') == 2  # "update" and "release"
    assert body.count('data-tags="event,general"') == 2  # "meet" and "event"
    assert 'data-tags="general"' in body


# ---------------------------------------------------------------------------
# /healthz
# ---------------------------------------------------------------------------


def test_healthz_reports_unhealthy_when_the_database_is_down(
    client, monkeypatch, topsoj_logs
):
    healthy = client.get("/healthz")
    assert healthy.status_code == 200
    assert json.loads(healthy.data) == {"status": "ok"}

    monkeypatch.setattr(application, "db", BrokenDB())
    resp = client.get("/healthz")
    assert resp.status_code == 503
    assert json.loads(resp.data) == {"status": "unhealthy"}
    assert "Health check DB ping failed: database is down" in topsoj_logs.text


# ---------------------------------------------------------------------------
# error handler
# ---------------------------------------------------------------------------


def test_api_errorhandler_hides_tracebacks_on_500(client, topsoj_logs):
    app = client.application
    with app.test_request_context("/api/problems"):
        try:
            raise ValueError("secret internal detail")
        except ValueError as exc:
            resp = application.errorhandler(exc)
    assert resp.status_code == 500
    body = json.loads(resp.get_data())
    assert body == {"status": "fail", "message": "Internal Server Error"}
    # The traceback belongs in the log, never in the API response.
    assert b"secret internal detail" not in resp.get_data()
    assert "secret internal detail" in topsoj_logs.text


def test_api_errorhandler_passes_through_client_errors(client):
    app = client.application
    with app.test_request_context("/api/problems"):
        resp = application.errorhandler(NotFound())
    assert resp.status_code == 404
    assert json.loads(resp.get_data())["status"] == "fail"


# ---------------------------------------------------------------------------
# /updateproblemrecommend and /database
# ---------------------------------------------------------------------------


def test_update_pr_runs_the_recommender_in_the_background(client, database, monkeypatch):
    make_user(database, 1, "boss", perms=["ADMIN"])
    login_as(client, 1, "boss", perms=["ADMIN"])

    ran = []
    monkeypatch.setattr(problem_recommend, "update_interest", lambda: ran.append(True))
    threads = []

    def spawn(target=None, **kwargs):
        thread = RecordingThread(target=target, **kwargs)
        threads.append(thread)
        return thread

    monkeypatch.setattr(application, "threading", types.SimpleNamespace(Thread=spawn))

    resp = client.get("/updateproblemrecommend")
    assert resp.status_code == 302
    assert resp.headers["Location"] == "/admin/console"
    assert len(threads) == 1
    assert threads[0].daemon is True and threads[0].started
    assert ran == [True], "update_pr_calc must invoke the recommender"

    follow = client.get("/admin/console")
    assert b"Successfully started" in follow.data


def test_update_pr_is_refused_to_non_admins(client, database, monkeypatch):
    make_user(database, 1, "regular")
    login_as(client, 1, "regular")
    ran = []
    monkeypatch.setattr(problem_recommend, "update_interest", lambda: ran.append(True))
    resp = client.get("/updateproblemrecommend")
    assert resp.status_code == 302
    assert resp.headers["Location"] == "/"
    assert ran == []


def test_update_pr_calc_delegates_to_problem_recommend(monkeypatch):
    ran = []
    monkeypatch.setattr(
        problem_recommend, "update_interest", lambda: ran.append("called")
    )
    application.update_pr_calc()
    assert ran == ["called"]


def test_database_page_is_admin_only(client, database, monkeypatch):
    monkeypatch.setattr(
        application, "cdb", lambda name: f"- Table: {name}\n  - Column: id\n"
    )

    make_user(database, 1, "regular")
    login_as(client, 1, "regular")
    denied = client.get("/database")
    assert denied.status_code == 302
    assert denied.headers["Location"] == "/"

    make_user(database, 2, "boss", perms=["SUPERADMIN"])
    login_as(client, 2, "boss", perms=["SUPERADMIN"])
    allowed = client.get("/database")
    assert allowed.status_code == 200
    body = allowed.data.decode()
    assert "database: - Table: database.db" in body
    assert "problem database: - Table: problemdatabase.db" in body
    # Newlines are converted to <br> so the dump renders as HTML.
    assert "<br>" in body


# ---------------------------------------------------------------------------
# annual report / wrapped helpers
# ---------------------------------------------------------------------------


def test_parse_expiration_normalises_to_utc():
    naive = application.parse_expiration("2026-03-01T12:00:00")
    assert naive == datetime(2026, 3, 1, 12, 0, tzinfo=timezone.utc)

    aware = application.parse_expiration("2026-03-01T12:00:00+05:00")
    assert aware == datetime(2026, 3, 1, 7, 0, tzinfo=timezone.utc)
    assert aware.tzinfo is timezone.utc

    with pytest.raises(ValueError):
        application.parse_expiration("not-a-date")


def test_annual_report_window_covers_a_full_eastern_year():
    start, end = application.annual_report_window(2025)
    assert start == datetime(2025, 1, 1, 5, 0, tzinfo=timezone.utc)  # EST is UTC-5
    assert end == datetime(2026, 1, 1, 5, 0, tzinfo=timezone.utc)
    eastern = ZoneInfo("America/New_York")
    assert start.astimezone(eastern).hour == end.astimezone(eastern).hour == 0


def test_annual_report_release_is_gated_on_the_flag_file(monkeypatch, tmp_path):
    flag = tmp_path / "release.txt"
    monkeypatch.setitem(application.app.config, "ANNUAL_REPORT_RELEASE_FILE", str(flag))
    assert application.annual_report_release_enabled() is False
    flag.write_text("go", encoding="utf-8")
    assert application.annual_report_release_enabled() is True

    monkeypatch.setitem(application.app.config, "ANNUAL_REPORT_RELEASE_FILE", "")
    assert application.annual_report_release_enabled() is False


def test_user_has_annual_report_counts_only_in_window_solves(client, database):
    make_user(database, 1, "solver")
    make_user(database, 2, "lurker")

    assert application.user_has_annual_report(None, REPORT_YEAR) is False

    # Nothing solved yet.
    assert not application.user_has_annual_report(1, REPORT_YEAR)

    database.execute(
        (
            "INSERT INTO submissions (date, user_id, problem_id, correct) "
            "VALUES('2024-06-01 12:00:00', 1, 'old', 1)"
        )
    )
    assert not application.user_has_annual_report(1, REPORT_YEAR)

    database.execute(
        (
            "INSERT INTO submissions (date, user_id, problem_id, correct) "
            "VALUES('2025-06-01 12:00:00', 1, 'p1', 0)"
        )
    )
    assert not application.user_has_annual_report(1, REPORT_YEAR)

    database.execute(
        (
            "INSERT INTO submissions (date, user_id, problem_id, correct) "
            "VALUES('2025-06-01 12:05:00', 1, 'p1', 1)"
        )
    )
    assert application.user_has_annual_report(1, REPORT_YEAR)
    # Another user's solve must not count.
    assert not application.user_has_annual_report(2, REPORT_YEAR)


@pytest.mark.parametrize(
    ("timestamp", "eligible"),
    (
        ("2025-01-01T04:59:59.999999Z", False),
        ("2025-01-01 05:00:00", True),
        ("2026-01-01 04:59:59.999999", True),
        ("2026-01-01 05:00:00", False),
        ("2026-01-01T05:00:00.000001Z", False),
    ),
)
def test_user_has_annual_report_uses_eastern_midnight_edges(
    client, database, timestamp, eligible
):
    make_user(database, 1, "solver")
    database.execute(
        "INSERT INTO submissions(date, user_id, problem_id, correct) VALUES(?, 1, 'p1', 1)",
        timestamp,
    )

    assert application.user_has_annual_report(1, REPORT_YEAR) is eligible


def test_wrapped_seen_marker_is_per_user_and_idempotent(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    assert application.wrapped_seen_path(9, 2025) == os.path.join(
        "metadata", "users", "9", "wrapped_seen_2025.txt"
    )

    assert application.user_has_seen_wrapped(None, 2025) is False
    application.mark_wrapped_seen(None, 2025)
    assert not os.path.exists(os.path.join("metadata", "users"))

    assert application.user_has_seen_wrapped(9, 2025) is False
    application.mark_wrapped_seen(9, 2025)
    marker = tmp_path / "metadata" / "users" / "9" / "wrapped_seen_2025.txt"
    assert marker.exists()
    assert application.user_has_seen_wrapped(9, 2025) is True

    # A second call must not clobber the existing marker.
    marker.write_text("kept", encoding="utf-8")
    application.mark_wrapped_seen(9, 2025)
    assert marker.read_text(encoding="utf-8") == "kept"

    # A different year is tracked separately.
    assert application.user_has_seen_wrapped(9, 2024) is False


def test_inject_wrapped_context_caches_eligibility_in_the_session(
    monkeypatch, client, tmp_path
):
    app = client.application
    flag = tmp_path / "release.txt"
    monkeypatch.setitem(app.config, "ANNUAL_REPORT_RELEASE_FILE", str(flag))

    with app.test_request_context("/"):
        flask.session["user_id"] = 5
        context = application.inject_wrapped_context()
        assert context["wrapped_release_enabled"] is False
        assert context["wrapped_available"] is False
        assert "wrapped_eligible" not in flask.session

    flag.write_text("go", encoding="utf-8")
    lookups = []
    monkeypatch.setattr(
        application,
        "user_has_annual_report",
        lambda uid, year: lookups.append((uid, year)) or True,
    )

    with app.test_request_context("/"):
        flask.session["user_id"] = 5
        flask.session["wrapped_pending"] = True
        context = application.inject_wrapped_context()
        assert context["wrapped_release_enabled"] is True
        assert context["wrapped_available"] is True
        assert context["wrapped_pending"] is True
        assert context["wrapped_year"] == app.config["ANNUAL_REPORT_YEAR"]
        assert flask.session["wrapped_eligible"] is True
        # A second call inside the same session reuses the cached value.
        application.inject_wrapped_context()
        assert lookups == [(5, app.config["ANNUAL_REPORT_YEAR"])]

    # Anonymous visitors never trigger the lookup.
    with app.test_request_context("/"):
        context = application.inject_wrapped_context()
        assert context["wrapped_available"] is False
    assert lookups == [(5, app.config["ANNUAL_REPORT_YEAR"])]


# ---------------------------------------------------------------------------
# annual report routes
# ---------------------------------------------------------------------------


def test_year_in_review_redirects_until_the_feature_ships(
    client, database, monkeypatch, tmp_path
):
    make_user(database, 1, "reader")
    login_as(client, 1, "reader")
    monkeypatch.setitem(
        application.app.config,
        "ANNUAL_REPORT_RELEASE_FILE",
        str(tmp_path / "missing.txt"),
    )
    resp = client.get("/year-in-review")
    assert resp.status_code == 302
    assert resp.headers["Location"] == "/"


def test_year_in_review_preview_requires_superadmin(
    client, database, monkeypatch, tmp_path
):
    monkeypatch.setitem(
        application.app.config,
        "ANNUAL_REPORT_RELEASE_FILE",
        str(tmp_path / "missing.txt"),
    )
    make_user(database, 1, "boss", perms=["ADMIN"])
    login_as(client, 1, "boss", perms=["ADMIN"])
    assert client.get("/year-in-review?preview=1").status_code == 403


def test_year_in_review_preview_renders_for_superadmin(
    client, database, monkeypatch, tmp_path, wrapped_seen_cleanup
):
    monkeypatch.setitem(
        application.app.config,
        "ANNUAL_REPORT_RELEASE_FILE",
        str(tmp_path / "missing.txt"),
    )
    make_user(database, 1, "root", perms=["SUPERADMIN"])
    login_as(client, 1, "root", perms=["SUPERADMIN"])
    wrapped_seen_cleanup.append(1)

    resp = client.get("/year-in-review?preview=1")
    assert resp.status_code == 200
    assert b"wrap-summary" in resp.data
    with client.session_transaction() as sess:
        assert sess["wrapped_seen"] is True
        assert sess["wrapped_pending"] is False


def test_year_in_review_marks_the_report_seen_once_released(
    client, database, monkeypatch, tmp_path, wrapped_seen_cleanup
):
    flag = tmp_path / "release.txt"
    flag.write_text("go", encoding="utf-8")
    monkeypatch.setitem(application.app.config, "ANNUAL_REPORT_RELEASE_FILE", str(flag))
    make_user(database, 3, "reader")
    login_as(client, 3, "reader")
    with client.session_transaction() as sess:
        sess["wrapped_pending"] = True
    wrapped_seen_cleanup.append(3)

    year = application.app.config["ANNUAL_REPORT_YEAR"]
    assert not application.user_has_seen_wrapped(3, year)

    resp = client.get("/year-in-review")
    assert resp.status_code == 200
    assert application.user_has_seen_wrapped(3, year)
    with client.session_transaction() as sess:
        assert sess["wrapped_pending"] is False
        assert sess["wrapped_seen"] is True


def test_year_in_review_requires_login(client, database):
    resp = client.get("/year-in-review")
    assert resp.status_code == 302
    assert "/login-required" in resp.headers["Location"]


def test_wrapped_dismiss_clears_the_pending_prompt(client, database):
    make_user(database, 1, "reader")
    login_as(client, 1, "reader")
    with client.session_transaction() as sess:
        sess["wrapped_pending"] = True

    resp = client.post("/wrapped/dismiss")
    assert resp.status_code == 200
    assert json.loads(resp.data) == {"status": "success", "data": {"dismissed": True}}
    with client.session_transaction() as sess:
        assert sess["wrapped_pending"] is False


def test_wrapped_prompted_clears_the_pending_prompt(client, database):
    make_user(database, 1, "reader")
    login_as(client, 1, "reader")
    with client.session_transaction() as sess:
        sess["wrapped_pending"] = True

    resp = client.post("/wrapped/prompted")
    assert resp.status_code == 200
    assert json.loads(resp.data) == {"status": "success", "data": {"prompted": True}}
    with client.session_transaction() as sess:
        assert sess["wrapped_pending"] is False


def test_wrapped_endpoints_require_login(client, database):
    for path in ("/wrapped/dismiss", "/wrapped/prompted"):
        resp = client.post(path)
        assert resp.status_code == 302
        assert "/login-required" in resp.headers["Location"]


# ---------------------------------------------------------------------------
# daily_tasks maintenance script
# ---------------------------------------------------------------------------


def test_daily_tasks_replaces_a_previous_metadata_backup(monkeypatch, tmp_path):
    import importlib

    import daily_tasks

    monkeypatch.chdir(tmp_path)
    (tmp_path / "metadata").mkdir()
    (tmp_path / "metadata" / "keep.txt").write_text("v1", encoding="utf-8")
    (tmp_path / "logs").mkdir()

    importlib.reload(daily_tasks)
    backup = tmp_path / "backups" / "metadata" / "keep.txt"
    assert backup.read_text(encoding="utf-8") == "v1"

    # Second run: the backup directory already exists and must be replaced, not
    # merged, so a file deleted from metadata/ disappears from the backup too.
    (tmp_path / "metadata" / "keep.txt").write_text("v2", encoding="utf-8")
    (tmp_path / "metadata" / "gone.txt").write_text("x", encoding="utf-8")
    importlib.reload(daily_tasks)
    assert backup.read_text(encoding="utf-8") == "v2"
    assert (tmp_path / "backups" / "metadata" / "gone.txt").exists()

    (tmp_path / "metadata" / "gone.txt").unlink()
    importlib.reload(daily_tasks)
    assert not (tmp_path / "backups" / "metadata" / "gone.txt").exists()
