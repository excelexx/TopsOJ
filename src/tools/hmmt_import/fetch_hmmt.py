"""Download HMMT problem and solution PDFs into a local cache.

    python fetch_hmmt.py --season nov                 # every November round
    python fetch_hmmt.py --season feb --from 2015     # February, 2015 onward
    python fetch_hmmt.py --refresh-inventory          # re-scan hmmt.org first

Files land in ``cache/<year>_<season>_<round>_<kind>.pdf`` and are never
re-downloaded once present, so re-running after a failure is cheap. The
archive is static -- a tournament's PDFs do not change after it is posted --
which is what makes an unconditional cache safe here.
"""

import argparse
import os
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import archive  # noqa: E402

CACHE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'cache')

# The bucket is a plain static host; this is politeness, not a requirement.
WORKERS = 8


def cache_path(year, season, round_slug, kind, cache_dir=CACHE_DIR):
    return os.path.join(cache_dir, f"{year}_{season}_{round_slug}_{kind}.pdf")


def download(url, destination, retries=3, timeout=60):
    """Fetch one PDF, returning 'cached', 'ok', or an error string."""
    if os.path.exists(destination) and os.path.getsize(destination) > 1024:
        return 'cached'
    last_error = 'unknown error'
    for attempt in range(retries):
        try:
            request = urllib.request.Request(
                url, headers={'User-Agent': archive.BROWSER_UA}
            )
            with urllib.request.urlopen(request, timeout=timeout) as response:
                payload = response.read()
            if len(payload) < 1024:
                return f"suspiciously small ({len(payload)} bytes)"
            # Write via a temp name so an interrupted run cannot leave a
            # truncated PDF that the cache check would later accept.
            temporary = destination + '.part'
            with open(temporary, 'wb') as handle:
                handle.write(payload)
            os.replace(temporary, destination)
            return 'ok'
        except (urllib.error.URLError, urllib.error.HTTPError, OSError) as error:
            last_error = str(error)
            if attempt < retries - 1:
                time.sleep(1.5 * (attempt + 1))
    return last_error


def fetch(rounds, cache_dir=CACHE_DIR, workers=WORKERS, kinds=('problems', 'solutions')):
    """Download both PDFs for each round. Returns (results, failures)."""
    os.makedirs(cache_dir, exist_ok=True)
    jobs = []
    for year, season, round_slug in rounds:
        for kind in kinds:
            url = (
                archive.problems_url(year, season, round_slug)
                if kind == 'problems'
                else archive.solutions_url(year, season, round_slug)
            )
            jobs.append(
                (
                    year,
                    season,
                    round_slug,
                    kind,
                    url,
                    cache_path(year, season, round_slug, kind, cache_dir),
                )
            )

    results = {}
    with ThreadPoolExecutor(workers) as pool:
        outcomes = pool.map(lambda job: download(job[4], job[5]), jobs)
        for job, outcome in zip(jobs, outcomes):
            results[(job[0], job[1], job[2], job[3])] = outcome
    failures = {
        key: value for key, value in results.items() if value not in ('ok', 'cached')
    }
    return results, failures


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument(
        '--season', choices=('nov', 'feb'), help='limit to one tournament (default: both)'
    )
    parser.add_argument('--from', dest='first_year', type=int)
    parser.add_argument('--to', dest='last_year', type=int)
    parser.add_argument('--cache-dir', default=CACHE_DIR)
    parser.add_argument(
        '--all-rounds',
        action='store_true',
        help='include proof rounds that cannot be graded',
    )
    parser.add_argument(
        '--refresh-inventory',
        action='store_true',
        help='re-scan hmmt.org for new tournaments first',
    )
    args = parser.parse_args(argv)

    if args.refresh_inventory:
        print('scanning hmmt.org for tournaments...')
        found = archive.discover()
        archive.write_inventory(found)
        print(f"  inventory now lists {len(found)} rounds")

    selected = archive.rounds(
        season=args.season,
        first_year=args.first_year,
        last_year=args.last_year,
        gradeable_only=not args.all_rounds,
    )
    if not selected:
        print('no rounds matched')
        return 1

    years = [year for year, _, _ in selected]
    print(
        f"{len(selected)} rounds ({min(years)}-{max(years)}), "
        f"{len(selected) * 2} PDFs -> {args.cache_dir}"
    )
    results, failures = fetch(selected, cache_dir=args.cache_dir)

    downloaded = sum(1 for value in results.values() if value == 'ok')
    cached = sum(1 for value in results.values() if value == 'cached')
    print(f"downloaded {downloaded}, already cached {cached}, failed {len(failures)}")
    for key, value in sorted(failures.items()):
        print(f"  FAILED {key[0]} {key[1]} {key[2]} {key[3]}: {value}")

    skipped = [
        entry
        for entry in archive.rounds(
            season=args.season,
            first_year=args.first_year,
            last_year=args.last_year,
            gradeable_only=False,
        )
        if entry not in selected
    ]
    if skipped and not args.all_rounds:
        print(f"\nskipped {len(skipped)} ungradeable rounds:")
        for season, round_slug in sorted({(entry[1], entry[2]) for entry in skipped}):
            print(
                f"  {archive.round_name(season, round_slug)}: "
                f"{archive.SKIPPED_ROUNDS[(season, round_slug)]}"
            )
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
