"""Download the Integration Bee archive into a local cache.

    python fetch_bee.py                  # everything: qualifiers and decks
    python fetch_bee.py --qualifiers     # just the qualifying exams
    python fetch_bee.py --probe          # report what exists, download nothing

Files land in ``cache/`` and are never re-downloaded once present. The archive
is static -- a year's PDFs do not change after they are posted -- which is what
makes an unconditional cache safe, and makes re-running after a failure cheap.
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

# A single MIT homepage, not a CDN. This is politeness, not a rate limit.
WORKERS = 6


def qualifier_path(year, kind, cache_dir=CACHE_DIR):
    return os.path.join(cache_dir, f"qual_{year}_{kind}.pdf")


def main_path(year, round_slug, cache_dir=CACHE_DIR):
    return os.path.join(cache_dir, f"main_{year}_{round_slug}.pdf")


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
            if not payload.startswith(b'%PDF'):
                return 'not a PDF (the host served an error page)'
            # Write via a temp name so an interrupted run cannot leave a
            # truncated PDF that the cache check would later accept.
            temporary = destination + '.part'
            with open(temporary, 'wb') as handle:
                handle.write(payload)
            os.replace(temporary, destination)
            return 'ok'
        except urllib.error.HTTPError as error:
            return f"HTTP {error.code}"
        except (urllib.error.URLError, OSError) as error:
            last_error = str(error)
            if attempt < retries - 1:
                time.sleep(1.5 * (attempt + 1))
    return last_error


def plan(qualifiers=True, main=True, cache_dir=CACHE_DIR):
    """The (url, destination, label) triples this run would fetch."""
    jobs = []
    if qualifiers:
        for year, kind, url in archive.qualifier_documents():
            jobs.append((url, qualifier_path(year, kind, cache_dir), f"{year} {kind}"))
    if main:
        for year, round_slug, url in archive.main_documents():
            jobs.append(
                (url, main_path(year, round_slug, cache_dir), f"{year} {round_slug}")
            )
    return jobs


def fetch(jobs, workers=WORKERS):
    """Download each job. Returns (results, failures)."""
    with ThreadPoolExecutor(max_workers=workers) as pool:
        outcomes = list(pool.map(lambda job: download(job[0], job[1]), jobs))
    results = [(label, outcome) for (_, _, label), outcome in zip(jobs, outcomes)]
    failures = [
        (label, outcome) for label, outcome in results if outcome not in ('ok', 'cached')
    ]
    return results, failures


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--qualifiers', action='store_true', help='qualifying exams only')
    parser.add_argument('--main', action='store_true', help='main-competition decks only')
    parser.add_argument(
        '--probe',
        action='store_true',
        help='report which URLs exist without downloading; use this to check '
        'whether a new year has been posted',
    )
    parser.add_argument('--cache-dir', default=CACHE_DIR)
    args = parser.parse_args(argv)

    want_qualifiers = args.qualifiers or not args.main
    want_main = args.main or not args.qualifiers
    os.makedirs(args.cache_dir, exist_ok=True)
    jobs = plan(want_qualifiers, want_main, args.cache_dir)

    if args.probe:
        for url, _, label in jobs:
            request = urllib.request.Request(
                url, method='HEAD', headers={'User-Agent': archive.BROWSER_UA}
            )
            try:
                with urllib.request.urlopen(request, timeout=30) as response:
                    print(f"  {response.status}  {label}")
            except urllib.error.HTTPError as error:
                print(f"  {error.code}  {label}")
        return 0

    results, failures = fetch(jobs)
    fresh = sum(1 for _, outcome in results if outcome == 'ok')
    cached = sum(1 for _, outcome in results if outcome == 'cached')
    print(f"{len(results)} documents: {fresh} downloaded, {cached} already cached")
    for label, outcome in failures:
        print(f"  FAILED {label}: {outcome}")
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
