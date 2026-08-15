"""Read the hand-transcribed PDF manifests and check them against the database.

The PDF-sourced rounds (TxO, the 2024 mock AMCs) have no LaTeX source in the
archive, so their statements are transcribed by hand into
``manifests/<key>.json``. Each entry carries the answer printed in the source
document alongside the statement; ``verify`` compares that against the
``problems.flag`` column, which is what actually grades a submission.

That cross-check is the whole point of storing the answer: a transcription can
silently drift onto the wrong problem (the rounds are ordered differently in
the "no solutions" and "with solutions" documents), and a mismatched answer is
the cheapest signal that it has.
"""

import json
import os
import re
import sqlite3

MANIFEST_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "manifests")


def load(key):
    path = os.path.join(MANIFEST_DIR, key + ".json")
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def load_all():
    """Return {problem_id: {"md":..., "answer":...}} across every manifest."""
    problems = {}
    if not os.path.isdir(MANIFEST_DIR):
        return problems
    for name in sorted(os.listdir(MANIFEST_DIR)):
        if not name.endswith(".json"):
            continue
        with open(os.path.join(MANIFEST_DIR, name), encoding="utf-8") as handle:
            data = json.load(handle)
        for problem_id, entry in data.get("problems", {}).items():
            problems[problem_id] = entry
    return problems


def normalise(answer):
    """Loosen an answer for comparison: strip math markup, spacing and degrees."""
    if answer is None:
        return None
    text = str(answer).strip()
    text = re.sub(r"\\text(bf|rm|it)?\s*", "", text)
    text = re.sub(r"\^?\\circ|\^\{\\circ\}", "", text)
    text = re.sub(r"[\s{}$,]", "", text)
    text = re.sub(r"^\((.)\)$", r"\1", text)  # (B) -> B
    return text


def verify(database_path):
    """Compare every manifest answer with the stored flag.

    Returns ``(checked, mismatches)`` where a mismatch is
    ``(problem_id, manifest_answer, database_flag)``.
    """
    connection = sqlite3.connect("file:%s?mode=ro" % database_path, uri=True)
    try:
        mismatches = []
        entries = load_all()
        for problem_id, entry in sorted(entries.items()):
            row = connection.execute(
                "select flag from problems where id=?", (problem_id,)
            ).fetchone()
            if row is None:
                mismatches.append((problem_id, entry.get("answer"), "<no such problem>"))
                continue
            if normalise(entry.get("answer")) != normalise(row[0]):
                mismatches.append((problem_id, entry.get("answer"), row[0]))
        return len(entries), mismatches
    finally:
        connection.close()
