"""Strip LaTeX's @{...} inter-column material from array column specs.

`\\begin{array}{r@{\\;}r@{\\;}r}` is valid LaTeX and a natural way to typeset a
column addition, but KaTeX does not implement `@{...}` and fails the whole
span. Dropping it to `{rrr}` renders correctly — the spacing it controlled is
cosmetic.

Deterministic, so this is a rewrite rather than another model round-trip: the
model reproduces the same construct on retry about half the time.

  python -m cemc_convert.repair_arrays --contest fermat --dry-run
"""

import argparse
import re

from aops_import.md2html import md2html

from . import build

# The column spec of an array/tabular-style environment: the brace group that
# follows \begin{array}. Only that group is touched, so an @ appearing in the
# body (an email address in a word problem, say) is left alone.
ARRAY_SPEC = re.compile(
    r'(\\begin\{(?:array|darray)\}\s*\{)([^{}]*(?:\{[^{}]*\}[^{}]*)*)(\})'
)
AT_GROUP = re.compile(r'@\{[^{}]*(?:\{[^{}]*\}[^{}]*)*\}')


def fix_spec(spec):
    return AT_GROUP.sub('', spec)


def fix_markdown(markdown):
    count = 0

    def replace(match):
        nonlocal count
        cleaned = fix_spec(match.group(2))
        if cleaned != match.group(2):
            count += 1
        return match.group(1) + cleaned + match.group(3)

    return ARRAY_SPEC.sub(replace, markdown), count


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
            print(f'  {directory.name}: {count} column spec(s) cleaned')
            if not args.dry_run:
                path.write_text(fixed, encoding='utf-8')
                (directory / 'description.html').write_text(
                    md2html(fixed), encoding='utf-8'
                )
    print(f'{changed} problem(s) {"would be " if args.dry_run else ""}fixed')


if __name__ == '__main__':
    main()
