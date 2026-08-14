"""Download AoPS wiki problem pages so they don't have to be saved by hand.

    python fetch_aops.py "2025 AMC 10A" "2025 AIME I" -o pages/
    python fetch_aops.py --missing -o pages/            # everything the site lacks
    python fetch_aops.py --missing -o pages/ --parse    # ... and parse each one

Pages are fetched through the wiki's own API (``action=parse``), which returns
the same rendered HTML a browser gets, with the image ``src`` attributes left
absolute -- exactly what ``parse_aops.py`` expects from a manual "HTML Only"
save. ``--parse`` chains straight into it.

Run this on a normal machine. The wiki sits behind Cloudflare and returns 403
to our server, so a download there fails no matter what; the script says so and
points at the manual save rather than trying to work around it.

It asks for a handful of public pages with a delay between them. Keep it that
way -- there is no reason to hit the wiki harder than a person reading it.
"""

import argparse
import gzip
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import contests  # noqa: E402

API = 'https://artofproblemsolving.com/wiki/api.php'
PAGE = 'https://artofproblemsolving.com/wiki/index.php/'
WIKI_URL = 'https://artofproblemsolving.com/wiki/index.php/'
CDX = 'http://web.archive.org/cdx/search/cdx'
WAYBACK = 'https://web.archive.org/web/{stamp}id_/{url}'
BROWSER_UA = (
    'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 '
    '(KHTML, like Gecko) Chrome/122.0 Safari/537.36'
)


class Blocked(Exception):
    """The wiki refused the request (Cloudflare, usually)."""


class NotFound(Exception):
    """The page does not exist -- normally a contest that hasn't happened yet."""


def _decode(raw):
    """Decompress if needed.

    The archive's ``id_`` mode replays the bytes the origin server sent, so a
    page stored gzipped comes back gzipped with no ``Content-Encoding`` for
    urllib to act on.
    """
    if raw[:2] == b'\x1f\x8b':
        raw = gzip.decompress(raw)
    elif raw[:1] == b'\x78':  # zlib
        try:
            raw = zlib.decompress(raw)
        except zlib.error:
            pass
    return raw.decode('utf-8', errors='replace')


def _request(url, user_agent, timeout=45):
    request = urllib.request.Request(
        url,
        headers={
            'User-Agent': user_agent,
            'Accept': 'text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8',
            'Accept-Language': 'en-US,en;q=0.9',
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return _decode(response.read())
    except urllib.error.HTTPError as error:
        if error.code in (403, 429, 503):
            raise Blocked(f"HTTP {error.code}") from error
        if error.code == 404:
            raise NotFound("HTTP 404") from error
        raise


def count_problems(markup):
    """How many problems on the page actually have a statement.

    Counting headings is not enough: AoPS creates the section skeleton as soon
    as a contest is announced, so an archived copy can have all 25 ``Problem N``
    headings and nothing between them. Statements are extracted with the real
    parser, which is what the import ultimately depends on.
    """
    import parse_aops

    try:
        problems = parse_aops.parse_problems(
            parse_aops.parse_html(markup), parse_aops.ImageFetcher(enabled=False)
        )
    except Exception:
        return 0
    return sum(1 for problem in problems if problem['md'].strip())


def wayback_captures(title, user_agent, limit=12):
    """Capture timestamps for a wiki page, newest first."""
    query = urllib.parse.urlencode(
        {
            'url': WIKI_URL + title,
            'output': 'json',
            'filter': 'statuscode:200',
            'limit': str(-limit),
        }
    )
    for attempt in range(3):
        try:
            rows = json.loads(_request(f"{CDX}?{query}", user_agent) or '[]')
            return [row[1] for row in rows[1:]][::-1]
        except Exception:
            time.sleep(3 * (attempt + 1))
    return []


def fetch_via_wayback(title, user_agent, expected=1, delay=2.0):
    """Newest archived capture that actually holds the problems.

    Captures taken before a contest was published are stubs, so walk back until
    one has the expected number of ``Problem N`` sections.
    """
    best = None
    for stamp in wayback_captures(title, user_agent):
        try:
            markup = _request(
                WAYBACK.format(stamp=stamp, url=WIKI_URL + title), user_agent
            )
        except Exception:
            time.sleep(delay)
            continue
        found = count_problems(markup)
        if best is None or found > best[1]:
            best = (markup, found, stamp)
        if found >= expected:
            return best
        time.sleep(delay)
    if best is None:
        raise NotFound(f"no usable capture for {title}")
    return best


def fetch_page(title, user_agent=BROWSER_UA, retries=2):
    """Return the rendered HTML for a wiki page title.

    Tries the API first (a clean, self-contained fragment) and falls back to
    the ordinary page URL, which is what a browser save produces.
    """
    query = urllib.parse.urlencode(
        {
            'action': 'parse',
            'page': title,
            'prop': 'text',
            'format': 'json',
            'formatversion': '2',
        }
    )
    last_error = None
    for attempt in range(retries + 1):
        try:
            payload = json.loads(_request(f"{API}?{query}", user_agent))
            if 'error' in payload:
                code = payload['error'].get('code', '')
                if code in ('missingtitle', 'nosuchpageid'):
                    raise NotFound(payload['error'].get('info', code))
                raise RuntimeError(payload['error'].get('info', code))
            text = payload['parse']['text']
            if isinstance(text, dict):  # formatversion=1 shape
                text = text['*']
            return (
                f"<!DOCTYPE html><html><head><meta charset=\"utf-8\">"
                f"<title>{title.replace('_', ' ')} - AoPS Wiki</title></head>"
                f"<body>{text}</body></html>"
            )
        except (Blocked, NotFound):
            raise
        except Exception as error:  # transient: JSON/network/shape
            last_error = error
            if attempt < retries:
                time.sleep(2 * (attempt + 1))

    # API unavailable but not blocked -- try the human-facing URL.
    try:
        return _request(PAGE + urllib.parse.quote(title), user_agent)
    except (Blocked, NotFound):
        raise
    except Exception as error:
        raise RuntimeError(f"{error} (API error was: {last_error})") from error


def missing_contests(database_path, through_year):
    """Years each series is missing, by comparing ids already in the database."""
    import sqlite3

    connection = sqlite3.connect(database_path)
    try:
        rows = connection.execute(
            "SELECT category, substr(id, 1, 2) FROM problems "
            "WHERE contest_problem=1 GROUP BY 1, 2"
        ).fetchall()
    finally:
        connection.close()

    present = {}
    for category, prefix in rows:
        if not prefix.isdigit():
            continue
        year = 1900 + int(prefix) if int(prefix) >= 83 else 2000 + int(prefix)
        present.setdefault(category, set()).add(year)

    wanted = []
    for spec in contests.SPECS.values():
        years = present.get(spec.category)
        if not years:
            continue  # series we have nothing of: needs a deliberate first import
        for year in range(max(years) + 1, through_year + 1):
            wanted.append((spec, year))
    return sorted(wanted, key=lambda pair: (pair[1], pair[0].key))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument(
        'contest', nargs='*', help='contests to fetch, e.g. "2025 AMC 10A"'
    )
    parser.add_argument(
        '-o', '--out', default='aops_pages', help='directory for the downloaded pages'
    )
    parser.add_argument(
        '--missing',
        action='store_true',
        help='fetch every year the site does not have yet',
    )
    parser.add_argument(
        '--through',
        type=int,
        default=None,
        help='last year to consider for --missing (default: this year)',
    )
    parser.add_argument(
        '--parse', action='store_true', help='run parse_aops.py on each downloaded page'
    )
    parser.add_argument(
        '--delay', type=float, default=2.0, help='seconds between requests (default: 2)'
    )
    parser.add_argument(
        '--force',
        action='store_true',
        help='re-download pages already in the output directory',
    )
    parser.add_argument(
        '--no-wayback',
        action='store_true',
        help='do not fall back to the Wayback Machine',
    )
    parser.add_argument(
        '--wayback-only',
        action='store_true',
        help='skip the wiki and read archived captures directly '
        '(what the server has to do -- the wiki 403s it)',
    )
    parser.add_argument('--user-agent', default=BROWSER_UA)
    parser.add_argument(
        '--database',
        default=os.path.join(
            os.path.dirname(os.path.abspath(__file__)), '..', '..', 'database.db'
        ),
    )
    args = parser.parse_args(argv)

    targets = []
    for text in args.contest:
        spec, year = contests.resolve(text)
        targets.append((spec, year))
    if args.missing:
        through = args.through or time.localtime().tm_year
        targets.extend(missing_contests(args.database, through))
    if not targets:
        parser.error('name at least one contest, or pass --missing')

    os.makedirs(args.out, exist_ok=True)
    downloaded, skipped, failed = [], [], []
    first = True
    for spec, year in targets:
        title = spec.wiki_title(year)
        if title is None:
            skipped.append(
                f"{spec.category} {year}: not on the AoPS wiki "
                f"(CEMC publishes it as a PDF)"
            )
            continue
        path = os.path.join(args.out, f"{title}.html")
        if os.path.exists(path) and not args.force:
            skipped.append(f"{title}: already downloaded")
            downloaded.append((spec, year, path))
            continue
        if not first:
            time.sleep(args.delay)
        first = False
        markup = None
        if not args.wayback_only:
            try:
                markup = fetch_page(title, args.user_agent)
            except Blocked as error:
                if args.no_wayback:
                    print(f"  {title}: blocked ({error})")
                    failed.append(title)
                    print(
                        "\nThe wiki is refusing this connection. Run this from a "
                        "normal machine (not\nthe server), use the archive "
                        "fallback, or save the pages by hand -- see\nREADME.md. "
                        "Do not try to work around the block."
                    )
                    break
                print(f"  {title}: wiki blocked ({error}), trying the archive")
            except NotFound:
                skipped.append(f"{title}: no such page (contest not published yet?)")
                continue
            except Exception as error:
                print(f"  {title}: {error}; trying the archive")

        if markup is None:
            try:
                markup, found, stamp = fetch_via_wayback(
                    title, args.user_agent, spec.count_for(year), args.delay
                )
            except NotFound as error:
                skipped.append(f"{title}: {error}")
                continue
            except Exception as error:
                print(f"  {title}: archive failed ({error})")
                failed.append(title)
                continue
            if found < spec.count_for(year):
                print(
                    f"  {title}: archive copy has only {found}/{spec.count_for(year)} "
                    f"problems (capture {stamp}) -- needs a manual save"
                )
                failed.append(title)
                continue
            print(f"  {title}: from archive capture {stamp}")
        with open(path, 'w', encoding='utf-8') as handle:
            handle.write(markup)
        print(f"  {title} -> {path}")
        downloaded.append((spec, year, path))

    for note in skipped:
        print(f"  skipped {note}")

    if args.parse and downloaded:
        import parse_aops

        print()
        for spec, year, path in downloaded:
            manifest = os.path.join(args.out, f"{year % 100:02d}_{spec.key}.json")
            try:
                parse_aops.main(
                    [path, '-o', manifest, '--contest', f"{year} {spec.category}"]
                )
            except SystemExit as exit_code:  # parse_aops.main errors out per page
                print(f"  {path}: parse failed ({exit_code})")

    print(f"\n{len(downloaded)} page(s) available, {len(failed)} failed")
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
