"""Put bare numbers in a problem statement into maths mode.

A digit run typed as prose renders in the body font while every other quantity
on the page renders through KaTeX, so "the 48th position" sits visibly next to
"$47$" in the same sentence. This rewrites the prose ones -- and only those.

What is deliberately left alone:

  * anything already inside `$...$`, an HTML tag, a link target or a code span
  * the trailing boilerplate (the answer-format note and the credit line), whose
    digits are instructions to the solver rather than part of the question
  * a run glued to letters on its left, which makes it part of a name rather
    than a quantity: MP3, AMC10, Grade 8A

Ordinal suffixes and the plural "s" stay outside the maths, matching how the
rest of the corpus is written: `the $48$th position`, `exactly four $8$s`.

  python -m cemc_convert.wrap_numbers --dry-run
  python -m cemc_convert.wrap_numbers --contest pascal cayley
"""

import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from aops_import.md2html import md2html

from . import build

# Blocks the importers append to every problem. They carry digits ("input 034")
# that belong to the site's instructions, not to the question.
NOTES = (
    'If there are no answer choices shown',
    'Answers are checked by value',
    'Leading zeroes must be inputted',
    'For an indefinite integral',
)

DISPLAY = re.compile(r'(?<!\\)\$\$.+?(?<!\\)\$\$', re.S)
INLINE = re.compile(r'(?<!\\)\$(?:[^$\\]|\\.)+?(?<!\\)\$', re.S)
TAG = re.compile(r'<[^>]+>')
LINK = re.compile(r'\]\([^)]*\)')
CODE = re.compile(r'`[^`]*`')

NUMBER = re.compile(r'\d+(?:[.,]\d+)*')
ORDINAL = re.compile(r'(?:st|nd|rd|th)(?![A-Za-z])')
PLURAL = re.compile(r's(?![A-Za-z])')


def statement_end(text):
    """Where the question stops and the site's boilerplate begins."""
    end = len(text)
    rule = text.find('\n___')
    if rule != -1:
        end = rule
    for note in NOTES:
        index = text.find(note)
        if index != -1:
            end = min(end, index)
    return end


def mask(text):
    """Blank out every region whose digits are already handled.

    Replacement is space-for-space so offsets into the mask are offsets into
    the original.
    """
    for pattern in (DISPLAY, INLINE, CODE, TAG, LINK):
        text = pattern.sub(lambda m: ' ' * len(m.group(0)), text)
    return text


def spans(text):
    """Yield (start, end) of each digit run that should be wrapped.

    The span may reach one character left of the digits to swallow an escaped
    dollar, so that "\\$63" becomes "$\\$63$" rather than "\\$$63$".
    """
    limit = statement_end(text)
    masked = mask(text)[:limit]

    for match in NUMBER.finditer(masked):
        start, end = match.span()
        before = text[:start]
        after = text[end:]

        if before.endswith('\\$'):
            start -= 2
        elif before.endswith('$'):
            # Inside a region the masker could not pair up -- a stray delimiter
            # has already broken the maths here. Wrapping would compound it.
            continue
        elif before and (before[-1].isalnum() or before[-1] == '_'):
            continue

        if after[:1].isalpha():
            # A suffix is only ever an ordinal or a plural; anything else means
            # the digits name something (8A, 2D) and are not a quantity.
            if not ORDINAL.match(after) and not PLURAL.match(after):
                continue
        elif re.match(r'_[A-Za-z0-9]', after):
            # part of an identifier; a lone trailing underscore is a blank to
            # be filled in ("893-44_ _") and the digits before it are a number
            continue

        yield start, end


def rewrite(text):
    out, position = [], 0
    for start, end in spans(text):
        out.append(text[position:start])
        out.append(f'${text[start:end]}$')
        position = end
    out.append(text[position:])
    return ''.join(out)


def unsafe(before, after):
    """Why the rewrite must not be kept, or None if it is sound.

    The masker pairs `$` delimiters left to right, so a statement whose maths is
    already malformed gives it bogus spans and a wrap can land against an
    existing delimiter -- turning `$...$` into an accidental `$$...$$` display
    block. Counting delimiters catches that without having to model the damage.
    """
    if before.count('$$') != after.count('$$'):
        return 'would create or destroy a $$ display delimiter'
    if after.count('$') % 2:
        return 'leaves an odd number of $ delimiters'
    added = build.check_katex(after)
    if added and added != build.check_katex(before):
        return f'introduces {added}'
    return None


CEMC = re.compile(r'^\d\d_(?P<contest>pascal|cayley|fermat|gauss7|gauss8)_p\d\d$')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--contest', nargs='*', help='limit to these contests')
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args()

    changed, skipped = 0, []
    for directory in sorted(build.METADATA_ROOT.iterdir()):
        match = CEMC.match(directory.name)
        if not match:
            continue
        if args.contest and match.group('contest') not in args.contest:
            continue
        path = directory / 'description.md'
        if not path.is_file():
            continue

        text = path.read_text(encoding='utf-8')
        updated = rewrite(text)
        if updated == text:
            continue

        reason = unsafe(text, updated)
        if reason:
            skipped.append(f'{directory.name}: {reason}')
            continue

        changed += 1
        for start, end in spans(text):
            context = text[max(0, start - 45) : end + 25].replace('\n', ' ')
            print(f'  {directory.name}: ...{context}...')
        if not args.dry_run:
            path.write_text(updated, encoding='utf-8')
            (directory / 'description.html').write_text(
                md2html(updated), encoding='utf-8'
            )

    print(f'\n{changed} files ' + ('would change' if args.dry_run else 'rewritten'))
    if skipped:
        print(f'{len(skipped)} skipped as unsafe:')
        for line in skipped:
            print('   ' + line)


if __name__ == '__main__':
    main()
