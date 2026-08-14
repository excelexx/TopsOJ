"""Import a CEMC year published as HTML, end to end.

Unlike the PDF years there is no transcription step: the statement, its
mathematics and its answer choices are taken from the source markup, so the
result is the author's own LaTeX. Diagrams are decoded out of the base64 data
URIs the document embeds.

Writes images, description files and database rows, and is idempotent — an
existing row or description is left alone, so a re-run fills gaps only.

  python -m cemc_convert.import_html_year --year 2026 --dry-run
"""

import argparse
import json
import re
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from aops_import.contests import SPECS
from aops_import.md2html import md2html

from . import build, cemc_html
from .pcf_answers import ANSWER, html_to_text

CACHE = build.REPO_ROOT / 'backups' / 'cemc-pdfs'
CONTEST_PROBLEM_NUM = 25
NOTE = 'If there are no answer choices shown, enter a numerical answer.'

# (contest key, CEMC document name, display name for the footer)
CONTESTS = [
    ('pascal', 'Pascal', 'Pascal'),
    ('cayley', 'Cayley', 'Cayley'),
    ('fermat', 'Fermat', 'Fermat'),
    ('gauss7', 'Gauss7', 'Gauss'),
    ('gauss8', 'Gauss8', 'Gauss'),
]


def normalise_answer(value):
    """Drop the response-form padding from a numeric answer.

    CEMC's Part C answers are integers 0-99 and the paper tells students to
    code a one-digit answer with a leading zero ("07"), so the published key
    prints "04". That zero is an artefact of the bubble sheet; the site's
    answer box has no two-digit constraint and compares answers as exact
    strings, so keeping it would fail anyone who types the obvious "4".
    """
    if value and re.fullmatch(r'0\d+', value):
        return str(int(value))
    return value


def footer(display_name):
    anchor = '#pcf' if display_name != 'Gauss' else ''
    return (
        f'**Full credit to this problem is given to the '
        f'[CEMC](https://cemc.uwaterloo.ca/), you may view all '
        f'{display_name} contests [here](https://www.cemc.uwaterloo.ca/'
        f'contests/past_contests.html{anchor}).**'
    )


def answers_for(year, contest, name):
    """Answer key for one contest, from its HTML solutions.

    Gauss publishes one solutions document covering both grades, 25 answers
    each in grade order; the others have one document per contest.
    """
    if contest.startswith('gauss'):
        path = cemc_html.download(
            year, 'Gauss', CACHE / f'{year}GaussSolution.html', kind='Solution'
        )
        found = [
            m.group('letter') or m.group('number')
            for m in ANSWER.finditer(
                html_to_text(path.read_text(encoding='utf-8', errors='replace'))
            )
        ]
        if len(found) != 50:
            raise ValueError(f'{year} Gauss solutions: {len(found)} answers, expected 50')
        half = found[:25] if contest == 'gauss7' else found[25:]
        return {i + 1: a for i, a in enumerate(half)}

    path = cemc_html.download(
        year, name, CACHE / f'{year}{name}Solution.html', kind='Solution'
    )
    found = [
        m.group('letter') or m.group('number')
        for m in ANSWER.finditer(
            html_to_text(path.read_text(encoding='utf-8', errors='replace'))
        )
    ]
    return {i + 1: a for i, a in enumerate(found[:25])}


def import_contest(year, contest, name, display_name, database, dry_run):
    spec = SPECS[contest]
    prefix = f'{year % 100:02d}'
    crops_dir = build.STATIC_ROOT / contest / str(year) / 'crops'
    html_path = cemc_html.download(year, name, CACHE / f'{year}{name}Contest.html')
    html = html_path.read_text(encoding='utf-8', errors='replace')

    counters = {}

    def saver_for(number):
        def save(data, extension, alt):
            counters[number] = counters.get(number, 0) + 1
            index = counters[number]
            problem_id = f'{prefix}_{contest}_p{number:02d}'
            suffix = '' if index == 1 else str(index)
            filename = f'{problem_id}_fig{suffix}.{extension}'
            if not dry_run:
                crops_dir.mkdir(parents=True, exist_ok=True)
                (crops_dir / filename).write_bytes(data)
            return f'/static/{contest}/{year}/crops/{filename}'

        return save

    problems = cemc_html.parse_problems(html, saver_for)
    try:
        keys = answers_for(year, contest, name)
    except Exception as exc:
        keys = {}
        print(f'      no answer key ({type(exc).__name__}: {str(exc)[:60]})', flush=True)

    rows, written, issues = [], 0, []
    for number, statement, choices in problems:
        problem_id = f'{prefix}_{contest}_p{number:02d}'
        blocks = [statement]
        if choices:
            blocks.append(build.render_choices(choices))
        body = '\n\n'.join(b for b in blocks if b.strip())

        problem_issues = build.check_katex(body)
        if not body.strip():
            problem_issues.append('empty statement')
        if problem_issues:
            issues.append(f'{problem_id}: {"; ".join(problem_issues)}')
            continue

        markdown = '\n\n'.join([body, NOTE, '___', footer(display_name)]) + '\n'
        if not dry_run:
            directory = build.METADATA_ROOT / problem_id
            directory.mkdir(parents=True, exist_ok=True)
            (directory / 'description.md').write_text(markdown, encoding='utf-8')
            (directory / 'description.html').write_text(
                md2html(markdown), encoding='utf-8'
            )
        written += 1

        answer = normalise_answer(keys.get(number))
        exists = database.execute(
            'select 1 from problems where id=?', (problem_id,)
        ).fetchone()
        if not exists:
            rows.append(
                (
                    problem_id,
                    spec.name_template.format(year=year, n=number),
                    spec.points(number),
                    spec.category,
                    answer or '',
                    0 if answer else 1,
                    '',
                    0,
                    1,
                    CONTEST_PROBLEM_NUM,
                    None,
                    0,
                )
            )

    return problems, written, rows, issues, sum(counters.values())


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--year', type=int, default=2026)
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args()

    database = sqlite3.connect(build.REPO_ROOT / 'src' / 'database.db')
    total_rows, total_files, total_images, all_issues = [], 0, 0, []

    for contest, name, display_name in CONTESTS:
        try:
            problems, written, rows, issues, images = import_contest(
                args.year, contest, name, display_name, database, args.dry_run
            )
        except Exception as exc:
            print(
                f'  {args.year} {contest}: FAILED {type(exc).__name__}: {str(exc)[:90]}',
                flush=True,
            )
            continue
        total_rows += rows
        total_files += written
        total_images += images
        all_issues += issues
        print(
            f'  {args.year} {contest}: {len(problems)} parsed, {written} written, '
            f'{images} images, {len(rows)} new rows'
            + (f', {len(issues)} ISSUES' if issues else ''),
            flush=True,
        )

    if not args.dry_run and total_rows:
        database.executemany(
            'insert into problems (id, name, point_value, category, flag, '
            'draft, flag_hint, instanced, contest_problem, '
            'contest_problem_num, private_org, private) '
            'values (?,?,?,?,?,?,?,?,?,?,?,?)',
            total_rows,
        )
        database.commit()

    print(f'\ndescriptions written: {total_files}')
    print(f'images decoded      : {total_images}')
    print(f'rows inserted       : {len(total_rows)}')
    print(f'issues              : {len(all_issues)}')
    for issue in all_issues[:10]:
        print('   ', issue)
    if args.dry_run:
        print('DRY RUN — nothing written')


if __name__ == '__main__':
    main()
