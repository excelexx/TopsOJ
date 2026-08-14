"""Typeset every bare number in imported problem statements as maths.

The importers reproduce whatever their source wrote, and the sources are
inconsistent: one AMC statement says "a regular 6-sided die" while the next
wraps the same quantity as $6$. On a site that renders maths, the unwrapped
ones show in the body font and read as though they meant something different.

Only the *statement* is rewritten. A stored problem is three parts --

    <statement>

    <note>            (optional: the AIME leading-zeroes note, the CEMC one)

    ___

    <footer>          (attribution)

-- and the last two are generated, not authored. They are also full of digits
that must not become maths: a licence named "CC BY-NC 3.0", a URL with a year
in it, the AIME note's own `034` example. So the text after the ``___`` rule is
never touched, and a trailing block matching a known note is left alone too.

    python wrap_statement_numbers.py                    # report, write nothing
    python wrap_statement_numbers.py --category "AMC 10A"
    python wrap_statement_numbers.py --commit
"""

import argparse
import os
import re
import sqlite3
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, 'hmmt_import'))
sys.path.insert(0, os.path.join(HERE, 'aops_import'))

import latexnums  # noqa: E402
from md2html import md2html  # noqa: E402

REPO_ROOT = os.path.abspath(os.path.join(HERE, '..', '..'))
SRC_DIR = os.path.join(REPO_ROOT, 'src')
METADATA_ROOT = os.path.join(SRC_DIR, 'metadata', 'problems')

# The generated blocks that sit between a statement and the ``___`` rule.
# Matched by prefix so a wording tweak does not silently turn a note into
# something this rewrites.
KNOWN_NOTES = (
    'Leading zeroes must be inputted',
    'If there are no answer choices shown',
    'Answers are checked by value',
)

RULE = re.compile(r'^\s*___\s*$', re.M)

# Series whose statements came from an importer, so their mixed convention is
# the source's rather than an author's decision. Hand-authored categories
# (Problem of the Day, User Authored, the in-house contests) are left alone:
# there, an unwrapped number may well be deliberate.
IMPORTED_SERIES = (
    'AMC 8',
    'AMC 10',
    'AMC 10A',
    'AMC 10B',
    'AMC 10P',
    'AMC 12',
    'AMC 12A',
    'AMC 12B',
    'AMC 12P',
    'AIME',
    'AIME I',
    'AIME II',
    'AHSME',
    'AJHSME',
    'Pascal',
    'Cayley',
    'Fermat',
    'Gauss 7',
    'Gauss 8',
)


def split_problem(text):
    """Return (statement, tail) where tail is notes + rule + footer, verbatim.

    ``tail`` is returned untouched and re-appended unchanged, so nothing this
    script does can alter attribution or a note.
    """
    match = None
    for match in RULE.finditer(text):
        pass  # the last rule is the footer boundary
    if match is None:
        return text, ''
    head, tail = text[: match.start()], text[match.start() :]

    blocks = re.split(r'(\n\s*\n)', head)
    # blocks alternates content, separator, content, ... Walk back over any
    # trailing note blocks and hand them to the tail.
    index = len(blocks)
    while index >= 3:
        content = blocks[index - 1].strip()
        if not content:
            index -= 1
            continue
        if content.startswith(KNOWN_NOTES):
            index -= 2
            continue
        break
    return ''.join(blocks[:index]), ''.join(blocks[index:]) + tail


def candidates(connection, category=None, exclude_prefix=None):
    query = "SELECT id, category FROM problems"
    clauses, params = [], []
    if category:
        clauses.append("category = ?")
        params.append(category)
    if clauses:
        query += " WHERE " + " AND ".join(clauses)
    rows = connection.execute(query, params).fetchall()
    if exclude_prefix:
        rows = [r for r in rows if not (r[1] or '').startswith(exclude_prefix)]
    return rows


BACKSLASH = chr(92)


def unbalanced(statement):
    """True when the statement's maths delimiters do not pair up.

    Such a statement is already damaged, and the damage matters here: the
    protection pass finds maths by pairing ``$`` with the next ``$``, so with
    an odd count it pairs the wrong ones and treats real maths as prose. These
    are skipped rather than guessed at -- they need fixing on their own terms.
    """
    stripped = re.sub(r'`[^`]*`', '', statement)
    count = sum(
        1
        for i, ch in enumerate(stripped)
        if ch == '$' and (i == 0 or stripped[i - 1] != BACKSLASH)
    )
    return count % 2 == 1


def plan(connection, category=None, exclude_prefix=None, skipped=None):
    """Which problems would change, and how many numbers in each."""
    changes = []
    for problem_id, problem_category in candidates(connection, category, exclude_prefix):
        path = os.path.join(METADATA_ROOT, problem_id, 'description.md')
        if not os.path.exists(path):
            continue
        with open(path, encoding='utf-8') as handle:
            text = handle.read()
        statement, tail = split_problem(text)
        if unbalanced(statement):
            if skipped is not None:
                skipped.append((problem_id, problem_category))
            continue
        bare = latexnums.bare_numbers(statement)
        if bare:
            changes.append((problem_id, problem_category, bare, statement, tail))
    return changes


def _tokenize(markdown):
    seen, tokens = set(), []
    for word in markdown.split():
        if word not in seen:
            seen.add(word)
            tokens.append(word)
    return tokens


def apply(changes, problem_db_path):
    """Rewrite description.md/html and refresh the keyword index."""
    problem_db = sqlite3.connect(problem_db_path)
    try:
        for problem_id, _category, _bare, statement, tail in changes:
            wrapped = latexnums.wrap_numbers(statement)
            markdown = wrapped + tail
            directory = os.path.join(METADATA_ROOT, problem_id)
            with open(
                os.path.join(directory, 'description.md'), 'w', encoding='utf-8'
            ) as handle:
                handle.write(markdown)
            with open(
                os.path.join(directory, 'description.html'), 'w', encoding='utf-8'
            ) as handle:
                handle.write(md2html(markdown))
            with problem_db:
                problem_db.execute(
                    "DELETE FROM problems WHERE problem_id=?", (problem_id,)
                )
                problem_db.executemany(
                    "INSERT INTO problems (problem_id, keyword) VALUES (?, ?)",
                    [(problem_id, word) for word in _tokenize(markdown)],
                )
    finally:
        problem_db.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--category', help='limit to one category')
    parser.add_argument('--exclude-prefix', help='skip categories starting with this')
    parser.add_argument(
        '--commit', action='store_true', help='actually rewrite (default is a report)'
    )
    parser.add_argument('--database', default=os.path.join(SRC_DIR, 'database.db'))
    parser.add_argument(
        '--problem-database', default=os.path.join(SRC_DIR, 'problemdatabase.db')
    )
    parser.add_argument('--imported-only', action='store_true',
                        help='restrict to IMPORTED_SERIES categories')
    parser.add_argument('--show', type=int, default=6)
    args = parser.parse_args(argv)

    connection = sqlite3.connect(args.database)
    try:
        skipped = []
        changes = plan(connection, args.category, args.exclude_prefix, skipped)
        if args.imported_only:
            changes = [c for c in changes if c[1] in IMPORTED_SERIES]
    finally:
        connection.close()

    by_category = {}
    for _id, category, bare, _s, _t in changes:
        entry = by_category.setdefault(category, [0, 0])
        entry[0] += 1
        entry[1] += len(bare)
    print(
        f"{len(changes)} statements would change, "
        f"{sum(v[1] for v in by_category.values())} numbers wrapped\n"
    )
    for category, (problems, numbers) in sorted(
        by_category.items(), key=lambda kv: -kv[1][0]
    ):
        print(f"  {category:34} {problems:5} problems, {numbers:6} numbers")

    print()
    for problem_id, _c, bare, statement, _t in changes[: args.show]:
        before = ' '.join(statement.split())[:96]
        after = ' '.join(latexnums.wrap_numbers(statement).split())[:96]
        print(f"  {problem_id}  {bare[:6]}")
        print(f"    before: {before}")
        print(f"    after : {after}")

    if not args.commit:
        print("\nreport only -- re-run with --commit to write")
        return 0
    apply(changes, args.problem_database)
    print(f"\nrewrote {len(changes)} statements")
    return 0


if __name__ == '__main__':
    sys.exit(main())
