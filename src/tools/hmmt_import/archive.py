"""The HMMT archive, as a table of rounds and the URLs that hold them.

Every tournament HMMT has ever run is published as a pair of PDFs on a
predictable path::

    https://hmmt-archive.s3.amazonaws.com/tournaments/2022/feb/algnt/problems.pdf
    https://hmmt-archive.s3.amazonaws.com/tournaments/2022/feb/algnt/solutions.pdf

So the archive can be walked without scraping anything, provided you know
which (year, season, round) triples exist. ``ROUNDS`` below is that list,
measured by walking the index pages rather than guessed -- HMMT renamed and
merged rounds repeatedly (February ran six two-subject rounds in 2011 alone),
and the gaps are real. ``discover()` re-derives it from the live site when a
new tournament is added.

The bucket itself refuses ListObjects, which is why the index pages are the
enumeration path.
"""

import json
import os
import re
import urllib.request

S3_ROOT = 'https://hmmt-archive.s3.amazonaws.com/tournaments'
INDEX_URL = 'https://www.hmmt.org/www/archive/problems'
ARCHIVE_PAGE = 'https://www.hmmt.org/www/archive/{id}'

# www.hmmt.org sits behind Cloudflare and answers 403 to a default urllib
# User-Agent. The S3 bucket needs no such header.
BROWSER_UA = (
    'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 '
    '(KHTML, like Gecko) Chrome/122.0 Safari/537.36'
)

INVENTORY_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), 'inventory.json'
)

# Rounds that cannot become auto-graded problems, and why. Keeping the reason
# next to the exclusion stops someone "fixing" the gap later.
SKIPPED_ROUNDS = {
    ('feb', 'team'): 'proof round from 2013 on -- "Determine, with proof"',
    ('feb', 'oral'): 'presented aloud to judges; no written answer key',
    ('feb', 'pow'): 'proof-based Problem of the Week',
    ('feb', 'team1'): 'proof-based half of the split team round',
    ('feb', 'team2'): 'proof-based half of the split team round',
}

# The Invitational (HMIC) is proof-based and lives at a different path shape
# (tournaments/<year>/hmic/) with no round segment.
SKIPPED_SEASONS = ('hmic',)

# Rounds that are the exception to their own series. November's Team round is
# short-answer in every year but its first, where it is an investigation asking
# students to "Explain why", "Show that" and "Prove that" -- no gradeable
# answer exists, so transcribing it would spend money to produce nothing.
SKIPPED_YEARS = {
    (2008, 'nov', 'team'): 'proof-based investigation, unlike later years',
}

# Human names for the round slugs, used to build categories and problem names.
ROUND_NAMES = {
    'gen': 'General',
    'gen1': 'General 1',
    'gen2': 'General 2',
    'thm': 'Theme',
    'team': 'Team',
    'guts': 'Guts',
    'alg': 'Algebra',
    'algnt': 'Algebra and Number Theory',
    'comb': 'Combinatorics',
    'geo': 'Geometry',
    'calc': 'Calculus',
    'adv': 'Advanced Topics',
    'algcalc': 'Algebra and Calculus',
    'algcomb': 'Algebra and Combinatorics',
    'alggeo': 'Algebra and Geometry',
    'calccomb': 'Calculus and Combinatorics',
    'calcgeo': 'Calculus and Geometry',
    'combgeo': 'Combinatorics and Geometry',
    'oral': 'Oral',
    'pow': 'Problem of the Week',
}

SEASON_NAMES = {'nov': 'November', 'feb': 'February'}


def problems_url(year, season, round_slug):
    return f"{S3_ROOT}/{year}/{season}/{round_slug}/problems.pdf"


def solutions_url(year, season, round_slug):
    return f"{S3_ROOT}/{year}/{season}/{round_slug}/solutions.pdf"


def round_name(season, round_slug):
    """ "November Guts", "February Algebra and Number Theory"."""
    return (
        f"{SEASON_NAMES.get(season, season.title())} "
        f"{ROUND_NAMES.get(round_slug, round_slug.title())}"
    )


def is_gradeable(season, round_slug, year=None):
    """False for rounds that cannot be machine-checked (see SKIPPED_ROUNDS)."""
    if season in SKIPPED_SEASONS:
        return False
    if (season, round_slug) in SKIPPED_ROUNDS:
        return False
    return year is None or (year, season, round_slug) not in SKIPPED_YEARS


def load_inventory(path=INVENTORY_PATH):
    """Return the recorded [(year, season, round), ...] triples."""
    with open(path, encoding='utf-8') as handle:
        return [tuple(entry) for entry in json.load(handle)['rounds']]


def rounds(
    season=None, first_year=None, last_year=None, gradeable_only=True, path=INVENTORY_PATH
):
    """The archive filtered down to the rounds worth importing."""
    selected = []
    for year, round_season, round_slug in load_inventory(path):
        if season is not None and round_season != season:
            continue
        if first_year is not None and year < first_year:
            continue
        if last_year is not None and year > last_year:
            continue
        if gradeable_only and not is_gradeable(round_season, round_slug, year):
            continue
        selected.append((year, round_season, round_slug))
    return sorted(selected)


def _get(url, user_agent=BROWSER_UA, timeout=45):
    request = urllib.request.Request(url, headers={'User-Agent': user_agent})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read().decode('utf-8', 'replace')


def discover(user_agent=BROWSER_UA):
    """Re-derive the round list from the live site.

    Reads the archive index for its tournament ids, then each tournament page
    for the S3 links it points at. Returns the same triples as
    ``load_inventory``, so a new tournament is picked up by running this and
    writing the result back to inventory.json.
    """
    index = _get(INDEX_URL, user_agent)
    tournament_ids = sorted(set(re.findall(r'/www/archive/(\d+)', index)), key=int)
    found = set()
    for tournament_id in tournament_ids:
        page = _get(ARCHIVE_PAGE.format(id=tournament_id), user_agent)
        for link in re.findall(
            r'hmmt-archive\.s3\.amazonaws\.com/tournaments/([^"\']+)', page
        ):
            parts = link.split('/')
            # tournaments/<year>/<season>/<round>/problems.pdf; the Invitational
            # and the results pages have a different shape and are skipped.
            if len(parts) != 4 or parts[3] != 'problems.pdf':
                continue
            year, season, round_slug = parts[0], parts[1], parts[2]
            if not year.isdigit() or round_slug == 'results':
                continue
            found.add((int(year), season, round_slug))
    return sorted(found)


def write_inventory(triples, path=INVENTORY_PATH):
    payload = {
        'note': 'Generated by archive.discover(); do not hand-edit.',
        'rounds': [list(triple) for triple in sorted(triples)],
    }
    with open(path, 'w', encoding='utf-8') as handle:
        json.dump(payload, handle, indent=1)
        handle.write('\n')
    return len(triples)
