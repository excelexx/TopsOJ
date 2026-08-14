"""Acquire the Gauss contests: download PDFs, split them into problem images.

Writes images to data/static/gauss7|gauss8/<year>/ using the same id scheme as
the existing corpus ({yy}_{contest}_p{nn}), so everything downstream — figure
detection, transcription, metadata — works unchanged.

  python -m cemc_convert.import_gauss --from 1998 --to 2025
"""

import argparse
import json
import sys

from . import build, cemc_pdf

PDF_CACHE = build.REPO_ROOT / 'backups' / 'cemc-pdfs'
REPORT = build.REPO_ROOT / 'backups' / 'gauss-import-report.json'
GRADES = {'gauss7': 'Gauss7', 'gauss8': 'Gauss8'}


def year_prefix(year):
    return f'{year % 100:02d}'


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--from', dest='start', type=int, default=1998)
    parser.add_argument('--to', dest='end', type=int, default=2025)
    args = parser.parse_args()

    report = {}
    total = 0
    for year in range(args.start, args.end + 1):
        for contest, document_name in GRADES.items():
            key = f'{year}-{contest}'
            image_dir = build.STATIC_ROOT / contest / str(year)
            template = f'{year_prefix(year)}_{contest}_p{{nn}}'
            try:
                written, warning = cemc_pdf.fetch_and_split(
                    year, document_name, PDF_CACHE, image_dir, template
                )
                report[key] = {'count': len(written), 'warning': warning}
                total += len(written)
                flag = f'  WARNING {warning}' if warning else ''
                print(f'  {year} {contest}: {len(written)}{flag}', flush=True)
            except Exception as exc:
                report[key] = {'count': 0, 'error': f'{type(exc).__name__}: {exc}'[:200]}
                print(f'  {year} {contest}: ERROR {exc}', flush=True)
            REPORT.parent.mkdir(parents=True, exist_ok=True)
            REPORT.write_text(json.dumps(report, indent=1))

    problems = sum(v.get('count', 0) for v in report.values())
    problems_bad = [k for k, v in report.items() if v.get('error') or v.get('warning')]
    print(f'\ntotal problem images: {problems}')
    print(f'contests with issues: {len(problems_bad)} {problems_bad}')
    print(f'report -> {REPORT}')


if __name__ == '__main__':
    main()
