import os
import secrets
import sys

# DO NOT MODIFY THESE SETTINGS! Scroll down for settings that you should change.
# The secret key is read from secret_key.txt (or the TOPSOJ_SECRET_KEY env var)
# and generated on first run if absent.
SECRET_KEY = os.getenv("TOPSOJ_SECRET_KEY")
if not SECRET_KEY:
    try:
        with open("secret_key.txt", "r") as file:
            SECRET_KEY = file.readline().strip()
    except Exception as e:
        sys.stderr.write(str(e))
# Generate and persist a key if none exists or the file was empty. Reading the
# handle back after writing would return '' (cursor at EOF), so use the
# in-memory value directly.
if not SECRET_KEY:
    SECRET_KEY = secrets.token_hex(48)  # 384 bits
    try:
        with open("secret_key.txt", "w") as file:
            file.write(SECRET_KEY)
    except Exception as e:
        sys.stderr.write(str(e))


def _env_str(name, default):
    val = os.getenv(name)
    return val if val is not None else default


def _env_bool(name, default):
    val = os.getenv(name)
    if val is None:
        return default
    return val.strip().lower() in ("1", "true", "yes", "on")


def _env_int(name, default):
    val = os.getenv(name)
    if val is None:
        return default
    try:
        return int(val)
    except ValueError:
        return default


TEMPLATES_AUTO_RELOAD = True
# Flask-WTF expires a CSRF token 3600s after the page that carried it was
# rendered. Contest rounds run longer than that -- the Summer team round is
# two hours -- so a contestant who loaded the paper and worked straight
# through had their final submit rejected for a stale token. None drops the
# age check only; the token is still bound to the session, so it dies with
# the session like any other.
WTF_CSRF_TIME_LIMIT = None
SESSION_PERMANENT = False
SESSION_TYPE = "filesystem"
SESSION_COOKIE_SAMESITE = "Strict"
SESSION_COOKIE_HTTPONLY = True
# Use an absolute path for filesystem-backed sessions so cachelib can safely
# create temporary files regardless of the process working directory.
_DEFAULT_SESSION_DIR = os.path.join(os.path.dirname(__file__), "..", "session")
# cachelib defaults this to 500. Once the session directory holds more files
# than the threshold it evicts the oldest on every write, which during a
# contest silently deletes the session of anyone still reading the paper --
# taking session['drafts'] with it, so they finalize an empty answer sheet.
SESSION_FILE_THRESHOLD = 100000
SESSION_FILE_DIR = os.path.abspath(os.getenv("TOPSOJ_SESSION_DIR", _DEFAULT_SESSION_DIR))
os.makedirs(SESSION_FILE_DIR, mode=0o770, exist_ok=True)

# Configure your email settings here (overridable via TOPSOJ_MAIL_* env vars)
MAIL_SERVER = _env_str("TOPSOJ_MAIL_SERVER", "smtp.gmail.com")
MAIL_PORT = _env_int("TOPSOJ_MAIL_PORT", 587)
MAIL_USE_TLS = _env_bool("TOPSOJ_MAIL_USE_TLS", True)
MAIL_USERNAME = _env_str("TOPSOJ_MAIL_USERNAME", "your email address")
MAIL_PASSWORD = _env_str("TOPSOJ_MAIL_PASSWORD", "your email password")
MAIL_DEFAULT_SENDER = (
    _env_str("TOPSOJ_MAIL_SENDER_NAME", "sender name"),
    _env_str("TOPSOJ_MAIL_SENDER_EMAIL", "sender email"))

# Configure your hcaptcha settings here
USE_CAPTCHA = _env_bool("TOPSOJ_USE_CAPTCHA", False)
HCAPTCHA_SECRET = _env_str("TOPSOJ_HCAPTCHA_SECRET", "0xdeADbeEf")
HCAPTCHA_SITE = _env_str("TOPSOJ_HCAPTCHA_SITE", "site_key")
EXTERNAL_REQUEST_TIMEOUT = _env_int("TOPSOJ_EXTERNAL_REQUEST_TIMEOUT", 8)

# Configure other settings here
"""
If you are running CTFOJ under a proxy (e.g. PythonAnywhere, Nginx, or Apache), users'
IP addresses should come from the X-Forwarded-For header. This is done automatically on
PythonAnywhere, but with Nginx, you should add this line to your server block:
        proxy_set_header        X-Forwarded-For  $proxy_add_x_forwarded_for;
Apache/other proxies should also set the header to the real user IP.
If you enable this option, you MUST set the X-Forwarded-For header.
"""
USE_X_FORWARDED_FOR = _env_bool("TOPSOJ_USE_X_FORWARDED_FOR", False)

"""
NUM_PROXIES is the number of trusted reverse proxies in front of the app when
USE_X_FORWARDED_FOR is enabled. The real client IP is taken as the Nth value
from the end of X-Forwarded-For. Setting this too high lets clients spoof their
IP address, so it must match your actual proxy chain (usually 1).
"""
NUM_PROXIES = _env_int("TOPSOJ_NUM_PROXIES", 1)

"""
CLUB_NAME should store the name of your CTF club. It will be displayed in the navbar,
footer, and page title.
"""
CLUB_NAME = _env_str("TOPSOJ_CLUB_NAME", "your club name")

"""
LOGGING_FILE_LOCATION should store a path (relative or absolute) to the location of your
site logs. It is recommended to leave it alone, however, if you change it, you should also
change it in daily_tasks.py.
"""
LOGGING_FILE_LOCATION = "logs/application.log"

"""
USE_HOMEPAGE controls whether a homepage is shown to unregistered users. If you would like
to use a homepage, create one first through the admin console, and then turn this on. If
you do not create a homepage first but turn on this setting, the site will break.
"""
USE_HOMEPAGE = _env_bool("TOPSOJ_USE_HOMEPAGE", False)

"""
HOMEPAGE_FILE should store a path to your homepage. Unless you already have a homepage
elsewhere, it is recommended to use the default location.
"""
HOMEPAGE_FILE = "metadata/homepage.html"

"""
SESSION_COOKIE_SECURE controls whether the session cookie (and other cookies) should only
be served over HTTPS. Change it to False if your club does not support HTTPS or unexpected
errors are happening.
"""
SESSION_COOKIE_SECURE = _env_bool("TOPSOJ_SESSION_COOKIE_SECURE", True)

"""
DOCS_URL controls the website users are redirected to when they access the route /docs.
By default, this is set to the GitHub wiki documentation for the CTFOJ platform itself.
"""
DOCS_URL = "https://github.com/jdabtieu/CTFOJ/wiki"

"""
If you would like to use CTFOJ-managed instances (see CTFOJ-Instancer on GitHub for setup,
add your Bearer token to the INSTANCER_TOKEN variable.
Then, update INSTANCER_HOST with the http(s) hostname of the instancer server
"""
INSTANCER_TOKEN = _env_str("TOPSOJ_INSTANCER_TOKEN", "")
INSTANCER_HOST = _env_str("TOPSOJ_INSTANCER_HOST", "http://ctfoj.instancer:8080")

"""
ANNUAL_REPORT_YEAR controls which year is shown in the TopsOJ Wrapped experience.
ANNUAL_REPORT_RELEASE_FILE stores a flag file that indicates the feature is live.
"""
ANNUAL_REPORT_YEAR = 2025
ANNUAL_REPORT_RELEASE_FILE = "metadata/annual_report_release.txt"

"""
API_KEY_EXPIRY_DAYS controls how long an issued API key remains valid before
the holder must request a new one.
"""
API_KEY_EXPIRY_DAYS = _env_int("TOPSOJ_API_KEY_EXPIRY_DAYS", 14)

"""
MAX_UPLOAD_MB caps the size of any request body (file uploads + form data) to
prevent resource-exhaustion denial-of-service. Raise it if you host very large
problem attachments. Flask returns HTTP 413 for requests over the limit.
"""
MAX_UPLOAD_MB = _env_int("TOPSOJ_MAX_UPLOAD_MB", 64)
MAX_CONTENT_LENGTH = MAX_UPLOAD_MB * 1024 * 1024

# Self-service competition teams. The token pepper is deliberately separate
# from Flask's session secret so either credential can be rotated independently.
# Production startup will reject an empty pepper once team routes are enabled.
TEAM_TOKEN_PEPPER = _env_str("TOPSOJ_TEAM_TOKEN_PEPPER", "")
_TEAM_TOKEN_PEPPER_FILE = os.path.join(os.path.dirname(__file__), "team_token_pepper.txt")
if not TEAM_TOKEN_PEPPER:
    try:
        with open(_TEAM_TOKEN_PEPPER_FILE, "r") as file:
            TEAM_TOKEN_PEPPER = file.readline().strip()
    except OSError:
        pass
if not TEAM_TOKEN_PEPPER:
    TEAM_TOKEN_PEPPER = secrets.token_hex(48)
    try:
        with open(_TEAM_TOKEN_PEPPER_FILE, "w") as file:
            file.write(TEAM_TOKEN_PEPPER)
    except OSError as error:
        sys.stderr.write(str(error))
TEAM_REAUTH_SECONDS = _env_int("TOPSOJ_TEAM_REAUTH_SECONDS", 900)
TEAM_INVITE_LIFETIME_SECONDS = _env_int(
    "TOPSOJ_TEAM_INVITE_LIFETIME_SECONDS", 7 * 24 * 60 * 60
)
# A week, matching the invitation lifetime and the service ceiling. Teams form
# as soon as a contest is announced and finish assembling days later, so a
# one-day code expired while it was still sitting in someone's group chat --
# and an expired code simply stops appearing, giving the captain nothing to
# explain why their teammates cannot get in.
TEAM_JOIN_CODE_LIFETIME_SECONDS = _env_int(
    "TOPSOJ_TEAM_JOIN_CODE_LIFETIME_SECONDS", 7 * 24 * 60 * 60
)
TEAM_MAX_JOIN_CODE_USES = 4

"""
Operational / scaling environment variables (read directly in application.py and
db.py rather than from this config, because they're needed before app.config is
populated). Documented here for discoverability:

  TOPSOJ_RATELIMIT_STORAGE_URI  Rate-limit backend (default "memory://", which is
                                per-process). Set to e.g. redis://host:6379 so
                                limits are shared across gunicorn workers.
  TOPSOJ_SLOW_REQUEST_MS        Log a warning for requests slower than this many
                                milliseconds (default 1500; <=0 disables).
  TOPSOJ_LOG_MAX_BYTES          Max size of the rotating log file (default 10 MB).
  TOPSOJ_LOG_BACKUP_COUNT       Rotated log backups to keep (default 10).
  SENTRY_DSN                    If set (and sentry-sdk installed), enables Sentry
                                error monitoring.
  SENTRY_TRACES_SAMPLE_RATE     Sentry trace sample rate (default 0.0).
  SENTRY_ENVIRONMENT            Sentry environment tag (default "production").
"""

# Default settings for user interventions. These can be overridden at runtime
# to provide a more customized experience for different intervention types.
INTERVENTION_DEFAULTS = {
    # Default length of an intervention session (minutes)
    "duration": 10,
    # Whether reminder notifications should be shown
    "reminders": True,
    # Intensity level can be low/medium/high
    "intensity": "medium",
    # Optional notes displayed with the intervention
    "notes": "",
    # Theme controls visual styling; sites may customize available themes
    "theme": "default",
}
