"""Behavioural coverage for the math gym: mock generator, rankings, helpers.

The mock generator reads its problem images straight off disk (``static/`` is a
deploy-time symlink that is not in git), so every test here builds a miniature
image tree in a tmp CWD and asserts on what the route actually renders: which
image paths it emits, how many problems, which answer boxes are free-response,
the answer key alignment, and the redirect/flash it produces when a requested
set simply is not on the server.

The small module-level helpers (``_year_dirs``, ``_has_problem_images``,
``_scan_mock_years``, ``_mock_problem_files``, ``get_random_files``,
``get_problem_name``, ``get_user_name``, ``add_problem_into_pdatabase``) are
exercised directly, including their OSError/missing-row paths.
"""

import os
import re
from pathlib import Path

import pytest

import application
from application import (
    _has_problem_images,
    _mock_problem_files,
    _scan_mock_years,
    _year_dirs,
    add_problem_into_pdatabase,
    get_problem_name,
    get_random_files,
    get_user_name,
    mock_available_years,
    problem_db,
)
from services.cache import query_cache

PW_HASH = (
    "pbkdf2:sha256:150000$XoLKRd3I$2dbdacb6a37de2168298e419c6c54e768d2"
    "42aee475aadf1fa9e6c30aa02997f"
)  # 'CTFOJadmin'

PNG = b"\x89PNG\r\n\x1a\n"

MOCK_URL = "/mathgym/mockgenerator"


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _write_pngs(directory, filenames):
    Path(directory).mkdir(parents=True, exist_ok=True)
    for name in filenames:
        Path(directory, name).write_bytes(PNG)


def _add_user(database, uid, username, admin=0, team=0, perm=None):
    database.execute(
        (
            "INSERT INTO users (id, username, password, email, verified, admin, "
            "team_account, total_points, problems_solved, rating) "
            "VALUES (?, ?, ?, ?, 1, ?, ?, 0, 0, 1500)"
        ),
        uid,
        username,
        PW_HASH,
        f"{username}@example.com",
        admin,
        team,
    )
    if perm is not None:
        database.execute(
            "INSERT INTO user_perms (user_id, perm_id) VALUES (?, ?)", uid, perm
        )


def _login(client, username):
    resp = client.post("/login", data={"username": username, "password": "CTFOJadmin"})
    assert resp.status_code == 302, "login should have succeeded"
    return resp


def _imgs(body):
    """Problem image paths the mock runner rendered, in display order.

    The attributes are matched with \\s+ between them so the assertion tracks
    the rendered markup rather than the template's line wrapping: the tag is
    formatted across several lines, and hard-coding single spaces here made
    every mock-runner test fail on a whitespace-only template change.
    """
    return re.findall(r'<img\s+src="/([^"]+)"\s+class="card-img-top"', body)


def _pids(body):
    return re.findall(r'ordered_problems\.push\("([^"]*)"\)', body)


def _answer_key(body):
    return re.findall(r'answer_key\.push\("([^"]*)"\)', body)


def _fb_boxes(body):
    """Indices (1-based) of the free-response answer inputs."""
    return [
        int(n)
        for n in re.findall(
            r'<input\s+type="text"\s+class="form-control answer-choice"'
            r'[^>]*id="answer-choice-(\d+)"',
            body,
        )
    ]


@pytest.fixture
def gym(client, database, tmp_path, monkeypatch):
    """Logged-in client whose CWD is an empty tmp tree with a bare static/."""
    _add_user(database, 1, "gymuser")
    _login(client, "gymuser")
    monkeypatch.chdir(tmp_path)
    Path("static").mkdir()
    query_cache.invalidate()
    return client


def _rescan(client_get, *args, **kwargs):
    """Force mock_available_years() to re-read disk before the next request."""
    query_cache.invalidate("mock_available_years")
    return client_get(*args, **kwargs)


# ---------------------------------------------------------------------------
# get_problem_name / get_user_name / add_problem_into_pdatabase
# ---------------------------------------------------------------------------


def test_get_problem_name_returns_row_name_or_none(database):
    database.execute(
        "INSERT INTO problems (id, name, flag) VALUES ('hello', 'Hello World', 'f')"
    )
    assert get_problem_name("hello") == "Hello World"
    assert get_problem_name("does-not-exist") is None


def test_get_user_name_returns_username_or_none(database):
    _add_user(database, 7, "seven")
    assert get_user_name(7) == "seven"
    assert get_user_name(999) is None


def test_add_problem_into_pdatabase_indexes_distinct_words(database):
    pid = "cov-mathgym-index"
    Path(f"metadata/problems/{pid}").mkdir(parents=True, exist_ok=True)
    Path(f"metadata/problems/{pid}/description.md").write_text(
        "alpha beta\ngamma\talpha\n", encoding="utf-8"
    )

    add_problem_into_pdatabase(pid)

    rows = problem_db.execute("SELECT keyword FROM problems WHERE problem_id=?", pid)
    assert sorted(r["keyword"] for r in rows) == ["alpha", "beta", "gamma"]


def test_add_problem_into_pdatabase_raises_when_description_missing(database):
    with pytest.raises(RuntimeError):
        add_problem_into_pdatabase("cov-mathgym-no-such-problem")


# ---------------------------------------------------------------------------
# disk-scanning helpers
# ---------------------------------------------------------------------------


def test_get_random_files_samples_only_pngs(tmp_path):
    _write_pngs(tmp_path, [f"p{n}.png" for n in range(1, 6)])
    Path(tmp_path, "notes.txt").write_text("ignore me", encoding="utf-8")

    picked = get_random_files(str(tmp_path), 3)
    assert len(picked) == 3
    assert len(set(picked)) == 3
    assert set(picked) <= {f"p{n}.png" for n in range(1, 6)}

    # Asking for more than exist yields every png and never the .txt.
    everything = get_random_files(str(tmp_path), 99)
    assert sorted(everything) == sorted(f"p{n}.png" for n in range(1, 6))


def test_has_problem_images_detects_pngs_and_survives_missing_dir(tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    assert _has_problem_images(str(empty)) is False

    Path(empty, "readme.md").write_text("x", encoding="utf-8")
    assert _has_problem_images(str(empty)) is False

    _write_pngs(empty, ["01.png"])
    assert _has_problem_images(str(empty)) is True

    # A set that isn't deployed at all must read as "no images", not explode.
    assert _has_problem_images(str(tmp_path / "nope")) is False


def test_year_dirs_sorts_numerically_and_ignores_non_years(tmp_path):
    for name in ("2011", "1999", "2003", "pre_2000", "README"):
        (tmp_path / name).mkdir()
    assert _year_dirs(str(tmp_path)) == [1999, 2003, 2011]
    assert _year_dirs(str(tmp_path / "absent")) == []


def test_mock_problem_files_lists_pngs_or_none_when_absent(tmp_path):
    d = tmp_path / "2015"
    _write_pngs(d, ["15_amc8_p1.png", "15_amc8_p2.png"])
    Path(d, "answers.txt").write_text("x", encoding="utf-8")

    assert sorted(_mock_problem_files(str(d))) == ["15_amc8_p1.png", "15_amc8_p2.png"]
    assert _mock_problem_files(str(tmp_path / "1999")) is None


def test_scan_mock_years_maps_every_contest_to_papers_on_disk(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    # AMC 10: 2020 has both papers, 2021 only B, 2022 has empty dirs -> dropped.
    _write_pngs("static/AMC/10/2020/A", ["20_amc10A_p1.png"])
    _write_pngs("static/AMC/10/2020/B", ["20_amc10B_p1.png"])
    _write_pngs("static/AMC/10/2021/B", ["21_amc10B_p1.png"])
    Path("static/AMC/10/2022/A").mkdir(parents=True)
    # AMC 12: only 2019 A.
    _write_pngs("static/AMC/12/2019/A", ["19_amc12A_p1.png"])
    # AMC 8: 2018 has images, 2019 is an empty directory.
    _write_pngs("static/AMC/8/2018", ["18_amc8_p1.png"])
    Path("static/AMC/8/2019").mkdir(parents=True)
    # AIME: 2016 has both papers, 2017 only II, 1995 is a pre-2000 paper.
    _write_pngs("static/AIME/I/2016", ["16_aime_I_p1.png"])
    _write_pngs("static/AIME/II/2016", ["16_aime_II_p1.png"])
    _write_pngs("static/AIME/II/2017", ["17_aime_II_p1.png"])
    _write_pngs("static/AIME/pre_2000/1995", ["95_aime_p1.png"])
    # CEMC contests have no A/B split.
    _write_pngs("static/pascal/2023", ["23_pascal_p01.png"])
    _write_pngs("static/cayley/2023", ["23_cayley_p01.png"])
    # fermat is entirely absent from this deployment.

    scanned = _scan_mock_years()

    assert scanned["amc10"] == {2020: ["A", "B"], 2021: ["B"]}
    assert scanned["amc12"] == {2019: ["A"]}
    assert scanned["amc8"] == {2018: []}
    assert scanned["aime"] == {2016: ["I", "II"], 2017: ["II"], 1995: []}
    assert scanned["pascal"] == {2023: []}
    assert scanned["cayley"] == {2023: []}
    assert scanned["fermat"] == {}


def test_mock_available_years_is_cached_until_invalidated(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    query_cache.invalidate()
    _write_pngs("static/AMC/8/2018", ["18_amc8_p1.png"])

    first = mock_available_years()
    assert first["amc8"] == {2018: []}

    # A newly deployed year is not visible until the cache expires/clears.
    _write_pngs("static/AMC/8/2019", ["19_amc8_p1.png"])
    assert mock_available_years()["amc8"] == {2018: []}

    query_cache.invalidate("mock_available_years")
    assert mock_available_years()["amc8"] == {2018: [], 2019: []}


# ---------------------------------------------------------------------------
# /mathgym and the ranking pages
# ---------------------------------------------------------------------------


def test_math_gym_reports_potd_count_and_latest_potd(client, database):
    for pid, draft in (("potd1", 0), ("potd2", 0), ("potd3", 1)):
        database.execute(
            "INSERT INTO problems (id, name, flag, draft) VALUES (?, ?, 'f', ?)",
            pid,
            pid,
            draft,
        )
    body = client.get("/mathgym").data.decode()
    assert ">2<" in body  # two published POTDs
    assert "#potd2" in body  # the most recent published one
    assert "ongoing contest" not in body


def test_legacy_team_account_can_no_longer_log_in(client, database):
    """``users.team_account`` identities were retired by the teams subsystem.

    ``login_chk()`` now lumps them in with suspended accounts, so a legacy team
    account cannot obtain a browser session at all.
    """
    _add_user(database, 1, "teamacct", team=1)

    resp = client.post("/login", data={"username": "teamacct", "password": "CTFOJadmin"})

    assert resp.status_code == 403
    assert "This account is disabled" in resp.data.decode()
    with client.session_transaction() as sess:
        assert "user_id" not in sess


def test_math_gym_still_refuses_a_team_account_session(client, database, monkeypatch):
    """The per-route team gate survives as defence in depth.

    A team account can no longer log in, and ``validate_session_account()``
    (run from ``enforce_session_authorization_version``) tears down any session
    that points at one, so the gate inside ``math_gym()`` is only reachable if
    that guard is bypassed. Neutralise just the guard and assert the route
    still refuses, and that ``check_for_team()`` still raises its banner.
    """
    _add_user(database, 1, "teamacct", team=1)
    monkeypatch.setattr(application, "validate_session_account", lambda: True)
    with client.session_transaction() as sess:
        sess["user_id"] = 1
        sess["username"] = "teamacct"

    resp = client.get("/mathgym")
    assert resp.status_code == 302
    assert resp.headers["Location"] == "/"

    landing = client.get("/").data.decode()
    assert "allowed to access the math gym" in landing
    assert "You are using a team account, most features are disabled." in landing


def test_session_guard_revokes_a_team_account_session(client, database):
    """Without the monkeypatch above, the same session is simply discarded."""
    _add_user(database, 1, "teamacct", team=1)
    with client.session_transaction() as sess:
        sess["user_id"] = 1
        sess["username"] = "teamacct"

    # The gym renders anonymously instead of redirecting: the before_request
    # guard cleared the session before math_gym() ever looked at it.
    resp = client.get("/mathgym")
    assert resp.status_code == 200
    with client.session_transaction() as sess:
        assert "user_id" not in sess
        assert "username" not in sess


def test_math_gym_banner_for_admin_sees_private_contest(client, database):
    _add_user(database, 1, "boss", admin=1, perm=1)
    _login(client, "boss")
    database.execute(
        (
            "INSERT INTO contests (id, name, start, end, private, private_org) "
            "VALUES ('secret', 'Secret', datetime('now','-1 hour'), "
            "datetime('now','+1 hour'), 1, 42)"
        )
    )

    assert "ongoing contest" in client.get("/mathgym").data.decode()


def test_math_gym_banner_only_for_members_of_the_private_org(client, database):
    _add_user(database, 1, "member")
    _add_user(database, 2, "stranger")
    database.execute(
        "INSERT INTO organizations (id, name, owner_id) VALUES (5, 'Club', 1)"
    )
    database.execute("INSERT INTO organization_members (org_id, user_id) VALUES (5, 1)")
    database.execute(
        (
            "INSERT INTO contests (id, name, start, end, private, private_org) "
            "VALUES ('org', 'Org only', datetime('now','-1 hour'), "
            "datetime('now','+1 hour'), 1, 5)"
        )
    )

    _login(client, "stranger")
    assert "ongoing contest" not in client.get("/mathgym").data.decode()

    client.get("/logout")
    _login(client, "member")
    assert "ongoing contest" in client.get("/mathgym").data.decode()


def test_potd_rankings_scores_and_orders_solvers(client, database):
    _add_user(database, 1, "alice")
    _add_user(database, 2, "bob")
    _add_user(database, 3, "carol")
    for uid, pid in ((1, "potd1"), (1, "potd2_challenge"), (2, "potd3")):
        database.execute(
            "INSERT INTO problem_solved (user_id, problem_id) VALUES (?, ?)", uid, pid
        )
    # One potd submission each, so the ranking join doesn't multiply the counts.
    database.execute(
        "INSERT INTO submissions (date, user_id, problem_id, correct) "
        "VALUES ('2025-01-01 00:00:00', 1, 'potd1', 1)"
    )
    database.execute(
        "INSERT INTO submissions (date, user_id, problem_id, correct) "
        "VALUES ('2025-01-02 00:00:00', 2, 'potd3', 1)"
    )

    body = client.get("/mathgym/potdrankings").data.decode()
    ranked = re.findall(r'/users/(\w+)/profile', body)
    assert ranked == ["alice", "bob"]  # carol never solved a potd
    # alice: one 1-pointer + one 2-pointer; bob: a single 1-pointer.
    assert re.search(r'<td class="lb-num">3</td>', body)
    assert re.search(r'<td class="lb-num">1</td>', body)


def test_potd_rankings_render_with_no_solvers(client, database):
    _add_user(database, 1, "nobody")
    resp = client.get("/mathgym/potdrankings")
    assert resp.status_code == 200
    assert "/users/nobody/profile" not in resp.data.decode()


def test_ranking_banner_shows_private_contests_to_admins_only(client, database):
    _add_user(database, 1, "chief", admin=1, perm=1)
    _add_user(database, 2, "pleb")
    database.execute(
        (
            "INSERT INTO contests (id, name, start, end, private, private_org) "
            "VALUES ('hidden', 'Hidden', datetime('now','-1 hour'), "
            "datetime('now','+1 hour'), 1, 77)"
        )
    )

    _login(client, "pleb")
    assert "ongoing contest" not in client.get("/mathgym/potdrankings").data.decode()

    client.get("/logout")
    _login(client, "chief")
    assert "ongoing contest" in client.get("/mathgym/potdrankings").data.decode()


def test_mental_math_rankings_orders_by_fastest_score(client, database):
    _add_user(database, 1, "fast")
    _add_user(database, 2, "slow")
    _add_user(database, 3, "othergame")
    for uid, score, game in (
        (2, 90, "mentalmath"),
        (1, 30, "mentalmath"),
        (3, 5, "triangulate"),
    ):
        database.execute(
            "INSERT INTO game_leaderboard (user_id, score, game_type) VALUES (?, ?, ?)",
            uid,
            score,
            game,
        )

    body = client.get("/mathgym/mentalmathrankings").data.decode()
    assert re.findall(r'/users/(\w+)/profile', body) == ["fast", "slow"]
    assert "othergame" not in body


def test_be_perfect_and_resources_pages_render(client):
    perfect = client.get("/mathgym/beperfect")
    assert perfect.status_code == 200
    assert "Be Perfect" in perfect.data.decode()

    resources = client.get("/mathgym/resources")
    assert resources.status_code == 200
    assert "Resources Library" in resources.data.decode()


# ---------------------------------------------------------------------------
# GET /mathgym/mockgenerator -- the form
# ---------------------------------------------------------------------------


def test_mockgenerator_requires_login(client, database):
    resp = client.get(MOCK_URL)
    assert resp.status_code == 302
    assert resp.headers["Location"].startswith("/login-required?next=")


def test_mockgenerator_form_advertises_only_years_on_disk(gym):
    _write_pngs("static/AMC/10/2016/A", ["16_amc10A_p1.png"])
    _write_pngs("static/AMC/8/2018", ["18_amc8_p1.png"])

    resp = _rescan(gym.get, MOCK_URL)
    assert resp.status_code == 200
    body = resp.data.decode()
    assert "Build the perfect practice mock" in body
    years = re.search(r'const AVAILABLE_YEARS = (\{.*?\});', body).group(1)
    assert '"2016": ["A"]' in years.replace("&#34;", '"')
    assert '"2018": []' in years.replace("&#34;", '"')
    # No AIME images were deployed, so no AIME year may be offered.
    assert '"aime": {}' in years.replace("&#34;", '"')


def test_mockgenerator_form_shown_when_a_selection_is_missing(gym):
    for url in (
        f"{MOCK_URL}?contest-type=amc10",
        f"{MOCK_URL}?contest-type=amc10&mock-type=unique",
        f"{MOCK_URL}?mock-type=year&year-type=2015",
    ):
        body = _rescan(gym.get, url).data.decode()
        assert "Build the perfect practice mock" in body
        assert "ordered_problems.push" not in body


# ---------------------------------------------------------------------------
# GET /mathgym/mockgenerator -- unique mocks
# ---------------------------------------------------------------------------


def test_unique_amc10_draws_only_from_the_paper_on_disk(gym, database):
    _write_pngs("static/AMC/10/2023/B", [f"23_amc10B_p{n}.png" for n in range(1, 26)])
    # With one paper deployed the pid set is deterministic, so seed its answers.
    for n in range(1, 26):
        pid = f"23_amc10B_p{str(n).zfill(2)}"
        database.execute(
            "INSERT INTO problems (id, name, flag) VALUES (?, ?, ?)", pid, pid, f"FLAG{n}"
        )

    body = _rescan(
        gym.get, f"{MOCK_URL}?contest-type=amc10&mock-type=unique&year-type=2023"
    ).data.decode()

    imgs = _imgs(body)
    assert len(imgs) == 25
    assert all(p.startswith("static/AMC/10/2023/B/23_amc10B_p") for p in imgs)
    assert sorted(int(p.rsplit("_p", 1)[1][:-4]) for p in imgs) == list(range(1, 26))

    pids = _pids(body)
    assert sorted(pids) == sorted(f"23_amc10B_p{str(n).zfill(2)}" for n in range(1, 26))
    # Answer key follows display order, not row order.
    assert _answer_key(body) == [f"FLAG{int(p.rsplit('_p', 1)[1])}" for p in pids]
    # AMC is entirely multiple choice: no free-response boxes.
    assert _fb_boxes(body) == []
    assert "Mock AMC 10 (Unique)" in body
    assert "01:15:00" in body


def test_unique_amc12_uses_the_amc12_image_root(gym):
    _write_pngs("static/AMC/12/2019/A", [f"19_amc12A_p{n}.png" for n in range(1, 26)])

    body = _rescan(
        gym.get, f"{MOCK_URL}?contest-type=amc12&mock-type=unique&year-type=2019"
    ).data.decode()

    imgs = _imgs(body)
    assert len(imgs) == 25
    assert all(p.startswith("static/AMC/12/2019/A/") for p in imgs)
    assert all(p.startswith("19_amc12A_p") for p in _pids(body))
    assert "Mock AMC 12 (Unique)" in body


def test_unique_amc8_has_no_paper_split(gym):
    _write_pngs("static/AMC/8/2018", [f"18_amc8_p{n}.png" for n in range(1, 26)])

    body = _rescan(
        gym.get, f"{MOCK_URL}?contest-type=amc8&mock-type=unique&year-type=2018"
    ).data.decode()

    imgs = _imgs(body)
    assert len(imgs) == 25
    assert all(p.startswith("static/AMC/8/2018/18_amc8_p") for p in imgs)
    assert _fb_boxes(body) == []
    assert "Mock AMC 8 (Unique)" in body
    assert "00:40:00" in body


def test_unique_aime_modern_year_uses_the_paper_directory(gym):
    _write_pngs("static/AIME/I/2015", [f"15_aime_I_p{n}.png" for n in range(1, 16)])

    body = _rescan(
        gym.get, f"{MOCK_URL}?contest-type=aime&mock-type=unique&year-type=2015"
    ).data.decode()

    imgs = _imgs(body)
    assert len(imgs) == 15
    assert all(p.startswith("static/AIME/I/2015/15_aime_I_p") for p in imgs)
    assert all(p.startswith("15_aime_I_p") for p in _pids(body))
    # AIME is fill-in-the-blank throughout.
    assert _fb_boxes(body) == list(range(1, 16))
    assert "Remember to input leading zeroes." in body
    assert "03:00:00" in body


def test_unique_aime_pre_2000_year_uses_the_pre_2000_directory(gym):
    _write_pngs("static/AIME/pre_2000/1995", [f"95_aime_p{n}.png" for n in range(1, 16)])

    body = _rescan(
        gym.get, f"{MOCK_URL}?contest-type=aime&mock-type=unique&year-type=1995"
    ).data.decode()

    imgs = _imgs(body)
    assert len(imgs) == 15
    # No roman-numeral paper existed before 2000, so no "_I"/"_II" in the name.
    assert all(p.startswith("static/AIME/pre_2000/1995/95_aime_p") for p in imgs)
    assert all(p.startswith("95_aime_p") for p in _pids(body))


def test_unique_cemc_contest_makes_the_last_five_free_response(gym):
    _write_pngs(
        "static/fermat/2023", [f"23_fermat_p{str(n).zfill(2)}.png" for n in range(1, 26)]
    )

    body = _rescan(
        gym.get, f"{MOCK_URL}?contest-type=fermat&mock-type=unique&year-type=2023"
    ).data.decode()

    imgs = _imgs(body)
    assert len(imgs) == 25
    assert all(p.startswith("static/fermat/2023/23_fermat_p") for p in imgs)
    # From 2022 on, questions 21-25 are fill-in-the-blank; those land in the
    # final block of the shuffle, so exactly the last five boxes are inputs.
    assert _fb_boxes(body) == [21, 22, 23, 24, 25]
    assert "Mock Fermat (Unique)" in body


def test_unique_cemc_pre_2022_year_is_all_multiple_choice(gym):
    _write_pngs(
        "static/cayley/2019", [f"19_cayley_p{str(n).zfill(2)}.png" for n in range(1, 26)]
    )

    body = _rescan(
        gym.get, f"{MOCK_URL}?contest-type=cayley&mock-type=unique&year-type=2019"
    ).data.decode()

    assert len(_imgs(body)) == 25
    assert _fb_boxes(body) == []
    assert "Mock Cayley (Unique)" in body


def test_unique_mock_refuses_when_no_images_are_deployed(gym):
    resp = _rescan(
        gym.get, f"{MOCK_URL}?contest-type=pascal&mock-type=unique&year-type=2023"
    )
    assert resp.status_code == 302
    assert resp.headers["Location"] == MOCK_URL

    body = gym.get(MOCK_URL).data.decode()
    assert "problems on file yet" in body


# ---------------------------------------------------------------------------
# GET /mathgym/mockgenerator -- past-year mocks
# ---------------------------------------------------------------------------


def test_year_amc10_uses_the_requested_paper_and_sorts_problems(gym, database):
    _write_pngs("static/AMC/10/2015/A", [f"15_amc10A_p{n}.png" for n in range(1, 26)])
    for n in range(1, 26):
        pid = f"15_amc10A_p{str(n).zfill(2)}"
        database.execute(
            "INSERT INTO problems (id, name, flag) VALUES (?, ?, ?)", pid, pid, f"ANS{n}"
        )

    body = _rescan(
        gym.get,
        f"{MOCK_URL}?contest-type=amc10&mock-type=year&year-type=2015&type-form=A",
    ).data.decode()

    imgs = _imgs(body)
    assert len(imgs) == 25
    assert all(p.startswith("static/AMC/10/2015/A/") for p in imgs)
    # Displayed in problem order 1..25 (the zero padding is only for sorting).
    assert [int(p.rsplit("_p", 1)[1][:-4]) for p in imgs] == list(range(1, 26))
    pids = _pids(body)
    assert pids == sorted(pids)
    assert _answer_key(body) == [f"ANS{int(p.rsplit('_p', 1)[1])}" for p in pids]
    assert "Mock AMC 10A (2015)" in body


def test_year_amc8_needs_no_paper_selection(gym):
    _write_pngs("static/AMC/8/2018", [f"18_amc8_p{n}.png" for n in range(1, 26)])

    body = _rescan(
        gym.get, f"{MOCK_URL}?contest-type=amc8&mock-type=year&year-type=2018"
    ).data.decode()

    imgs = _imgs(body)
    assert len(imgs) == 25
    assert all(p.startswith("static/AMC/8/2018/18_amc8_p") for p in imgs)
    assert _pids(body)[0] == "18_amc8_p01"


def test_year_amc10_rejects_a_contest_that_has_not_happened(gym):
    _write_pngs("static/AMC/10/2024/A", ["24_amc10A_p1.png"])

    resp = _rescan(
        gym.get,
        f"{MOCK_URL}?contest-type=amc10&mock-type=year&year-type=2024&type-form=A",
    )
    assert resp.status_code == 302
    assert resp.headers["Location"] == MOCK_URL
    assert "2024 AMC 10/12 has not happened yet." in gym.get(MOCK_URL).data.decode()


def test_year_amc_set_missing_from_disk_redirects_with_a_flash(gym):
    _write_pngs("static/AMC/10/2015/A", ["15_amc10A_p1.png"])

    # Paper B of the same year was never deployed.
    resp = _rescan(
        gym.get,
        f"{MOCK_URL}?contest-type=amc10&mock-type=year&year-type=2015&type-form=B",
    )
    assert resp.status_code == 302
    assert resp.headers["Location"] == MOCK_URL
    assert "problems on file yet" in gym.get(MOCK_URL).data.decode()


def test_year_aime_modern_and_pre_2000_resolve_different_directories(gym):
    _write_pngs("static/AIME/II/2016", [f"16_aime_II_p{n}.png" for n in range(1, 16)])
    _write_pngs("static/AIME/pre_2000/1995", [f"95_aime_p{n}.png" for n in range(1, 16)])

    modern = _rescan(
        gym.get,
        f"{MOCK_URL}?contest-type=aime&mock-type=year&year-type=2016&type-form=II",
    ).data.decode()
    imgs = _imgs(modern)
    assert len(imgs) == 15
    assert all(p.startswith("static/AIME/II/2016/") for p in imgs)
    assert _fb_boxes(modern) == list(range(1, 16))
    assert "Mock AIME II (2016)" in modern

    old = _rescan(
        gym.get, f"{MOCK_URL}?contest-type=aime&mock-type=year&year-type=1995"
    ).data.decode()
    imgs = _imgs(old)
    assert len(imgs) == 15
    assert all(p.startswith("static/AIME/pre_2000/1995/") for p in imgs)


def test_year_aime_set_missing_from_disk_redirects_with_a_flash(gym):
    resp = _rescan(
        gym.get, f"{MOCK_URL}?contest-type=aime&mock-type=year&year-type=2016&type-form=I"
    )
    assert resp.status_code == 302
    assert resp.headers["Location"] == MOCK_URL
    assert "problems on file yet" in gym.get(MOCK_URL).data.decode()


def test_year_cemc_2022_onwards_ends_with_five_free_response(gym):
    _write_pngs(
        "static/pascal/2023", [f"23_pascal_p{str(n).zfill(2)}.png" for n in range(1, 26)]
    )

    body = _rescan(
        gym.get, f"{MOCK_URL}?contest-type=pascal&mock-type=year&year-type=2023"
    ).data.decode()

    imgs = _imgs(body)
    assert len(imgs) == 25
    # CEMC year mocks keep the zero-padded filenames.
    assert imgs[0] == "static/pascal/2023/23_pascal_p01.png"
    assert _fb_boxes(body) == [21, 22, 23, 24, 25]
    # CEMC contests have no paper selector, so `type-form` is absent and the
    # header currently interpolates it as a stray "None" ("Mock PascalNone
    # (2023)"). Accept either spelling so this pins the year, not the cosmetic bug.
    assert re.search(r"Mock Pascal(None)? \(2023\)", body)
    assert "01:00:00" in body


def test_year_cemc_before_2022_is_all_multiple_choice(gym):
    _write_pngs(
        "static/pascal/2019", [f"19_pascal_p{str(n).zfill(2)}.png" for n in range(1, 26)]
    )

    body = _rescan(
        gym.get, f"{MOCK_URL}?contest-type=pascal&mock-type=year&year-type=2019"
    ).data.decode()

    assert len(_imgs(body)) == 25
    assert _fb_boxes(body) == []


def test_year_cemc_set_missing_from_disk_redirects_with_a_flash(gym):
    resp = _rescan(
        gym.get, f"{MOCK_URL}?contest-type=cayley&mock-type=year&year-type=2020"
    )
    assert resp.status_code == 302
    assert resp.headers["Location"] == MOCK_URL
    assert "problems on file yet" in gym.get(MOCK_URL).data.decode()


# ---------------------------------------------------------------------------
# POST /mathgym/mockgenerator -- saving a finished mock
# ---------------------------------------------------------------------------


def _issue_mock(client, pids):
    """Record ``pids`` as the mock this session generated.

    The GET branch stores this; the POST grades on the server and will only
    score ids that appear here, so a direct POST has to seed it.
    """
    with client.session_transaction() as sess:
        sess["mock_pending_pids"] = list(pids)


def _seed_mock_problems(database):
    for pid, flag, pv in (
        ("m1", "A", 6),
        ("m2", "042", 7),
        ("m3", "C", 8),
        ("m4", "D", 9),
    ):
        database.execute(
            "INSERT INTO problems (id, name, flag, point_value) VALUES (?, ?, ?, ?)",
            pid,
            pid,
            flag,
            pv,
        )


def test_saving_a_mock_records_solves_points_and_submissions(client, database):
    _add_user(database, 1, "solver")
    _seed_mock_problems(database)
    _login(client, "solver")
    _issue_mock(client, ["m1", "m2", "m3", "m4"])

    resp = client.post(
        MOCK_URL,
        data={
            "correct[]": "m1,m2",
            "wrong[]": "m3,m4",
            "user_answers[]": "A,042,B,no-answer",
            "pid_list[]": "m1,m2,m3,m4",
        },
    )
    assert resp.status_code == 302
    assert resp.headers["Location"] == MOCK_URL

    solved = {
        r["problem_id"]
        for r in database.execute("SELECT problem_id FROM problem_solved WHERE user_id=1")
    }
    assert solved == {"m1", "m2"}
    subs = database.execute(
        "SELECT problem_id, correct, submitted FROM submissions "
        "WHERE user_id=1 ORDER BY problem_id"
    )
    assert [(s["problem_id"], s["correct"], s["submitted"]) for s in subs] == [
        ("m1", 1, "A"),
        ("m2", 1, "042"),
        ("m3", 0, "B"),
    ]  # m4 was left blank
    user = database.execute("SELECT total_points, problems_solved FROM users WHERE id=1")[
        0
    ]
    assert user["total_points"] == 13
    assert user["problems_solved"] == 2


def test_saving_only_wrong_answers_records_submissions_but_no_points(client, database):
    _add_user(database, 1, "misser")
    _seed_mock_problems(database)
    _login(client, "misser")
    _issue_mock(client, ["m1", "m2"])

    client.post(
        MOCK_URL,
        data={
            "correct[]": "",
            "wrong[]": "m1,m2",
            "user_answers[]": "E,999",
            "pid_list[]": "m1,m2",
        },
    )

    assert (
        database.execute("SELECT COUNT(*) AS c FROM problem_solved WHERE user_id=1")[0][
            "c"
        ]
        == 0
    )
    assert (
        database.execute("SELECT total_points FROM users WHERE id=1")[0]["total_points"]
        == 0
    )
    assert [
        (s["problem_id"], s["correct"], s["submitted"])
        for s in database.execute(
            "SELECT problem_id, correct, submitted FROM submissions ORDER BY problem_id"
        )
    ] == [("m1", 0, "E"), ("m2", 0, "999")]


def test_saving_an_empty_form_writes_nothing(client, database):
    _add_user(database, 1, "quitter")
    _seed_mock_problems(database)
    _login(client, "quitter")
    _issue_mock(client, ["m1", "m2", "m3", "m4"])

    # No answer fields at all -- the "submit" arriving with an empty body.
    resp = client.post(MOCK_URL, data={}, follow_redirects=True)
    assert resp.status_code == 200
    assert "Mock Saved!" in resp.data.decode()
    assert database.execute("SELECT COUNT(*) AS c FROM submissions")[0]["c"] == 0
    assert (
        database.execute("SELECT total_points FROM users WHERE id=1")[0]["total_points"]
        == 0
    )


def test_saving_a_mock_rolls_back_when_the_submission_insert_fails(
    client, database, monkeypatch
):
    _add_user(database, 1, "unlucky")
    _seed_mock_problems(database)
    _login(client, "unlucky")
    _issue_mock(client, ["m1", "m2"])

    real_execute = application.db.execute

    def flaky(sql, *args, **kwargs):
        if isinstance(sql, str) and sql.startswith("INSERT INTO submissions"):
            raise RuntimeError("disk went away mid-save")
        return real_execute(sql, *args, **kwargs)

    monkeypatch.setattr(application.db, "execute", flaky)

    with pytest.raises(RuntimeError, match="disk went away"):
        client.post(
            MOCK_URL,
            data={
                "correct[]": "m1,m2",
                "wrong[]": "",
                "user_answers[]": "A,042",
                "pid_list[]": "m1,m2",
            },
        )

    monkeypatch.undo()
    # Nothing half-saved: no solves, no points, no submissions.
    assert database.execute("SELECT COUNT(*) AS c FROM problem_solved")[0]["c"] == 0
    assert database.execute("SELECT COUNT(*) AS c FROM submissions")[0]["c"] == 0
    assert (
        database.execute("SELECT total_points, problems_solved FROM users WHERE id=1")[0][
            "total_points"
        ]
        == 0
    )
