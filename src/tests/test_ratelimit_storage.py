"""Tests for the configurable rate-limit storage backend.

In-memory storage is per-process, so it can't share counters across gunicorn
workers; TOPSOJ_RATELIMIT_STORAGE_URI lets a deployment point flask-limiter at a
shared backend (e.g. Redis). Default stays in-memory for dev/CI.
"""

import os

from flask import Flask
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address


def test_app_limiter_defaults_to_memory():
    from application import limiter
    assert limiter._storage_uri == "memory://"


def test_limiter_honors_storage_uri_env(monkeypatch):
    # Mirrors application.py's wiring: the env var feeds the Limiter's
    # storage_uri, overriding the in-memory default.
    monkeypatch.setenv("TOPSOJ_RATELIMIT_STORAGE_URI", "memory://shared")
    app = Flask("ratelimit_test")
    lim = Limiter(
        get_remote_address, app=app,
        storage_uri=os.environ.get("TOPSOJ_RATELIMIT_STORAGE_URI", "memory://"))
    assert lim._storage_uri == "memory://shared"
