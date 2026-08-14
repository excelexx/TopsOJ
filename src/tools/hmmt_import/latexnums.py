"""Wrap bare numbers in a statement so every quantity is typeset as maths.

A transcription can come back mixing the two conventions inside one sentence
-- "If she gets a 1 or 2 ... If she rolls a $3, 4$, or 5" -- which reads as
though the wrapped numbers meant something the others did not. This makes the
choice uniform after the fact, deterministically, so a thousand statements can
be corrected without re-running (and re-rolling) the transcription.

Everything hinges on not touching text that only looks like prose:

* maths already delimited by ``$...$`` or ``$$...$$`` -- rewrapping would
  nest delimiters and break the span;
* HTML, whose attributes are full of digits (a crop's URL carries the year,
  the problem number and the figure index);
* ``\\text{...}`` and friends, where a digit is deliberately upright;
* markdown code spans.

A number is wrapped on its own rather than in a group, so "1, 2, 3" becomes
"$1$, $2$, $3$" and the commas stay prose. Ordinals ("21st") and identifiers
("p2") are left alone: the trailing letter says the digits are part of a word,
not a quantity.
"""

import re

# Spans whose interior must survive untouched, matched in one pass so that
# whichever opens first wins -- an <img> whose alt text contains a dollar sign
# must not be split by the maths rule, and vice versa.
PROTECTED = re.compile(
    r'(?P<display>(?<!\\)\$\$.*?(?<!\\)\$\$)'
    r'|(?P<inline>(?<!\\)\$.*?(?<!\\)\$)'
    # A tag, allowing a quoted attribute to contain ">". AoPS statements embed
    # Asymptote source in an alt attribute, and that source is full of "for
    # (int i = 0; i < n; ++i)" -- a plain <[^>]*> ends at the first > inside
    # the quotes and leaves the rest of the program looking like prose.
    r'|(?P<tag><(?:[^>"\']|"[^"]*"|\'[^\']*\')*>)'
    r'|(?P<code>`[^`]*`)',
    re.S,
)

# A bare quantity: digits, optionally with a decimal point or thousands
# commas. Rejected when glued to a letter, an underscore, a preceding digit or
# dot, or a backslash -- those are words, identifiers and control sequences.
BARE_NUMBER = re.compile(
    r'(?<![\w.\\$])'
    r'(?P<number>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)'
    # A following "." only disqualifies when a digit follows it, so a decimal
    # is taken whole while a number ending a sentence is still wrapped. A
    # following "$" disqualifies outright: "5$x$" would otherwise become
    # "$5$$x$", and that "$$" opens a display-maths span.
    r'(?!\w|\.\d|\$)'
)


def _wrap_prose(text, followed_by_math=False):
    """Wrap every bare number in a run of ordinary prose.

    ``followed_by_math`` says the next thing after this run is a maths span.
    A number flush against the end is then left alone, because wrapping it
    would put "$" next to the span's opening "$" and the pair would read as a
    display-maths delimiter. The lookahead in BARE_NUMBER cannot see this: the
    split has already removed the span from view.
    """

    def replace(match):
        if followed_by_math and match.end() == len(text):
            return match.group('number')
        return f"${match.group('number')}$"

    return BARE_NUMBER.sub(replace, text)


def wrap_numbers(markdown):
    """Return the statement with every bare number typeset as maths."""
    out, cursor = [], 0
    for match in PROTECTED.finditer(markdown or ''):
        out.append(
            _wrap_prose(markdown[cursor : match.start()], match.group(0).startswith('$'))
        )
        out.append(match.group(0))
        cursor = match.end()
    out.append(_wrap_prose((markdown or '')[cursor:]))
    return ''.join(out)


def bare_numbers(markdown):
    """The bare numbers this module would actually wrap, for auditing.

    Deliberately defined as "what wrap_numbers would change", not "what looks
    like a loose number". A digit flush against a maths span is left alone on
    purpose -- wrapping it would emit "$$" and open display mode -- and an
    audit that kept reporting those would never reach zero, hiding the real
    misses among permanent noise.
    """
    found, cursor = [], 0
    for match in PROTECTED.finditer(markdown or ''):
        chunk = markdown[cursor : match.start()]
        starts_math = match.group(0).startswith('$')
        for hit in BARE_NUMBER.finditer(chunk):
            if starts_math and hit.end() == len(chunk):
                continue
            found.append(hit.group('number'))
        cursor = match.end()
    found += BARE_NUMBER.findall((markdown or '')[cursor:])
    return found
