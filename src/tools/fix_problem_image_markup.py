"""Repair malformed image attributes in problem description markup.

Screenshot-based problem statements (AMC 8/10/12) were written with a missing
closing quote::

    <img src="..." width="900px style="border-radius: 17px;">

An HTML parser reads that as ``width='900px style='`` and discards the style
declaration entirely, so the intended rounded corners never render. The
corrected markup is::

    <img src="..." width="900px" style="border-radius: 17px;">

Descriptions live on disk (``metadata/problems/<id>/description.{html,md}`` and
``metadata/contests/<cid>/<pid>/description.{html,md}``), so this is a file
rewrite -- no database access is involved.

The script is dry-run by default. ``--apply`` writes the change, copying each
modified file to ``<file>.bak-<stamp>`` first so a bad run can be reversed.

Usage::

    python tools/fix_problem_image_markup.py                 # report only
    python tools/fix_problem_image_markup.py --apply         # rewrite
    python tools/fix_problem_image_markup.py --root /srv/app # explicit root
"""

import argparse
import os
import re
import shutil
import sys
import time

# Matches an attribute whose value swallowed the following attribute name
# because its closing quote is missing, e.g. width="900px style=". Only a
# numeric/bare token followed by whitespace and `<name>=` is repaired, so
# legitimate multi-word values (title="a b") are never touched.
_BROKEN_ATTR = re.compile(
    r'(?P<first>[A-Za-z_:][\w:.-]*)="(?P<value>[^"\s]*)\s+(?P<second>[A-Za-z_:][\w:.-]*)="'
)

_DESCRIPTION_NAMES = ("description.html", "description.md")


def repair_text(text):
    """Return (repaired_text, number_of_fixes) for one file's contents."""
    return _BROKEN_ATTR.subn(
        lambda m: f'{m.group("first")}="{m.group("value")}" {m.group("second")}="',
        text,
    )


def iter_description_files(root):
    """Yield every problem/contest description file beneath *root*, sorted."""
    found = []
    for base in (
        os.path.join(root, "metadata", "problems"),
        os.path.join(root, "metadata", "contests"),
    ):
        for dirpath, _dirnames, filenames in os.walk(base):
            for name in filenames:
                if name in _DESCRIPTION_NAMES:
                    found.append(os.path.join(dirpath, name))
    return sorted(found)


def repair_file(path, apply_changes, stamp):
    """Repair one file. Returns the number of fixes the file needed."""
    with open(path, "r", encoding="utf-8") as handle:
        original = handle.read()
    repaired, count = repair_text(original)
    if count and apply_changes:
        shutil.copy2(path, f"{path}.bak-{stamp}")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(repaired)
    return count


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--root", default=".", help="application root containing metadata/ (default: .)"
    )
    parser.add_argument(
        "--apply", action="store_true", help="write the repairs (default: report only)"
    )
    args = parser.parse_args(argv)

    paths = iter_description_files(args.root)
    if not paths:
        print(f"No description files found under {args.root}/metadata.")
        return 1

    stamp = time.strftime("%Y%m%d-%H%M%S")
    changed, total = 0, 0
    for path in paths:
        count = repair_file(path, args.apply, stamp)
        if count:
            changed += 1
            total += count
            print(f"{'fixed' if args.apply else 'would fix'} {count:2d}  {path}")

    verb = "Repaired" if args.apply else "Would repair"
    print(f"\n{verb} {total} attribute(s) across {changed} of {len(paths)} file(s).")
    if changed and not args.apply:
        print("Re-run with --apply to write the changes.")
    return 0


if __name__ == "__main__":  # pragma: no cover - exercised through main(argv)
    sys.exit(main())
