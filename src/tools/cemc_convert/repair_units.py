"""Wrap bare unit words that ended up inside math mode.

KaTeX sets bare letters in math mode as italic variables, so `$31 cm$` renders
"cm" as the product c*m rather than an upright unit. It is valid LaTeX, so no
parse check catches it — only rendering does.

The rewrite is deliberately narrow: a unit is only wrapped when it directly
follows a number, which is what distinguishes the unit "cm" from a variable
named c times m, or from a segment name like KM.

  python -m cemc_convert.repair_units --contest pascal --dry-run
"""

import argparse
import re

from . import build
from aops_import.md2html import md2html


# Units, plus the connective words that join parts of a compound answer
# ("2 or 3"). Both render as italic variables when left bare in math mode.
UNITS = (
    r'cm|mm|km|kg|m|g|L|mL|s|h|min|sec|hr|hrs|units?|cents?|days?|hours?|'
    r'minutes?|seconds?|litres?|grams?|metres?|kilometres?|degrees?|'
    r'and|or|to'
)
# A number, then whitespace, then a unit word standing alone. The trailing
# lookahead keeps it from matching the head of a longer identifier.
BARE_UNIT = re.compile(rf'(?<=[\d),}}])(\s+)({UNITS})(?![A-Za-z])')

INLINE = re.compile(r'(?<!\\)\$((?:[^$\\]|\\.)+?)(?<!\\)\$', re.S)
DISPLAY = re.compile(r'(?<!\\)\$\$(.+?)(?<!\\)\$\$', re.S)


def fix_math(tex):
    """Return (fixed_tex, replacements_made) for one math span."""
    return BARE_UNIT.subn(lambda m: '\\ \\text{' + m.group(2) + '}', tex)


def fix_markdown(markdown):
    total = 0

    def replace(match, display):
        nonlocal total
        fixed, count = fix_math(match.group(1))
        total += count
        wrapper = '$$' if display else '$'
        return f'{wrapper}{fixed}{wrapper}'

    markdown = DISPLAY.sub(lambda m: replace(m, True), markdown)
    markdown = INLINE.sub(lambda m: replace(m, False), markdown)
    return markdown, total


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--contest', required=True)
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args()

    changed = 0
    for directory in sorted(build.METADATA_ROOT.iterdir()):
        if not re.match(rf'\d\d_{args.contest}_p\d\d$', directory.name):
            continue
        path = directory / 'description.md'
        if not path.exists():
            continue
        original = path.read_text(encoding='utf-8')
        fixed, count = fix_markdown(original)
        if count:
            changed += 1
            print(f'  {directory.name}: {count} unit(s) wrapped')
            if not args.dry_run:
                path.write_text(fixed, encoding='utf-8')
                (directory / 'description.html').write_text(
                    md2html(fixed), encoding='utf-8'
                )

    print(f'\n{changed} problem(s) {"would be " if args.dry_run else ""}fixed')


if __name__ == '__main__':
    main()
