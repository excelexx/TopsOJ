"""Tests for the /healthz liveness probe."""

import json


def test_healthz_ok(client, database):
    resp = client.get("/healthz")
    assert resp.status_code == 200
    assert json.loads(resp.data)["status"] == "ok"


def test_healthz_available_during_maintenance(client, database):
    import os
    open("maintenance_mode", "w").close()
    try:
        resp = client.get("/healthz")
        assert resp.status_code == 200
        assert json.loads(resp.data)["status"] == "ok"
    finally:
        if os.path.exists("maintenance_mode"):
            os.remove("maintenance_mode")


def test_healthz_needs_no_authentication(client, database):
    # No session set; the probe must still answer.
    resp = client.get("/healthz")
    assert resp.status_code == 200
