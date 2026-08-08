"""End-to-end tests for mock-generator answer fetching.

Two real improvements are covered:

1. Unique mode previously did a flag SELECT per problem (N+1) and crashed with
   an IndexError if a generated problem id wasn't in the DB. It now batches the
   read and skips missing ids, so the page renders instead of 500-ing.

2. Year mode fetched answers with `... WHERE id IN (pids)`. That happens to come
   back in id-sorted order today because `problems.id` is UNIQUE-indexed and the
   pids are pre-sorted -- so the answer key aligned by luck of the query plan.
   The fix aligns answers to pids explicitly (services.mock.ordered_answers), so
   grading no longer depends on the planner serving IN in sorted order. This
   test pins that alignment property end-to-end over the real year-mode path.
"""

import os
import re
import shutil

PW_HASH = ("pbkdf2:sha256:150000$XoLKRd3I$2dbdacb6a37de2168298e419c6c54e768d2"
           "42aee475aadf1fa9e6c30aa02997f")  # 'CTFOJadmin'

YEAR = "2007"
IMG_DIR = f"static/AMC/8/{YEAR}"


def _login(client, database):
    database.execute(
        "INSERT INTO users (id, username, password, email, verified) "
        "VALUES (1, 'u', ?, 'u@e.com', 1)", PW_HASH)
    client.post('/login', data={'username': 'u', 'password': 'CTFOJadmin'})


def test_unique_mode_renders_without_problems_seeded(client, database):
    # Previously the per-pid flag lookup did `[0]` on an empty result -> 500.
    _login(client, database)
    # Unique mode draws from the papers present on disk, so give it one to draw
    # from; the point here is that the problems have no rows in the DB.
    paper_dir = "static/AMC/10/2023/A"
    os.makedirs(paper_dir, exist_ok=True)
    try:
        for n in range(1, 26):
            open(f"{paper_dir}/23_amc10A_p{n}.png", "w").close()
        resp = client.get(
            "/mathgym/mockgenerator?contest-type=amc10&mock-type=unique&year-type=2023")
        assert resp.status_code == 200
    finally:
        shutil.rmtree("static/AMC/10", ignore_errors=True)


def test_year_mode_answer_key_aligns_to_pids(client, database):
    _login(client, database)
    # Seed the 25 problems in scrambled insertion order.
    order = list(range(13, 26)) + list(range(1, 13))
    for n in order:
        pid = f"{YEAR[-2:]}_amc8_p{str(n).zfill(2)}"
        database.execute(
            "INSERT INTO problems (id, name, flag, point_value) VALUES (?, ?, ?, 6)",
            pid, pid, f"FLAG_{pid}")

    os.makedirs(IMG_DIR, exist_ok=True)
    try:
        for n in range(1, 26):
            open(f"{IMG_DIR}/{YEAR[-2:]}_amc8_p{n}.png", "w").close()

        resp = client.get(
            f"/mathgym/mockgenerator?contest-type=amc8&mock-type=year&year-type={YEAR}")
        assert resp.status_code == 200
        body = resp.data.decode()

        answer_key = re.findall(r'answer_key\.push\("([^"]*)"\)', body)
        pids = re.findall(r'ordered_problems\.push\("([^"]*)"\)', body)
        assert len(answer_key) == 25 and len(pids) == 25
        # The i-th answer key entry is the i-th displayed problem's flag.
        assert answer_key == [f"FLAG_{pid}" for pid in pids]
        assert pids == sorted(pids)
    finally:
        shutil.rmtree(f"static/AMC/8/{YEAR}", ignore_errors=True)
