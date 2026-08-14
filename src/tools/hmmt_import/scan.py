"""Audit every transcribed manifest before anything reaches the database.

A sample proves a low defect rate, not a zero one, so the whole corpus is
scanned rather than spot-checked. Nothing here calls the API: the checks are
either local computation or a re-derivation from the PDFs, so this can be run
as often as it takes.

Four classes, in descending order of how badly they would show:

* **Invented quantities** -- a statement asserting a number its own problem in
  the PDF never contains. Re-splits the source to get each problem's own text,
  because the manifest deliberately does not carry it.
* **KaTeX failures** -- maths the site cannot render at all.
* **Italic units** -- ``$31 cm$`` is valid LaTeX that renders "cm" as italic
  c times m. No syntax check catches it; it has to be looked for by name.
* **Unmatchable answers** -- answers the comparator cannot read, which fall
  back to exact string matching and so demand the solver reproduce them
  character for character.

    python scan.py                 # audit everything
    python scan.py --json report.json
"""

import argparse
import glob
import json
import os
import re
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(
    0,
    os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..')),
)

import split  # noqa: E402
import verify  # noqa: E402

# Units and connectives that must never sit bare in maths. Single letters are
# excluded deliberately: "m" is a variable far more often than it is metres.
BARE_WORDS = (
    'cm',
    'mm',
    'km',
    'kg',
    'ft',
    'in',
    'sec',
    'min',
    'hr',
    'hrs',
    'and',
    'or',
    'if',
    'then',
    'for',
    'all',
    'is',
    'are',
    'the',
)

MATH_SPAN = re.compile(r'(?<!\\)\$\$(.+?)(?<!\\)\$\$|(?<!\\)\$(.+?)(?<!\\)\$', re.S)


def math_spans(markdown):
    """Every maths fragment, honouring \\$ as a literal dollar sign."""
    return [display or inline for display, inline in MATH_SPAN.findall(markdown or '')]


def italic_word_hits(markdown):
    """Bare unit/connective words sitting inside maths, outside \\text{}."""
    hits = []
    for span in math_spans(markdown):
        stripped = re.sub(r'\\(?:text|mathrm|operatorname)\s*\{[^{}]*\}', ' ', span)
        # Row-spacing directives carry a real length unit -- "\\[2mm]" is not
        # the word "mm" rendered in italics, and flagging it buries the ones
        # that are.
        stripped = re.sub(r'\\\\\s*\[[^\]]*\]', ' ', stripped)
        stripped = re.sub(r'\{[^{}]*\}', ' ', stripped)  # array column specs
        stripped = re.sub(r'\\[a-zA-Z]+', ' ', stripped)
        for word in BARE_WORDS:
            if re.search(r'(?<![A-Za-z])' + word + r'(?![A-Za-z])', stripped):
                hits.append(word)
    return sorted(set(hits))


def katex_failures(items, katex_path, node='node'):
    """Render every span through the site's own KaTeX build."""
    if not os.path.exists(katex_path):
        return None
    with tempfile.TemporaryDirectory() as directory:
        payload = os.path.join(directory, 'spans.json')
        script = os.path.join(directory, 'check.js')
        with open(payload, 'w', encoding='utf-8') as handle:
            json.dump(items, handle)
        with open(script, 'w', encoding='utf-8') as handle:
            handle.write(
                "const katex=require(%s);const fs=require('fs');\n"
                "const items=JSON.parse(fs.readFileSync(process.argv[2],'utf8'));\n"
                "const bad=[];\n"
                "for(const it of items){try{katex.renderToString(it.tex,"
                "{displayMode:false,throwOnError:true,strict:false});}\n"
                "catch(e){bad.push({id:it.id,tex:it.tex.slice(0,90),"
                "msg:String(e.message).slice(0,90)});}}\n"
                "console.log(JSON.stringify(bad));\n"
                % json.dumps(katex_path.replace('\\', '/'))
            )
        try:
            done = subprocess.run(
                [node, script, payload], capture_output=True, timeout=900
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
        if done.returncode != 0:
            return None
        return json.loads(done.stdout.decode('utf-8', 'replace') or '[]')


def source_texts(year, season, round_slug, cache_dir, workdir):
    """Re-derive each problem's own PDF text, by number."""
    pdf = os.path.join(cache_dir, f"{year}_{season}_{round_slug}_problems.pdf")
    if not os.path.exists(pdf):
        return {}
    out = os.path.join(workdir, f"{year}_{season}_{round_slug}")
    written, _ = split.split_round(pdf, out, 'p{nn}')
    return {index: text for index, (_id, _path, text) in enumerate(written, start=1)}


def audit(manifest_dir, cache_dir, workdir, katex_path):
    problems_total = 0
    invented, unmatchable, italics, rounds = [], [], [], []
    spans = []

    for path in sorted(glob.glob(os.path.join(manifest_dir, '*.json'))):
        with open(path, encoding='utf-8') as handle:
            manifest = json.load(handle)
        year = manifest['year']
        _, season, round_slug = manifest['contest_key'].split('_', 2)
        texts = source_texts(year, season, round_slug, cache_dir, workdir)
        problems = manifest['problems']
        problems_total += len(problems)

        for problem in problems:
            problem_id = (
                f"{year % 100:02d}_hmmt_{season}_{round_slug}_p{problem['num']:02d}"
            )
            source = texts.get(problem['num'])
            if source is not None:
                unknown = verify._unknown_numbers(
                    verify.statement_numbers(problem['md']), source
                )
                if unknown:
                    invented.append((problem_id, unknown))
            hits = italic_word_hits(problem['md'])
            if hits:
                italics.append((problem_id, hits))
            for tex in math_spans(problem['md']):
                spans.append({'id': problem_id, 'tex': tex})
            spans.append({'id': problem_id + ' [answer]', 'tex': problem['answer']})

        unresolved = manifest.get('unresolved_figures') or []
        errors = manifest.get('blocked_by') or []
        if unresolved or errors:
            rounds.append((os.path.basename(path), len(unresolved), errors))

    try:
        from services.math_answers import parse_math

        for path in sorted(glob.glob(os.path.join(manifest_dir, '*.json'))):
            with open(path, encoding='utf-8') as handle:
                manifest = json.load(handle)
            _, season, round_slug = manifest['contest_key'].split('_', 2)
            for problem in manifest['problems']:
                if parse_math(problem['answer']) is None:
                    unmatchable.append(
                        (
                            f"{manifest['year'] % 100:02d}_hmmt_{season}_"
                            f"{round_slug}_p{problem['num']:02d}",
                            problem['answer'],
                        )
                    )
    except ImportError:
        unmatchable = None

    return {
        'problems': problems_total,
        'spans': spans,
        'invented': invented,
        'italics': italics,
        'unmatchable': unmatchable,
        'rounds_needing_attention': rounds,
        'katex': katex_failures(spans, katex_path),
    }


def main(argv=None):
    here = os.path.dirname(os.path.abspath(__file__))
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--manifests', default=os.path.join(here, 'manifests'))
    parser.add_argument('--cache', default=os.path.join(here, 'cache'))
    parser.add_argument('--workdir', default=os.path.join(here, 'pages'))
    parser.add_argument(
        '--katex',
        default=os.path.abspath(
            os.path.join(here, '..', '..', 'assets', 'js', 'katex.min.js')
        ),
    )
    parser.add_argument('--json')
    args = parser.parse_args(argv)

    report = audit(args.manifests, args.cache, args.workdir, args.katex)
    total = report['problems']
    print(
        f"{total} problems across "
        f"{len(glob.glob(os.path.join(args.manifests, '*.json')))} rounds, "
        f"{len(report['spans'])} maths spans\n"
    )

    def section(label, rows, formatter):
        print(f"{label}: {len(rows)}")
        for row in rows[:12]:
            print(f"    {formatter(row)}")
        if len(rows) > 12:
            print(f"    ... and {len(rows) - 12} more")

    katex = report['katex']
    if katex is None:
        print('KaTeX render failures: not checked (node or katex.min.js unavailable)')
    else:
        section(
            'KaTeX render failures',
            katex,
            lambda r: f"{r['id']}: {r['msg']}  |  {r['tex']}",
        )
    section(
        'statements asserting numbers not in the source PDF',
        report['invented'],
        lambda r: f"{r[0]}: {r[1]}",
    )
    section(
        'bare units/words italicised inside maths',
        report['italics'],
        lambda r: f"{r[0]}: {r[1]}",
    )
    if report['unmatchable'] is None:
        print('unmatchable answers: not checked (sympy unavailable)')
    else:
        section(
            'answers that only match as an exact string',
            report['unmatchable'],
            lambda r: f"{r[0]}: {r[1][:60]}",
        )
    section(
        'rounds with held-back figures or blocking errors',
        report['rounds_needing_attention'],
        lambda r: f"{r[0]}: {r[1]} held back, {len(r[2])} error(s)",
    )

    if args.json:
        with open(args.json, 'w', encoding='utf-8') as handle:
            json.dump(
                {k: v for k, v in report.items() if k != 'spans'},
                handle,
                indent=1,
                ensure_ascii=False,
            )
        print(f"\nwrote {args.json}")
    return 0


if __name__ == '__main__':
    sys.exit(main())
