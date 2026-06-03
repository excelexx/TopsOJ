"""Tests for /api/organization input validation.

Regression: the handler fetched the organization row but never checked it
existed, so an unknown id fell through to read_file() and 500'd. It now mirrors
the sibling /api/profile endpoint and returns 404.
"""

import json


def test_missing_id_returns_400(client, database):
    resp = client.get("/api/organizations")
    assert resp.status_code == 400
    assert json.loads(resp.data)["status"] == "fail"


def test_unknown_org_returns_404(client, database):
    resp = client.get("/api/organizations?id=999")
    assert resp.status_code == 404
    assert json.loads(resp.data)["status"] == "fail"
