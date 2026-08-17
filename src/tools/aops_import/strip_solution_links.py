"""Remove the wiki leftovers on AoPS-imported statements.

Two artefacts, both from ``parse_aops.py`` collecting siblings until the next
heading and so running past the end of a statement.

**The solution link.** Every problem on a contest page ends with a link to its
own solution page:

    <p><br /><a href="...1960_AHSME_Problems/Problem_10">Solution</a></p>

Wiki links were flattened to their text, leaving the word "Solution" under the
answer choices on the live site.

**The navigation and copyright boxes.** The last problem on a paper is followed
by the "See Also" rail and the MAA copyright line with no heading in between,
so the final statement swallowed both.

The parser no longer produces either, but statements imported before the fix
still carry them. This repairs those in place.

    python strip_solution_links.py            # report what would change
    python strip_solution_links.py --apply    # write the changes

Idempotent: running it twice changes nothing the second time, so it is safe to
run on any copy of ``metadata/problems`` including production's.

``description.html`` is regenerated with ``md2html`` -- the same converter the
importer used -- but ONLY when the file on disk still matches what that
converter produces from the current markdown. A statement someone edited by
hand since import gets a narrower textual fix instead, so the edit survives.
"""

import argparse
import io
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from contests import AIME_NOTE  # noqa: E402
from md2html import md2html  # noqa: E402

_DEFAULT_ROOT = os.path.abspath(
    os.path.join(os.path.dirname(__file__), '..', '..', 'metadata', 'problems'))

# The credit line the importer appends, separated by a markdown rule. Anything
# after it is boilerplate, not statement, and must not be touched.
_ATTRIBUTION = re.compile(r'\n_{3,}\s*\n')

# The artefact: the bare word at the very end of the statement, optionally
# preceded by the <br> that AoPS's own paragraph break left behind.
_TRAILING = re.compile(r'(?:[ \t]*<br>)?[ \t]*\bSolutions?\b[ \t]*$', re.I)

# A block with nothing left in it but line breaks.
_ONLY_BREAKS = re.compile(r'^(?:\s|<br\s*/?>)*$', re.I)

# For hand-edited html: the same trailing word, inside the last paragraph.
_HTML_PARA = re.compile(r'<p>(?:\s|<br\s*/?>)*Solutions?\s*</p>\s*', re.I)
_HTML_TRAILING = re.compile(r'[ \t]*\bSolutions?\b\s*(</p>)', re.I)

# The wiki's navigation template and MAA copyright box, which follow the LAST
# problem on a paper with no heading in between -- so the old parser walked
# straight into them. One shape per block they flatten into.
_FOOTER_BLOCKS = (
    # "**$2014$ AIME I** (**Problems** ... **Answer Key** ... Resources)"
    re.compile(r'^\*\*\$.+\((?=.*(?:Answer\s*Key|Resources))', re.S),
    re.compile(r'^(Preceded|Followed) by\b', re.I),
    # The problem-number rail: only $n$ links and bullet separators.
    re.compile(r'^(?:\s|\$\d+\$|\*\*.\*\*|&bull;|•)+$'),
    re.compile(r'^\*+\s*All .*Problems and Solutions\s*\*+$', re.I),
    re.compile(r'^These problems are copyrighted\b', re.I),
)


def _is_scraped_footer(block):
    """True for a block that came from the wiki's page furniture."""
    text = block.strip()
    return any(pattern.match(text) for pattern in _FOOTER_BLOCKS)


def _is_boilerplate(block):
    """Notes the importer appends after the statement, not statement text."""
    return block.strip() == AIME_NOTE.strip()


def _drop(blocks, index):
    """Remove block ``index`` and the blank line that separated it."""
    blocks[index] = ''
    if index and blocks[index - 1].strip() == '':
        blocks[index - 1] = ''


def strip_statement(markdown):
    """``markdown`` without the wiki leftovers. Idempotent.

    Removes two things, both from the same cause -- the parser walking past the
    end of a statement: the "Solution" link AoPS puts after every problem, and
    the navigation/copyright boxes that follow the last problem on a paper.
    """
    split = _ATTRIBUTION.search(markdown)
    if split:
        body, tail = markdown[:split.start()], markdown[split.start():]
    else:
        body, tail = markdown, ''

    blocks = re.split(r'(\n\s*\n)', body)
    changed = False

    # The navigation and copyright blocks, wherever they sit.
    for index, block in enumerate(blocks):
        if index % 2 or not block.strip():
            continue
        if _is_scraped_footer(block):
            _drop(blocks, index)
            changed = True

    # The solution link, at the end of the statement proper. AIME statements
    # carry the importer's "leading zeroes" note after it, so step over what
    # the importer appended rather than assuming the artefact is last.
    for index in range(len(blocks) - 1, -1, -1):
        block = blocks[index]
        if index % 2 or not block.strip() or _is_boilerplate(block):
            continue
        fixed = _TRAILING.sub('', block.rstrip())
        if fixed != block.rstrip():
            changed = True
            if _ONLY_BREAKS.match(fixed):
                _drop(blocks, index)
            else:
                blocks[index] = fixed
        break

    if not changed:
        return markdown
    body = ''.join(blocks).rstrip()
    # The blank line before the attribution rule has to survive, or md2html
    # reads "___" as part of the paragraph above it instead of a rule.
    return body + ('\n\n' + tail.lstrip('\n') if tail else '\n')


def strip_html(html):
    """Narrow fix for a description.html we cannot safely regenerate."""
    fixed = _HTML_PARA.sub('', html, count=1)
    if fixed != html:
        return fixed
    return _HTML_TRAILING.sub(r'\1', html, count=1)


def repair(root, apply_changes):
    changed, regenerated, patched, skipped = [], 0, 0, 0
    for name in sorted(os.listdir(root)):
        md_path = os.path.join(root, name, 'description.md')
        html_path = os.path.join(root, name, 'description.html')
        if not os.path.exists(md_path):
            continue
        markdown = io.open(md_path, encoding='utf-8').read()
        fixed_md = strip_statement(markdown)
        if fixed_md == markdown:
            continue

        html = io.open(html_path, encoding='utf-8').read() if os.path.exists(html_path) else None
        if html is None:
            fixed_html = None
            skipped += 1
        elif html.strip() == md2html(markdown).strip():
            fixed_html = md2html(fixed_md)
            regenerated += 1
        else:
            # Edited since import -- keep the edit, remove only the word.
            fixed_html = strip_html(html)
            patched += 1

        changed.append(name)
        if apply_changes:
            io.open(md_path, 'w', encoding='utf-8', newline='\n').write(fixed_md)
            if fixed_html is not None:
                io.open(html_path, 'w', encoding='utf-8', newline='\n').write(fixed_html)
    return changed, regenerated, patched, skipped


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', default=_DEFAULT_ROOT,
                        help='metadata/problems directory to repair')
    parser.add_argument('--apply', action='store_true',
                        help='write the changes (default is a dry run)')
    args = parser.parse_args(argv)

    changed, regenerated, patched, skipped = repair(args.root, args.apply)
    verb = 'Repaired' if args.apply else 'Would repair'
    print(f'{verb} {len(changed)} statements '
          f'(html regenerated {regenerated}, patched in place {patched}, '
          f'no html {skipped})')
    for name in changed[:20]:
        print('  ', name)
    if len(changed) > 20:
        print(f'   ... and {len(changed) - 20} more')
    if not args.apply and changed:
        print('\nDry run. Re-run with --apply to write.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
