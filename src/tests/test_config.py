import os
import subprocess
import sys

SRC_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _setting(tmp_path, attr, env=None):
    code = (
        "import sys; sys.path.insert(0, %r);"
        "import default_settings as d;"
        "print('VAL=' + repr(getattr(d, %r)))" % (SRC_DIR, attr)
    )
    environ = dict(os.environ)
    environ.update(env or {})
    result = subprocess.run(
        [sys.executable, "-c", code], cwd=str(tmp_path),
        capture_output=True, text=True, env=environ)
    vals = [ln[4:] for ln in result.stdout.splitlines() if ln.startswith("VAL=")]
    assert vals, result.stderr
    return eval(vals[0])


def test_env_overrides_string_setting(tmp_path):
    assert _setting(tmp_path, "CLUB_NAME") == "your club name"
    assert _setting(tmp_path, "CLUB_NAME", {"TOPSOJ_CLUB_NAME": "MyClub"}) == "MyClub"


def test_env_overrides_bool_and_int(tmp_path):
    assert _setting(tmp_path, "USE_CAPTCHA", {"TOPSOJ_USE_CAPTCHA": "true"}) is True
    assert _setting(tmp_path, "SESSION_COOKIE_SECURE",
                    {"TOPSOJ_SESSION_COOKIE_SECURE": "false"}) is False
    assert _setting(tmp_path, "MAX_UPLOAD_MB", {"TOPSOJ_MAX_UPLOAD_MB": "5"}) == 5


def test_app_boots_without_settings_py(tmp_path):
    """The app must load with only default_settings (no settings.py present)."""
    # Run a fresh interpreter in a clean dir so secret_key/session are created
    # there, with no settings.py on the path.
    code = (
        "import sys; sys.path.insert(0, %r);"
        "import os;"
        "[os.makedirs(p, exist_ok=True) for p in ('logs','metadata')];"
        "import default_settings as d;"
        "print('CLUB=' + d.CLUB_NAME)" % SRC_DIR
    )
    result = subprocess.run(
        [sys.executable, "-c", code], cwd=str(tmp_path),
        capture_output=True, text=True)
    assert "CLUB=your club name" in result.stdout, result.stderr
    assert not (tmp_path / "settings.py").exists()
