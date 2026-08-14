"""Re-transcribe individual problems the audit rejected, in place.

A defect rate near zero still leaves a handful of problems across a thousand,
and re-running a whole round to fix one of them wastes the other thirty-five.
This takes a list of problem ids, re-transcribes exactly those, and patches
their manifests -- so the fix costs a few cents and the audit can be re-run
immediately.

    python repair.py 25_hmmt_nov_team_p04 24_hmmt_nov_gen_p08
    python repair.py --from-scan report.json      # everything the audit flagged
"""

import argparse
import glob
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import split  # noqa: E402
import transcribe  # noqa: E402

PROBLEM_ID = re.compile(
    r'^(?P<yy>\d{2})_hmmt_(?P<season>nov|feb)_(?P<round>[a-z0-9]+)'
    r'_p(?P<num>\d{2})$'
)


def parse_problem_id(problem_id):
    match = PROBLEM_ID.match(problem_id)
    if not match:
        raise ValueError(f"not an HMMT problem id: {problem_id}")
    year = int(match.group('yy'))
    year += 1900 if year >= 90 else 2000
    return year, match.group('season'), match.group('round'), int(match.group('num'))


def manifest_path(manifest_dir, year, season, round_slug):
    return os.path.join(manifest_dir, f"{year % 100:02d}_hmmt_{season}_{round_slug}.json")


def repair(client, problem_id, manifest_dir, cache_dir, workdir, effort='high'):
    """Re-transcribe one problem and write it back. Returns a status string."""
    year, season, round_slug, number = parse_problem_id(problem_id)
    path = manifest_path(manifest_dir, year, season, round_slug)
    if not os.path.exists(path):
        return f"no manifest at {path}"
    with open(path, encoding='utf-8') as handle:
        manifest = json.load(handle)

    pdf = os.path.join(cache_dir, f"{year}_{season}_{round_slug}_problems.pdf")
    identifier = f"{year % 100:02d}_hmmt_{season}_{round_slug}_p{{nn}}"
    written, _ = split.split_round(
        pdf, os.path.join(workdir, f"{year}_{season}_{round_slug}"), identifier
    )
    images = {index: entry[1] for index, entry in enumerate(written, start=1)}
    if number not in images:
        return f"problem {number} not found in the split"

    result, usage = transcribe.transcribe_statement(client, images[number], effort)
    statement, _count = transcribe.place_figures(
        result['md'], images[number], problem_id, year, season, round_slug
    )

    for problem in manifest['problems']:
        if problem['num'] == number:
            before = problem['md']
            problem['md'] = statement
            problem['figure_kind'] = result['figure_kind']
            break
    else:
        return f"problem {number} is not in the manifest (it may be held back)"

    manifest.setdefault('repaired', []).append(problem_id)
    with open(path, 'w', encoding='utf-8') as handle:
        json.dump(manifest, handle, indent=1, ensure_ascii=False)
        handle.write('\n')
    changed = 'changed' if before != statement else 'UNCHANGED'
    return f"{changed}  ({usage.input_tokens} in / {usage.output_tokens} out)"


def ids_from_scan(report_path):
    """Every problem id the audit report flagged, deduplicated."""
    with open(report_path, encoding='utf-8') as handle:
        report = json.load(handle)
    found = []
    for entry in report.get('invented') or []:
        found.append(entry[0])
    for entry in report.get('katex') or []:
        found.append(str(entry['id']).replace(' [answer]', ''))
    for entry in report.get('italics') or []:
        found.append(entry[0])
    ordered = []
    for problem_id in found:
        if problem_id not in ordered and PROBLEM_ID.match(problem_id):
            ordered.append(problem_id)
    return ordered


def main(argv=None):
    here = os.path.dirname(os.path.abspath(__file__))
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('problem_ids', nargs='*')
    parser.add_argument('--from-scan')
    parser.add_argument('--manifests', default=os.path.join(here, 'manifests'))
    parser.add_argument('--cache', default=os.path.join(here, 'cache'))
    parser.add_argument('--workdir', default=os.path.join(here, 'pages'))
    parser.add_argument('--effort', default='high')
    args = parser.parse_args(argv)

    targets = list(args.problem_ids)
    if args.from_scan:
        targets += [i for i in ids_from_scan(args.from_scan) if i not in targets]
    if not targets:
        print('nothing to repair')
        return 0

    import anthropic

    client = anthropic.Anthropic(api_key=transcribe.load_api_key())
    for problem_id in targets:
        try:
            status = repair(
                client, problem_id, args.manifests, args.cache, args.workdir, args.effort
            )
        except Exception as error:  # noqa: BLE001 - reported, batch continues
            status = f"FAILED ({type(error).__name__}: {error})"
        print(f"{problem_id}: {status}")
    return 0


if __name__ == '__main__':
    sys.exit(main())
