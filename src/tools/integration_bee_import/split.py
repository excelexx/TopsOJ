"""Work out which page of a PDF holds which problem.

The two document shapes need opposite treatment.

**Main-competition decks** are slide-per-problem, and every problem is printed
twice in a row: once alone, then again with its answer written underneath.
Both slides carry the same title line ("Quarterfinal #1 Problem 2"), so the
deck can be split without looking at a single pixel -- pair up consecutive
equal titles and you have (statement page, answer page) for every problem, in
tournament order. The pairing is asserted rather than assumed: a deck where a
title does not appear exactly twice in a row is refused, because a silent
off-by-one here would attach the wrong answer to a problem.

**Qualifying exams** are a dense two-column paper of 20-25 numbered integrals
over one or two pages, with the answer key as a separate PDF. There is nothing
to pair and nothing reliable to cut on -- the columns interleave in the text
layer -- so a qualifier page is transcribed whole and the numbering printed on
the paper is what identifies each problem.

The round each problem belongs to also comes from the title line. A tournament
round is not always one deck: the Lightning Round is a handful of exhibition
integrals scattered through the quarterfinal and finals decks, and tiebreakers
are printed in their own section of the deck for the round they decide. So the
label is mapped to a round key here, and ``build.py`` regroups across decks.
"""

import re

# Title -> round key. Order matters: "Quarterfinal Tiebreakers" must be tested
# before the bare "Quarterfinal #k", and the Lightning Round before both,
# because it appears inside their decks.
_ROUND_PATTERNS = [
    (re.compile(r'^Lightning\s+Round$', re.I), 'lightning'),
    (re.compile(r'^Regular\s+Season$', re.I), 'regular'),
    (re.compile(r'^Quarterfinal\s+Tiebreakers$', re.I), 'quarterfinal'),
    (re.compile(r'^Quarterfinals?\s*#\s*\d+$', re.I), 'quarterfinal'),
    (re.compile(r'^Semifinal\s+Tiebreakers$', re.I), 'semifinal'),
    (re.compile(r'^Semifinals?\s*#\s*\d+$', re.I), 'semifinal'),
    (re.compile(r'^Finals?\s+Tiebreakers$', re.I), 'finals'),
    (re.compile(r'^Finals?$', re.I), 'finals'),
]

# "Quarterfinal #1 Problem 2" -> label "Quarterfinal #1", number 2.
_SLIDE_TITLE = re.compile(r'^(?P<label>.+?)\s+Problem\s+(?P<num>\d+)\s*$', re.I)

# Section dividers ("MIT Integration Bee: Semifinals") carry no problem.
_SECTION_TITLE = re.compile(r'^MIT\s+Integration\s+Bee\b', re.I)


class SplitError(RuntimeError):
    """The deck did not have the shape every posted deck has had."""


def round_key(label):
    """Map a slide's label to the tournament round it belongs to."""
    cleaned = ' '.join(label.split())
    for pattern, key in _ROUND_PATTERNS:
        if pattern.match(cleaned):
            return key
    raise SplitError(f"unrecognised round label {label!r}")


def split_deck(headers):
    """Pair a deck's slide titles into problems.

    Takes the per-page header lines (``pdfpages.page_headers``) and returns a
    list of dicts with the 1-based ``statement_page`` and ``answer_page``, the
    printed ``label`` and ``printed_num``, and the ``round`` key. Raises
    ``SplitError`` rather than guessing when the pairing does not hold.
    """
    problems = []
    index = 0
    while index < len(headers):
        header = headers[index]
        if not header or _SECTION_TITLE.match(header):
            index += 1
            continue
        match = _SLIDE_TITLE.match(header)
        if not match:
            raise SplitError(f"page {index + 1}: unexpected slide title {header!r}")
        if index + 1 >= len(headers) or headers[index + 1] != header:
            raise SplitError(
                f"page {index + 1}: {header!r} is not followed by its answer slide"
            )
        label = ' '.join(match.group('label').split())
        problems.append(
            {
                'label': label,
                'printed_num': int(match.group('num')),
                'round': round_key(label),
                'statement_page': index + 1,
                'answer_page': index + 2,
            }
        )
        index += 2
    if not problems:
        raise SplitError('no problem slides found')
    _check_numbering(problems)
    return problems


def _check_numbering(problems):
    """Each label's problems must run 1..N in the order they are printed.

    This is the second guard on the pairing: a mis-split would show up as a
    label whose numbering repeats or skips.
    """
    seen = {}
    for problem in problems:
        expected = seen.get(problem['label'], 0) + 1
        if problem['printed_num'] != expected:
            raise SplitError(
                f"{problem['label']}: expected problem {expected}, "
                f"found {problem['printed_num']} on page {problem['statement_page']}"
            )
        seen[problem['label']] = expected


def deck_rounds(problems):
    """The round keys present in a deck, in the order they first appear."""
    order = []
    for problem in problems:
        if problem['round'] not in order:
            order.append(problem['round'])
    return order
