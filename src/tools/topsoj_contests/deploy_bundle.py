"""Build the deployment bundle for the imported contests.

    python -m tools.topsoj_contests.deploy_bundle OUTPUT_DIR

Writes three things to OUTPUT_DIR:

``statements.tar``   the metadata/problems/<id>/ directories this import wrote
``static/``          any figure the statements reference
``insert_rows.sql``  INSERT OR IGNORE for the new problem rows

The SQL is separated from the statement files on purpose. Production's
``database.db`` holds live submissions, users and ratings that this checkout
does not have, so it must never be replaced wholesale -- the rows are merged
into it instead, and ``INSERT OR IGNORE`` keeps a re-run from duplicating or
clobbering anything that is already there.
"""

import os
import shutil
import sqlite3
import sys
import tarfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from topsoj_contests import manifest, newcontests, sources  # noqa: E402
from topsoj_contests.build import METADATA_ROOT, REPO_ROOT, REPO_SRC  # noqa: E402

STATIC_ROOT = os.path.join(REPO_ROOT, "data", "static")


def imported_ids():
    """Every problem id this importer is responsible for."""
    ids = set(manifest.load_all())
    for spec in sources.TEX_SPECS:
        ids.update(spec["ids"])
    ids.update(row["id"] for row in newcontests.collect())
    return sorted(ids)


def escape(value):
    if value is None:
        return "NULL"
    return "'" + str(value).replace("'", "''") + "'"


def main():
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    out = os.path.abspath(sys.argv[1])
    os.makedirs(out, exist_ok=True)
    os.makedirs(os.path.join(out, "static"), exist_ok=True)

    ids = imported_ids()

    # 1. statements
    tar_path = os.path.join(out, "statements.tar")
    missing = []
    with tarfile.open(tar_path, "w") as tar:
        for problem_id in ids:
            directory = os.path.join(METADATA_ROOT, problem_id)
            if not os.path.isdir(directory):
                missing.append(problem_id)
                continue
            tar.add(directory, arcname=problem_id)

    # 2. figures
    figures = []
    for problem_id, (name, _origin) in sources.FIGURES.items():
        source_path = os.path.join(STATIC_ROOT, name)
        if os.path.exists(source_path):
            shutil.copyfile(source_path, os.path.join(out, "static", name))
            figures.append(name)

    # 3. rows for the problems this import created
    connection = sqlite3.connect(
        "file:%s?mode=ro" % os.path.join(REPO_SRC, "database.db"), uri=True
    )
    new_ids = [row["id"] for row in newcontests.collect()]
    lines = [
        "-- New contest problem rows produced by tools/topsoj_contests.",
        "-- INSERT OR IGNORE: safe to re-run, and never overwrites an existing row.",
        "BEGIN;",
    ]
    exported = 0
    for problem_id in new_ids:
        row = connection.execute(
            "select id, name, point_value, category, flag, draft, flag_hint,"
            " instanced, contest_problem, contest_problem_num, private"
            " from problems where id=?",
            (problem_id,),
        ).fetchone()
        if row is None:
            continue
        exported += 1
        lines.append(
            "INSERT OR IGNORE INTO problems (id, name, point_value, category, flag,"
            " draft, flag_hint, instanced, contest_problem, contest_problem_num,"
            " private) VALUES (%s, %s, %d, %s, %s, %d, %s, %d, %d, %d, %d);"
            % (
                escape(row[0]),
                escape(row[1]),
                row[2],
                escape(row[3]),
                escape(row[4]),
                row[5],
                escape(row[6]),
                row[7],
                row[8],
                row[9],
                row[10],
            )
        )
    lines.append("COMMIT;")
    connection.close()

    with open(os.path.join(out, "insert_rows.sql"), "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")

    print("statements bundled: %d (%s)" % (len(ids) - len(missing), tar_path))
    if missing:
        print("  MISSING statement dirs: %d %s" % (len(missing), missing[:5]))
    print("figures staged:     %d %s" % (len(figures), figures))
    print("insert rows:        %d" % exported)
    print("bundle size:        %.1f MB" % (os.path.getsize(tar_path) / 1024 / 1024))
    return 1 if missing else 0


if __name__ == "__main__":
    raise SystemExit(main())
