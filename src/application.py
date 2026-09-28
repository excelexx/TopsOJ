import logging
from logging.handlers import RotatingFileHandler
import traceback
import os
import json
import requests
import sys
import zipfile
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo
import random
import math
import quicksort
from urllib.parse import urlencode

UTC = timezone.utc

import warnings

warnings.filterwarnings("ignore", category=DeprecationWarning)

import jwt
import time
from flask import (
    abort,
    Flask,
    flash,
    g,
    redirect,
    render_template,
    request,
    Response,
    send_from_directory,
    session,
    url_for,
)
from flask_mail import Mail
from flask_session import Session
from flask_wtf.csrf import CSRFProtect
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from werkzeug.exceptions import HTTPException, InternalServerError, default_exceptions
from werkzeug.security import check_password_hash, generate_password_hash

from helpers import *  # noqa
from db import *
from middlewares import ProxyFix
from database_structure_indicator import *
from services.answers import submission_is_correct, uses_math_answers
from services.cache import query_cache
from services.leaderboard import competition_rank
from services.mock import NO_ANSWER, plan_mock_save, ordered_answers
from services.search import problem_ids_for_keywords, index_problem_keywords
from services.problem_feedback import (
    ensure_problem_upvotes_table,
    ensure_difficulty_votes_table,
)
from services.submission_visibility import public_submission_predicate
import problem_recommend
import changelog_data
import contest_promo
import sponsors
import ratings
from services import registration
from services import site_config
import mock_contests
from services import mock_catalog
import threading
from curriculum import (
    CurriculumValidationError,
    load_curriculum_payload,
    persist_course_package,
    validate_course_package,
)
from team_data import (
    TeamSchemaError,
    fetch_team_sections,
    fetch_team_members,
    fetch_team_flex_items,
    require_team_schema,
)

app = Flask(__name__)

# Rate-limit storage. Defaults to in-memory (per-process), which does NOT share
# counters across gunicorn workers; set TOPSOJ_RATELIMIT_STORAGE_URI to a shared
# backend (e.g. redis://host:6379) in multi-worker deployments so limits are
# enforced globally. Read from the env here because the limiter is constructed
# before app.config is populated.
# Rate limiting can be switched off wholesale with TOPSOJ_RATELIMIT_ENABLED=0.
# A contest room shares one NAT address, so a per-minute cap reads an entire
# school as one client and locks all of them out at once. This must be set on
# the constructor, not in default_settings: init_app snapshots the flag with
# config.setdefault(), and app.config is not populated until further below.
# Switching it off also removes login brute-force protection, so it is a
# contest-day measure to be reverted afterwards, never a default.
RATELIMIT_ENABLED = os.environ.get(
    "TOPSOJ_RATELIMIT_ENABLED", "1"
).strip().lower() not in ("0", "false", "no", "off")

limiter = Limiter(
    get_remote_address,
    app=app,
    storage_uri=os.environ.get("TOPSOJ_RATELIMIT_STORAGE_URI", "memory://"),
    enabled=RATELIMIT_ENABLED,
)

# Load an optional deployment-specific settings.py first, then default_settings.
# default_settings is loaded unconditionally (and last) so the app always boots
# with a complete config -- even when settings.py is absent -- and so the
# env-var-driven defaults take effect. Configure the app via environment
# variables (preferred) or by editing default_settings.py.
try:
    app.config.from_object('settings')
except Exception as e:
    sys.stderr.write(f"No settings.py loaded ({e}); using default_settings/env.\n")
app.config.from_object('default_settings')

app.jinja_env.globals['CLUB_NAME'] = app.config['CLUB_NAME']
app.jinja_env.globals['USE_CAPTCHA'] = app.config['USE_CAPTCHA']
app.jinja_env.globals.update(check_perm=check_perm)
# Lets a template ask whether a problem's category accepts any equivalent
# form of an answer, so the answer box can offer a LaTeX preview there.
app.jinja_env.globals.update(uses_math_answers=uses_math_answers)


def parse_expiration(value):
    """Parse ISO date strings with optional timezone into aware UTC datetimes."""
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)
    return dt


def annual_report_release_enabled():
    release_file = app.config.get("ANNUAL_REPORT_RELEASE_FILE")
    return bool(release_file and os.path.exists(release_file))


def annual_report_window(year):
    eastern = ZoneInfo("America/New_York")
    start_eastern = datetime(year, 1, 1, 0, 0, 0, tzinfo=eastern)
    end_eastern = datetime(year, 12, 31, 23, 59, 0, tzinfo=eastern)
    return start_eastern.astimezone(timezone.utc), end_eastern.astimezone(timezone.utc)


def user_has_annual_report(user_id, year):
    if not user_id:
        return False
    start_date, end_date = annual_report_window(year)
    rows = db.execute(
        (
            "SELECT COUNT(DISTINCT problem_id) AS cnt FROM submissions "
            "WHERE correct = 1 AND user_id = ? AND date >= ? AND date <= ?"
        ),
        user_id,
        start_date,
        end_date,
    )
    return rows and rows[0]["cnt"] > 0


def wrapped_seen_path(user_id, year):
    return os.path.join("metadata", "users", str(user_id), f"wrapped_seen_{year}.txt")


def user_has_seen_wrapped(user_id, year):
    if not user_id:
        return False
    return os.path.exists(wrapped_seen_path(user_id, year))


def mark_wrapped_seen(user_id, year):
    if not user_id:
        return
    user_dir = os.path.join("metadata", "users", str(user_id))
    os.makedirs(user_dir, exist_ok=True)
    seen_path = wrapped_seen_path(user_id, year)
    if not os.path.exists(seen_path):
        open(seen_path, "a").close()


@app.context_processor
def inject_current_year():
    """Expose the current year so the footer can render it server-side.

    It used to be filled in by JavaScript on DOMContentLoaded, which left a
    visibly empty copyright line on every first paint.
    """
    return dict(current_year=datetime.now().year)


@app.context_processor
def inject_contest_promo():
    """Expose the contest promotion to every template.

    layout.html links to it from the nav on every page, so this cannot be
    passed per-route. Returns None when the promotion is switched off.
    """
    return dict(promo=contest_promo.active(db))


@app.context_processor
def inject_sponsors():
    """Expose the sponsor list to every template.

    Both the homepage and the contest page render it, and neither is the only
    caller, so this rides along on the context rather than being threaded
    through each route.
    """
    return dict(sponsors=sponsors.active())


@app.context_processor
def inject_wrapped_context():
    release_enabled = annual_report_release_enabled()
    eligible = False
    report_year = app.config.get("ANNUAL_REPORT_YEAR", 2025)
    if session.get("user_id") and release_enabled:
        eligible = session.get("wrapped_eligible")
        if eligible is None:
            eligible = user_has_annual_report(session.get("user_id"), report_year)
            session["wrapped_eligible"] = eligible
    return dict(
        wrapped_release_enabled=release_enabled,
        wrapped_available=bool(eligible),
        wrapped_pending=bool(
            session.get("wrapped_pending") and eligible and release_enabled
        ),
        wrapped_seen=bool(session.get("wrapped_seen")),
        wrapped_year=report_year,
    )


# Add middlewares
if app.config["USE_X_FORWARDED_FOR"]:
    app.wsgi_app = ProxyFix(app.wsgi_app, num_proxies=app.config.get("NUM_PROXIES", 1))

# Configure logging
# Rotate the log file so it can't grow without bound and fill the disk. Size
# and retention are configurable via env (defaults: 10 MB x 10 files).
LOG_HANDLER = RotatingFileHandler(
    app.config['LOGGING_FILE_LOCATION'],
    maxBytes=int(os.environ.get("TOPSOJ_LOG_MAX_BYTES", 10 * 1024 * 1024)),
    backupCount=int(os.environ.get("TOPSOJ_LOG_BACKUP_COUNT", 10)),
)
LOG_HANDLER.setFormatter(
    logging.Formatter(
        fmt="[TOPSOJ] [{section}] [{levelname}] [{asctime}] {message}", style='{'
    )
)


class _SectionDefaultFilter(logging.Filter):
    """Ensure every record has a ``section`` attribute.

    The handler format references ``{section}``; records logged without
    ``extra={"section": ...}`` would otherwise raise during formatting.
    """

    def filter(self, record):
        if not hasattr(record, "section"):
            record.section = "general"
        return True


LOG_HANDLER.addFilter(_SectionDefaultFilter())
logger = logging.getLogger("TOPSOJ")
logger.addHandler(LOG_HANDLER)
logger.propagate = False
# Route library/root logs through the same rotating handler (instead of a
# second, non-rotating FileHandler on the same path, which would have left the
# file unbounded and could corrupt rotation) plus the console.
root_logger = logging.getLogger()
for handler in root_logger.handlers[:]:
    root_logger.removeHandler(handler)
root_logger.setLevel(logging.DEBUG)
root_logger.addHandler(LOG_HANDLER)
root_logger.addHandler(logging.StreamHandler())

# Optional remote error monitoring. Only activates when SENTRY_DSN is set and
# sentry-sdk is installed (pip install sentry-sdk); otherwise it's a no-op, so
# dev/CI are unaffected and no hard dependency is added.
SENTRY_DSN = os.environ.get("SENTRY_DSN")
if SENTRY_DSN:
    try:
        import sentry_sdk
        from sentry_sdk.integrations.flask import FlaskIntegration

        def _scrub_sentry_event(event, hint):
            request_data = event.get("request")
            if isinstance(request_data, dict):
                request_data.pop("data", None)
                request_data.pop("cookies", None)
                headers = request_data.get("headers")
                if isinstance(headers, dict):
                    for key in list(headers):
                        if key.lower() in {
                            "authorization",
                            "cookie",
                            "x-api-key",
                            "x-zen-session-token",
                        }:
                            headers[key] = "[Filtered]"
                # Query strings can contain legacy API keys/reset tokens.
                request_data.pop("query_string", None)
            event.pop("user", None)
            return event

        sentry_sdk.init(
            dsn=SENTRY_DSN,
            integrations=[FlaskIntegration()],
            traces_sample_rate=float(os.environ.get("SENTRY_TRACES_SAMPLE_RATE", 0.0)),
            environment=os.environ.get("SENTRY_ENVIRONMENT", "production"),
            send_default_pii=False,
            before_send=_scrub_sentry_event,
        )
        logger.info("Sentry error monitoring enabled", extra={"section": "general"})
    except Exception as exc:  # missing package or bad config must not break boot
        sys.stderr.write(f"Sentry not initialized: {exc}\n")

# Configure flask-session
Session(app)
# Optional Redis session backend (set TOPSOJ_SESSION_REDIS_URL). Unset keeps the
# filesystem backend above. See topsoj_sessions.py for the why.
from topsoj_sessions import install_redis_sessions  # noqa: E402
install_redis_sessions(app)

# Configure flask-mail
mail = Mail(app)

# Configure flask-WTF
csrf = CSRFProtect(app)
csrf.init_app(app)

# Load API
from views.api import api as view_api  # noqa
from views.contest import api as view_contest  # noqa
from views.course import api as view_course  # noqa
from views.problem import api as view_problem  # noqa
from views.admin import api as view_admin  # noqa
from views.organization import api as view_organization  # noqa
from views.tournament import api as view_tournament
from views.zen import zen as view_zen
from views.teams import teams as view_teams
from views.interventions import api as view_interventions  # noqa

app.register_blueprint(view_api, url_prefix="/api")
app.register_blueprint(view_contest, url_prefix="/contest")
app.register_blueprint(view_course)
app.register_blueprint(view_problem, url_prefix="/problem")
app.register_blueprint(view_admin, url_prefix="/admin")
app.register_blueprint(view_organization, url_prefix="/organization")
app.register_blueprint(view_tournament, url_prefix="/tournament")
app.register_blueprint(view_zen)
app.register_blueprint(view_teams, url_prefix="/teams")
app.register_blueprint(view_interventions)


# Validate settings.
#
# This makes outbound network calls (an SMTP handshake to test the mail
# credentials, and an hCaptcha request). These MUST NOT run inline at import
# time: gunicorn imports this module to boot each worker, and smtplib opens its
# connection with no timeout, so an unreachable/slow mail server blocks worker
# boot forever. gunicorn then kills the worker that never signalled readiness,
# and the proxy in front returns 502 Bad Gateway. Run the checks in a background
# daemon thread so worker boot always completes immediately.
def _validate_settings():
    with app.app_context():
        try:
            send_email(
                'TOPSOJ Email Setup',
                app.config['MAIL_DEFAULT_SENDER'],
                [app.config['MAIL_DEFAULT_SENDER']],
                (
                    'This email tests your configured email settings for TOPSOJ. '
                    '<b>Please note that HTML is supported.</b> '
                    'Please ignore this email.'
                ),
            )
        except Exception as error:
            logging.warning("Settings validation: Email credentials invalid.")
            logging.warning(str(error))
        else:
            logging.debug("Settings validation: Email credentials valid.")
        if app.config['USE_CAPTCHA']:
            try:
                captcha = requests.post(
                    'https://hcaptcha.com/siteverify',
                    data={
                        'secret': app.config['HCAPTCHA_SECRET'],
                        'response': "placeholder",
                        'sitekey': app.config['HCAPTCHA_SITE'],
                    },
                    timeout=app.config.get("EXTERNAL_REQUEST_TIMEOUT", 8),
                )
                captcha.raise_for_status()
                captcha_payload = captcha.json()
            except (requests.RequestException, ValueError) as error:
                logging.warning("Settings validation: hCaptcha request failed.")
                logging.warning(str(error))
            else:
                if (
                    len(captcha_payload.get("error-codes", [])) == 1
                ):  # only error is invalid input
                    logging.debug("Settings validation: hCaptcha credentials valid.")
                else:
                    logging.warning("Settings validation: hCaptcha credentials invalid.")
        if app.config['USE_HOMEPAGE']:
            if os.path.isfile(app.config['HOMEPAGE_FILE']):
                logging.debug("Settings validation: Homepage file exists.")
            else:
                logging.warning("Settings validation: Homepage file nonexistent.")


if not app.config['TESTING'] and "pytest" not in sys.modules:
    # Unreachable under the test suite by construction: the guard above exists
    # precisely to keep this background thread (which performs live settings
    # validation, including network checks) from starting during pytest.
    threading.Thread(target=_validate_settings, daemon=True).start()  # pragma: no cover


@app.before_request
def enforce_session_authorization_version():
    if session.get("user_id"):
        validate_session_account()


@app.before_request
def check_for_maintenance():
    # Don't prevent login, asset fetches, or health checks
    if (
        request.path == '/login'
        or request.path.startswith('/assets/')
        or request.path == '/healthz'
    ):
        return

    maintenance_mode = bool(os.path.exists('maintenance_mode'))
    if maintenance_mode:
        if request.path.startswith('/api/'):
            if not check_perm(["ADMIN", "SUPERADMIN", "SITE_TESTER"], api_get_perms()):
                return json_fail("The site is currently undergoing maintenance", 503)
            else:
                return

        # Prevent Internal Server error if session only contains CSRF token
        if not check_perm(["ADMIN", "SUPERADMIN", "SITE_TESTER"]):
            return render_template("error/maintenance.html"), 503
        else:
            flash("Maintenance mode is enabled", "maintenance")


@app.before_request
def check_for_testing():
    if check_perm(["SITE_TESTER"]):
        flash("You are in site testing mode, some features may be broken.", "testing")


@app.before_request
def check_for_team():
    if session.get("username"):
        # Cache the team-account flag in the session so we don't query the
        # users table on every single request (cleared on logout).
        if "team_account" not in session:
            row = db.execute(
                "SELECT team_account AS team FROM users WHERE username=?",
                session.get("username"),
            )
            session["team_account"] = bool(row and row[0]['team'])
        if session["team_account"]:
            flash("You are using a team account, most features are disabled.", "team")


# Slow-request logging for observability. Disabled when the threshold is <= 0.
SLOW_REQUEST_MS = int(os.environ.get("TOPSOJ_SLOW_REQUEST_MS", 1500))

# Bounds of the point-value filter on /problems. The filter form renders its
# range inputs from these, and the route clamps incoming bounds to them.
POINTS_MIN = 1
POINTS_MAX = 10

# (value, label) pairs for the /problems sort control. The values are the same
# ones the column headers emit, so picking a sort here and clicking a column
# header stay interchangeable. A leading "-" means descending.
PROBLEM_SORT_OPTIONS = (
    ("", "Default"),
    ("name", "Name (A–Z)"),
    ("-name", "Name (Z–A)"),
    ("category", "Category (A–Z)"),
    ("-category", "Category (Z–A)"),
    ("points", "Value (low first)"),
    ("-points", "Value (high first)"),
    ("difficulty", "Rating (easy first)"),
    ("-difficulty", "Rating (hard first)"),
    ("solves", "Solves (fewest)"),
    ("-solves", "Solves (most)"),
    ("upvotes", "Likes (fewest)"),
    ("-upvotes", "Likes (most)"),
)


def _is_slow(elapsed_ms, threshold_ms):
    return threshold_ms > 0 and elapsed_ms >= threshold_ms


@app.before_request
def _start_request_timer():
    g._request_start = time.monotonic()


@app.after_request
def _log_slow_request(response):
    start = getattr(g, "_request_start", None)
    if start is not None:
        elapsed_ms = (time.monotonic() - start) * 1000
        if _is_slow(elapsed_ms, SLOW_REQUEST_MS):
            logger.warning(
                "Slow request: %s %s -> %s in %.0f ms",
                request.method,
                request.path,
                response.status_code,
                elapsed_ms,
                extra={"section": "perf"},
            )
    return response


# One-line summary of operational config so ops can confirm what's active.
logger.info(
    "TOPSOJ startup config: ratelimit_storage=%s, slow_request_ms=%s, "
    "log_max_bytes=%s, log_backups=%s, sentry=%s",
    (
        os.environ.get("TOPSOJ_RATELIMIT_STORAGE_URI", "memory://").split(":", 1)[0]
        + "://[redacted]"
    ),
    SLOW_REQUEST_MS,
    os.environ.get("TOPSOJ_LOG_MAX_BYTES", 10 * 1024 * 1024),
    os.environ.get("TOPSOJ_LOG_BACKUP_COUNT", 10),
    "on" if SENTRY_DSN else "off",
    extra={"section": "general"},
)


@app.route("/")
def index():
    page = (parse_page(request.args.get("page")) - 1) * 10

    data = db.execute(
        "SELECT * FROM announcements ORDER BY id DESC LIMIT 10 OFFSET ?", page
    )
    announcement_tags = set()
    for announcement in data:
        title = announcement.get("name", "")
        tags = ["General"]
        lowered_title = title.lower()
        if "contest" in lowered_title:
            tags.append("Contest")
        if "maintenance" in lowered_title:
            tags.append("Maintenance")
        if "update" in lowered_title or "release" in lowered_title:
            tags.append("Update")
        if "event" in lowered_title or "meet" in lowered_title:
            tags.append("Event")
        announcement["tags"] = sorted(set(tags))
        announcement_tags.update(announcement["tags"])
    length = db.execute("SELECT COUNT(*) AS cnt FROM announcements")[0]["cnt"]
    homepage_org_ids = [
        row["org_id"]
        for row in db.execute(
            "SELECT org_id FROM organization_members WHERE user_id=?",
            session.get("user_id", 0),
        )
    ]
    if check_perm(["ADMIN", "SUPERADMIN"]):
        contest_visibility = ""
        contest_visibility_args = []
    else:
        contest_visibility = " AND (private=0 OR private_org IN (?))"
        contest_visibility_args = [homepage_org_ids]
    contests_happening_soon = db.execute(
        "SELECT * FROM contests WHERE start > datetime('now') "
        "AND start <= datetime('now', '+3 days')"
        + contest_visibility
        + " ORDER BY start ASC",
        *contest_visibility_args,
    )
    points_all_time = db.execute(
        "SELECT username, rating, total_points FROM users ORDER BY total_points DESC LIMIT 3"
    )
    # The weekly leaderboard is an expensive 7-day aggregate that's identical for
    # every visitor. Compute the full ranked list once (cached briefly), then
    # serve both the global top-3 and an individual user's rank from it in Python
    # -- this replaces a second, per-user RANK() query that ran on every
    # logged-in load. A few seconds of staleness on a leaderboard is acceptable.
    weekly_leaderboard = query_cache.get_or_set(
        "homepage_weekly_leaderboard",
        60,
        lambda: (
            db.execute(f"""SELECT u.id, u.username, u.rating, u.admin, SUM(p.point_value) AS total_points FROM users u
                         JOIN (SELECT DISTINCT s.problem_id, s.user_id
                             FROM submissions s
                             LEFT JOIN contests visibility_contest
                               ON visibility_contest.id=s.contest_id
                             WHERE {public_submission_predicate('s', 'visibility_contest')}
                             AND s.correct = 1
                             AND s.date >= datetime('now', '-7 days')) solved ON u.id = solved.user_id
                         JOIN problems p ON solved.problem_id = p.id
                         WHERE u.banned = 0
                         GROUP BY u.id, u.username, u.rating, u.admin
                         ORDER BY total_points DESC;
                         """)
        ),
    )
    points_last_week = weekly_leaderboard[:3]
    # select all current ongoing contests
    is_ongoing_contest = False
    if check_perm(["ADMIN", "SUPERADMIN"]):
        is_ongoing_contest = len(
            db.execute(
                (
                    "SELECT id AS n FROM contests WHERE end > datetime('now') AND "
                    "start <= datetime('now') ORDER BY end DESC"
                )
            )
        )
    else:
        org_ids = [
            row["org_id"]
            for row in db.execute(
                "SELECT org_id FROM organization_members WHERE user_id=:uid",
                uid=session.get("user_id", 0),
            )
        ]
        is_ongoing_contest = len(
            db.execute(
                (
                    "SELECT id AS n FROM contests WHERE end > datetime('now') AND "
                    "start <= datetime('now') AND (private = 0 OR private_org IN (:orgs)) ORDER BY end DESC"
                ),
                orgs=org_ids,
            )
        )
    recent_contests = db.execute(
        "SELECT * FROM contests WHERE end < datetime('now')"
        + contest_visibility
        + " ORDER BY end DESC LIMIT 3",
        *contest_visibility_args,
    )
    if not session.get("username"):
        # `promo` reaches this template via inject_contest_promo().
        return render_template("homepage.html")
    else:
        user_summary = db.execute(
            "SELECT rating, total_points, streak FROM users WHERE id=:uid",
            uid=session.get("user_id"),
        )
        next_contest = contests_happening_soon[0] if contests_happening_soon else None
        # Derive the current user's weekly rank from the cached full leaderboard
        # (RANK() semantics preserved by competition_rank) instead of a separate
        # window-function query.
        uid = session.get("user_id")
        user_points_last_week = [
            {
                "username": row["username"],
                "rating": row["rating"],
                "admin": row["admin"],
                "total_points": row["total_points"],
                "rank": row["rank"],
            }
            for row in competition_rank(weekly_leaderboard)
            if str(row["id"]) == str(uid)
        ]
        return render_template(
            "index.html",
            yes_user=len(user_points_last_week) > 0,
            user_points_last_week=user_points_last_week,
            data=data,
            announcement_tags=sorted(announcement_tags),
            length=-(-length // 10),
            points_all_time=points_all_time,
            points_last_week=points_last_week,
            recent_contests=recent_contests,
            is_ongoing_contest=is_ongoing_contest,
            contests_happening_soon=contests_happening_soon,
            user_summary=user_summary[0] if user_summary else None,
            next_contest=next_contest,
        )


@app.route("/tools/clock-tool")
def clock_tool():
    return render_template("tools/clock_tool.html")


@app.route("/year-in-review")
@login_required
def year_in_review():
    year = app.config.get("ANNUAL_REPORT_YEAR", 2025)
    preview = request.args.get("preview") == "1"
    if not preview and not annual_report_release_enabled():
        return redirect("/")
    if preview and not check_perm(["SUPERADMIN"]):
        return abort(403)
    session["wrapped_pending"] = False
    session["wrapped_seen"] = True
    mark_wrapped_seen(session.get("user_id"), year)
    return render_template("annual_report.html", report_year=year, is_preview=preview)


@app.route("/wrapped/dismiss", methods=["POST"])
@login_required
def wrapped_dismiss():
    session["wrapped_pending"] = False
    return json_success({"dismissed": True})


@app.route("/wrapped/prompted", methods=["POST"])
@login_required
def wrapped_prompted():
    session["wrapped_pending"] = False
    return json_success({"prompted": True})


@app.route("/privacy")
def privacy():
    return render_template("privacy.html")


@app.route("/terms")
def terms():
    return render_template("terms.html")


@app.route("/docs")
def docs():
    return redirect(app.config['DOCS_URL'])


@app.route("/impostergame")
def impostergame():
    return render_template("imposter.html")


@app.route("/about")
def about():
    return render_template("about.html")


_ASSET_VERSIONS = {}


def asset_url(path):
    """``/assets/js/katex.min.js`` -> ``/assets/js/katex.min.js?v=<stamp>``.

    Editing a cached script used to leave readers on the old copy until the
    week-long cache expired -- upgrading katex.min.js against a new
    stylesheet broke every fraction on the site for exactly that reason.
    Putting the file's fingerprint in the URL means a changed file is a new
    URL and is picked up on the next load, which in turn lets the response
    keep a long cache lifetime instead of revalidating on every page.
    """
    stamp = _ASSET_VERSIONS.get(path)
    if stamp is None:
        try:
            info = os.stat(os.path.join(app.root_path, path.lstrip('/')))
            stamp = f"{int(info.st_mtime):x}{info.st_size:x}"
        except OSError:
            stamp = ''  # missing file: let the normal 404 surface it
        _ASSET_VERSIONS[path] = stamp
    return f"{path}?v={stamp}" if stamp else path


app.jinja_env.globals.update(asset_url=asset_url)


@app.route("/assets/<path:filename>")
def get_asset(filename):
    resp = send_from_directory("assets/", filename)
    resp.headers['Cache-Control'] = 'max-age=604800, must-revalidate'
    return resp


@app.after_request
def cache_static_files(resp):
    # Flask 3 serves /static without a max-age, so browsers re-fetched images
    # like the 280KB favicon on every page load. Mirror the 7-day policy that
    # /assets/ already uses. Other routes (downloads, pages) are unaffected.
    if request.path.startswith('/static/') and resp.status_code == 200:
        resp.headers['Cache-Control'] = 'max-age=604800, must-revalidate'
    return resp


def update_pr_calc():
    # put simultaneous running restrictions here
    problem_recommend.update_interest()


@app.route("/updateproblemrecommend")
@admin_required
@limiter.limit("1 per day", key_func=lambda: "global")
def update_pr():
    thread = threading.Thread(target=update_pr_calc)
    thread.daemon = True
    thread.start()

    flash("Successfully started", "success")

    return redirect("/admin/console")


@app.route("/database")
def dbase():
    if not check_perm(["ADMIN", "SUPERADMIN"]):
        return redirect('/')
    database = "database: " + cdb("database.db").replace('\n', '<br>')
    pdb1 = "problem database: " + cdb("problemdatabase.db").replace('\n', '<br>')

    return render_template("database.html", database=database, problemdatabase=pdb1)


@app.route("/dl/<problem_id>.zip")
@login_required
def dl_file(problem_id):
    problem = db.execute("SELECT * FROM problems WHERE id=?", problem_id)
    if len(problem) == 0 or (
        problem[0]["draft"]
        and not check_perm(["ADMIN", "SUPERADMIN", "PROBLEM_MANAGER", "CONTENT_MANAGER"])
    ):
        return abort(404)
    return send_from_directory("dl/", f"{problem_id}.zip", as_attachment=True)


@app.route("/subfile/<contest_id>/<problem_id>/<uid>")
@login_required
def sub_file(problem_id, contest_id, uid):
    # Ensure contest and problem exist
    if not contest_exists(contest_id):
        return render_template("contest/contest_noexist.html"), 404

    if (
        str(uid) != str(session["user_id"])
        and not check_perm(
            ["ADMIN", "SUPERADMIN", "PROBLEM_MANAGER", "CONTENT_MANAGER", "SITE_TESTER"]
        )
        and not has_contest_perms(contest_id)
    ):
        return abort(404)

    # Ensure user exists
    check = db.execute("SELECT * FROM users WHERE id=:uid", uid=uid)
    if len(check) == 0:
        return abort(404)

    contest_info = db.execute("SELECT * FROM contests WHERE id=:cid", cid=contest_id)
    org_data = (
        db.execute(
            "SELECT org_id FROM organization_members WHERE user_id=:uid",
            uid=session["user_id"],
        )
        if session.get("user_id")
        else []
    )
    organizations = set([row["org_id"] for row in org_data])
    if (
        contest_info[0]["private"]
        and contest_info[0]["private_org"] not in organizations
        and not check_perm(["ADMIN", "SUPERADMIN"])
    ):
        return abort(404)

    check = db.execute(
        ("SELECT * FROM contest_problems WHERE contest_id=:cid AND problem_id=:pid"),
        cid=contest_id,
        pid=problem_id,
    )
    if len(check) != 1 or (
        check[0]["draft"] and not check_perm(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER"])
    ):
        return abort(404)

    # construct folder name
    filepath = f"dl/{contest_id}/{uid}/{problem_id}"

    BASE_DIR = os.path.abspath("dl")
    if not os.path.commonpath([BASE_DIR, os.path.abspath(filepath)]) == BASE_DIR:
        return abort(403)  # no files outside "dl"

    if not os.path.exists(filepath):
        return abort(404)

    files = os.listdir(filepath)
    quicksort.quicksort(files, 0, len(files) - 1)

    if len(files) >= 1 and os.path.isfile(os.path.join(filepath, files[-1])):
        return send_from_directory(filepath, files[-1])
    else:
        return abort(404)


@app.route("/dl/<contest_id>/<problem_id>.zip")
@login_required
def dl_contest(contest_id, problem_id):
    contest = db.execute("SELECT * FROM contests WHERE id=?", contest_id)
    if len(contest) == 0:
        return abort(404)
    # Ensure contest started or user is admin
    start = datetime.strptime(contest[0]["start"], "%Y-%m-%d %H:%M:%S")
    if datetime.now(timezone.utc) < start.replace(tzinfo=timezone.utc) and not check_perm(
        ["ADMIN", "SUPERADMIN", "CONTENT_MANAGER"]
    ):
        return abort(404)
    problem = db.execute(
        ("SELECT * FROM contest_problems WHERE contest_id=? AND problem_id=?"),
        contest_id,
        problem_id,
    )
    if len(problem) == 0 or (
        problem[0]["draft"] and not check_perm(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER"])
    ):
        return abort(404)
    return send_from_directory(
        "dl/", f"{contest_id}/{problem_id}.zip", as_attachment=True
    )


@app.route("/login", methods=["GET", "POST"])
@limiter.limit("5 per minute;40 per hour", methods=["POST"])
def login():
    # Forget user id
    session.clear()
    session.permanent = True  # Have to re-set this after clear

    if request.method == "GET":
        return render_template("auth/login.html", site_key=app.config['HCAPTCHA_SITE'])

    # Reached using POST

    # Ensure username and password were submitted
    if not request.form.get("username") or not request.form.get("password"):
        flash('Username and password cannot be blank', 'danger')
        return render_template(
            "auth/login.html", site_key=app.config['HCAPTCHA_SITE']
        ), 400

    # Ensure captcha is valid
    if app.config['USE_CAPTCHA']:
        if not check_captcha(
            app.config['HCAPTCHA_SECRET'],
            request.form.get('h-captcha-response'),
            app.config['HCAPTCHA_SITE'],
        ):
            return render_template(
                "auth/login.html", site_key=app.config['HCAPTCHA_SITE']
            ), 400

    # Ensure user is allowed to log in
    rows = db.execute(
        "SELECT * FROM users WHERE username=:username",
        username=request.form.get("username"),
    )
    code = login_chk(rows)
    if code != 0:
        return render_template(
            "auth/login.html", site_key=app.config['HCAPTCHA_SITE']
        ), code

    perms = db.execute("SELECT perm_id FROM user_perms WHERE user_id=?", rows[0]["id"])

    # Rotate the server-side session identifier at the privilege boundary.
    # Clearing values alone can leave the pre-auth session id reusable.
    # Remember which user has logged in
    session["user_id"] = rows[0]["id"]
    session["username"] = rows[0]["username"]
    session["perms"] = set([x["perm_id"] for x in perms])
    session["auth_version"] = rows[0].get("auth_version", 1)
    app.session_interface.regenerate(session)
    report_year = app.config.get("ANNUAL_REPORT_YEAR", 2025)
    seen_wrapped = user_has_seen_wrapped(rows[0]["id"], report_year)
    session["wrapped_seen"] = seen_wrapped
    session["wrapped_pending"] = not seen_wrapped
    if annual_report_release_enabled():
        session["wrapped_eligible"] = user_has_annual_report(rows[0]["id"], report_year)

    logger.info(
        (
            f"User #{session['user_id']} ({session['username']}) logged in "
            f"on IP {request.remote_addr}"
        ),
        extra={"section": "auth"},
    )
    # Redirect user to next page
    next_url = request.form.get("next")
    if is_safe_next_url(next_url):
        return redirect(next_url)
    return redirect('/')


@app.route("/login-required")
def login_required_page():
    next_url = request.args.get("next") or "/"
    if not is_safe_next_url(next_url):
        next_url = "/"
    message = request.args.get("message") or "Sign in to keep your progress synced."
    return render_template("zen/login_required.html", message=message, next_url=next_url)


@app.route("/logout")
def logout():
    session.clear()
    return redirect("/")


@app.route("/register", methods=["GET", "POST"])
# Generous backstop behind the captcha: high enough not to block a classroom
# registering from one shared/NAT IP, low enough to cap scripted abuse.
@limiter.limit("50 per hour", methods=["POST"])
def register():
    if request.method == "GET":
        return render_template("auth/register.html", site_key=app.config['HCAPTCHA_SITE'])

    # Reached using POST

    username = request.form.get("username")
    password = request.form.get("password")
    confirmation = request.form.get("confirmation")
    email = request.form.get("email")

    code = register_chk(username, password, confirmation, email)
    if code:
        return render_template(
            "auth/register.html", site_key=app.config['HCAPTCHA_SITE']
        ), code
    email = email.strip().lower()

    if password == '12345678':
        flash("Please choose a password better than that.", "danger")
        return render_template(
            "auth/register.html", site_key=app.config['HCAPTCHA_SITE']
        ), 400

    # Ensure captcha is valid
    if app.config['USE_CAPTCHA']:
        if not check_captcha(
            app.config['HCAPTCHA_SECRET'],
            request.form.get('h-captcha-response'),
            app.config['HCAPTCHA_SITE'],
        ):
            return render_template(
                "auth/register.html", site_key=app.config['HCAPTCHA_SITE']
            ), 400

    # Create entry & check for duplicate
    try:
        db.execute(
            (
                "INSERT INTO users(username, password, email, join_date, verified) "
                "VALUES(?, ?, ?, datetime('now'), 1)"
            ),
            username,
            generate_password_hash(password),
            email,
        )
    except ValueError:
        if (
            db.execute("SELECT COUNT(*) AS cnt FROM users WHERE username=?", username)[0][
                "cnt"
            ]
            > 0
        ):
            flash('Username already exists', 'danger')
        elif (
            db.execute("SELECT COUNT(*) AS cnt FROM users WHERE email=?", email)[0]["cnt"]
            > 0
        ):
            flash('Email already exists', 'danger')
        return render_template(
            "auth/register.html", site_key=app.config['HCAPTCHA_SITE']
        ), 409

    flash('Your account has been created and verified.', 'success')
    logger.info(
        (
            f"User {username} ({email}) has been auto-verified on registration "
            f"from IP {request.remote_addr}"
        ),
        extra={"section": "auth"},
    )
    return render_template("auth/register.html", site_key=app.config['HCAPTCHA_SITE'])


@app.route('/confirmregister/<token>')
def confirm_register(token):
    try:
        token = jwt.decode(token, app.config['SECRET_KEY'], algorithms=['HS256'])
    except Exception as e:
        sys.stderr.write(str(e))
        token = 0
    if not token:
        flash("Email verification link invalid", "danger")
        return redirect("/register")
    if parse_expiration(token["expiration"]) < datetime.now(timezone.utc):
        db.execute(
            "DELETE FROM users WHERE verified=0 and email=:email", email=token['email']
        )
        flash(
            "Email verification link expired. Please register again using the same email.",  # noqa
            "danger",
        )
        return redirect("/register")

    r = db.execute(
        "UPDATE users SET verified=1 WHERE email=? AND verified=0", token['email']
    )
    if r == 0:
        flash("Email verification link invalid", "danger")
        return redirect("/register")

    # Log user in
    user_rows = db.execute("SELECT * FROM users WHERE email=?", token['email'])
    if not user_rows:
        flash("Email verification link invalid", "danger")
        return redirect("/register")
    user = user_rows[0]
    perms = db.execute("SELECT * FROM user_perms WHERE user_id=?", user["id"])
    session["user_id"] = user["id"]
    session["username"] = user["username"]
    session["perms"] = set([x["perm_id"] for x in perms])
    session["auth_version"] = user.get("auth_version", 1)
    app.session_interface.regenerate(session)
    report_year = app.config.get("ANNUAL_REPORT_YEAR", 2025)
    seen_wrapped = user_has_seen_wrapped(user["id"], report_year)
    session["wrapped_seen"] = seen_wrapped
    session["wrapped_pending"] = not seen_wrapped
    if annual_report_release_enabled():
        session["wrapped_eligible"] = user_has_annual_report(user["id"], report_year)

    os.makedirs("metadata/users/" + str(session["user_id"]), exist_ok=True)
    open('metadata/users/' + str(session["user_id"]) + '/profile.md', 'w').close()
    open('metadata/users/' + str(session["user_id"]) + '/profile.html', 'w').close()

    logger.info(
        (
            f"User #{session['user_id']} ({session['username']}) has successfully "
            f"registered on IP {request.remote_addr}"
        ),
        extra={"section": "auth"},
    )
    return redirect("/problem/helloworld")


@app.route('/cancelregister/<token>')
def cancel_register(token):
    try:
        token = jwt.decode(token, app.config['SECRET_KEY'], algorithms=['HS256'])
    except Exception as e:
        sys.stderr.write(str(e))
        token = 0
    if not token:
        flash("Email verification link invalid", "danger")
        return redirect("/register")
    if parse_expiration(token["expiration"]) < datetime.now(timezone.utc):
        flash(
            "Email verification link expired. Please register again using the same email.",  # noqa
            "danger",
        )
        return redirect("/register")
    r = db.execute("DELETE FROM users WHERE verified=0 and email=?", token['email'])
    if r == 0:
        flash("Email verification link invalid", "danger")
        return redirect("/register")
    flash("Your registration has been successfully removed from our database.", "success")
    logger.info(
        (
            f"User with email {token['email']} has cancelled "
            f"registration on IP {request.remote_addr}"
        ),
        extra={"section": "auth"},
    )
    return redirect("/register")


@app.route("/settings")
@login_required
def settings():
    highlight_tags = bool(request.args.get("highlight_tags"))
    show_tags = db.execute(
        "SELECT show_global_tags FROM users WHERE id=:uid", uid=session["user_id"]
    )[0]['show_global_tags']
    timed_mode = db.execute(
        "SELECT timed_mode FROM users WHERE id=:uid", uid=session["user_id"]
    )[0]['timed_mode']
    return render_template(
        "settings.html",
        show_tags=show_tags,
        highlight_tags=highlight_tags,
        timed_mode=timed_mode,
    )


@app.route("/settings/apikeys")
@api_login_required
def getapikeys():
    user_id = get_user_id()

    now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    apikeys = db.execute(
        """SELECT
                                apikeycreationdate,
                                platform,
                                apikey,
                                julianday(?)-julianday(apikeycreationdate) > 14 AS is_expired
                            FROM api_keys WHERE id=?
                            ORDER BY apikeycreationdate DESC""",
        now,
        user_id,
    )

    return json_success(apikeys)


@app.route("/settings/delapikey/<apikey>")
@api_login_required
def delapikey(apikey):
    user_id = get_user_id()

    db.execute("""DELETE FROM api_keys WHERE id=? AND apikey=?""", user_id, apikey)

    return json_success("Successfully deleted")


@app.route("/settings/changepassword", methods=["GET", "POST"])
# Limit before the login check so it also caps unauthenticated hits; guards the
# old-password check against brute-forcing via a hijacked session.
@limiter.limit("10 per hour", methods=["POST"])
@login_required
def changepassword():
    if request.method == "GET":
        return render_template("auth/changepassword.html")

    # Reached using POST

    old_password = request.form.get("password")
    new_password = request.form.get("newPassword")
    confirmation = request.form.get("confirmation")

    # Ensure passwords were submitted and they match
    if not old_password:
        flash('Password cannot be blank', 'danger')
        return render_template("auth/changepassword.html"), 400
    if not new_password or len(new_password) < 8:
        flash('New password must be at least 8 characters', 'danger')
        return render_template("auth/changepassword.html"), 400
    if not confirmation or new_password != confirmation:
        flash('Passwords do not match', 'danger')
        return render_template("auth/changepassword.html"), 400

    # Ensure username exists and password is correct
    rows = db.execute("SELECT * FROM users WHERE id=:id", id=session["user_id"])
    if len(rows) != 1 or not check_password_hash(rows[0]["password"], old_password):
        flash('Incorrect password', 'danger')
        return render_template("auth/changepassword.html"), 401

    db.execute(
        "UPDATE users SET password=:new,auth_version=auth_version+1 WHERE id=:id",
        new=generate_password_hash(new_password),
        id=session["user_id"],
    )
    db.execute("DELETE FROM api_keys WHERE id=:id", id=session["user_id"])
    session["auth_version"] = db.execute(
        "SELECT auth_version FROM users WHERE id=:id", id=session["user_id"]
    )[0]["auth_version"]
    session.pop("password_confirmed_at", None)
    app.session_interface.regenerate(session)

    logger.info(
        (
            f"User #{session['user_id']} ({session['username']}) has changed "
            "their password"
        ),
        extra={"section": "auth"},
    )
    flash("Password change successful", "success")
    return redirect("/settings")


@app.route("/settings/toggletags", methods=["POST"])
@login_required
def toggletags():
    show_tags = db.execute(
        "SELECT show_global_tags FROM users WHERE id=:uid", uid=session["user_id"]
    )[0]['show_global_tags']
    db.execute(
        "UPDATE users SET show_global_tags=:new_show_tags WHERE id=:uid",
        new_show_tags=not show_tags,
        uid=session["user_id"],
    )
    flash("Successfully changed tag showing setting.", "success")
    return redirect("/settings")


@app.route("/settings/toggletimed", methods=["POST"])
@login_required
def toggletimed():
    timed_mode = db.execute(
        "SELECT timed_mode FROM users WHERE id=:uid", uid=session["user_id"]
    )[0]['timed_mode']
    db.execute(
        "UPDATE users SET timed_mode=:new_timed_mode WHERE id=:uid",
        new_timed_mode=not timed_mode,
        uid=session["user_id"],
    )
    flash("Successfully changed timed mode setting.", "success")
    return redirect("/settings")


@app.route("/forgotpassword", methods=["GET", "POST"])
@limiter.limit("10 per hour", methods=["POST"])
def forgotpassword():
    if request.method == "GET":
        return render_template(
            "auth/forgotpassword.html", site_key=app.config['HCAPTCHA_SITE']
        )

    # Reached via POST

    email = request.form.get("email")
    if not email:
        flash('Email cannot be blank', 'danger')
        return render_template("auth/forgotpassword.html"), 400

    # Ensure captcha is valid
    if app.config['USE_CAPTCHA']:
        if not check_captcha(
            app.config['HCAPTCHA_SECRET'],
            request.form.get('h-captcha-response'),
            app.config['HCAPTCHA_SITE'],
        ):
            return render_template(
                "auth/forgotpassword.html", site_key=app.config['HCAPTCHA_SITE']
            ), 400

    rows = db.execute(
        "SELECT * FROM users WHERE email = :email", email=request.form.get("email")
    )

    if len(rows) == 1:
        token = create_jwt({'user_id': rows[0]["id"]}, app.config['SECRET_KEY'])
        text = render_template(
            'email/reset_password.html', username=rows[0]["username"], token=token
        )
        logger.info(
            (
                f"User #{rows[0]['id']} ({rows[0]['username']}) initiated a "
                f"password reset from IP {request.remote_addr}"
            ),
            extra={"section": "auth"},
        )
        if not app.config['TESTING']:
            if not send_email(
                'TopsOJ Password Reset', app.config['MAIL_DEFAULT_SENDER'], [email], text
            ):
                flash(
                    (
                        'We were unable to send the password reset email. '
                        'Please contact support or try again later.'
                    ),
                    'danger',
                )
                return render_template("auth/forgotpassword.html"), 503

    flash(
        (
            'If there is an account associated with that email, a password reset email '
            'has been sent'
        ),
        'success',
    )
    return render_template("auth/forgotpassword.html")


@app.route('/resetpassword/<token>', methods=['GET', 'POST'])
@limiter.limit("10 per hour", methods=["POST"])
def reset_password_user(token):
    try:
        token = jwt.decode(token, app.config['SECRET_KEY'], algorithms=['HS256'])
        user_id = token['user_id']
    except Exception as e:
        sys.stderr.write(str(e))
        user_id = 0
    if not user_id or parse_expiration(token["expiration"]) < datetime.now(timezone.utc):
        flash('Password reset link expired/invalid', 'danger')
        return redirect('/forgotpassword')

    if request.method == "GET":
        return render_template('auth/resetpassword.html')

    password = request.form.get("password")
    confirmation = request.form.get("confirmation")

    if not password or len(password) < 8:
        flash('New password must be at least 8 characters', 'danger')
        return render_template("auth/resetpassword.html"), 400
    if not confirmation or password != confirmation:
        flash('Passwords do not match', 'danger')
        return render_template("auth/resetpassword.html"), 400

    db.execute(
        "UPDATE users SET password=:new,auth_version=auth_version+1 WHERE id=:id",
        new=generate_password_hash(password),
        id=user_id,
    )
    db.execute("DELETE FROM api_keys WHERE id=:id", id=user_id)

    logger.info(
        (f"User #{user_id} completed a password reset from IP {request.remote_addr}"),
        extra={"section": "auth"},
    )
    flash('Your password has been successfully reset', 'success')
    return redirect("/login")


@app.route("/contests")
def contests():
    per_page = 6

    def parse_page(param):
        value = request.args.get(param, 1)
        try:
            value = int(value)
        except (TypeError, ValueError):
            value = 1
        return max(value, 1)

    def paginate_list(items, page):
        total_items = len(items)
        total_pages = math.ceil(total_items / per_page) if total_items else 1
        page = min(max(page, 1), total_pages)
        start = (page - 1) * per_page
        end = start + per_page
        return items[start:end], total_pages, total_items, page

    current_page = parse_page("current_page")
    future_page = parse_page("future_page")
    past_page = parse_page("past_page")

    running_tournaments = db.execute("SELECT * FROM tournaments WHERE status=0")

    contests_base_query = (
        "SELECT contests.*, organizations.name AS organization_name "
        "FROM contests "
        "LEFT JOIN organizations ON contests.private_org = organizations.id "
    )

    past_all = db.execute(
        contests_base_query + "WHERE end < datetime('now') ORDER BY end DESC"
    )
    current_all = db.execute(
        contests_base_query
        + "WHERE end > datetime('now') AND start <= datetime('now') ORDER BY end DESC"
    )
    future_all = db.execute(
        contests_base_query + "WHERE start > datetime('now') ORDER BY start ASC"
    )

    contest_rows = past_all + current_all + future_all

    def table_exists(name):
        return bool(
            db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name=:name",
                name=name,
            )
        )

    contest_tags_map = {}
    available_tags = []
    if table_exists('contest_tags') and table_exists('tags') and contest_rows:
        tag_rows = db.execute(
            "SELECT ct.contest_id, t.name FROM contest_tags ct "
            "JOIN tags t ON ct.tag_id = t.id"
        )
        for row in tag_rows:
            tag_name = row['name']
            contest_id = row['contest_id']
            if not tag_name:
                continue
            contest_tags_map.setdefault(contest_id, set()).add(tag_name)
        available_tags = sorted(
            {tag for tags in contest_tags_map.values() for tag in tags}
        )

    for contest in contest_rows:
        contest['tags'] = sorted(contest_tags_map.get(contest['id'], set()))

    search_term = request.args.get('search', '').strip()
    selected_tags = request.args.getlist('tags')
    start_from = request.args.get('start_from', '').strip()
    start_to = request.args.get('start_to', '').strip()
    end_from = request.args.get('end_from', '').strip()
    end_to = request.args.get('end_to', '').strip()

    def parse_date(value):
        if not value:
            return None
        try:
            return datetime.strptime(value, "%Y-%m-%d").date()
        except (TypeError, ValueError):
            return None

    start_from_date = parse_date(start_from)
    start_to_date = parse_date(start_to)
    end_from_date = parse_date(end_from)
    end_to_date = parse_date(end_to)

    def parse_timestamp(value):
        if not value:
            return None
        try:
            return datetime.strptime(value, "%Y-%m-%d %H:%M:%S")
        except (TypeError, ValueError):
            return None

    def matches_filters(contest):
        contest_name = contest.get('name', '')
        contest_tags = set(contest.get('tags', []))
        contest_start = parse_timestamp(contest.get('start'))
        contest_end = parse_timestamp(contest.get('end'))

        if search_term and search_term.lower() not in contest_name.lower():
            return False

        if selected_tags:
            if not contest_tags:
                return False
            if not set(selected_tags).issubset(contest_tags):
                return False

        if start_from_date and (
            not contest_start or contest_start.date() < start_from_date
        ):
            return False

        if start_to_date and (not contest_start or contest_start.date() > start_to_date):
            return False

        if end_from_date and (not contest_end or contest_end.date() < end_from_date):
            return False

        if end_to_date and (not contest_end or contest_end.date() > end_to_date):
            return False

        return True

    organizations = {
        row["org_id"]
        for row in db.execute(
            "SELECT org_id FROM organization_members WHERE user_id=:uid",
            uid=session.get("user_id", 0),
        )
    }
    is_admin = check_perm(["ADMIN", "SUPERADMIN"])

    def filter_contests(data):
        if is_admin:
            return data
        return [
            contest
            for contest in data
            if not (contest['private'] and contest['private_org'] not in organizations)
        ]

    past_filtered = [
        contest for contest in filter_contests(past_all) if matches_filters(contest)
    ]
    current_filtered = [
        contest for contest in filter_contests(current_all) if matches_filters(contest)
    ]
    future_filtered = [
        contest for contest in filter_contests(future_all) if matches_filters(contest)
    ]

    past, past_total_pages, past_total_items, past_page = paginate_list(
        past_filtered, past_page
    )
    current, current_total_pages, current_total_items, current_page = paginate_list(
        current_filtered, current_page
    )
    future, future_total_pages, future_total_items, future_page = paginate_list(
        future_filtered, future_page
    )

    # One batched lookup of the viewer's window per current contest, instead of
    # a query per contest (was N+1 over the page of current contests).
    current_ids = [contest['id'] for contest in current]
    user_windows = {}
    if session.get("user_id") and current_ids:
        user_windows = {
            row['contest_id']: row['end_time']
            for row in db.execute(
                "SELECT contest_id, end_time FROM contest_users WHERE user_id=:uid AND contest_id IN (:cids)",
                uid=session['user_id'],
                cids=current_ids,
            )
        }
    for contest in current:
        contest['first_time'] = contest['id'] not in user_windows
        if not contest['first_time']:
            contest['window_ended'] = None
            if contest['use_window_timer']:
                end_t = user_windows[contest['id']]
                contest['window_ended'] = end_t is not None and datetime.now(
                    timezone.utc
                ) > datetime.strptime(end_t, "%Y-%m-%d %H:%M:%S").replace(
                    tzinfo=timezone.utc
                )

    filter_query_params = {}
    for key in request.args:
        if key in {'current_page', 'future_page', 'past_page'}:
            continue
        values = request.args.getlist(key)
        # Unreachable: werkzeug builds request.args as a MultiDict from parsed
        # (key, value) pairs, so every key it yields has at least one value
        # ('?k' and '?k=' both give ['']). Kept as a defensive guard.
        if not values:  # pragma: no cover
            continue
        if len(values) == 1:
            filter_query_params[key] = values[0]
        else:
            filter_query_params[key] = values

    def build_link(section, target_page, anchor):
        params = dict(filter_query_params)
        params['current_page'] = current_page if section != 'current' else target_page
        params['future_page'] = future_page if section != 'future' else target_page
        params['past_page'] = past_page if section != 'past' else target_page
        query = urlencode(params, doseq=True)
        base_url = url_for('contests')
        if query:
            base_url = f"{base_url}?{query}"
        return f"{base_url}{anchor}"

    def pagination_links(section, page_value, total_pages, anchor):
        if total_pages <= 1:
            return {'previous': None, 'next': None}
        links = {'previous': None, 'next': None}
        if page_value > 1:
            prev_page = page_value - 1
            links['previous'] = build_link(section, prev_page, anchor)
        if page_value < total_pages:
            next_page = page_value + 1
            links['next'] = build_link(section, next_page, anchor)
        return links

    current_links = pagination_links(
        'current', current_page, current_total_pages, '#ongoing-contests'
    )
    future_links = pagination_links(
        'future', future_page, future_total_pages, '#future-contests'
    )
    past_links = pagination_links('past', past_page, past_total_pages, '#past-contests')

    return render_template(
        "contest/contests.html",
        past=past,
        current=current,
        future=future,
        running_tournaments=running_tournaments,
        current_page=current_page,
        current_total_pages=current_total_pages,
        current_total_items=current_total_items,
        future_page=future_page,
        future_total_pages=future_total_pages,
        future_total_items=future_total_items,
        past_page=past_page,
        past_total_pages=past_total_pages,
        past_total_items=past_total_items,
        per_page=per_page,
        search_term=search_term,
        available_tags=available_tags,
        selected_tags=selected_tags,
        start_from=start_from,
        start_to=start_to,
        end_from=end_from,
        end_to=end_to,
        current_links=current_links,
        future_links=future_links,
        past_links=past_links,
    )


@app.route("/contests/create", methods=["GET", "POST"])
@perm_required(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER"])
def create_contest():
    if request.method == "GET":
        return render_template("contest/create.html")

    # Reached using POST

    contest_id = request.form.get("contest_id")

    # Ensure contest ID is valid
    if not contest_id or not verify_text(contest_id) or contest_id == "None":
        flash('Invalid contest ID', 'danger')
        return render_template("contest/create.html"), 400

    contest_name = request.form.get("contest_name")
    scoreboard_key = request.form.get("scoreboard_key")

    # Ensure contest doesn't already exist
    check = db.execute(
        "SELECT * FROM contests WHERE id=:cid OR name=:contest_name",
        cid=contest_id,
        contest_name=contest_name,
    )
    if len(check) != 0:
        flash('A contest with that name or ID already exists', 'danger')
        return render_template("contest/create.html"), 409

    start = request.form.get("start")
    end = request.form.get("end")

    # Ensure start and end dates are valid
    check_start = datetime.strptime(start, "%Y-%m-%dT%H:%M:%S.%fZ")
    check_end = datetime.strptime(end, "%Y-%m-%dT%H:%M:%S.%fZ")
    if check_end.replace(tzinfo=timezone.utc) < check_start.replace(tzinfo=timezone.utc):
        flash('Contest cannot end before it starts!', 'danger')
        return render_template("contest/create.html"), 400

    description_md = (request.form.get("description_md") or "").replace('\r', '')
    description_html = (
        sanitize_html(request.form.get("description_html")) or ""
    ).replace('\r', '')
    scoreboard_visible = bool(request.form.get("scoreboard_visible"))
    style = request.form.get("style")
    use_window_timer = bool(request.form.get("use_window_timer"))
    rated = bool(request.form.get("rated"))
    window_time = -1
    submission_limit_raw = request.form.get("submission_limit")
    if submission_limit_raw in (None, ""):
        submission_limit = -1
    else:
        try:
            submission_limit = int(submission_limit_raw)
        except ValueError:
            flash('Submission limit must be -1 or a positive integer', 'danger')
            return render_template("contest/create.html"), 400
    show_verdict = bool(request.form.get("show_verdicts"))
    team = bool(request.form.get("team"))
    export_category = request.form.get("export_category")
    weight = float(request.form.get("weight")) if rated else 0
    group_id = request.form.get("group_id")

    if use_window_timer:
        window_time = request.form.get("window_time")

    if submission_limit == 0 or submission_limit < -1:
        flash('Submission limit must be -1 or a positive integer', 'danger')
        return render_template("contest/create.html"), 400

    if style not in ["standard", "guts", "amc", "aime", "full_solution"]:
        flash('Invalid contest style', 'danger')
        return render_template("contest/create.html"), 400

    if style == 'full_solution':
        show_verdict = False

    if not description_md:
        flash('Description cannot be empty', 'danger')
        return render_template("contest/create.html"), 400

    if not (0 <= weight <= 1):
        flash('Contest weight must be between 0 and 1, inclusive.', 'danger')
        return render_template("contest/create.html"), 400

    db.execute(
        (
            "INSERT INTO contests (id, name, start, end, scoreboard_visible, scoreboard_key, style, default_submission_limit, use_window_timer, window_time_seconds, team_contest, show_verdict, export_category, rated, weight, group_id)"
            " VALUES (?, ?, datetime(?), datetime(?), ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
        ),
        contest_id,
        contest_name,
        start,
        end,
        scoreboard_visible,
        scoreboard_key,
        style,
        submission_limit,
        use_window_timer,
        window_time,
        team,
        show_verdict,
        export_category,
        rated,
        weight,
        group_id,
    )

    # exist_ok: a directory left behind by an earlier failed delete would
    # otherwise raise FileExistsError here -- after the contest row is already
    # inserted -- leaving a contest with no description.
    os.makedirs('metadata/contests/' + contest_id, exist_ok=True)
    write_file('metadata/contests/' + contest_id + '/description.md', description_md)
    write_file('metadata/contests/' + contest_id + '/description.html', description_html)

    logger.info(
        (
            f"User #{session['user_id']} ({session['username']}) created "
            f"contest {contest_id}"
        ),
        extra={"section": "contest"},
    )
    flash('Contest successfully created', 'success')
    return redirect("/contest/" + contest_id)


def _ongoing_contest_exists():
    """Whether the viewer can see an in-progress contest (drives gym banners).

    Site admins see any ongoing contest; everyone else sees public ones plus
    those private to an org they belong to. Safe for anonymous callers.
    """
    if check_perm(["ADMIN", "SUPERADMIN"]):
        return (
            len(
                db.execute(
                    "SELECT id FROM contests WHERE end > datetime('now') "
                    "AND start <= datetime('now')"
                )
            )
            > 0
        )
    org_ids = [
        row["org_id"]
        for row in db.execute(
            "SELECT org_id FROM organization_members WHERE user_id=:uid",
            uid=session.get("user_id", 0),
        )
    ]
    return (
        len(
            db.execute(
                (
                    "SELECT id FROM contests WHERE end > datetime('now') "
                    "AND start <= datetime('now') AND (private = 0 OR private_org IN (:orgs))"
                ),
                orgs=org_ids,
            )
        )
        > 0
    )


@app.route("/mathgym")
def math_gym():
    team_account = (
        db.execute(
            "SELECT team_account AS team FROM users WHERE id=:id", id=session["user_id"]
        )[0]['team']
        if session.get("user_id")
        else False
    )
    if team_account:
        flash(
            "You are using a team account, so you aren't allowed to access the math gym!",
            "danger",
        )
        return redirect("/")
    mcp_raw = db.execute(
        "SELECT id FROM problems WHERE id LIKE 'potd%' AND draft=0 ORDER BY id;"
    )
    all_potds = [val['id'] for val in mcp_raw]
    is_ongoing_contest = False
    if check_perm(["ADMIN", "SUPERADMIN"]):
        is_ongoing_contest = len(
            db.execute(
                (
                    "SELECT id AS n FROM contests WHERE end > datetime('now') AND "
                    "start <= datetime('now') ORDER BY end DESC"
                )
            )
        )
    else:
        org_ids = [
            row["org_id"]
            for row in db.execute(
                "SELECT org_id FROM organization_members WHERE user_id=:uid",
                uid=session.get("user_id", 0),
            )
        ]
        is_ongoing_contest = len(
            db.execute(
                (
                    "SELECT id AS n FROM contests WHERE end > datetime('now') AND "
                    "start <= datetime('now') AND (private = 0 OR private_org IN (:orgs)) ORDER BY end DESC"
                ),
                orgs=org_ids,
            )
        )
    return render_template(
        "gym/gym.html",
        potd_count=len(all_potds),
        most_recent_potd=all_potds[-1] if all_potds else None,
        is_ongoing_contest=is_ongoing_contest,
    )


def get_problem_name(problem_id):
    name = db.execute(
        "SELECT name FROM problems WHERE id = :problem_id", problem_id=problem_id
    )

    if name:
        return name[0]['name']
    else:
        return None


@app.route("/mathgym/potdrankings")
def potd_rankings():
    # Global aggregate over every POTD solve (~0.4 s); identical for every viewer.
    ranking_rows = query_cache.get_or_set("potd_rankings", 60, lambda: db.execute(
        (
            "SELECT u.id AS user_id, u.username, u.rating, u.admin, "
            "SUM(CASE WHEN ps.problem_id LIKE 'potd%' AND "
            "(ps.problem_id LIKE '%normal' OR ps.problem_id GLOB '*[0-9]') "
            "THEN 1 ELSE 0 END) AS one_pointers, "
            "SUM(CASE WHEN ps.problem_id LIKE 'potd%' AND ps.problem_id LIKE '%challenge' "
            "THEN 1 ELSE 0 END) AS two_pointers, "
            "COALESCE(MAX(s.date), '') AS most_recent_sub "
            "FROM users u "
            "JOIN problem_solved ps ON ps.user_id = u.id AND ps.problem_id LIKE 'potd%' "
            "LEFT JOIN submissions s ON s.user_id = u.id AND s.problem_id LIKE 'potd%' "
            "GROUP BY u.id "
            "ORDER BY (one_pointers + 2 * two_pointers) DESC, most_recent_sub ASC"
        )
    ))
    result_list = [
        {
            'username': row['username'],
            'potd_points': row['one_pointers'] + 2 * row['two_pointers'],
            'most_recent_sub': row['most_recent_sub'],
            'rating': row['rating'],
            'admin': row['admin'],
        }
        for row in ranking_rows
    ]
    return render_template(
        "gym/potd_rankings.html",
        rank_data=result_list,
        is_ongoing_contest=_ongoing_contest_exists(),
    )


def add_problem_into_pdatabase(pid):
    """Index a problem's description words for keyword search
    (see services.search.index_problem_keywords)."""
    index_problem_keywords(problem_db, pid)


def get_user_name(user_id):
    name = db.execute("SELECT username FROM users WHERE id = :user_id", user_id=user_id)

    if name:
        return name[0]['username']
    else:
        return None


'''
@app.route("/problemranking/<problem_id>")
def problem_rankings(problem_id):
    user_info = db.execute("SELECT user_id,time_taken FROM problem_solved WHERE problem_id = :problem_id AND time_taken!=-1 ORDER BY time_taken ASC",
                           problem_id=problem_id)
    result_list = []
    for user_dict in user_info:
        user_id = user_dict['user_id']
        result_dict = {
            'username': get_user_name(user_id),
            'potd_points': user_dict['time_taken']
        }
        result_list.append(result_dict)
    result_list.sort(key=lambda x: x['potd_points'], reverse=False)
    return render_template("problem/problem_rankings.html", rank_data=result_list, problem_name=get_problem_name(problem_id), problem_id=problem_id)
'''


@app.route("/mathgym/mentalmathrankings")
def mental_math_rankings():
    rank_data = db.execute("""
        SELECT gl.user_id, gl.score, u.username, u.rating, u.admin
        FROM game_leaderboard AS gl
        JOIN users AS u ON gl.user_id = u.id
        WHERE gl.game_type = 'mentalmath'
        ORDER BY gl.score ASC
    """)
    return render_template(
        "gym/mentalmath_rankings.html",
        rank_data=rank_data,
        is_ongoing_contest=_ongoing_contest_exists(),
    )


@app.route("/add", methods=['POST'])  # add problem todo
@perm_required(["ADMIN", "SUPERADMIN", "PROBLEM_MANAGER", "CONTENT_MANAGER"])
def add_t():
    try:
        data = request.get_json()
        contest = str(data.get('contest'))
        start = data.get('start')
        end = data.get('end')
        cnt = data.get('cnt')

        if (
            contest is None
            or start is None
            or end is None
            or cnt is None
            or not isinstance(start, int)
            or not isinstance(end, int)
            or not isinstance(cnt, int)
        ):
            raise ValueError("Invalid submission value")

        for i in range(start, end + 1):
            for j in range(cnt):
                pid = str(i) + '_' + contest
                pid += '_' + str(j + 1)

                pname = str(i) + ' ' + contest
                pname += ' ' + str(j + 1)

                find = db.execute("SELECT * FROM problem_todo WHERE id=:pid", pid=pid)

                if len(find) == 0:
                    db.execute(
                        "INSERT INTO problem_todo (id,name) VALUES (?,?)", pid, pname
                    )

        return "", 200
    except Exception as e:
        print(f"Error processing timeTaken: {e}")
        return "", 400


@app.route("/done", methods=['POST'])
@perm_required(["ADMIN", "SUPERADMIN", "PROBLEM_MANAGER", "CONTENT_MANAGER"])
def del_t():
    try:
        data = request.get_json()
        pid = str(data.get('pid'))
        print(pid)

        # Dead guard: the str() above always yields a str, so pid is never
        # None (a missing key becomes the string 'None'). Left as-is because
        # repairing it changes this endpoint's reply to a missing pid from 200
        # to 400, which is a behaviour change rather than a coverage fix.
        if pid is None:  # pragma: no cover
            raise ValueError("Invalid submission value")

        if pid == "all":
            keywords = str(data.get('keywords'))
            db.execute(
                "DELETE FROM problem_todo WHERE LOWER(id) LIKE ? OR LOWER(name) LIKE ?",
                '%' + keywords.lower() + '%',
                '%' + keywords.lower() + '%',
            )
            print("deleted all")
        else:
            pid = pid.replace('%20', ' ')
            db.execute("DELETE FROM problem_todo WHERE id=:pid", pid=pid)

        return "", 200
    except Exception as e:
        print(f"Error processing timeTaken: {e}")
        return "", 400


@app.route("/submit-time", methods=['POST'])
@api_login_required
def submit_time():
    try:
        data = request.get_json(silent=True) or {}
        raw_time = data.get('timeTaken')
        if (
            isinstance(raw_time, bool)
            or not isinstance(raw_time, (int, float))
            or not math.isfinite(raw_time)
            or raw_time <= 0
            or raw_time > 3600
        ):
            raise ValueError("Invalid timeTaken value")
        time_taken = int(raw_time * 1000)

        # Update the user's time_taken_on_mental_math value
        user_id = get_user_id()

        current_time = db.execute(
            "SELECT * FROM game_leaderboard WHERE user_id=? AND game_type='mentalmath'",
            user_id,
        )

        if len(current_time) != 0:
            score = int((time_taken + current_time[0]['score'] * 2) / 3)
        else:
            score = time_taken

        play_time = db.execute(
            "SELECT last_play_time FROM game_times WHERE user_id=:uid AND game_type='mentalmath'",
            uid=user_id,
        )
        if len(play_time) == 0 or datetime.now(UTC) - datetime.strptime(
            play_time[0]['last_play_time'], "%Y-%m-%d %H:%M:%S"
        ).replace(tzinfo=timezone.utc) >= timedelta(hours=4):
            if len(play_time) == 0:
                db.execute(
                    "INSERT INTO game_times (user_id, last_play_time, game_type) VALUES (?, datetime('now'), 'mentalmath')",
                    user_id,
                )
            else:
                db.execute(
                    "UPDATE game_times SET last_play_time=datetime('now') WHERE user_id=:uid AND game_type='mentalmath'",
                    uid=user_id,
                )
            if len(current_time) != 0:
                db.execute(
                    "UPDATE game_leaderboard SET score=:score WHERE user_id=:uid AND game_type='mentalmath'",
                    score=score,
                    uid=user_id,
                )
            else:
                db.execute(
                    "INSERT INTO game_leaderboard (user_id, score, game_type) VALUES (?, ?, 'mentalmath')",
                    user_id,
                    score,
                )

        return json_success({})
    except Exception as e:
        print(f"Error processing timeTaken: {e}")
        return "", 400


@app.route("/mathgym/mentalmath")
@login_required
def mental_math():
    play_time = db.execute(
        "SELECT last_play_time FROM game_times WHERE user_id=:uid AND game_type='mentalmath'",
        uid=session["user_id"],
    )
    if len(play_time) == 0 or datetime.now(UTC) - datetime.strptime(
        play_time[0]['last_play_time'], "%Y-%m-%d %H:%M:%S"
    ).replace(tzinfo=timezone.utc) >= timedelta(hours=4):
        return render_template("gym/mentalmath.html", ranked=True)
    else:
        return render_template(
            "gym/mentalmath.html",
            ranked=False,
            mins=int(
                4 * 60
                - (
                    datetime.now(UTC)
                    - datetime.strptime(
                        play_time[0]['last_play_time'], "%Y-%m-%d %H:%M:%S"
                    ).replace(tzinfo=timezone.utc)
                ).total_seconds()
                / 60
            ),
        )


@app.route("/mathgym/triangulate", methods=["GET", "POST"])
def triangulate():
    if session.get("username"):
        last_play_time = db.execute(
            "SELECT last_play_time FROM game_times WHERE user_id=:uid",
            uid=session["user_id"],
        )
        best_score = db.execute(
            "SELECT score FROM game_leaderboard WHERE user_id=:uid AND game_type='triangulate'",
            uid=session["user_id"],
        )
        best_score = "N/A" if not best_score else best_score[0]['score']
        time_left = None
        rated = False
        if last_play_time:
            last_play_time = datetime.strptime(
                last_play_time[0]['last_play_time'], "%Y-%m-%d %H:%M:%S"
            ).replace(tzinfo=timezone.utc)
            if datetime.now(UTC) - last_play_time > timedelta(hours=3):
                rated = True
            time_left = timedelta(hours=3) - (datetime.now(UTC) - last_play_time)
        else:
            rated = True
    if request.method == "GET":
        if session.get("username"):
            if not rated:
                hours, remainder = divmod(time_left.seconds, 3600)
                minutes, seconds = divmod(remainder, 60)
                end_time = datetime.now(UTC) + time_left
                time_left = f"{hours}:{minutes}:{seconds}"
                return render_template(
                    "gym/triangulate.html",
                    rated=rated,
                    time_left=time_left,
                    end_time=end_time,
                    best_score=best_score,
                )
            return render_template(
                "gym/triangulate.html", rated=rated, best_score=best_score
            )
        else:
            return render_template("gym/triangulate.html", rated=False, no_account=True)
    if session.get("username"):
        score = float(request.form.get("score"))
        play_time = db.execute(
            "SELECT last_play_time FROM game_times WHERE user_id=:uid AND game_type='triangulate'",
            uid=session["user_id"],
        )
        if play_time:
            if datetime.now(UTC) - datetime.strptime(
                play_time[0]['last_play_time'], "%Y-%m-%d %H:%M:%S"
            ).replace(tzinfo=timezone.utc) >= timedelta(hours=4):
                db.execute(
                    "UPDATE game_times SET last_play_time=datetime('now') WHERE user_id=:uid AND game_type='triangulate'",
                    uid=session["user_id"],
                )
                user_lb_info = db.execute(
                    "SELECT score FROM game_leaderboard WHERE user_id=:uid AND game_type='triangulate'",
                    uid=session["user_id"],
                )
                if user_lb_info:
                    if score < user_lb_info[0]['score']:
                        db.execute(
                            "UPDATE game_leaderboard SET score=:score WHERE user_id=:uid AND game_type='triangulate'",
                            score=score,
                            uid=session["user_id"],
                        )
                else:
                    db.execute(
                        "INSERT INTO game_leaderboard (user_id, score, game_type) VALUES (?, ?, 'triangulate')",
                        session["user_id"],
                        score,
                    )
        else:
            db.execute(
                "INSERT INTO game_times (user_id, last_play_time, game_type) VALUES (?, datetime('now'), 'triangulate')",
                session["user_id"],
            )
            db.execute(
                "INSERT INTO game_leaderboard (user_id, score, game_type) VALUES (?, ?, 'triangulate')",
                session["user_id"],
                score,
            )
        logger.info(
            (
                f"User #{session['user_id']} ({session['username']}) played a game of triangulate."
            )
        )
    else:
        logger.info(("A user without an account has played a game of triangulate."))
    return redirect("/mathgym/triangulate")


@app.route("/mathgym/triangulate/leaderboard")
def triangulate_leaderboard():
    rank_data = db.execute("""
        SELECT gl.user_id, gl.score, u.username, u.rating, u.admin
        FROM game_leaderboard AS gl
        JOIN users AS u ON gl.user_id = u.id
        WHERE gl.game_type = 'triangulate'
        ORDER BY gl.score ASC
    """)
    return render_template(
        "gym/triangulate_rankings.html",
        rank_data=rank_data,
        is_ongoing_contest=_ongoing_contest_exists(),
    )


@app.route("/mathgym/beperfect")
def be_perfect():
    return render_template("gym/beperfect.html")


@app.route("/mathgym/resources")
def resources():
    return render_template("gym/resources.html")


def get_random_files(directory, num_files):
    png_files = [f for f in os.listdir(directory) if f.endswith('.png')]
    return random.sample(png_files, min(num_files, len(png_files)))


def _has_problem_images(directory):
    try:
        return any(f.endswith(".png") for f in os.listdir(directory))
    except OSError:
        return False


def _year_dirs(path):
    try:
        return sorted(int(d) for d in os.listdir(path) if d.isdigit())
    except OSError:
        return []


def _scan_mock_years():
    """Map each mock contest type to the years whose problem images exist on disk.

    Returns {contest_type: {year: [variants]}}, where variants are the A/B (AMC
    10/12) or I/II (AIME) papers actually present and is empty for contests
    without that split. The gym's image sets live under static/, which is not
    tracked in git, so years can go missing on a server without any code change
    -- offering such a year in the dropdown used to crash the by-year generator
    with FileNotFoundError.
    """
    available = {}
    for ctype, root in (("amc10", "static/AMC/10"), ("amc12", "static/AMC/12")):
        available[ctype] = {
            year: present
            for year in _year_dirs(root)
            if (
                present := [
                    v for v in ("A", "B") if _has_problem_images(f"{root}/{year}/{v}")
                ]
            )
        }

    available["amc8"] = {
        year: []
        for year in _year_dirs("static/AMC/8")
        if _has_problem_images(f"static/AMC/8/{year}")
    }

    aime = {}
    for variant in ("I", "II"):
        for year in _year_dirs(f"static/AIME/{variant}"):
            if _has_problem_images(f"static/AIME/{variant}/{year}"):
                aime.setdefault(year, []).append(variant)
    for year in _year_dirs("static/AIME/pre_2000"):
        if _has_problem_images(f"static/AIME/pre_2000/{year}"):
            aime.setdefault(year, [])
    available["aime"] = aime

    for ctype in ("pascal", "cayley", "fermat", "gauss7", "gauss8"):
        root = f"static/{ctype}"
        available[ctype] = {
            year: [] for year in _year_dirs(root) if _has_problem_images(f"{root}/{year}")
        }
    return available


def mock_available_years():
    """Cached view of _scan_mock_years(); the image sets change very rarely."""
    return query_cache.get_or_set("mock_available_years", 300, _scan_mock_years)


def _mock_problem_files(base_directory):
    """PNG filenames for a by-year mock, or None when that set isn't on disk."""
    try:
        return [f for f in os.listdir(base_directory) if f.endswith(".png")]
    except OSError:
        return None


def _mock_set_unavailable():
    flash(
        "We don't have that contest's problems on file yet. "
        "Please pick a different year, or try a unique mock.",
        "danger",
    )
    return redirect("/mathgym/mockgenerator")


@app.route("/mathgym/mockgenerator", methods=["GET", "POST"])
@login_required
def mockgenerator():
    contest_type = request.args.get("contest-type")
    mock_type = request.args.get("mock-type")
    year_type = request.args.get("year-type")
    type = request.args.get("type-form")
    if request.method == "GET":
        # Everything below is driven by mock_contests.CONTESTS + the problems
        # table. There is deliberately no per-contest branching left: adding a
        # contest is one registry entry, and a contest with no problems simply
        # never appears.
        index = mock_catalog.build_index(db)

        if not contest_type or not mock_type:
            return render_template(
                "gym/mock_generator.html",
                generate=False,
                families=mock_catalog.picker_options(index),
                available_years=mock_catalog.years_payload(index),
            )

        spec = mock_contests.get(contest_type)
        if spec is None or contest_type not in index:
            return _mock_set_unavailable()

        if mock_type == "unique":
            picked = mock_catalog.sample_unique(
                index, spec, random, mock_catalog.typical_length(index, spec)
            )
        elif mock_type == "year":
            if not year_type or not str(year_type).isdigit():
                return _mock_set_unavailable()
            picked = mock_catalog.paper(index, spec, int(year_type), type)
        else:
            return _mock_set_unavailable()

        if not picked:
            return _mock_set_unavailable()

        # Statements, not screenshots: the mock renders the same LaTeX the
        # problem pages do, so a contest needs no page images to be mockable.
        problems = mock_catalog.build_problems(picked, read_file)
        pids = [problem["pid"] for problem in problems]
        problem_type = [problem["kind"] for problem in problems]
        answers = [flag for _number, _pid, flag in picked]

        formatted_contest_type = spec["label"]
        # Scored off the paper's real length, so a contest whose length changed
        # between years (AHSME) is not scored against a stale constant.
        mx_score = spec["points"] * len(problems)
        time = spec["duration"]

        title = f"Mock {formatted_contest_type}"
        if mock_type == "unique":
            title += " (Unique)"
        else:
            title += f" {type} ({year_type})" if type else f" ({year_type})"

        # The page embeds the answer key and grades in the browser, so the
        # verdict it posts back cannot be trusted. Remember which problems this
        # session actually issued; the POST re-grades against exactly these ids
        # and ignores everything else the client claims to have solved.
        session["mock_pending_pids"] = pids
        flash("Here are your problems! The timer has started.", "success")
        return render_template(
            "gym/mock_generator.html",
            problem_type=problem_type,
            problems=problems,
            answers=answers,
            generate=True,
            time=time,
            contest_type=formatted_contest_type,
            mock_type=mock_type,
            year_type=year_type,
            max_score=mx_score,
            type=type,
            title=title,
            pids=pids,
        )

    # `correct[]` and `wrong[]` are deliberately NOT read. Grading happens in
    # the browser against an embedded answer key, so those fields are
    # attacker-controlled: trusting them let any user POST arbitrary problem
    # ids and collect their point value, solve credit and rating movement.
    # Only the submitted answers are taken from the form; the verdict is
    # recomputed below.
    user_answers = request.form.getlist("user_answers[]")
    pid_list = request.form.getlist("pid_list[]")
    user_answers = user_answers[0].split(',') if user_answers and user_answers[0] else []
    pid_list = pid_list[0].split(',') if pid_list and pid_list[0] else []

    issued_pids = session.pop("mock_pending_pids", None)
    if not issued_pids:
        flash(
            "That mock was already submitted, or was not generated in this session.",
            "danger",
        )
        return redirect("/mathgym/mockgenerator")
    issued = set(issued_pids)

    # Keep display order, drop any id this session did not issue, and ignore a
    # repeated id after its first answer.
    pid_to_user_answers = {}
    for i in range(min(len(pid_list), len(user_answers))):
        pid = pid_list[i]
        if pid in issued and pid not in pid_to_user_answers:
            pid_to_user_answers[pid] = user_answers[i]

    uid = session["user_id"]
    graded_rows = {}
    if pid_to_user_answers:
        for row in db.execute(
            (
                "SELECT id, flag, point_value, category, contest_problem "
                "FROM problems WHERE id IN (?)"
            ),
            list(pid_to_user_answers),
        ):
            graded_rows[row["id"]] = row

    # Server-side verdict, using the same comparison a normal practice
    # submission uses so a mock grades identically to the problem page.
    correct, wrong = [], []
    for pid, submitted in pid_to_user_answers.items():
        row = graded_rows.get(pid)
        if row is None:
            continue
        if submitted and submitted != NO_ANSWER and submission_is_correct(submitted, row):
            correct.append(pid)
        else:
            wrong.append(pid)

    problem_info = {
        pid: {
            "flag": graded_rows[pid]["flag"],
            "point_value": graded_rows[pid]["point_value"],
        }
        for pid in correct
    }
    already_solved = set()
    if correct:
        already_solved = {
            row["problem_id"]
            for row in db.execute(
                "SELECT problem_id FROM problem_solved WHERE user_id=? AND problem_id IN (?)",
                uid,
                correct,
            )
        }

    plan = plan_mock_save(
        correct, wrong, pid_to_user_answers, problem_info, already_solved
    )

    # Apply all effects atomically and in O(1) statements: a multi-row insert
    # for newly-solved problems, a single summed points update, and a multi-row
    # insert for submissions. The transaction means a mid-save error can't leave
    # a half-recorded mock.
    if plan.submissions or plan.newly_solved:
        db.execute("BEGIN")
        try:
            if plan.newly_solved:
                rows = ", ".join(["(?, ?)"] * len(plan.newly_solved))
                solved_params = []
                for pid in plan.newly_solved:
                    solved_params += [uid, pid]
                # `rows` is only "(?, ?)" repeated; every value is bound below.
                solved_sql = (
                    "INSERT INTO problem_solved (user_id, problem_id) VALUES " + rows
                )  # noqa: E501  # nosec B608
                db.execute(solved_sql, *solved_params)
                db.execute(
                    (
                        "UPDATE users SET total_points=total_points+:pv, "
                        "problems_solved=problems_solved+:n WHERE id=:uid"
                    ),
                    pv=plan.points_delta,
                    n=len(plan.newly_solved),
                    uid=uid,
                )
            if plan.submissions:
                rows = ", ".join(
                    ["(datetime('now'), ?, ?, ?, ?)"] * len(plan.submissions)
                )
                sub_params = []
                for pid, is_correct, submitted in plan.submissions:
                    sub_params += [uid, pid, is_correct, submitted]
                # `rows` is only value-placeholder tuples; every value is bound.
                sub_sql = (
                    "INSERT INTO submissions (date, user_id, problem_id, correct, submitted) VALUES "
                    + rows
                )  # noqa: E501  # nosec B608
                db.execute(sub_sql, *sub_params)
            db.execute("COMMIT")
        except Exception:
            db.execute("ROLLBACK")
            raise

    flash(
        "Mock Saved! New problems have been added to your profiles and submissions.",
        "success",
    )
    return redirect("/mathgym/mockgenerator")


# The category filter now lists 55+ entries, which is far too many to scan as a
# flat list. Each entry is bucketed into the contest family it belongs to so the
# picker can render <optgroup>s; order here is the order shown to the user.
CATEGORY_FAMILIES = (
    ("AMC", lambda c: c.startswith("AMC")),
    ("AIME", lambda c: c.startswith("AIME")),
    ("AHSME / AJHSME", lambda c: c in ("AHSME", "AJHSME")),
    (
        "CEMC (Waterloo)",
        lambda c: (
            c.split()[0]
            in (
                "Gauss",
                "Cayley",
                "Fermat",
                "Pascal",
                "Euclid",
                "Fryer",
                "Galois",
                "Hypatia",
            )
        ),
    ),
    ("HMMT", lambda c: c.startswith("HMMT")),
    ("MIT Integration Bee", lambda c: c.startswith("MIT Integration Bee")),
    ("Naboj", lambda c: c.startswith("Naboj")),
    ("Mock contests", lambda c: c.startswith("Mock")),
    (
        "TopsOJ contests",
        lambda c: c.split()[0] in ("Christmas", "Holiday", "TxO", "March", "GAME"),
    ),
    ("Private", lambda c: c.startswith("[PRIVATE]")),
)


def group_categories(categories):
    """Bucket category names into contest families for the filter <optgroup>s.

    Anything that matches no family lands in a trailing "Other" group, so a
    newly imported contest is always reachable even before it gets a rule.
    """
    groups = {name: [] for name, _ in CATEGORY_FAMILIES}
    groups["Other"] = []
    for row in categories:
        name = row["category"] if not isinstance(row, str) else row
        if not name:
            continue
        for family, matches in CATEGORY_FAMILIES:
            try:
                hit = matches(name)
            except IndexError:  # a blank-ish name has no first token
                hit = False
            if hit:
                groups[family].append(name)
                break
        else:
            groups["Other"].append(name)
    return [(family, sorted(names)) for family, names in groups.items() if names]


def problems_url(drop=(), **changes):
    """Current /problems URL with `drop` removed and `changes` applied.

    Lets the filter chips and quick filters render as ordinary links, so
    removing a filter keeps working when JavaScript fails. Any change resets
    pagination, since page 7 of the old result set means nothing in the new one.
    """
    args = request.args.to_dict(flat=False)
    for key in drop:
        args.pop(key, None)
    for key, value in changes.items():
        if value is None:
            args.pop(key, None)
        else:
            args[key] = [value]
    args.pop("page", None)
    return url_for("problems", **args)


app.jinja_env.globals.update(problems_url=problems_url)


@app.route('/problems')
def problems():
    silly = request.args.get("silly", default="false")
    if silly == 'true':
        silly = True
    else:
        silly = False

    bookmarked = request.args.get("bookmarked", default="false")
    if bookmarked == 'true':
        bookmarked = True
    else:
        bookmarked = False

    keywords = request.args.get("keywords", default="")
    original = keywords

    page = (parse_page(request.args.get("page")) - 1) * 50

    category = request.args.get("category")
    if not category:
        category = None

    title = request.args.get("title")
    if not title:
        title = None

    # A half-open range is a normal thing for a user to ask for, so fill in the
    # missing side from the slider bounds instead of rejecting the request. A
    # non-numeric bound used to raise ValueError here and return a 500.
    points_ub = request.args.get("pub")
    points_lb = request.args.get("plb")
    if not points_ub and not points_lb:
        points_ub = None
        points_lb = None
    else:
        try:
            points_lb = int(points_lb) if points_lb else POINTS_MIN
            points_ub = int(points_ub) if points_ub else POINTS_MAX
        except ValueError:
            flash("Point range must be whole numbers.", "danger")
            return redirect(url_for("problems"))
        points_lb = max(POINTS_MIN, min(POINTS_MAX, points_lb))
        points_ub = max(POINTS_MIN, min(POINTS_MAX, points_ub))
        if points_lb > points_ub:
            points_lb, points_ub = points_ub, points_lb

    # The filter form submits one `tags` pair per checked box, so a plain
    # getlist() is the common case. Single-value links stay on the older
    # JSON / comma-separated path so bookmarks and saved filters keep working.
    tag_values = request.args.getlist("tags")
    if len(tag_values) > 1:
        parsed_tags = [tag.strip() for tag in tag_values if tag.strip()]
        tags = parsed_tags or None
    else:
        tags = request.args.get("tags")
        if not tags:
            tags = None
        else:
            parsed_tags = None
            try:
                parsed_tags = json.loads(tags)
            except json.JSONDecodeError:
                parsed_tags = None
            if isinstance(parsed_tags, str):
                parsed_tags = [parsed_tags]
            if parsed_tags is None:
                parsed_tags = [tag.strip() for tag in tags.split(",") if tag.strip()]
            if not isinstance(parsed_tags, list):
                flash("Invalid tags filter provided.", "danger")
                return redirect(url_for("problems"))
            if not parsed_tags or parsed_tags == ["None"]:
                tags = None
            else:
                tags = parsed_tags

    nosolve = request.args.get("nosolves")
    if not nosolve:
        nosolve = None
    else:
        nosolve = bool(nosolve)

    clienthidesolves = request.args.get("clienthidesolves")
    if not clienthidesolves:
        clienthidesolves = None
    else:
        clienthidesolves = bool(clienthidesolves)

    user_data_filters = {
        "bookmarked": bookmarked,
        "silly": silly,
        "clienthidesolves": clienthidesolves,
    }
    if any(user_data_filters.values()) and not session.get('user_id'):
        flash("You need to log in to use user-specific filters.", "danger")
        return redirect("/login")

    order_type = request.args.get("order")
    if not order_type:
        order_type = None

    solved_data = (
        db.execute(
            "SELECT problem_id FROM problem_solved WHERE user_id=:uid",
            uid=session["user_id"],
        )
        if session.get("user_id")
        else []
    )
    solved = set()
    selected_tags = set()
    for row in solved_data:
        solved.add(row["problem_id"])

    organizations = {
        row["org_id"]
        for row in db.execute(
            "SELECT org_id FROM organization_members WHERE user_id=:uid",
            uid=session.get("user_id", 0),
        )
    }

    # create query
    args = []
    query = "SELECT p.*, COUNT(DISTINCT problem_solved.user_id) AS sols FROM problems p LEFT JOIN problem_solved ON p.id=problem_solved.problem_id"
    count_query = "SELECT COUNT(*) AS cnt FROM problems p"
    selectable_query = "SELECT DISTINCT p.id FROM problems p"
    CTE = []
    modifier = " WHERE (draft=0"

    if silly:
        CTE.insert(
            0,
            """wrong AS (
                SELECT user_id, problem_id, correct, submitted, MIN(date) AS min_date
                FROM submissions
                GROUP BY user_id, problem_id)""",
        )
        query += " LEFT JOIN wrong ON p.id=wrong.problem_id"
        count_query += " LEFT JOIN wrong ON p.id=wrong.problem_id"
        selectable_query += " LEFT JOIN wrong ON p.id=wrong.problem_id"
        args.append(session['user_id'])
        modifier += " AND wrong.correct=0 AND wrong.user_id=?"

    if bookmarked:
        CTE.insert(
            0,
            """bm AS (
                SELECT pid FROM bookmarks WHERE uid=?)""",
        )
        query += " INNER JOIN bm ON bm.pid=p.id"
        count_query += " INNER JOIN bm ON bm.pid=p.id"
        selectable_query += " INNER JOIN bm ON bm.pid=p.id"
        args.insert(0, session['user_id'])

    if keywords != "":
        original = keywords
        keywords = keywords.split(" ")

        # Case-insensitive keyword match (keywords are stored verbatim), matching
        # the title search below which also LOWER()s both sides.
        problems = problem_ids_for_keywords(problem_db, keywords)

        modifier += " AND p.id IN (?)"
        args.append(problems)

    if category is not None:
        modifier += " AND category=?"
        args.append(category)
    if title is not None:
        modifier += " AND (LOWER(p.name) LIKE ? OR LOWER(p.id) LIKE ?)"
        processed = '%' + title.lower() + '%'
        args += [processed, processed]
    if points_ub is not None and points_lb is not None:
        modifier += " AND p.point_value BETWEEN ? AND ?"
        args += [points_lb, points_ub]
    if tags is not None:
        query += " LEFT JOIN problem_tags pt ON p.id = pt.problem_id"
        query += " LEFT JOIN tags t ON pt.tag_id = t.id"
        count_query += " LEFT JOIN problem_tags pt ON p.id = pt.problem_id"
        count_query += " LEFT JOIN tags t ON pt.tag_id = t.id"
        selectable_query += " LEFT JOIN problem_tags pt ON p.id = pt.problem_id"
        selectable_query += " LEFT JOIN tags t ON pt.tag_id = t.id"
        modifier += " AND t.name IN (?)"
        args.append(tags)
        selected_tags = set(tags)
    if nosolve is not None and nosolve:
        count_query += " LEFT JOIN problem_solved ON p.id=problem_solved.problem_id"
        selectable_query += " LEFT JOIN problem_solved ON p.id=problem_solved.problem_id"
        modifier += " AND problem_solved.problem_id IS NULL"
    if clienthidesolves is not None and clienthidesolves:
        CTE.insert(
            0,
            """user_solved AS (
                        SELECT * FROM problem_solved WHERE user_id=?)""",
        )
        args.insert(0, session['user_id'])
        count_query += " LEFT JOIN user_solved ON user_solved.problem_id=p.id"
        query += " LEFT JOIN user_solved ON user_solved.problem_id=p.id"
        selectable_query += " LEFT JOIN user_solved ON user_solved.problem_id=p.id"
        modifier += " AND user_solved.problem_id IS NULL"

    if not check_perm(["ADMIN", "SUPERADMIN"]):
        modifier += " AND (p.private=0"
        if organizations:
            modifier += " OR p.private_org IN (?))"
            args.append(list(organizations))
        else:
            modifier += ")"

    query += modifier + ')'
    count_query += modifier + ')'
    selectable_query += modifier + ')'
    query += " GROUP BY p.id"
    string_CTE = "WITH"

    if len(CTE) > 0:
        for i in CTE:
            string_CTE += ' ' + i
            if i != CTE[-1]:
                string_CTE += ','
            string_CTE += ' '
        count_query = string_CTE + count_query
        query = string_CTE + query
        selectable_query = string_CTE + selectable_query

    if order_type:
        reverse = order_type[0] == '-'
        if reverse:
            order_type = order_type[1:]
        if order_type == "name":
            query += " ORDER BY p.name"
        elif order_type == "category":
            query += " ORDER BY category"
        elif order_type == "points":
            query += " ORDER BY p.point_value"
        elif order_type == "solves":
            query += " ORDER BY sols"
        elif order_type == "upvotes":
            # Top-rated sort. Correlated subquery (not a JOIN) so it can't
            # fan out the existing COUNT(sols) aggregate; use order=-upvotes
            # for most-upvoted first.
            ensure_problem_upvotes_table(db)
            query += (
                " ORDER BY (SELECT COUNT(*) FROM problem_upvotes WHERE problem_id=p.id)"
            )
        elif order_type == "difficulty":
            # Community difficulty; order=-difficulty for hardest first
            # (unrated problems sort last under DESC).
            ensure_difficulty_votes_table(db)
            query += (
                " ORDER BY (SELECT AVG(difficulty) FROM "
                "problem_difficulty_votes WHERE problem_id=p.id)"
            )
        query += " DESC" if reverse else " ASC"
    else:
        reverse = False
        query += " ORDER BY p.id ASC"

    selectable_problems = [row['id'] for row in db.execute(selectable_query, *args)]

    query += " LIMIT 50 OFFSET ?"
    paged_args = list(args)
    paged_args.append(page)
    data = db.execute(query, *paged_args)
    length = db.execute(count_query, *args)

    # Dead guard: db.execute() returns a list of row dicts, so this compares a
    # list against an int and is never true (further down the same list is
    # unpacked with length[0]['cnt']). An empty result set is handled by the
    # template's empty state instead.
    if length == 0:  # pragma: no cover
        flash('No such problems exist.', 'warning')
        return redirect("/problems")

    if data:
        problem_ids = [row['id'] for row in data]
        tag_rows = db.execute(
            (
                "SELECT pt.problem_id, t.name FROM problem_tags pt "
                "JOIN tags t ON pt.tag_id = t.id "
                "WHERE pt.problem_id IN (?)"
            ),
            problem_ids,
        )
        tag_map = {}
        for row in tag_rows:
            tag_map.setdefault(row['problem_id'], []).append(row['name'])

        # Batch-fetch community difficulty (avg + count) and like counts for the
        # page's rows so the listing can show/sort them without an N+1.
        ensure_difficulty_votes_table(db)
        ensure_problem_upvotes_table(db)
        diff_map = {
            r['problem_id']: (r['avg'], r['cnt'])
            for r in db.execute(
                (
                    "SELECT problem_id, AVG(difficulty) AS avg, COUNT(*) AS cnt "
                    "FROM problem_difficulty_votes WHERE problem_id IN (?) "
                    "GROUP BY problem_id"
                ),
                problem_ids,
            )
        }
        upvote_map = {
            r['problem_id']: r['cnt']
            for r in db.execute(
                (
                    "SELECT problem_id, COUNT(*) AS cnt FROM problem_upvotes "
                    "WHERE problem_id IN (?) GROUP BY problem_id"
                ),
                problem_ids,
            )
        }
        for row in data:
            row['tags'] = sorted(tag_map.get(row['id'], []))
            avg, cnt = diff_map.get(row['id'], (None, 0))
            row['difficulty_avg'] = round(avg, 1) if avg is not None else None
            row['difficulty_count'] = cnt
            row['upvotes'] = upvote_map.get(row['id'], 0)
    # Unreachable body: this branch is only taken when `data` is falsy, i.e.
    # an empty list, so iterating it can never yield a row.
    else:  # pragma: no cover
        for row in data:
            row['tags'] = []
            row['difficulty_avg'] = None
            row['difficulty_count'] = 0
            row['upvotes'] = 0

    categories = db.execute(
        "SELECT DISTINCT category FROM problems WHERE draft=0 OR private_org IN (?)",
        list(organizations),
    )
    categories.sort(key=lambda x: x['category'])

    is_ongoing_contest = False
    if check_perm(["ADMIN", "SUPERADMIN"]):
        is_ongoing_contest = len(
            db.execute(
                (
                    "SELECT id AS n FROM contests WHERE end > datetime('now') AND "
                    "start <= datetime('now') ORDER BY end DESC"
                )
            )
        )
    else:
        org_ids = [
            row["org_id"]
            for row in db.execute(
                "SELECT org_id FROM organization_members WHERE user_id=:uid",
                uid=session.get("user_id", 0),
            )
        ]
        is_ongoing_contest = len(
            db.execute(
                (
                    "SELECT id AS n FROM contests WHERE end > datetime('now') AND "
                    "start <= datetime('now') AND (private = 0 OR private_org IN (:orgs)) ORDER BY end DESC"
                ),
                orgs=org_ids,
            )
        )

    attempted = (
        db.execute(
            "SELECT DISTINCT problem_id FROM submissions WHERE correct=0 "
            "AND user_id=:uid",
            uid=session["user_id"],
        )
        if session.get("user_id")
        else []
    )
    incorrect = set(
        [val['problem_id'] for val in attempted if val['problem_id'] not in solved]
    )
    tags_raw = db.execute(
        (
            "SELECT DISTINCT tags.name FROM tags "
            "JOIN problem_tags ON tags.id = problem_tags.tag_id;"
        )
    )
    all_tags = ["None"] + sorted([val['name'] for val in tags_raw])
    length = length[0]['cnt']
    # Site-wide counters and widgets below are identical for every visitor and
    # were ~60% of this page's time (full scans of submissions on every hit,
    # mostly for crawlers). Share them per worker for a minute.
    _STATS_TTL = 60
    total_problems = query_cache.get_or_set(
        "problems:total_problems", _STATS_TTL,
        lambda: db.execute("SELECT COUNT(*) as cnt FROM problems WHERE draft=0")[0]['cnt'],
    )
    public_stats_from = (
        " FROM submissions s LEFT JOIN contests visibility_contest "
        "ON visibility_contest.id=s.contest_id WHERE "
        + public_submission_predicate("s", "visibility_contest")
    )
    submitted_problems = query_cache.get_or_set(
        "problems:submitted_problems", _STATS_TTL,
        lambda: db.execute(
            "SELECT COUNT(DISTINCT s.problem_id) AS cnt" + public_stats_from
        )[0]['cnt'],
    )
    submitted_users = query_cache.get_or_set(
        "problems:submitted_users", _STATS_TTL,
        lambda: db.execute(
            "SELECT COUNT(DISTINCT s.user_id) AS cnt" + public_stats_from
        )[0]['cnt'],
    )
    subs = query_cache.get_or_set(
        "problems:subs", _STATS_TTL,
        lambda: db.execute("SELECT COUNT(*) AS cnt" + public_stats_from)[0]['cnt'],
    )
    empty_problems = total_problems - submitted_problems
    plb = points_lb if points_lb else 1
    pub = points_ub if points_ub else 10
    show_tags = (
        db.execute(
            "SELECT show_global_tags FROM users WHERE id=:uid", uid=session["user_id"]
        )[0]['show_global_tags']
        if session.get("user_id")
        else True
    )

    # Get top 5 problems by most recent submissions in the past 7 days
    top_5_problems = query_cache.get_or_set("problems:top_5", _STATS_TTL, lambda: db.execute(f"""
        SELECT p.*, COUNT(*) AS cnt 
        FROM submissions s 
        LEFT JOIN contests visibility_contest ON visibility_contest.id=s.contest_id
        JOIN problems p ON s.problem_id = p.id 
        WHERE {public_submission_predicate('s', 'visibility_contest')}
          AND s.date >= datetime('now', '-7 days')
        GROUP BY p.id 
        ORDER BY cnt DESC 
        LIMIT 5
    """))

    visibility_filter = ""
    visibility_args = []
    if not check_perm(["ADMIN", "SUPERADMIN"]):
        visibility_filter = " AND (p.private=0"
        if organizations:
            visibility_filter += " OR p.private_org IN (?))"
            visibility_args.append(list(organizations))
        else:
            visibility_filter += ")"

    recent_problems_query = (
        "SELECT p.* FROM problems p WHERE p.draft=0"
        f"{visibility_filter} ORDER BY p.id DESC LIMIT 5"
    )
    recent_problems = db.execute(recent_problems_query, *visibility_args)

    # Single-pass first-attempt lookup: with a lone MIN() aggregate, SQLite
    # takes the bare s.correct from the row holding the minimum, i.e. the
    # user's first submission. The former self-join re-scanned the whole CTE
    # per incorrect submission (O(N*M)), which stalled this page for minutes
    # once submissions grew past ~100k rows.
    most_sillied_query = f"""
        WITH first_attempts AS (
            SELECT s.problem_id, s.user_id, MIN(s.rowid) AS first_rowid,
                   s.correct AS correct
            FROM submissions s
            LEFT JOIN contests visibility_contest ON visibility_contest.id=s.contest_id
            WHERE {public_submission_predicate('s', 'visibility_contest')}
            GROUP BY s.user_id, s.problem_id
        )
        SELECT p.id, p.name, p.category, p.point_value, COUNT(*) AS cnt
        FROM first_attempts fa
        JOIN problems p ON p.id = fa.problem_id
        WHERE fa.correct = 0 AND p.draft = 0
        {visibility_filter}
        GROUP BY p.id
        ORDER BY cnt DESC
        LIMIT 5
    """
    if visibility_args or visibility_filter != " AND (p.private=0)":
        # Admins and organization members see a different problem set, so the
        # entry is keyed by exactly what shapes the query: the filter and the
        # sorted org ids. Viewers with the same visibility share it.
        _vis_key = repr((visibility_filter, sorted(visibility_args[0]) if visibility_args else ()))
        most_sillied_problems = query_cache.get_or_set(
            "problems:most_sillied:" + _vis_key, _STATS_TTL,
            lambda: db.execute(most_sillied_query, *visibility_args),
        )
    else:
        most_sillied_problems = query_cache.get_or_set(
            "problems:most_sillied:public", _STATS_TTL,
            lambda: db.execute(most_sillied_query),
        )

    mobile_submit_count = query_cache.get_or_set(
        "problems:mobile_submit_count", _STATS_TTL,
        lambda: db.execute(
            "SELECT COUNT(*) AS cnt" + public_stats_from + " AND s.mobile=1"
        )[0]['cnt'],
    )

    recommended_problems = []
    if session.get('user_id'):
        # Same visibility the rest of this page applies, so a recommendation
        # never points at a draft or someone else's private problem. Five to
        # match the neighbouring widgets.
        recommended_problems = problem_recommend.fetch_user_interest(
            session.get('user_id'), k=5, org_ids=organizations
        )

    return render_template(
        'problem/problems.html',
        recommended_problems=recommended_problems,
        data=data,
        solved=solved,
        length=-(-length // 50),
        # How many problems the active filters actually matched. total_problems
        # is the site-wide count and does not move when a filter is applied, so
        # using it for "total results" reported 13k matches on a 5-row page.
        matching_problems=length,
        mobile_submit_count=mobile_submit_count,
        categories=categories,
        category_groups=group_categories(categories),
        selected=category,
        is_ongoing_contest=is_ongoing_contest,
        incorrect=incorrect,
        title=title,
        tags=all_tags,
        selected_tags=selected_tags,
        total_problems=total_problems,
        submitted_problems=submitted_problems,
        submitted_users=submitted_users,
        empty_problems=empty_problems,
        subs=subs,
        plb=plb,
        pub=pub,
        points_min=POINTS_MIN,
        points_max=POINTS_MAX,
        sort_options=PROBLEM_SORT_OPTIONS,
        # Echoed back so the filter form can re-check its own boxes without JS.
        # Read from request.args rather than order_type: the latter has already
        # had its leading "-" stripped while building the ORDER BY clause, so it
        # no longer carries the sort direction the form needs to re-select.
        order=request.args.get("order"),
        silly=silly,
        bookmarked=bookmarked,
        nosolves=bool(nosolve),
        clienthidesolves=bool(clienthidesolves),
        show_tags=show_tags,
        top_5_problems=top_5_problems,
        recent_problems=recent_problems,
        most_sillied_problems=most_sillied_problems,
        selectable_problems=selectable_problems,
        default=original,
    )


@app.route("/problems/create", methods=["GET", "POST"])
@perm_required(["ADMIN", "SUPERADMIN", "PROBLEM_MANAGER", "CONTENT_MANAGER"])
def create_problem():
    if request.method == "GET":
        return render_template("problem/create.html")

    # Reached via POST

    problem_id = request.form.get("id")
    name = request.form.get("name")
    description_md = request.form.get("description_md")
    description_html = sanitize_html(request.form.get("description_html"))
    hints_md = request.form.get("hints_md")
    hints_html = sanitize_html(request.form.get("hints_html"))
    point_value = request.form.get("point_value")
    category = request.form.get("category")
    ans = request.form.get("answer")
    draft = 1 if request.form.get("draft") else 0
    taglist = request.form.getlist("taglist[]")
    taglist = json.loads(taglist[0]) if taglist else []
    flag_hint = request.form.get("flag_hint")
    if not flag_hint:
        flag_hint = ""
    instanced = bool(request.form.get("instanced"))

    if (
        not problem_id
        or not name
        or not description_md
        or not point_value
        or not category
        or not ans
    ):
        flash('You have not entered all required fields', 'danger')
        return render_template("problem/create.html"), 400

    # Check if problem ID is valid
    if not verify_text(problem_id):
        flash('Invalid problem ID', 'danger')
        return render_template("problem/create.html"), 400

    # Check if flag is valid
    if not verify_flag(ans):
        flash('Invalid flag', 'danger')
        return render_template("problem/create.html"), 400

    description_md = description_md.replace('\r', '')
    if not hints_md:
        hints_md = ""

    # Ensure problem does not already exist
    problem_info = db.execute(
        "SELECT id FROM problems WHERE id=:problem_id OR name=:name",
        problem_id=problem_id,
        name=name,
    )
    if len(problem_info) != 0:
        flash('A problem with this name or ID already exists', 'danger')
        return render_template("problem/create.html"), 409

    # Check if file exists & upload if it does
    file = request.files["file"]
    if file.filename:
        filename = problem_id + ".zip"
        file.save("dl/" + filename)
        description_md += f'\n\n[{filename}](/dl/{filename})'

    # Modify problems table
    db.execute(
        (
            "INSERT INTO problems (id, name, point_value, category, flag, draft, "
            "flag_hint, instanced) VALUES (:id, :name, :point_value, :category, "
            ":flag, :draft, :fhint, :inst)"
        ),
        id=problem_id,
        name=name,
        point_value=point_value,
        category=category,
        flag=ans,
        draft=draft,
        fhint=flag_hint,
        inst=instanced,
    )

    # Add to tags table
    tags_raw = db.execute("SELECT name FROM tags")
    curr_tags = [] if not tags_raw else set([val['name'] for val in tags_raw])
    for tag in taglist:
        if tag not in curr_tags:
            db.execute("INSERT INTO tags (name) VALUES (:name)", name=tag)
        tid = db.execute("SELECT id FROM tags WHERE name=:name", name=tag)[0]['id']
        db.execute(
            ("INSERT INTO problem_tags (tag_id, problem_id) VALUES (:tid, :pid)"),
            tid=tid,
            pid=problem_id,
        )

    os.makedirs('metadata/problems/' + problem_id, exist_ok=True)
    write_file('metadata/problems/' + problem_id + '/description.md', description_md)
    write_file('metadata/problems/' + problem_id + '/description.html', description_html)
    write_file('metadata/problems/' + problem_id + '/hints.md', hints_md)
    write_file('metadata/problems/' + problem_id + '/hints.html', hints_html)
    add_problem_into_pdatabase(problem_id)
    open('metadata/problems/' + problem_id + '/editorial.md', 'w').close()
    logger.info(
        (
            f"User #{session['user_id']} ({session['username']}) created "
            f"problem {problem_id}"
        ),
        extra={"section": "problem"},
    )
    flash('Problem successfully created', 'success')
    return redirect("/problem/" + problem_id)


@app.route('/problems/draft')
@perm_required(["ADMIN", "SUPERADMIN", "PROBLEM_MANAGER", "CONTENT_MANAGER"])
def draft_problems():
    page = (parse_page(request.args.get("page")) - 1) * 50

    data = db.execute("SELECT * FROM problems WHERE draft=1 LIMIT 50 OFFSET ?", page)
    length = db.execute("SELECT COUNT(*) AS cnt FROM problems WHERE draft=1")[0]["cnt"]

    return render_template(
        'problem/draft_problems.html', data=data, length=-(-length // 50)
    )


@app.route("/users/<username>/profile")
def profile(username):
    user_info = db.execute(
        "SELECT * FROM users WHERE username=:username", username=username
    )
    if len(user_info) == 0:
        return render_template("error/404.html"), 404
    user_info[0]["streak_restores"] = refresh_streak_restores(db, user_info[0]["id"])
    user_info[0]["streak_rank"] = db.execute(
        (
            "SELECT COUNT(DISTINCT id)+1 AS cnt FROM users "
            "WHERE streak > :streak AND banned=0 AND verified=1"
        ),
        streak=user_info[0]["streak"],
    )[0]["cnt"]
    user_info[0]["streak_grace_end"] = STREAK_GRACE_END.isoformat()
    user_info[0]["streak_grace_active"] = datetime.now(UTC).date() <= STREAK_GRACE_END
    organizations = db.execute(
        "SELECT o.id, o.name FROM organization_members om JOIN organizations o ON om.org_id=o.id WHERE om.user_id=:uid ORDER BY o.name ASC",
        uid=user_info[0]["id"],
    )

    # Category breakdown + solved-problem list. Private problems are only shown
    # to the profile owner and admins; everyone else sees the public catalog.
    uid = user_info[0]["id"]
    is_admin_profile_viewer = check_perm(["ADMIN", "SUPERADMIN"])
    is_self = session.get("username") == user_info[0]["username"]
    viewer_org_ids = [
        row["org_id"]
        for row in db.execute(
            "SELECT org_id FROM organization_members WHERE user_id=?",
            session.get("user_id", 0),
        )
    ]
    if is_admin_profile_viewer:
        private_clause, private_args = "", []
    else:
        private_clause = " AND (p.private=0 OR p.private_org IN (?))"
        private_args = [viewer_org_ids]
    category_breakdown = db.execute(
        "SELECT COALESCE(p.category, 'Uncategorized') AS category, "
        "COUNT(*) AS solved, COALESCE(SUM(p.point_value), 0) AS points "
        "FROM problem_solved ps JOIN problems p ON ps.problem_id=p.id "
        "WHERE ps.user_id=? AND p.draft=0"
        + private_clause
        + " GROUP BY p.category ORDER BY points DESC, solved DESC",
        uid,
        *private_args,
    )
    solved_problems = db.execute(
        "SELECT p.id, p.name, COALESCE(p.category, 'Uncategorized') AS category, "
        "p.point_value, p.private FROM problem_solved ps "
        "JOIN problems p ON ps.problem_id=p.id "
        "WHERE ps.user_id=? AND p.draft=0"
        + private_clause
        + " ORDER BY p.category ASC, p.point_value DESC, p.name ASC",
        uid,
        *private_args,
    )
    category_points_total = sum(row["points"] for row in category_breakdown) or 0

    # Recent activity: the user's most recently first-solved problems with dates
    # (problem_solved has no timestamp, so we read it from submissions).
    recent_activity = db.execute(
        "SELECT p.id, p.name, COALESCE(p.category, 'Uncategorized') AS category, "
        "p.point_value, MIN(s.date) AS solved_at FROM submissions s "
        "JOIN problems p ON s.problem_id = p.id "
        "WHERE s.user_id=? AND s.correct=1 AND s.contest_id IS NULL "
        "AND p.draft=0"
        + private_clause
        + " GROUP BY p.id ORDER BY solved_at DESC LIMIT 10",
        uid,
        *private_args,
    )

    return render_template(
        "profile/profile.html",
        user_data=user_info[0],
        # The rank tiers used to exist only in layout.html's client-side
        # username colouring, so a server-rendered profile could show the
        # number but never name the rank.
        tier=ratings.tier(user_info[0]["rating"]),
        tier_progress=ratings.progress(user_info[0]["rating"]),
        next_tier=ratings.next_tier(user_info[0]["rating"]),
        organizations=organizations,
        category_breakdown=category_breakdown,
        solved_problems=solved_problems,
        category_points_total=category_points_total,
        recent_activity=recent_activity,
        viewing_private=(is_self or is_admin_profile_viewer),
    )


@app.route("/users/<username>/profile/userinfo")
def userinfo(username):
    user_info = db.execute(
        "SELECT * FROM users WHERE username=:username", username=username
    )
    if len(user_info) == 0:
        return render_template("error/404.html"), 404
    user_info[0]["streak_restores"] = refresh_streak_restores(db, user_info[0]["id"])
    user_info[0]["streak_rank"] = db.execute(
        (
            "SELECT COUNT(DISTINCT id)+1 AS cnt FROM users "
            "WHERE streak > :streak AND banned=0 AND verified=1"
        ),
        streak=user_info[0]["streak"],
    )[0]["cnt"]
    user_info[0]["streak_grace_end"] = STREAK_GRACE_END.isoformat()
    user_info[0]["streak_grace_active"] = datetime.now(UTC).date() <= STREAK_GRACE_END
    uid = db.execute("SELECT id FROM users WHERE username=:username", username=username)[
        0
    ]["id"]
    submissions = db.execute(
        ("SELECT COUNT(*) as cnt FROM submissions WHERE user_id=:uid"), uid=uid
    )[0]["cnt"]

    better_points_users = db.execute(
        "SELECT COUNT(DISTINCT id)+1 AS cnt FROM users WHERE total_points > (SELECT total_points FROM users WHERE id=?) AND banned=0 AND verified=1",
        uid,
    )[0]['cnt']
    worse_points_users = db.execute(
        "SELECT COUNT(DISTINCT id) AS cnt FROM users WHERE total_points < (SELECT total_points FROM users WHERE id=?) AND banned=0 AND verified=1",
        uid,
    )[0]['cnt']
    total_points = better_points_users + worse_points_users

    better_solves_users = db.execute(
        "SELECT COUNT(DISTINCT id)+1 AS cnt FROM users WHERE problems_solved > (SELECT problems_solved FROM users WHERE id=?) AND banned=0 AND verified=1",
        uid,
    )[0]['cnt']
    worse_solves_users = db.execute(
        "SELECT COUNT(DISTINCT id) AS cnt FROM users WHERE problems_solved < (SELECT problems_solved FROM users WHERE id=?) AND banned=0 AND verified=1",
        uid,
    )[0]['cnt']
    total_solves = better_solves_users + worse_solves_users

    total_problems = db.execute("SELECT COUNT(*) AS cnt FROM problems")[0]["cnt"]
    percentage_solved = round(user_info[0]['problems_solved'] / total_problems * 100, 2)
    percentage_by_points = round(
        (total_points - better_points_users + 1) / total_points * 100, 2
    )
    percentage_by_solved = round(
        (total_solves - better_solves_users + 1) / total_solves * 100, 2
    )

    points_gradient, solved_gradient = "", ""
    if better_points_users == 1:
        points_gradient = (
            "linear-gradient(90deg, rgba(255,218,0,1) 0%, rgba(255,255,255,1) 100%);"
        )
    elif better_points_users == 2:
        points_gradient = (
            "linear-gradient(90deg, rgba(181,181,181,1) 0%, rgba(255,255,255,1) 100%);"
        )
    elif better_points_users == 3:
        points_gradient = (
            "linear-gradient(90deg, rgba(223,141,60,1) 0%, rgba(255,255,255,1) 100%);"
        )
    elif better_points_users == 4:
        points_gradient = (
            "linear-gradient(90deg, rgb(116, 31, 34) 0%, rgba(255,255,255,1) 100%);"
        )
    elif better_points_users == 5:
        points_gradient = (
            "linear-gradient(90deg, rgb(116, 31, 34) 0%, rgba(255,255,255,1) 100%);"
        )

    if better_solves_users == 1:
        solved_gradient = (
            "linear-gradient(90deg, rgba(255,218,0,1) 0%, rgba(255,255,255,1) 100%);"
        )
    elif better_solves_users == 2:
        solved_gradient = (
            "linear-gradient(90deg, rgba(181,181,181,1) 0%, rgba(255,255,255,1) 100%);"
        )
    elif better_solves_users == 3:
        solved_gradient = (
            "linear-gradient(90deg, rgba(223,141,60,1) 0%, rgba(255,255,255,1) 100%);"
        )
    elif better_solves_users == 4:
        solved_gradient = (
            "linear-gradient(90deg, rgb(116, 31, 34) 0%, rgba(255,255,255,1) 100%);"
        )
    elif better_solves_users == 5:
        solved_gradient = (
            "linear-gradient(90deg, rgb(116, 31, 34) 0%, rgba(255,255,255,1) 100%);"
        )

    organizations = db.execute(
        "SELECT o.id, o.name FROM organization_members om JOIN organizations o ON om.org_id=o.id WHERE om.user_id=:uid ORDER BY o.name ASC",
        uid=user_info[0]["id"],
    )
    rating_updates = db.execute(
        "SELECT * FROM rating_updates WHERE user_id=:uid ORDER BY date DESC",
        uid=user_info[0]["id"],
    )

    one_year_ago = datetime.now() - timedelta(days=365)
    one_year_ago = one_year_ago.strftime('%Y-%m-%d %H:%M:%S')
    contributions = db.execute(
        "SELECT strftime('%s', date) AS date, COUNT() AS count FROM submissions WHERE date>=? AND user_id=? GROUP BY DATE(date)",
        one_year_ago,
        uid,
    )
    contributions = {a['date']: a['count'] for a in contributions}
    customization = db.execute("SELECT profile_customize FROM users WHERE id=?", uid)[0]
    customization = bit_array(int(customization['profile_customize']))

    return render_template(
        "profile/userinfo.html",
        user_data=user_info[0],
        submissions=int(submissions),
        rank_by_points=better_points_users,
        rank_by_solved=better_solves_users,
        points_gradient=points_gradient,
        solved_gradient=solved_gradient,
        percentage_solved=percentage_solved,
        percentage_by_points=percentage_by_points,
        percentage_by_solved=percentage_by_solved,
        organizations=organizations,
        rating_updates=rating_updates,
        contributions=contributions,
        customization=customization,
    )


@app.route("/users/<username>/profile/customize/<num>")
@login_required
def customize_profile(username, num):
    num = int(num)
    user_info = db.execute(
        "SELECT * FROM users WHERE username=:username", username=username
    )
    if len(user_info) == 0:
        return render_template("error/404.html"), 404

    if session.get('user_id') != user_info[0]['id']:
        flash("You cannot customize other people's profile page", "danger")
        return redirect('/')

    customize = bit_array(int(user_info[0]['profile_customize']))
    customize[num] = 1 - customize[num]

    db.execute(
        "UPDATE users SET profile_customize=? WHERE id=?", customize.a, user_info[0]['id']
    )

    flash("Successfully changed visibility", "success")
    return redirect(f"/users/{username}/profile/userinfo")


@app.route("/users/<username>/profile/edit", methods=["GET", "POST"])
@login_required
def editprofile(username):
    user_data = db.execute(
        "SELECT id FROM users WHERE username=:username", username=username
    )
    if len(user_data) == 0:
        return render_template("error/404.html"), 404
    uid = user_data[0]["id"]
    if (session["username"] != username or session["user_id"] != uid) and not check_perm(
        ["SUPERADMIN"]
    ):
        return render_template("error/404.html"), 404
    if request.method == "GET":
        return render_template('profile/edit_profile.html', user_data=user_data[0])
    new_profile_md = request.form.get("profile_md")
    new_profile_html = sanitize_html(request.form.get("profile_html"))
    if not new_profile_md:
        flash('You have not entered a description.', 'danger')
        return render_template('profile/edit_profile.html', user_data=user_data[0]), 400
    write_file('metadata/users/' + str(uid) + '/profile.md', new_profile_md)
    write_file('metadata/users/' + str(uid) + '/profile.html', new_profile_html)
    logger.info(
        (f"User #{session['user_id']} ({session['username']}) updated their profile."),
        extra={"section": "profile"},
    )
    flash('Profile successfully edited', 'success')
    return redirect(f"/users/{username}/profile")


def _weekly_ranked_points():
    """The /rankings weekly board, ranked over every non-banned user.

    Same query the page used to run per viewer with ``WHERE id = :user_id``,
    computed once (shared, 60 s) for everyone. Only users with points are
    stored: RANK() puts every NULL total last and tied, so a viewer without
    points ranks ``len(scored) + 1``.
    """
    rows = db.execute(
        f"""WITH RankedPoints AS (
                        SELECT u.id, u.username, u.rating, u.admin, SUM(p.point_value) AS total_points,
                               RANK() OVER (ORDER BY SUM(p.point_value) DESC) AS rank
                        FROM users u
                        LEFT JOIN (SELECT DISTINCT s.problem_id, s.user_id
                              FROM submissions s
                              LEFT JOIN contests visibility_contest ON visibility_contest.id=s.contest_id
                              WHERE {public_submission_predicate('s', 'visibility_contest')}
                              AND s.correct = 1
                              AND s.date >= datetime('now', '-7 days')) solved ON u.id = solved.user_id
                        LEFT JOIN problems p ON solved.problem_id = p.id
                        WHERE u.banned = 0
                        GROUP BY u.id, u.username, u.rating, u.admin
                    )
                    SELECT id, username, rating, admin, total_points, rank
                    FROM RankedPoints WHERE total_points IS NOT NULL"""
    )
    return {row["id"]: row for row in rows}


def _weekly_rank_row(user_id):
    scored = query_cache.get_or_set("rankings:weekly_ranked", 60, _weekly_ranked_points)
    row = scored.get(user_id)
    if row is None:
        user = db.execute(
            "SELECT username, rating, admin FROM users WHERE id=? AND banned=0", user_id
        )
        if not user:
            return []
        row = dict(user[0], total_points=None, rank=len(scored) + 1)
    return [{k: row[k] for k in ("username", "rating", "admin", "total_points", "rank")}]


@app.route("/rankings")
def rankings():
    ensure_streak_columns(db)
    active_tab = request.args.get("tab", "rankings")
    if active_tab == "organizations":
        org_tab = request.args.get("org_tab", "public")
        org_private = org_tab == "private"
        query = """
        SELECT o.*, u.username AS owner_username, u.rating, u.admin, COUNT(DISTINCT om.user_id) AS users
        FROM organizations AS o
        JOIN users AS u ON o.owner_id = u.id
        LEFT JOIN organization_members AS om ON o.id = om.org_id
        WHERE o.private=:private
        GROUP BY o.name
        ORDER BY o.name ASC
        """
        data = db.execute(query, private=1 if org_private else 0)
        owned_organizations_data = (
            db.execute(
                "SELECT id FROM organizations WHERE owner_id=:uid AND private=:private",
                uid=session["user_id"],
                private=1 if org_private else 0,
            )
            if session.get("user_id")
            else []
        )
        owned = {org["id"] for org in owned_organizations_data}
        return render_template(
            "rankings.html",
            active_tab="organizations",
            org_private=org_private,
            organization_data=data,
            organization_owned=owned,
        )
    query = request.args.get("q")
    modifier = "WHERE verified=1 AND banned=0"
    args = []
    if query:
        modifier += " AND username LIKE ?"
        args = ['%' + escape_bind_colons(query) + '%']
    page = (parse_page(request.args.get("page")) - 1) * 30

    # Leaderboard ordered by total points
    # RANK() OVER computes the global, tie-aware rank over the whole filtered
    # set before LIMIT/OFFSET, so paginated rows still show their true rank and
    # equal scores share one (consistent with the weekly board / competition_rank).
    leaderboard_points = db.execute(
        f"SELECT *, RANK() OVER (ORDER BY total_points DESC) AS rank FROM users {modifier} ORDER BY total_points DESC LIMIT 30 OFFSET ?",
        *args,
        page,
    )

    # Leaderboard ordered by rating
    leaderboard_rating = db.execute(
        f"SELECT *, RANK() OVER (ORDER BY rating DESC) AS rank FROM users {modifier} ORDER BY rating DESC LIMIT 30 OFFSET ?",
        *args,
        page,
    )

    leaderboard_streak = db.execute(
        f"SELECT *, RANK() OVER (ORDER BY streak DESC) AS rank FROM users {modifier} ORDER BY streak DESC, streak_last_date DESC LIMIT 30 OFFSET ?",
        *args,
        page,
    )

    length = db.execute(f"SELECT COUNT(*) AS cnt FROM users {modifier}", *args)[0]["cnt"]
    banned_users = db.execute(
        "SELECT * FROM users WHERE verified=1 AND banned=1 ORDER BY total_points DESC"
    )

    is_ongoing_contest = False
    if check_perm(["ADMIN", "SUPERADMIN"]):
        is_ongoing_contest = len(
            db.execute(
                (
                    "SELECT id AS n FROM contests WHERE end > datetime('now') AND "
                    "start <= datetime('now') ORDER BY end DESC"
                )
            )
        )
    else:
        org_ids = [
            row["org_id"]
            for row in db.execute(
                "SELECT org_id FROM organization_members WHERE user_id=:uid",
                uid=session.get("user_id", 0),
            )
        ]
        is_ongoing_contest = len(
            db.execute(
                (
                    "SELECT id AS n FROM contests WHERE end > datetime('now') AND "
                    "start <= datetime('now') AND (private = 0 OR private_org IN (:orgs)) ORDER BY end DESC"
                ),
                orgs=org_ids,
            )
        )

    if page <= 1 and not query:
        # Decorate the top entries with medal images/titles, guarding against
        # leaderboards that have fewer than five users.
        _medal_images = [
            "../assets/images/gold.png",
            "../assets/images/silver.png",
            "../assets/images/bronze.png",
            "../assets/images/star.png",
            "../assets/images/star.png",
        ]
        _medal_titles = [
            "This user is first place.",
            "This user is second place.",
            "This user is third place.",
            "This user is fourth place.",
            "This user is fifth place.",
        ]
        for board in (leaderboard_points, leaderboard_rating, leaderboard_streak):
            for row in board:
                r = row["rank"]
                if 1 <= r <= len(_medal_images):
                    row["image"] = _medal_images[r - 1]
                    row["title"] = _medal_titles[r - 1]

    if length == 0:
        flash('No such users exist.', 'warning')
        return redirect(url_for("rankings"))

    points_last_week = query_cache.get_or_set("rankings:points_last_week", 60, lambda: db.execute(f"""SELECT u.username, u.rating, u.admin, SUM(p.point_value) AS total_points
                         FROM users u
                         LEFT JOIN (SELECT DISTINCT s.problem_id, s.user_id
                             FROM submissions s
                             LEFT JOIN contests visibility_contest ON visibility_contest.id=s.contest_id
                             WHERE {public_submission_predicate('s', 'visibility_contest')}
                             AND s.correct = 1
                             AND s.date >= datetime('now', '-7 days')) solved ON u.id = solved.user_id
                         LEFT JOIN problems p ON solved.problem_id = p.id
                         WHERE u.banned = 0
                         GROUP BY u.username
                         ORDER BY total_points DESC
                         LIMIT 3;
                         """))

    if session.get('username'):
        user_points_last_week = _weekly_rank_row(session.get('user_id'))
    else:
        user_points_last_week = []

    # The viewer's all-time points standing, computed over the whole board so
    # it's correct even when they're not on the current page. Tie-aware RANK().
    user_overall_rank = None
    if session.get('user_id'):
        overall = db.execute(
            """WITH Ranked AS (
                   SELECT id, total_points,
                          RANK() OVER (ORDER BY total_points DESC) AS rank
                   FROM users WHERE verified=1 AND banned=0)
               SELECT rank, total_points FROM Ranked WHERE id=:uid""",
            uid=session.get('user_id'),
        )
        if overall:
            user_overall_rank = {
                "rank": overall[0]["rank"],
                "total_points": overall[0]["total_points"],
                "total_users": length,
            }

    return render_template(
        "rankings.html",
        active_tab="rankings",
        leaderboard_points=leaderboard_points,
        yes_login=session.get('username'),
        user_points_last_week=user_points_last_week,
        user_overall_rank=user_overall_rank,
        leaderboard_rating=leaderboard_rating,
        leaderboard_streak=leaderboard_streak,
        is_ongoing_contest=is_ongoing_contest,
        banned_users=banned_users,
        length=-(-length // 30),
        page=page,
        client_username=session['username'] if session.get("username") else None,
        points_last_week=points_last_week,
    )


@app.route("/organizations")
def organizations():
    return redirect("/rankings?tab=organizations&org_tab=public")


@app.route("/organizations/public")
def organizations_public():
    return redirect("/rankings?tab=organizations&org_tab=public")


@app.route("/organizations/private")
def organizations_private():
    return redirect("/rankings?tab=organizations&org_tab=private")


@app.route("/organizations/create", methods=["GET", "POST"])
@admin_required
def create_organization():
    if request.method == "GET":
        return render_template("organization/createorganization.html")

    name = request.form.get("name")
    owner_id = request.form.get("owner")
    description_md = (request.form.get("description_md") or "").replace('\r', '')
    description_html = (
        sanitize_html(request.form.get("description_html")) or ""
    ).replace('\r', '')
    private = request.form.get("private_org")

    if not name or not owner_id or not description_md:
        flash('You have not entered all required fields.', 'danger')
        return render_template("organization/createorganization.html"), 400

    private = bool(private)
    password_hash = None
    if private:
        password = request.form.get("password")
        password_confirmation = request.form.get("password_confirmation")
        if not password or len(password) < 8:
            flash('Password must be at least 8 characters long.', 'danger')
            return render_template("organization/createorganization.html"), 400
        if password == '12345678':
            flash('Please choose a password better than that.', 'danger')
            return render_template("organization/createorganization.html"), 400
        if password != password_confirmation:
            flash('Passwords do not match.', 'danger')
            return render_template("organization/createorganization.html"), 400
        password_hash = generate_password_hash(password)

    db.execute(
        "INSERT INTO organizations (name, owner_id, private, join_code) VALUES (:name, :owner_id, :private, :password)",
        name=name,
        owner_id=owner_id,
        private=private,
        password=password_hash,
    )
    org_id = db.execute("SELECT id FROM organizations WHERE name=:name", name=name)[0][
        "id"
    ]
    db.execute(
        "INSERT INTO organization_members (org_id, user_id, admin) VALUES (:org_id, :owner_id, 1)",
        org_id=org_id,
        owner_id=owner_id,
    )

    write_file('metadata/organizations/' + str(org_id) + '.md', description_md)
    write_file('metadata/organizations/' + str(org_id) + '.html', description_html)

    logger.info(
        (
            f"User #{session['user_id']} ({session['username']}) created "
            f"organization {org_id}"
        ),
        extra={"section": "organization"},
    )

    flash('Organization successfully created', 'success')
    return redirect("/organizations")


@app.route("/team")
def team():
    try:
        require_team_schema(db)
    except TeamSchemaError as exc:
        abort(500, description=str(exc))
    sections = fetch_team_sections(db)
    members = fetch_team_members(db, [section["id"] for section in sections])
    flex_items = fetch_team_flex_items(db, [member["id"] for member in members])

    member_map = {member["id"]: {**member, "flex_items": []} for member in members}
    for item in flex_items:
        member = member_map.get(item["member_id"])
        if member is not None:
            member["flex_items"].append(item)

    section_map = {section["id"]: {**section, "members": []} for section in sections}
    for member in members:
        section = section_map.get(member["section_id"])
        if section is not None:
            section["members"].append(member_map[member["id"]])

    ordered_sections = [
        section_map[section["id"]] for section in sections if section["id"] in section_map
    ]
    return render_template("info/team.html", sections=ordered_sections)


@app.route("/changelog")
def changelog():
    return render_template(
        "info/changelog.html",
        releases=changelog_data.RELEASES,
        categories=changelog_data.CATEGORIES,
        counts=changelog_data.categoryCounts(),
        years=changelog_data.releaseYears(),
        total_items=changelog_data.totalItems(),
    )


@app.route("/summer")
def contest_promo_page():
    """Public contest page -- deliberately NOT login-gated.

    Contest pages under /contest/<id> require an account, so a prospective
    competitor had no way to read what a contest is or how to enter before
    signing up. This page is that entry point.
    """
    promo = contest_promo.active(db)
    if promo is None:
        return render_template("error/404.html"), 404
    return render_template("info/contest_page.html", promo=promo)


@app.route("/summer/register", methods=["GET", "POST"])
@login_required
def contest_registration():
    """Self-service sign-up for the promoted contest.

    This replaces the Google Form. Everyone fills it in for themselves, so the
    details always belong to the person who gave them.
    """
    promo = contest_promo.active(db)
    if promo is None:
        return render_template("error/404.html"), 404
    contest_id = promo["contest_id"]
    user_id = session["user_id"]

    if request.method == "POST":
        try:
            outcome = registration.register_user(
                db, contest_id, user_id, request.form)
        except registration.RegistrationError as error:
            flash(str(error), "danger")
            return redirect("/summer/register")
        flash(
            "You are registered for the contest!" if outcome == "created"
            else "Your registration details were updated.", "success")
        return redirect("/summer/register")

    entry = registration.registration_for(db, contest_id, user_id)
    user_team = registration.active_team_for(db, user_id)
    readiness = None
    team_entry = None
    join_state = None
    if user_team:
        readiness = registration.team_readiness(db, contest_id, user_team["id"])
        team_entry = registration.team_registration(db, contest_id, user_team["id"])
        division = registration.team_division(db, contest_id, user_team["id"])
        join_state = registration.team_join_state(
            db, user_team["id"], user_team["role"])
    else:
        # Entering alone still competes as a team of one, so the same rule
        # decides the division.
        division = registration.division_for(db, contest_id, [user_id])
    return render_template(
        "info/contest_register.html",
        promo=promo,
        entry=entry,
        division=division,
        grade_choices=[label for label, _ in registration.GRADE_CHOICES],
        current_grade=registration.grade_label(entry["grade"] if entry else None),
        junior_max_grade=registration.JUNIOR_MAX_GRADE,
        # NOT `team`: layout.html does {% set team = namespace(...) %} at top
        # level, which shadows any context variable of that name in every child
        # template. Passing `team` here rendered a Namespace instead of the row,
        # so the card showed no name and no captain ever matched role=='captain'
        # -- captains could not confirm their team's entry.
        user_team=user_team,
        readiness=readiness,
        team_entry=team_entry,
        # Captains assemble their roster from this page, so the join code lives
        # here as well as on /teams -- being sent elsewhere to find it is what
        # stranded them before.
        join_state=join_state,
        new_join_code=pop_new_join_code(),
        sensitive_unlocked=password_confirmation_is_recent(),
    )


@app.route("/summer/register/team", methods=["POST"])
@login_required
def contest_registration_team():
    """A captain confirming the team's entry, which also approves it."""
    promo = contest_promo.active(db)
    if promo is None:
        return render_template("error/404.html"), 404
    user_id = session["user_id"]
    team = registration.active_team_for(db, user_id)
    if not team:
        flash("You are not on a team.", "danger")
        return redirect("/summer/register")
    if team.get("role") != "captain":
        flash("Only the team captain can confirm the team's entry.", "danger")
        return redirect("/summer/register")
    try:
        outcome = registration.register_team(
            db, promo["contest_id"], team["id"], user_id)
    except registration.RegistrationError as error:
        flash(str(error), "danger")
        return redirect("/summer/register")
    flash(
        "Your team is entered." if outcome == "approved"
        else "Your team's entry is recorded and will be confirmed automatically.",
        "success")
    return redirect("/summer/register")


@app.route("/admin/contest", methods=["GET", "POST"])
@perm_required(["ADMIN", "SUPERADMIN"])
def admin_contest_settings():
    """Edit the contest promotion without touching code or restarting.

    Everything on the public contest surfaces is editable here: the copy, the
    dates, the fact grid, the schedule, the registration steps, the FAQ, the
    links, and whether the promotion is shown at all.
    """
    if request.method == "POST":
        if request.form.get("action") == "reset":
            site_config.clear(db, contest_promo.CONFIG_KEY)
            flash("Reset to the shipped defaults.", "success")
            return redirect("/admin/contest")

        current = contest_promo.resolve(db)
        saved = dict(current)
        saved["enabled"] = bool(request.form.get("enabled"))
        for field in (
            "name", "nav_label", "eyebrow", "tagline", "summary",
            "status_label", "date_display", "time_display", "starts_at_iso",
            "register_url", "discord_url", "discord_invite", "contest_url",
            "page_path", "contest_id", "rules_note",
        ):
            value = (request.form.get(field) or "").strip()
            # starts_at_iso and contest_url are meaningful when empty: they
            # switch the countdown and the extra link off.
            saved[field] = value or (None if field in
                                     ("starts_at_iso", "contest_url") else "")
        for field, (left, right) in contest_promo.LIST_FIELDS.items():
            saved[field] = site_config.text_to_pairs(
                request.form.get(field), left, right)

        site_config.set(db, contest_promo.CONFIG_KEY, saved,
                        session.get("user_id"))
        flash("Contest settings saved.", "success")
        return redirect("/admin/contest")

    promo = contest_promo.resolve(db)
    lists = {
        field: site_config.pairs_to_text(promo.get(field), left, right)
        for field, (left, right) in contest_promo.LIST_FIELDS.items()
    }
    stored = site_config.get(db, contest_promo.CONFIG_KEY)
    return render_template(
        "admin/contest_settings.html",
        promo=promo,
        lists=lists,
        customised=stored is not None,
    )


def _csv_cell(value):
    """Quote a value for CSV, doubling any embedded quotes."""
    text = "" if value is None else str(value)
    special = (",", '"', chr(13), chr(10))
    if any(ch in text for ch in special):
        return '"' + text.replace('"', '""') + '"'
    return text


@app.route("/admin/registrations")
@perm_required(["ADMIN", "SUPERADMIN"])
def admin_registrations():
    """Who has signed up. This is the replacement for reading form responses."""
    promo = contest_promo.active(db)
    if promo is None:
        return render_template("error/404.html"), 404
    contest_id = promo["contest_id"]
    rows = registration.all_registrations(db, contest_id)
    # Which division each person ends up in, so prizes can be split by category
    # without working it out from grades by hand.
    divisions = registration.divisions_by_user(db, contest_id)
    if request.args.get("format") == "csv":
        header = ("username", "full_name", "school", "grade", "division",
                  "country", "discord_handle", "prize_email", "heard_from",
                  "team_name", "registered_at")
        lines = [",".join(header)]
        for row in rows:
            lines.append(",".join(
                _csv_cell(divisions.get(row["user_id"], "open")
                          if column == "division" else row[column])
                for column in header))
        newline = chr(13) + chr(10)
        return Response(
            newline.join(lines) + newline,
            mimetype="text/csv",
            headers={"Content-Disposition":
                     f'attachment; filename="{contest_id}-registrations.csv"'},
        )
    return render_template(
        "admin/registrations.html",
        promo=promo,
        rows=rows,
        divisions=divisions,
        summary=registration.summary(db, contest_id),
    )


@app.route("/backtoschool")
def backtoschool():
    """The contest was announced under its old name; keep that link working."""
    promo = contest_promo.active(db)
    if promo is None:
        return render_template("error/404.html"), 404
    return redirect(promo.get("page_path", "/summer"), code=301)


@app.route("/discordserver")
def discordserver():
    return render_template("info/discordserver.html")


@app.route("/uptime")
def uptime():
    return render_template("info/uptime.html")


@app.route("/submissions")
def user_submissions():
    clauses = [public_submission_predicate("submissions", "visibility_contest")]
    args = []

    query = request.args.copy()
    if query.get("username"):
        clauses.append("users.username=?")
        args.append(escape_bind_colons(query.get("username")))

    if query.get("problem_id"):
        clauses.append("submissions.problem_id=?")
        args.append(escape_bind_colons(query.get("problem_id")))

    if query.get("correct"):
        clauses.append("submissions.correct=?")
        args.append(query.get("correct") == "AC")

    page = (parse_page(request.args.get("page")) - 1) * 50
    where = " WHERE " + " AND ".join(clauses)
    joins = (
        " FROM submissions LEFT JOIN users ON submissions.user_id=users.id "
        "LEFT JOIN contests visibility_contest "
        "ON visibility_contest.id=submissions.contest_id"
    )
    count_sql = "SELECT COUNT(*) AS cnt" + joins + where
    if len(clauses) == 1:
        # Unfiltered listing: a scan of every submission, identical for all.
        length = query_cache.get_or_set(
            "submissions:public_count", 60, lambda: db.execute(count_sql)[0]["cnt"]
        )
    else:
        length = db.execute(count_sql, *args)[0]["cnt"]

    args.append(page)
    submissions = db.execute(
        "SELECT submissions.*,users.username,users.rating,users.admin"
        + joins
        + where
        + " ORDER BY submissions.date ASC LIMIT 50 OFFSET ?",
        *args,
    )

    return render_template(
        "info/submissions_user.html", data=submissions, length=-(-length // 50)
    )


@app.route("/courses/create", methods=["GET", "POST"])
@perm_required(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER"])
def create_course():
    if request.method == "GET":
        return render_template("course/create.html")

    # Reached via POST

    course_id = request.form.get("id")
    name = request.form.get("name")
    summary_md = request.form.get("summary_md")
    summary_html = sanitize_html(request.form.get("summary_html"))
    description_md = request.form.get("description_md")
    description_html = sanitize_html(request.form.get("description_html"))
    public = bool(request.form.get("public"))

    if (
        not course_id
        or not name
        or not summary_md
        or not summary_html
        or not description_md
        or not description_html
    ):
        flash('You have not entered all required fields', 'danger')
        return render_template("course/create.html"), 400

    # Check if course ID is valid
    if not verify_text(course_id):
        flash('Invalid course ID', 'danger')
        return render_template("course/create.html"), 400

    summary_md = summary_md.replace('\r', '')
    description_md = description_md.replace('\r', '')

    # Ensure course does not already exist
    course_info = db.execute(
        "SELECT id FROM courses WHERE id=:course_id OR name=:name",
        course_id=course_id,
        name=name,
    )
    if len(course_info) != 0:
        flash('A course with this name or ID already exists', 'danger')
        return render_template("course/create.html"), 409

    # Modify courses table
    db.execute(
        (
            "INSERT INTO courses (id, name, public, date_created)"
            " VALUES (?, ?, ?, datetime('now'))"
        ),
        course_id,
        name,
        public,
    )

    os.makedirs('metadata/courses/' + course_id, exist_ok=True)
    write_file('metadata/courses/' + course_id + '/summary.md', summary_md)
    write_file('metadata/courses/' + course_id + '/summary.html', summary_html)
    write_file('metadata/courses/' + course_id + '/description.md', description_md)
    write_file('metadata/courses/' + course_id + '/description.html', description_html)
    logger.info(
        (
            f"User #{session['user_id']} ({session['username']}) created "
            f"course {course_id}"
        ),
        extra={"section": "problem"},
    )
    flash('Course successfully created', 'success')
    return redirect("/course/" + course_id)


@app.route("/courses/import", methods=["GET", "POST"])
@perm_required(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER"])
def import_courses():
    if request.method == "GET":
        return render_template("course/import.html")

    upload = request.files.get("package_file")
    if not upload or not upload.filename:
        flash("Please upload a curriculum package", "danger")
        return render_template("course/import.html"), 400

    overwrite = bool(request.form.get("overwrite"))
    filename = upload.filename.lower()

    try:
        if filename.endswith(".json"):
            payload = json.load(upload.stream)
        elif filename.endswith(".zip"):
            with zipfile.ZipFile(upload) as zf:
                if "curriculum.json" not in zf.namelist():
                    raise CurriculumValidationError("ZIP must include curriculum.json")
                with zf.open("curriculum.json") as handle:
                    payload = json.load(handle)
        else:
            flash("Unsupported file type. Upload a .json or .zip package.", "danger")
            return render_template("course/import.html"), 400

        course_packages = load_curriculum_payload(payload)
        imported_ids = []
        for package in course_packages:
            validate_course_package(package)
            imported_ids.append(persist_course_package(package, overwrite=overwrite))
    except (CurriculumValidationError, json.JSONDecodeError, zipfile.BadZipFile) as exc:
        flash(f"Curriculum import failed: {exc}", "danger")
        return render_template("course/import.html"), 400

    flash(f"Imported {len(imported_ids)} courses successfully.", "success")
    return redirect("/courses")


# Error handling
def errorhandler(e):
    tb = traceback.format_exc()
    if not isinstance(e, HTTPException):
        e = InternalServerError()
    # Log server errors so they're visible in the (rotated) log and to Sentry,
    # not just shown on the admin-facing 500 page.
    if e.code == 500:
        logger.error(
            "Unhandled exception on %s %s:\n%s",
            request.method,
            request.path,
            tb,
            extra={"section": "error"},
        )
    a = tb.replace('\n', '<br>')
    if request.path.startswith('/api/'):
        if e.code == 500:
            return json_fail("Internal Server Error", 500)
        return json_fail(e.description, e.code)
    if e.code == 404:
        return render_template("error/404.html"), 404
    if e.code == 500:
        if not check_perm(['ADMIN', 'SUPERADMIN', 'SITE_TESTER', 'CONTENT_MANAGER']):
            a = ''
        return render_template("error/500.html", a=a), 500
    return render_template("error/generic.html", e=e), e.code


for code in default_exceptions:
    app.errorhandler(code)(errorhandler)


@app.route("/teapot")
def teapot():
    return render_template("error/418.html"), 418


@app.route("/healthz")
@csrf.exempt
def healthz():
    """Liveness/readiness probe for load balancers and uptime monitors.

    Unauthenticated and exempt from maintenance mode; pings the database so a
    failed DB connection surfaces as 503 rather than a misleading 200.
    """
    try:
        db.execute("SELECT 1")
    except Exception as exc:
        logger.error("Health check DB ping failed: %s", exc, extra={"section": "general"})
        return {"status": "unhealthy"}, 503
    return {"status": "ok"}, 200


# Content Security Policy. 'unsafe-inline'/'unsafe-eval' are required for now
# because templates still embed inline <script>/<style> blocks and Plotly; the
# Phase 4 frontend work should remove these and move to nonces. The host
# allowlist below covers every external origin currently referenced by the
# templates (scripts, styles, fonts, iframes), so this should not break the UI.
CSP_POLICY = "; ".join(
    [
        "default-src 'self'",
        (
            "script-src 'self' 'unsafe-inline' 'unsafe-eval' "
            "https://cdn.jsdelivr.net https://cdn.plot.ly https://cdnjs.cloudflare.com "
            "https://d3js.org https://unpkg.com https://static.hetrix.io "
            "https://www.googletagmanager.com https://www.google-analytics.com "
            "https://hcaptcha.com https://*.hcaptcha.com"
        ),
        (
            "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net "
            "https://cdnjs.cloudflare.com https://fonts.googleapis.com https://unpkg.com "
            "https://hcaptcha.com https://*.hcaptcha.com"
        ),
        # jsdelivr serves the Bootstrap Icons webfonts that its own stylesheet
        # (already allowed under style-src) asks for; without it the homepage's
        # social icons are blocked and render as blank boxes. It is the same
        # origin already trusted for scripts, so this grants no new reach.
        (
            "font-src 'self' data: https://fonts.gstatic.com "
            "https://cdnjs.cloudflare.com https://cdn.jsdelivr.net"
        ),
        "img-src 'self' data: blob: https:",
        "connect-src 'self' https:",
        "frame-src https:",
        "worker-src 'self' blob:",
        "object-src 'none'",
        "base-uri 'self'",
        "frame-ancestors 'self'",
        "form-action 'self'",
    ]
)


# Security headers
@app.after_request
def security_policies(response):
    response.headers['Strict-Transport-Security'] = 'max-age=31536000; includeSubDomains'
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['X-Frame-Options'] = 'SAMEORIGIN'
    # X-XSS-Protection is deprecated and can introduce vulnerabilities; OWASP
    # recommends disabling the legacy auditor and relying on CSP instead.
    response.headers['X-XSS-Protection'] = '0'
    response.headers['Referrer-Policy'] = 'strict-origin-when-cross-origin'
    # Disable browser features the site does not use, limiting what injected
    # content could request.
    response.headers['Permissions-Policy'] = (
        'geolocation=(), microphone=(), camera=(), payment=(), usb=(), '
        'magnetometer=(), gyroscope=(), accelerometer=()'
    )
    response.headers['Content-Security-Policy'] = CSP_POLICY
    return response


if __name__ == "__main__":
    app.run(threaded=True, debug=os.environ.get("FLASK_DEBUG") == "1", port=5000)
