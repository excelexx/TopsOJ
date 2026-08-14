"""Audit the built manifests before anything is imported.

    python verify.py                 # audit every manifest
    python verify.py --manifest manifests/25_intbee_finals.json

A vision model reading a slide can drop a limit of integration, swap an
exponent, or quietly change a number, and none of that is visible in the
output -- a wrong integral reads exactly as well as a right one. So every
check here compares the transcription against something derived independently
of it:

* **Digits against the text layer.** ``pdftotext`` destroys the structure of
  the maths but preserves every digit, so a statement claiming a number the
  page never printed is wrong whatever it looks like. This is the strongest
  check and it is nearly free; the shared implementation lives in
  ``hmmt_import.verify``.
* **KaTeX against the site's own build.** Rendering each maths span through
  ``assets/js/katex.min.js`` is the only way to know a statement will display,
  rather than showing a solver a red error where the integral should be.
* **Answers against the comparator.** ``services.math_answers`` is what grades
  these categories, so an answer it cannot parse is an answer that only
  matches character for character. That is not fatal, but on a contest whose
  answers are expressions it is worth knowing about before import, not after.

Plus three checks specific to the Bee: every statement must actually contain
an integral sign, it must be a display-math block, and no answer may carry the
constant of integration -- the site tells solvers to leave `+C` off, so a
stored answer that includes it would reject every correct submission.
"""

import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pdfpages  # noqa: E402
from hmmt_import import scan as hmmt_scan  # noqa: E402
from hmmt_import import verify as hmmt_verify  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
MANIFEST_DIR = os.path.join(HERE, 'manifests')
CACHE_DIR = os.path.join(HERE, 'cache')
KATEX_PATH = os.path.abspath(
    os.path.join(HERE, '..', '..', 'assets', 'js', 'katex.min.js')
)

# An answer that carries its constant of integration cannot be matched: the
# footer tells solvers to leave it off, so the stored form is one no correct
# submission will ever be written in.
_TRAILING_CONSTANT = re.compile(r'[+\-]\s*\\?[Cc]\b\s*$')


def check_is_integral(problems):
    """Every Bee problem is an integral; a statement without one is a misread."""
    return [
        f"problem {problem['num']}: statement has no \\int"
        for problem in problems
        if '\\int' not in (problem.get('md') or '')
    ]


def check_display_math(problems):
    """Statements must be a single display block, which is how they render."""
    issues = []
    for problem in problems:
        statement = (problem.get('md') or '').strip()
        if not (statement.startswith('$$') and statement.endswith('$$')):
            issues.append(f"problem {problem['num']}: statement is not a $$...$$ block")
        elif '$$' in statement[2:-2]:
            issues.append(
                f"problem {problem['num']}: statement contains more than one block"
            )
    return issues


def check_answer_length(problems, limit=256):
    """``problems.flag`` is varchar(256), and the importer refuses more.

    Bee answers run long -- a nested-radical antiderivative is easily a
    hundred characters -- so this is a real ceiling rather than a theoretical
    one, and hitting it should stop the import rather than truncate an answer.
    """
    return [
        f"problem {problem['num']}: answer is {len(problem['answer'])} "
        f"characters; the column holds {limit}"
        for problem in problems
        if len(problem.get('answer') or '') > limit
    ]


def check_no_constant(problems):
    return [
        f"problem {problem['num']}: answer {problem['answer']!r} carries a "
        f"constant of integration"
        for problem in problems
        if _TRAILING_CONSTANT.search(problem.get('answer') or '')
    ]


def source_text(problem, cache_dir=CACHE_DIR):
    """The text layer of the PDF this problem was transcribed from."""
    path = os.path.join(cache_dir, problem['source_pdf'])
    if not os.path.exists(path):
        return None
    return pdfpages.text_layer(path)


def audit(manifest, cache_dir=CACHE_DIR, katex_path=KATEX_PATH):
    """Run every check over one manifest. Returns {check name: [issues]}."""
    problems = manifest['problems']
    report = {
        'statement missing an integral': check_is_integral(problems),
        'statement not display maths': check_display_math(problems),
        'answer missing': hmmt_verify.check_answers_present(problems),
        'answer carries +C': check_no_constant(problems),
        'answer too long for the column': check_answer_length(problems),
        'answer not machine-comparable': hmmt_verify.check_answers_parse(problems),
        # A Bee statement is one integral and nothing else, so the shared
        # minimum length -- written for worded contest problems -- flags real
        # ones. "$$\\int \\sec x\\,dx$$" is a complete problem in 19
        # characters; only something shorter than "$$\\int x\\,dx$$" is
        # actually truncated.
        'statement suspicious': hmmt_verify.check_statement_sanity(
            problems, min_length=14
        ),
    }

    # Numbers are checked against each source PDF separately: a round can be
    # assembled from two decks, and a digit from one is no evidence for the
    # other. Texts are read once per PDF rather than once per problem.
    texts, unknown = {}, []
    for problem in problems:
        name = problem.get('source_pdf')
        if name not in texts:
            texts[name] = source_text(problem, cache_dir)
        text = texts[name]
        if text is None:
            unknown.append(f"problem {problem['num']}: {name} is not in the cache")
            continue
        unknown.extend(hmmt_verify.check_against_text_layer([problem], text))
    report['numbers not in the PDF'] = unknown

    spans = []
    for problem in problems:
        for index, span in enumerate(hmmt_scan.math_spans(problem.get('md') or '')):
            spans.append(
                {'id': f"problem {problem['num']} span {index + 1}", 'tex': span}
            )
        answer = (problem.get('answer') or '').strip()
        if answer:
            spans.append({'id': f"problem {problem['num']} answer", 'tex': answer})
    failures = hmmt_scan.katex_failures(spans, katex_path)
    if failures is None:
        report['KaTeX'] = ['not checked (node or katex.min.js unavailable)']
    else:
        report['KaTeX'] = [f"{item['id']}: {item['msg']}" for item in failures]
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--manifest', action='append', help='repeatable')
    parser.add_argument('--manifest-dir', default=MANIFEST_DIR)
    parser.add_argument('--cache-dir', default=CACHE_DIR)
    parser.add_argument('--katex', default=KATEX_PATH)
    parser.add_argument(
        '--quiet', action='store_true', help='counts only, without the detail'
    )
    args = parser.parse_args(argv)

    # KaTeX quotes the offending source back, which on a maths answer can be
    # any Unicode at all -- a combining macron is enough to kill a cp1252
    # console mid-report, losing the findings printed after it.
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')

    paths = args.manifest or [
        os.path.join(args.manifest_dir, name)
        for name in sorted(os.listdir(args.manifest_dir))
        if name.endswith('.json')
    ]

    totals, problems_seen = {}, 0
    # The same statement in two rounds of one year is the signature of a
    # mis-split -- a deck read twice, or two rounds handed the same pages.
    # The same statement in two different years is not: the Bee reuses its
    # classics, and ∫x^x(1+log x)dx has been set more than once. Those are
    # reported without being counted as problems, because each is genuinely
    # that year's problem and belongs on the site under its own year.
    seen_statements = {}
    for path in paths:
        with open(path, encoding='utf-8') as handle:
            manifest = json.load(handle)
        for problem in manifest['problems']:
            key = ' '.join((problem.get('md') or '').split())
            if not key:
                continue
            where = (
                manifest['year'],
                f"{os.path.basename(path)} problem {problem['num']}",
            )
            if key in seen_statements:
                year, previous = seen_statements[key]
                if year == manifest['year']:
                    totals['same statement twice in one year'] = (
                        totals.get('same statement twice in one year', 0) + 1
                    )
                    print(f"  DUPLICATE: {where[1]} repeats {previous}")
                else:
                    print(f"  (reused by the Bee: {where[1]} = {previous})")
            else:
                seen_statements[key] = where
        report = audit(manifest, args.cache_dir, args.katex)
        problems_seen += len(manifest['problems'])
        flagged = sum(len(issues) for issues in report.values())
        print(
            f"{os.path.basename(path):28s} {len(manifest['problems']):3d} problems, "
            f"{flagged} flagged"
        )
        for check, issues in report.items():
            totals[check] = totals.get(check, 0) + len(issues)
            if issues and not args.quiet:
                print(f"  {check}:")
                for issue in issues:
                    print(f"    {issue}")

    print(f"\n{problems_seen} problems across {len(paths)} manifests")
    for check, count in sorted(totals.items(), key=lambda item: -item[1]):
        print(f"  {count:4d}  {check}")
    return 0


if __name__ == '__main__':
    sys.exit(main())
