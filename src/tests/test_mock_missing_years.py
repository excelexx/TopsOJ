"""The generator must only offer contests and years it can actually build.

This used to be decided by scanning ``static/`` for page images, which let the
picker and the code drift apart in both directions: Gauss 7/8 were listed with
images but no code path (an empty mock), and AMC 12 was listed with a code path
but no images at all. Availability is now read from the problems table, so the
picker and the generator cannot disagree.
"""

PW_HASH = ("pbkdf2:sha256:150000$XoLKRd3I$2dbdacb6a37de2168298e419c6c54e768d2"
           "42aee475aadf1fa9e6c30aa02997f")  # 'CTFOJadmin'


def _login(client, database):
    database.execute(
        "INSERT INTO users (id, username, password, email, verified) "
        "VALUES (1, 'u', ?, 'u@e.com', 1)", PW_HASH)
    client.post('/login', data={'username': 'u', 'password': 'CTFOJadmin'})


def _seed(database, prefix, category, count=25):
    for n in range(1, count + 1):
        pid = f"{prefix}_p{str(n).zfill(2)}"
        database.execute(
            "INSERT INTO problems (id, name, category, flag, point_value) "
            "VALUES (?, ?, ?, 'A', 6)", pid, pid, category)


def _body(resp):
    return resp.data.decode("utf-8", errors="replace")


def test_form_offers_only_contests_that_have_problems(client, database):
    _login(client, database)
    _seed(database, "07_amc8", "AMC 8")
    body = _body(client.get("/mathgym/mockgenerator"))
    assert 'value="amc8"' in body
    # Nothing was seeded for these, so they must not be selectable at all.
    for key in ("amc12", "gauss7", "ahsme", "aime"):
        assert f'value="{key}"' not in body


def test_form_advertises_only_the_years_it_holds(client, database):
    _login(client, database)
    _seed(database, "07_amc8", "AMC 8")
    _seed(database, "09_amc8", "AMC 8")
    body = _body(client.get("/mathgym/mockgenerator"))
    assert '"2007"' in body and '"2009"' in body
    assert '"2008"' not in body


def test_a_year_with_no_problems_does_not_generate(client, database):
    _login(client, database)
    _seed(database, "07_amc8", "AMC 8")
    resp = client.get(
        "/mathgym/mockgenerator?contest-type=amc8&mock-type=year&year-type=2008",
        follow_redirects=True)
    assert resp.status_code == 200
    assert "07_amc8_p01" not in _body(resp)


def test_a_year_that_is_present_generates(client, database):
    _login(client, database)
    _seed(database, "07_amc8", "AMC 8")
    body = _body(client.get(
        "/mathgym/mockgenerator?contest-type=amc8&mock-type=year&year-type=2007"))
    assert "07_amc8_p01" in body


def test_unique_mode_draws_only_from_seeded_papers(client, database):
    _login(client, database)
    _seed(database, "07_amc8", "AMC 8")
    body = _body(client.get(
        "/mathgym/mockgenerator?contest-type=amc8&mock-type=unique"))
    # Every drawn problem has to come from the one paper that exists.
    assert "07_amc8_p" in body
    assert "08_amc8_p" not in body


def test_an_unknown_contest_key_does_not_generate(client, database):
    _login(client, database)
    _seed(database, "07_amc8", "AMC 8")
    resp = client.get(
        "/mathgym/mockgenerator?contest-type=not-a-contest&mock-type=unique",
        follow_redirects=True)
    assert resp.status_code == 200
    assert "07_amc8_p01" not in _body(resp)


def test_gauss_generates_once_its_problems_exist(client, database):
    """Gauss was listed but unreachable; it must work like any other contest."""
    _login(client, database)
    _seed(database, "25_gauss7", "Gauss 7")
    body = _body(client.get(
        "/mathgym/mockgenerator?contest-type=gauss7&mock-type=year&year-type=2025"))
    assert "25_gauss7_p01" in body
    assert body.count('id="answer-choice-') == 25


def test_amc12_generates_from_statements_with_no_images(client, database):
    """AMC 12 has no page images anywhere; statements are all it needs."""
    _login(client, database)
    _seed(database, "25_amc12A", "AMC 12A")
    body = _body(client.get(
        "/mathgym/mockgenerator?contest-type=amc12&mock-type=year"
        "&year-type=2025&type-form=A"))
    assert "25_amc12A_p01" in body
    assert "static/AMC" not in body
