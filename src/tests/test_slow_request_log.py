"""Slow-request logging (observability)."""

import logging

import application
from application import _is_slow


def test_is_slow_logic():
    assert _is_slow(2000, 1500)
    assert _is_slow(1500, 1500)        # at threshold
    assert not _is_slow(100, 1500)
    assert not _is_slow(9999, 0)       # 0 disables
    assert not _is_slow(9999, -1)      # negative disables


def test_slow_request_is_logged(client, database, monkeypatch):
    # Force the threshold to 0... but the guard requires > 0, so use 1 ms and a
    # DB-backed page that always takes longer than that.
    monkeypatch.setattr(application, "SLOW_REQUEST_MS", 1)
    captured = []

    class _Capture(logging.Handler):
        def emit(self, record):
            captured.append(record)

    handler = _Capture()
    logging.getLogger("TOPSOJ").addHandler(handler)
    try:
        resp = client.get("/problems")
        assert resp.status_code == 200
    finally:
        logging.getLogger("TOPSOJ").removeHandler(handler)

    assert any("Slow request" in r.getMessage() for r in captured), \
        [r.getMessage() for r in captured]


def test_fast_request_not_logged_when_threshold_high(client, database, monkeypatch):
    monkeypatch.setattr(application, "SLOW_REQUEST_MS", 600000)  # 10 min
    captured = []

    class _Capture(logging.Handler):
        def emit(self, record):
            captured.append(record)

    handler = _Capture()
    logging.getLogger("TOPSOJ").addHandler(handler)
    try:
        client.get("/healthz")
    finally:
        logging.getLogger("TOPSOJ").removeHandler(handler)

    assert not any("Slow request" in r.getMessage() for r in captured)
