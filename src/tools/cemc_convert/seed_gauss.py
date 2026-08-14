"""Create database rows and metadata for the imported Gauss problems.

Seeds each problem in its image-based form — the same shape the rest of the
CEMC corpus started in — so the site is usable immediately and the normal
converter can transcribe them afterwards without special-casing anything.

Idempotent: existing rows and existing description files are left alone, so a
re-run after a partial failure only fills the gaps.

  python -m cemc_convert.seed_gauss --dry-run
  python -m cemc_convert.seed_gauss
"""

import argparse
import json
import sqlite3
import sys

sys.path.insert(0, str(__import__('pathlib').Path(__file__).resolve().parents[1]))

from aops_import.contests import SPECS
from aops_import.md2html import md2html

from . import build

ANSWERS = build.REPO_ROOT / 'backups' / 'gauss-answers.json'
CONTEST_PROBLEM_NUM = 25  # matches the existing CEMC rows

FOOTER = (
    '**Full credit to this problem is given to the '
    '[CEMC](https://cemc.uwaterloo.ca/), you may view all Gauss contests '
    '[here](https://www.cemc.uwaterloo.ca/contests/past_contests.html).**'
)
NOTE = 'If there are no answer choices shown, enter a numerical answer.'


def description_markdown(problem_id, contest, year):
    image = f'/static/{contest}/{year}/{problem_id}.png'
    return '\n\n'.join([f'<img src="{image}" width="900px">', NOTE, '___', FOOTER]) + '\n'


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args()

    keys = json.loads(ANSWERS.read_text())
    database = sqlite3.connect(build.REPO_ROOT / 'src' / 'database.db')
    existing = {
        row[0]
        for row in database.execute("select id from problems where id like '%_gauss%'")
    }

    created_rows = created_files = skipped = missing_answer = missing_image = 0
    to_insert = []

    for contest in ('gauss7', 'gauss8'):
        spec = SPECS[contest]
        grade = contest[-1]
        for year in range(1998, 2026):
            for number in range(1, 26):
                problem_id = spec.id_template.format(
                    yy=f'{year % 100:02d}', nn=f'{number:02d}'
                )
                image = build.STATIC_ROOT / contest / str(year) / f'{problem_id}.png'
                if not image.exists():
                    missing_image += 1
                    continue

                answer = keys.get(str(year), {}).get(grade, {}).get(str(number))
                if answer is None:
                    # 2025 has no published solutions yet. Import the problem
                    # as a draft rather than inventing an answer: it stays out
                    # of the practice list until a key exists.
                    missing_answer += 1

                directory = build.METADATA_ROOT / problem_id
                markdown = description_markdown(problem_id, contest, year)
                if not (directory / 'description.md').exists():
                    created_files += 1
                    if not args.dry_run:
                        directory.mkdir(parents=True, exist_ok=True)
                        (directory / 'description.md').write_text(
                            markdown, encoding='utf-8'
                        )
                        (directory / 'description.html').write_text(
                            md2html(markdown), encoding='utf-8'
                        )

                if problem_id in existing:
                    skipped += 1
                    continue
                to_insert.append(
                    (
                        problem_id,
                        spec.name_template.format(year=year, n=number),
                        spec.points(number),
                        spec.category,
                        answer or '',
                        0 if answer else 1,  # draft until an answer exists
                        '',
                        0,
                        1,
                        CONTEST_PROBLEM_NUM,
                        None,
                        0,
                    )
                )
                created_rows += 1

    if not args.dry_run and to_insert:
        database.executemany(
            'insert into problems (id, name, point_value, category, flag, '
            'draft, flag_hint, instanced, contest_problem, '
            'contest_problem_num, private_org, private) '
            'values (?,?,?,?,?,?,?,?,?,?,?,?)',
            to_insert,
        )
        database.commit()

    print(f'rows to insert : {created_rows}')
    print(f'description files: {created_files}')
    print(f'already present : {skipped}')
    print(f'no answer (draft): {missing_answer}')
    print(f'image missing   : {missing_image}')
    if args.dry_run:
        print('\nDRY RUN — nothing written')
        for row in to_insert[:3]:
            print('  sample:', row)


if __name__ == '__main__':
    main()
