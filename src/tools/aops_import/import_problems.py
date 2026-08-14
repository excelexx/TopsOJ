"""Load a parsed manifest into the live problem set.

    python import_problems.py 25_amc10A.json            # dry run: prints the plan
    python import_problems.py 25_amc10A.json --commit   # writes

For each problem this creates the ``problems`` row, the
``metadata/problems/<id>/`` files (description.md/html, empty hints + editorial,
matching what /problems/create writes), and the keyword-search index entries.

Nothing is written until ``--commit``, and a commit always takes a fresh backup
of both databases into ``data/backups/`` first.
"""

import argparse
import datetime
import json
import os
import shutil
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import contests  # noqa: E402
from md2html import md2html  # noqa: E402

_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..', '..'))
SRC_DIR = os.path.join(_REPO_ROOT, 'src')
BACKUP_DIR = os.path.join(_REPO_ROOT, 'data', 'backups')


def _tokenize(markdown):
    """Same tokens the app indexes: whitespace split, de-duplicated, in order."""
    seen, tokens = set(), []
    for word in markdown.split():
        if word not in seen:
            seen.add(word)
            tokens.append(word)
    return tokens


def build_rows(manifest, spec, year, draft):
    """Turn manifest entries into the exact rows/files that will be written."""
    rows = []
    # problems.contest_problem_num is NOT NULL, and it drives contest
    # prev/next navigation -- so for a series with no fixed length it is the
    # number of problems actually being imported, which is what the reader can
    # page through. HMMT's Guts round is the case: 36 printed, but the last
    # three are estimation problems that cannot be graded and are not here.
    contest_length = spec.count_for(year)
    if contest_length is None:
        contest_length = len(manifest['problems'])
    for problem in manifest['problems']:
        number = problem['num']
        statement = (problem['md'] or '').strip()
        markdown = statement + '\n\n' + spec.footer_block(year) + '\n'
        rows.append(
            {
                'id': spec.problem_id(year, number),
                'name': spec.name(year, number),
                'num': number,
                'point_value': spec.points(number, year),
                'category': spec.category,
                'flag': (
                    spec.normalize_answer(problem.get('answer'))
                    if problem.get('answer')
                    else None
                ),
                'draft': 1 if draft else 0,
                'contest_problem_num': contest_length,
                'md': markdown,
                'html': md2html(markdown),
            }
        )
    return rows


def check(rows, spec, connection, force, year=None):
    """Return a list of blocking problems with the import."""
    errors = []
    expected = spec.count_for(year) if year is not None else spec.count
    # A spec with no fixed length (HMMT) cannot be checked this way; its parse
    # stage asserts the numbering runs 1..N without gaps instead.
    if expected is not None and len(rows) != expected:
        errors.append(f"manifest has {len(rows)} problems, expected {expected}")
    for row in rows:
        if not row['flag']:
            errors.append(f"{row['id']}: no answer")
        if not row['md'].strip():
            errors.append(f"{row['id']}: empty statement")
    ids = [row['id'] for row in rows]
    names = [row['name'] for row in rows]
    placeholders = ','.join('?' * len(ids))
    existing = connection.execute(
        f"SELECT id FROM problems WHERE id IN ({placeholders})", ids
    ).fetchall()
    clashing_names = connection.execute(
        f"SELECT id, name FROM problems WHERE name IN ({','.join('?' * len(names))})",
        names,
    ).fetchall()
    if existing and not force:
        errors.append(
            "already in the database: "
            + ', '.join(row[0] for row in existing)
            + " (use --force to overwrite)"
        )
    for row in clashing_names:
        if row[0] not in ids:
            errors.append(f"name {row[1]!r} already used by problem {row[0]}")
    return errors, {row[0] for row in existing}


def backup(label):
    """Snapshot both databases with sqlite's online backup (WAL-safe)."""
    os.makedirs(BACKUP_DIR, exist_ok=True)
    stamp = datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
    made = []
    for name in ('database.db', 'problemdatabase.db'):
        source = sqlite3.connect(os.path.join(SRC_DIR, name))
        target_path = os.path.join(BACKUP_DIR, f"{name[:-3]}_{stamp}_pre_{label}.db")
        target = sqlite3.connect(target_path)
        with target:
            source.backup(target)
        target.close()
        source.close()
        made.append(target_path)
    return made


def write_problem(row, metadata_root):
    directory = os.path.join(metadata_root, row['id'])
    os.makedirs(directory, exist_ok=True)
    for filename, content in (
        ('description.md', row['md']),
        ('description.html', row['html']),
        ('hints.md', ''),
        ('hints.html', ''),
        ('editorial.md', ''),
    ):
        path = os.path.join(directory, filename)
        if filename.startswith('hints') or filename == 'editorial.md':
            if os.path.exists(path):
                continue  # never clobber hints/editorials someone wrote
        with open(path, 'w', encoding='utf-8') as handle:
            handle.write(content)


def commit(rows, existing_ids, metadata_root):
    database = sqlite3.connect(os.path.join(SRC_DIR, 'database.db'))
    problem_db = sqlite3.connect(os.path.join(SRC_DIR, 'problemdatabase.db'))
    try:
        with database:
            for row in rows:
                if row['id'] in existing_ids:
                    database.execute(
                        "UPDATE problems SET name=?, point_value=?, category=?, "
                        "flag=?, draft=?, contest_problem=1, contest_problem_num=? "
                        "WHERE id=?",
                        (
                            row['name'],
                            row['point_value'],
                            row['category'],
                            row['flag'],
                            row['draft'],
                            row['contest_problem_num'],
                            row['id'],
                        ),
                    )
                else:
                    database.execute(
                        "INSERT INTO problems (id, name, point_value, category, "
                        "flag, draft, flag_hint, instanced, contest_problem, "
                        "contest_problem_num, private) "
                        "VALUES (?, ?, ?, ?, ?, ?, '', 0, 1, ?, 0)",
                        (
                            row['id'],
                            row['name'],
                            row['point_value'],
                            row['category'],
                            row['flag'],
                            row['draft'],
                            row['contest_problem_num'],
                        ),
                    )
        for row in rows:
            write_problem(row, metadata_root)
        with problem_db:
            for row in rows:
                problem_db.execute(
                    "DELETE FROM problems WHERE problem_id=?", (row['id'],)
                )
                problem_db.executemany(
                    "INSERT INTO problems (problem_id, keyword) VALUES (?, ?)",
                    [(row['id'], word) for word in _tokenize(row['md'])],
                )
    finally:
        database.close()
        problem_db.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('manifest', help='JSON produced by parse_aops.py')
    parser.add_argument(
        '--commit', action='store_true', help='actually write (default is a dry run)'
    )
    parser.add_argument(
        '--draft', action='store_true', help='import as drafts instead of publishing'
    )
    parser.add_argument(
        '--force', action='store_true', help='overwrite problems that already exist'
    )
    parser.add_argument(
        '--skip-backup',
        action='store_true',
        help='do not snapshot the databases first. For batching many manifests '
        'behind a single backup the caller has already taken: the default '
        'copies both databases once per manifest, which across a 71-round '
        'import is gigabytes of byte-identical snapshots.',
    )
    parser.add_argument(
        '--metadata-dir', default=os.path.join(SRC_DIR, 'metadata', 'problems')
    )
    args = parser.parse_args(argv)

    with open(args.manifest, encoding='utf-8') as handle:
        manifest = json.load(handle)
    spec = contests.SPECS[manifest['contest_key']]
    year = manifest['year']

    rows = build_rows(manifest, spec, year, args.draft)
    database = sqlite3.connect(os.path.join(SRC_DIR, 'database.db'))
    try:
        errors, existing_ids = check(rows, spec, database, args.force, year)
    finally:
        database.close()

    print(
        f"{spec.category} {year} -> {len(rows)} problems "
        f"({'draft' if args.draft else 'published'})"
    )
    for row in rows:
        preview = ' '.join(row['md'].split())[:72]
        print(
            f"  {row['id']}  {row['point_value']}pt  ans={row['flag'] or '??':>3}  "
            f"{preview}..."
        )
    for warning in manifest.get('warnings', []):
        print(f"  manifest warning: {warning}")
    for error in errors:
        print(f"  ERROR: {error}")
    if errors:
        print("\nnot importing: fix the errors above")
        return 1
    if not args.commit:
        print("\ndry run -- re-run with --commit to write")
        return 0

    label = f"{year % 100:02d}_{spec.key}"
    if args.skip_backup:
        print("skipping backup at the caller's request")
    else:
        for path in backup(label):
            print(f"backed up {os.path.basename(path)}")
    commit(rows, existing_ids, args.metadata_dir)
    print(f"imported {len(rows)} problems into {spec.category}")
    return 0


if __name__ == '__main__':
    sys.exit(main())
