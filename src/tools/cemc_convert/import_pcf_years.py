"""Add Pascal/Cayley/Fermat years that postdate the original TopsOJ import.

The existing corpus stops at 2023 because that is when it was scraped, not
because CEMC stopped publishing. This fetches the later papers, splits them,
extracts their keys, and seeds rows in the same shape as the rest of the
corpus so the normal converter can transcribe them.

From 2024 these contests changed: questions 1-20 stay multiple choice and
21-25 became numeric-answer, so those rows carry a number in `flag` rather
than a letter. The site already supports that -- it is what the "enter a
numerical answer" note in every CEMC description is for.

  python -m cemc_convert.import_pcf_years --years 2024 2025 --dry-run
"""

import argparse
import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from aops_import.contests import SPECS
from aops_import.md2html import md2html

from . import build, cemc_pdf, pcf_answers

PDF_CACHE = build.REPO_ROOT / 'backups' / 'cemc-pdfs'
KEYS_OUT = build.REPO_ROOT / 'backups' / 'pcf-late-answers.json'
CONTESTS = {'pascal': 'Pascal', 'cayley': 'Cayley', 'fermat': 'Fermat'}
CONTEST_PROBLEM_NUM = 25

NOTE = 'If there are no answer choices shown, enter a numerical answer.'


def footer(display_name):
    return (
        f'**Full credit to this problem is given to the '
        f'[CEMC](https://cemc.uwaterloo.ca/), you may view all '
        f'{display_name} contests [here](https://www.cemc.uwaterloo.ca/'
        f'contests/past_contests.html#pcf).**'
    )


def description_markdown(problem_id, contest, year, display_name):
    image = f'/static/{contest}/{year}/{problem_id}.png'
    return (
        '\n\n'.join(
            [
                f'<img src="{image}" width="900px">',
                NOTE,
                '___',
                footer(display_name),
            ]
        )
        + '\n'
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--years', nargs='+', type=int, default=[2024, 2025])
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args()

    database = sqlite3.connect(build.REPO_ROOT / 'src' / 'database.db')
    existing = {r[0] for r in database.execute('select id from problems')}
    all_keys, to_insert = {}, []
    images = files = no_answer = 0

    for year in args.years:
        for contest, display_name in CONTESTS.items():
            spec = SPECS[contest]
            prefix = f'{year % 100:02d}'
            image_dir = build.STATIC_ROOT / contest / str(year)

            try:
                written, warning = cemc_pdf.fetch_and_split(
                    year,
                    display_name,
                    PDF_CACHE,
                    image_dir,
                    id_template=f'{prefix}_{contest}_p{{nn}}',
                )
                images += len(written)
                print(
                    f'  {year} {contest}: {len(written)} images'
                    + (f'  WARNING {warning}' if warning else ''),
                    flush=True,
                )
            except Exception as exc:
                print(f'  {year} {contest}: SPLIT FAILED {exc}', flush=True)
                continue

            try:
                keys = pcf_answers.fetch(year, display_name, PDF_CACHE)
                issues = pcf_answers.validate(keys)
                if issues:
                    print(f'      key issues: {issues}', flush=True)
            except Exception as exc:
                keys = {}
                print(f'      no solutions published ({type(exc).__name__})', flush=True)
            all_keys[f'{year}-{contest}'] = keys

            for number in range(1, 26):
                problem_id = f'{prefix}_{contest}_p{number:02d}'
                if not (image_dir / f'{problem_id}.png').exists():
                    continue
                answer = keys.get(number)
                if answer is None:
                    no_answer += 1

                directory = build.METADATA_ROOT / problem_id
                markdown = description_markdown(problem_id, contest, year, display_name)
                if not (directory / 'description.md').exists():
                    files += 1
                    if not args.dry_run:
                        directory.mkdir(parents=True, exist_ok=True)
                        (directory / 'description.md').write_text(
                            markdown, encoding='utf-8'
                        )
                        (directory / 'description.html').write_text(
                            md2html(markdown), encoding='utf-8'
                        )

                if problem_id in existing:
                    continue
                to_insert.append(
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

    if not args.dry_run:
        if to_insert:
            database.executemany(
                'insert into problems (id, name, point_value, category, flag, '
                'draft, flag_hint, instanced, contest_problem, '
                'contest_problem_num, private_org, private) '
                'values (?,?,?,?,?,?,?,?,?,?,?,?)',
                to_insert,
            )
            database.commit()
        KEYS_OUT.write_text(json.dumps(all_keys, indent=1))

    print(f'\nimages split : {images}')
    print(f'rows to insert: {len(to_insert)}')
    print(f'description files: {files}')
    print(f'no answer (draft): {no_answer}')
    if args.dry_run:
        print('DRY RUN — nothing written')
        for row in to_insert[:3]:
            print('  sample:', row)
        for row in to_insert[-2:]:
            print('  sample:', row)


if __name__ == '__main__':
    main()
