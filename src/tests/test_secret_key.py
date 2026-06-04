import os
import subprocess
import sys


SRC_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_secret_key_generated_when_missing(tmp_path):
    """First run (no secret_key.txt) must produce a valid, persisted key."""
    code = (
        "import sys; sys.path.insert(0, %r);"
        "import default_settings as d;"
        "print('KEY=' + (d.SECRET_KEY or ''))" % SRC_DIR
    )
    result = subprocess.run(
        [sys.executable, "-c", code], cwd=str(tmp_path),
        capture_output=True, text=True)
    keys = [ln[4:] for ln in result.stdout.splitlines() if ln.startswith("KEY=")]
    assert keys, result.stderr
    key = keys[0]
    # token_hex(48) -> 96 hex chars, and it must be persisted for reuse.
    assert len(key) == 96
    assert (tmp_path / "secret_key.txt").read_text().strip() == key


def test_secret_key_reused_when_present(tmp_path):
    (tmp_path / "secret_key.txt").write_text("a" * 96)
    code = (
        "import sys; sys.path.insert(0, %r);"
        "import default_settings as d;"
        "print('KEY=' + (d.SECRET_KEY or ''))" % SRC_DIR
    )
    result = subprocess.run(
        [sys.executable, "-c", code], cwd=str(tmp_path),
        capture_output=True, text=True)
    keys = [ln[4:] for ln in result.stdout.splitlines() if ln.startswith("KEY=")]
    assert keys, result.stderr
    assert keys[0] == "a" * 96
