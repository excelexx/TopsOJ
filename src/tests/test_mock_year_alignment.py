"""End-to-end tests for the mock generator over the real route.

The generator now builds mocks from the problems table and renders each
problem's LaTeX statement, so these seed problem rows rather than image files.

The alignment property is the important one: the answer key is rendered in the
same order as the problems, and grading depends on that. It used to align only
by luck of the query plan (``... WHERE id IN (pids)`` happening to come back
id-sorted), so it is pinned end-to-end here.
"""

import os
import re
import shutil

PW_HASH = ("pbkdf2:sha256:150000$XoLKRd3I$2dbdacb6a37de2168298e419c6c54e768d2"
           "42aee475aadf1fa9e6c30aa02997f")  # 'CTFOJadmin'


def _login(client, database):
    database.execute(
        "INSERT INTO users (id, username, password, email, verified) "
        "VALUES (1, 'u', ?, 'u@e.com', 1)", PW_HASH)
    client.post('/login', data={'username': 'u', 'password': 'CTFOJadmin'})


def seed_paper(database, prefix, category, count=25, flag=lambda n: "A",
               statements=False):
    """Insert one paper's problems, optionally with statement files."""
    pids = []
    for n in range(1, count + 1):
        pid = f"{prefix}_p{str(n).zfill(2)}"
        pids.append(pid)
        database.execute(
            "INSERT INTO problems (id, name, category, flag, point_value) "
            "VALUES (?, ?, ?, ?, 6)", pid, pid, category, flag(n))
        if statements:
            directory = os.path.join("metadata", "problems", pid)
            os.makedirs(directory, exist_ok=True)
            with open(os.path.join(directory, "description.html"), "w",
                      encoding="utf-8") as handle:
                handle.write(f"<p>Statement for {pid}</p>")
    return pids


def test_year_mode_answer_key_aligns_to_the_displayed_problems(client, database):
    _login(client, database)
    # Insert in scrambled order so a query that returns rows in insertion or
    # index order cannot pass by accident.
    order = list(range(13, 26)) + list(range(1, 13))
    for n in order:
        pid = f"07_amc8_p{str(n).zfill(2)}"
        database.execute(
            "INSERT INTO problems (id, name, category, flag, point_value) "
            "VALUES (?, ?, 'AMC 8', ?, 6)", pid, pid, f"FLAG{n:02d}")

    resp = client.get(
        "/mathgym/mockgenerator?contest-type=amc8&mock-type=year&year-type=2007")
    assert resp.status_code == 200
    body = resp.data.decode("utf-8", errors="replace")

    problem_ids = re.findall(r'problemIds\.push\("([^"]+)"\)', body)
    answers = re.findall(r'answer_key\.push\("([^"]*)"\)', body)
    assert problem_ids == [f"07_amc8_p{str(n).zfill(2)}" for n in range(1, 26)]
    # Nth answer belongs to the Nth problem.
    assert answers == [f"FLAG{n:02d}" for n in range(1, 26)]


def test_unique_mode_renders_when_a_problem_has_no_statement_file(client, database):
    """A missing statement must degrade to an empty body, not a 500."""
    _login(client, database)
    seed_paper(database, "23_amc10A", "AMC 10A")  # no statement files written
    resp = client.get(
        "/mathgym/mockgenerator?contest-type=amc10&mock-type=unique")
    assert resp.status_code == 200


def test_statements_are_rendered_instead_of_page_images(client, database):
    _login(client, database)
    try:
        seed_paper(database, "07_amc8", "AMC 8", statements=True)
        resp = client.get(
            "/mathgym/mockgenerator?contest-type=amc8&mock-type=year&year-type=2007")
        body = resp.data.decode("utf-8", errors="replace")
        assert "Statement for 07_amc8_p01" in body
        # The old runner embedded <img src="/static/...">; nothing should now.
        assert "static/AMC" not in body
    finally:
        for n in range(1, 26):
            shutil.rmtree(
                os.path.join("metadata", "problems", f"07_amc8_p{str(n).zfill(2)}"),
                ignore_errors=True)


def test_free_response_inputs_follow_the_stored_answers(client, database):
    """CEMC moved Pascal 21-25 to fill-in from 2022; that is data, not config."""
    _login(client, database)
    seed_paper(database, "22_pascal", "Pascal",
               flag=lambda n: str(n * 3) if n >= 21 else "B")
    resp = client.get(
        "/mathgym/mockgenerator?contest-type=pascal&mock-type=year&year-type=2022")
    body = resp.data.decode("utf-8", errors="replace")
    # 20 dropdowns and 5 typed inputs.
    assert body.count('id="answer-choice-') == 25
    assert len(re.findall(r'<input[^>]*id="answer-choice-\d+"', body)) == 5
