"""A missing announcement/contest metadata file must not 500 the API.

Announcement and contest bodies live on disk as ``.md``/``.html`` files next to
their database rows. If a row exists but its file does not -- e.g. a database
restored from a snapshot whose ``metadata/`` directory was not -- the read path
used to raise ``FileNotFoundError`` and return a 500, which silently broke the
homepage announcement feed (the JS fetch could not parse the error page, so the
bodies never un-hid). The endpoints now degrade to an empty body instead.
"""

import json
import os


def test_announcement_missing_metadata_file_is_not_500(client, database):
    # Row exists; its metadata file deliberately does not.
    database.execute(
        "INSERT INTO announcements (id, name, date) "
        "VALUES (7, 'Welcome back', datetime('now'))")
    path_md = "metadata/announcements/7.md"
    path_html = "metadata/announcements/7.html"
    for p in (path_md, path_html):
        if os.path.exists(p):
            os.remove(p)

    resp = client.get("/api/announcements?id=7")
    assert resp.status_code == 200
    body = json.loads(resp.data)
    assert body["status"] == "success"
    # Missing file -> empty body, not a crash.
    assert body["data"]["7_html"] == ""
    assert body["data"]["7_md"] == ""


def test_announcement_present_metadata_file_is_served(client, database):
    database.execute(
        "INSERT INTO announcements (id, name, date) "
        "VALUES (8, 'Patch notes', datetime('now'))")
    os.makedirs("metadata/announcements", exist_ok=True)
    try:
        with open("metadata/announcements/8.html", "w") as f:
            f.write("<p>hello</p>")
        with open("metadata/announcements/8.md", "w") as f:
            f.write("hello")
        resp = client.get("/api/announcements?id=8")
        assert resp.status_code == 200
        body = json.loads(resp.data)
        assert body["status"] == "success"
        assert body["data"]["8_html"] == "<p>hello</p>"
    finally:
        for p in ("metadata/announcements/8.html", "metadata/announcements/8.md"):
            if os.path.exists(p):
                os.remove(p)
