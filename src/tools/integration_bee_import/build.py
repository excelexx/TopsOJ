"""Turn transcribed documents into import manifests.

    python build.py                 # write manifests/ from raw/
    python build.py --summary       # just report what would be written

``transcribe.py`` writes one record per source document, because that is the
unit that gets read. The importer wants one manifest per (contest, year),
which is not the same thing in either direction:

* A round can span more than one document. The Lightning Round's integrals are
  printed inside the quarterfinal and finals decks, so a year's Lightning
  Round is assembled from two files.
* A document can hold more than one round. The same two decks each contain
  their own bracket problems alongside those Lightning integrals.

So this regroups by (year, round) and renumbers each group from 1. The
numbering follows the order the tournament ran -- decks in ``MAIN_ROUNDS``
order, and within a deck the order the slides are printed in, which is the
order ``split.py`` returns. That means a problem's number on this site is its
position in its round, not the number printed on its slide: the decks number
each matchup from 1, so four quarterfinal matchups all print a "Problem 1".
The printed label is kept in the manifest so the two can still be lined up.
"""

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import archive  # noqa: E402
from aops_import import contests  # noqa: E402

RAW_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'raw')
MANIFEST_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'manifests')

# split.py's round keys -> the contests.py spec key for that round.
SPEC_KEYS = {
    'qualifier': 'intbee_qual',
    'regular': 'intbee_regular',
    'quarterfinal': 'intbee_quarterfinal',
    'semifinal': 'intbee_semifinal',
    'finals': 'intbee_finals',
    'lightning': 'intbee_lightning',
}

# Where a document sits in the tournament, for ordering rounds that span
# several documents. The qualifier comes first because it is what the rest of
# the tournament is selected from.
_DOCUMENT_ORDER = ('qualifier',) + archive.MAIN_ROUNDS


def load_records(raw_dir=RAW_DIR):
    records = []
    for name in sorted(os.listdir(raw_dir)):
        if not name.endswith('.json'):
            continue
        with open(os.path.join(raw_dir, name), encoding='utf-8') as handle:
            records.append(json.load(handle))
    return records


def group(records):
    """Regroup transcribed documents into {(year, spec_key): [problems]}."""
    grouped = {}
    for record in records:
        try:
            document_rank = _DOCUMENT_ORDER.index(record['round_slug'])
        except ValueError:
            document_rank = len(_DOCUMENT_ORDER)
        for problem in record['problems']:
            key = (record['year'], SPEC_KEYS[problem['round']])
            grouped.setdefault(key, []).append(
                {
                    **problem,
                    'source_pdf': record['pdf'],
                    'sort': (document_rank, problem['position']),
                }
            )
    for problems in grouped.values():
        problems.sort(key=lambda item: item['sort'])
    return grouped


def build_manifest(year, spec_key, problems):
    """One manifest, numbered 1..N in tournament order."""
    warnings = []
    entries = []
    for number, problem in enumerate(problems, start=1):
        if not problem['md']:
            warnings.append(f"problem {number} ({problem['label']}): empty statement")
        if not problem['answer']:
            warnings.append(f"problem {number} ({problem['label']}): no answer")
        entries.append(
            {
                'num': number,
                'md': problem['md'],
                'answer': problem['answer'],
                # Kept so a problem on the site can be traced back to the
                # slide it came from; the importer ignores extra keys.
                'printed_label': problem['label'],
                'printed_num': problem['printed_num'],
                'source_pdf': problem['source_pdf'],
            }
        )
    return {
        'contest_key': spec_key,
        'year': year,
        'category': contests.SPECS[spec_key].category,
        'problems': entries,
        'warnings': warnings,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--raw-dir', default=RAW_DIR)
    parser.add_argument('--out', default=MANIFEST_DIR)
    parser.add_argument(
        '--summary', action='store_true', help='report the plan without writing'
    )
    args = parser.parse_args(argv)

    grouped = group(load_records(args.raw_dir))
    if not args.summary:
        os.makedirs(args.out, exist_ok=True)

    total, missing = 0, 0
    for (year, spec_key), problems in sorted(grouped.items()):
        manifest = build_manifest(year, spec_key, problems)
        total += len(manifest['problems'])
        missing += sum(1 for entry in manifest['problems'] if not entry['answer'])
        name = f"{year % 100:02d}_{spec_key}.json"
        print(
            f"{name:28s} {len(manifest['problems']):3d} problems"
            + (
                f"  ({len(manifest['warnings'])} warnings)"
                if manifest['warnings']
                else ""
            )
        )
        for warning in manifest['warnings']:
            print(f"    {warning}")
        if not args.summary:
            with open(os.path.join(args.out, name), 'w', encoding='utf-8') as handle:
                json.dump(manifest, handle, ensure_ascii=False, indent=1)

    print(
        f"\n{len(grouped)} manifests, {total} problems, "
        f"{missing} of them without an answer"
    )
    return 0


if __name__ == '__main__':
    sys.exit(main())
