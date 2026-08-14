"""Regression tests for mocks whose problem images aren't on disk.

The gym's problem images live under static/, which is not tracked in git, so a
year's image set can disappear from a server without any code change -- this is
what happened to the entire AMC 12 set. By-year mode then called os.listdir on
the missing directory, raising FileNotFoundError and serving a 500, while
unique mode quietly rendered a paper of broken <img> tags. Both now degrade to
an explanatory redirect, and the dropdowns are built from what is present so
users don't reach the dead end in the first place.

The conftest clears query_cache around every test, so the cached availability
map is always rebuilt from the directories a test creates.
"""

import os
import re
import shutil

import application
from services.cache import query_cache

PW_HASH = ("pbkdf2:sha256:150000$XoLKRd3I$2dbdacb6a37de2168298e419c6c54e768d2"
           "42aee475aadf1fa9e6c30aa02997f")  # 'CTFOJadmin'


def _login(client, database):
    database.execute(
        "INSERT INTO users (id, username, password, email, verified) "
        "VALUES (1, 'u', ?, 'u@e.com', 1)", PW_HASH)
    client.post('/login', data={'username': 'u', 'password': 'CTFOJadmin'})


def _make_paper(directory, prefix, count=25):
    os.makedirs(directory, exist_ok=True)
    for n in range(1, count + 1):
        open(f"{directory}/{prefix}_p{n}.png", "w").close()


def test_missing_year_redirects_instead_of_500(client, database):
    _login(client, database)
    resp = client.get("/mathgym/mockgenerator"
                      "?contest-type=amc12&mock-type=year&year-type=2013&type-form=B")
    assert resp.status_code == 302
    assert "/mathgym/mockgenerator" in resp.headers["Location"]


def test_missing_year_redirects_for_every_contest_family(client, database):
    _login(client, database)
    for query in (
        "contest-type=amc8&mock-type=year&year-type=1999",
        "contest-type=aime&mock-type=year&year-type=2013&type-form=I",
        "contest-type=pascal&mock-type=year&year-type=1899",
    ):
        resp = client.get(f"/mathgym/mockgenerator?{query}")
        assert resp.status_code == 302, query


def test_present_year_still_generates(client, database):
    _login(client, database)
    try:
        _make_paper("static/AMC/12/2013/B", "13_amc12B")
        resp = client.get("/mathgym/mockgenerator"
                          "?contest-type=amc12&mock-type=year&year-type=2013&type-form=B")
        assert resp.status_code == 200
        assert "13_amc12B_p1.png" in resp.data.decode()
    finally:
        shutil.rmtree("static/AMC/12", ignore_errors=True)


def test_dropdown_only_offers_years_present_on_disk(client, database):
    _login(client, database)
    try:
        _make_paper("static/AMC/12/2013/B", "13_amc12B")
        resp = client.get("/mathgym/mockgenerator")
        assert resp.status_code == 200
        # 2013 has a B paper only, and no other AMC 12 year exists.
        assert '"amc12": {"2013": ["B"]}' in resp.data.decode()
    finally:
        shutil.rmtree("static/AMC/12", ignore_errors=True)


def test_unique_mode_only_draws_papers_on_disk(client, database):
    _login(client, database)
    try:
        _make_paper("static/AMC/12/2013/B", "13_amc12B")
        resp = client.get(
            "/mathgym/mockgenerator?contest-type=amc12&mock-type=unique&year-type=-1")
        assert resp.status_code == 200
        srcs = re.findall(r'static/AMC/12/[^"\']+\.png', resp.data.decode())
        assert srcs, "expected the mock to reference AMC 12 images"
        for src in srcs:
            assert src.startswith("static/AMC/12/2013/B/"), src
    finally:
        shutil.rmtree("static/AMC/12", ignore_errors=True)


def test_unique_mode_redirects_when_contest_has_no_papers(client, database):
    _login(client, database)
    resp = client.get(
        "/mathgym/mockgenerator?contest-type=amc12&mock-type=unique&year-type=-1")
    assert resp.status_code == 302


def test_scan_reports_only_papers_that_exist():
    try:
        _make_paper("static/AMC/12/2013/A", "13_amc12A")
        os.makedirs("static/AMC/12/2013/B", exist_ok=True)  # empty -> not offered
        os.makedirs("static/AMC/12/2014", exist_ok=True)    # no papers -> year absent
        assert application._scan_mock_years()["amc12"] == {2013: ["A"]}
    finally:
        shutil.rmtree("static/AMC/12", ignore_errors=True)


def test_availability_map_is_cached_then_refreshable():
    first = application.mock_available_years()
    assert application.mock_available_years() is first  # served from cache
    query_cache.invalidate("mock_available_years")
    assert application.mock_available_years() is not first
