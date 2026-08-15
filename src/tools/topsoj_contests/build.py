"""Write description.md / description.html for the in-house TopsOJ contests.

    python -m tools.topsoj_contests.build --check     # report, write nothing
    python -m tools.topsoj_contests.build             # write metadata + figures

Run from ``src/``. Statements are written to ``metadata/problems/<id>/`` and
figures are copied to ``data/static/`` (which ``src/static`` symlinks to).

The importer refuses to overwrite a statement that already has content, so a
re-run only fills genuine gaps. Pass ``--force`` to rewrite regardless.
"""

import argparse
import os
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from aops_import.md2html import md2html  # noqa: E402
from topsoj_contests import manifest, parse, sources  # noqa: E402
from topsoj_contests.latex2md import latex_to_md  # noqa: E402

# .../src/tools/topsoj_contests/build.py -> .../src
REPO_SRC = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
REPO_ROOT = os.path.dirname(REPO_SRC)
METADATA_ROOT = os.path.join(REPO_SRC, "metadata", "problems")
STATIC_ROOT = os.path.join(REPO_ROOT, "data", "static")


def strip_figures(body):
    """Remove figure markup from a statement body.

    The ``<img>`` is re-attached from ``sources.FIGURES`` instead, because the
    LaTeX either points at a file the archive does not ship (``p11.png``) or
    inlines Asymptote that the site cannot render. Keeping one place that knows
    where a problem's picture lives beats trusting each document's own path.
    """
    import re

    body = re.sub(r"\\begin\{asy\}.*?\\end\{asy\}", "", body, flags=re.S)
    body = re.sub(r"\\includegraphics(?:\[[^\]]*\])?\{[^}]*\}", "", body)
    body = re.sub(
        r"\\begin\{(figure|center)\}\[?[^\]\n]*\]?\s*\\end\{\1\}", "", body, flags=re.S
    )
    return body


def statement_for(record, problem_id):
    """Full markdown for one problem: converted body plus any figure."""
    body = strip_figures(record["body"])
    markdown = latex_to_md(body, problem_id)
    figure = sources.figure_html(problem_id)
    if figure:
        markdown = markdown.rstrip() + "\n\n" + figure
    return markdown


def existing_statement(problem_id):
    path = os.path.join(METADATA_ROOT, problem_id, "description.md")
    if not os.path.isfile(path):
        return ""
    with open(path, encoding="utf-8", errors="replace") as handle:
        return handle.read().strip()


def to_html(markdown):
    """md2html, then drop the empty paragraphs a list block leaves behind.

    md2html wraps every non-raw block in ``<p>``, and a block that is a bare
    ``<ol>``/``<ul>`` is not on its raw-block list, so the sanitiser splits the
    invalid ``<p><ol>`` nesting into an empty ``<p></p>`` followed by the list.
    The list itself survives intact; only the stray empty paragraph needs
    removing, and doing it here keeps the shared converter untouched.
    """
    import re

    return re.sub(r"<p>\s*</p>\s*", "", md2html(markdown)).strip()


def write_statement(problem_id, markdown):
    directory = os.path.join(METADATA_ROOT, problem_id)
    os.makedirs(directory, exist_ok=True)
    html = to_html(markdown)
    for name, text in (("description.md", markdown), ("description.html", html)):
        with open(os.path.join(directory, name), "w", encoding="utf-8") as handle:
            handle.write(text)
    # The problem page reads hints/editorial unconditionally; create them empty
    # so a freshly imported problem matches the shape of an existing one.
    for name in ("hints.md", "hints.html", "editorial.md"):
        path = os.path.join(directory, name)
        if not os.path.exists(path):
            open(path, "w", encoding="utf-8").close()
    return html


def copy_figures(dry_run):
    """Stage every figure a statement references into data/static."""
    copied, missing = [], []
    for problem_id, (name, origin) in sources.FIGURES.items():
        target = os.path.join(STATIC_ROOT, name)
        if origin is None:
            if not os.path.exists(target):
                missing.append("%s: %s not staged" % (problem_id, name))
            continue
        source_path = os.path.join(sources.ZIP_ROOT, origin)
        if not os.path.exists(source_path):
            missing.append("%s: source %s missing" % (problem_id, origin))
            continue
        if not dry_run:
            shutil.copyfile(source_path, target)
        copied.append(name)
    return copied, missing


def build_tex(dry_run, force):
    written, skipped, failed = [], [], []
    for spec in sources.TEX_SPECS:
        path = os.path.join(sources.ZIP_ROOT, spec["source"])
        if not os.path.exists(path):
            failed.append("%s: source not found (%s)" % (spec["key"], path))
            continue
        records = parse.parse_file(path, spec["parser"])
        problem_ids = spec["ids"]
        if len(records) != len(problem_ids):
            failed.append(
                "%s: parsed %d problems but expected %d"
                % (spec["key"], len(records), len(problem_ids))
            )
            continue
        for record, problem_id in zip(records, problem_ids):
            if existing_statement(problem_id) and not force:
                skipped.append(problem_id)
                continue
            try:
                markdown = statement_for(record, problem_id)
            except Exception as error:  # noqa: BLE001
                failed.append("%s: %s" % (problem_id, error))
                continue
            if not markdown.strip():
                failed.append("%s: produced an empty statement" % problem_id)
                continue
            if not dry_run:
                write_statement(problem_id, markdown)
            written.append(problem_id)
    return written, skipped, failed


def build_manifests(dry_run, force):
    """Write the hand-transcribed PDF statements."""
    written, skipped, failed = [], [], []
    for problem_id, entry in sorted(manifest.load_all().items()):
        if existing_statement(problem_id) and not force:
            skipped.append(problem_id)
            continue
        markdown = entry.get("md", "").strip()
        if not markdown:
            failed.append("%s: manifest entry has no statement" % problem_id)
            continue
        figure = sources.figure_html(problem_id)
        if figure and figure not in markdown:
            markdown = markdown.rstrip() + "\n\n" + figure
        if not dry_run:
            write_statement(problem_id, markdown)
        written.append(problem_id)
    return written, skipped, failed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check", action="store_true", help="report what would change and write nothing"
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="rewrite statements that already have content",
    )
    args = parser.parse_args()

    checked, mismatches = manifest.verify(os.path.join(REPO_SRC, "database.db"))
    print("manifest answers checked against problems.flag: %d" % checked)
    for problem_id, transcribed, stored in mismatches:
        print(
            "  ANSWER MISMATCH: %s manifest=%r db=%r" % (problem_id, transcribed, stored)
        )

    written, skipped, failed = build_tex(args.check, args.force)
    for bucket, target in zip(
        build_manifests(args.check, args.force), (written, skipped, failed)
    ):
        target.extend(bucket)
    copied, missing = copy_figures(args.check)

    print("statements %s: %d" % ("to write" if args.check else "written", len(written)))
    print("skipped (already present): %d" % len(skipped))
    print("figures %s: %d" % ("to copy" if args.check else "copied", len(copied)))
    for problem in missing:
        print("  FIGURE MISSING: %s" % problem)
    for problem in failed:
        print("  FAILED: %s" % problem)
    return 1 if failed or missing or mismatches else 0


if __name__ == "__main__":
    raise SystemExit(main())
