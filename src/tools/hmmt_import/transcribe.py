"""Transcribe HMMT problems into LaTeX, with their figures.

Statements are transcribed one problem at a time from the per-problem images
``split.py`` produces; answers come from the round's solutions PDF in a single
pass, because an answer is one short line and paying a request per problem for
it would triple the cost for nothing.

Figures are the reason the work is per-problem. Three kinds of picture turn up
in an HMMT paper and they need opposite treatment, which is a judgement only
something that has read the problem can make:

* **Tabular** -- a grid of numbers, a column addition, an array with arrows.
  These are faithfully expressible as a LaTeX ``array`` and should be, so the
  statement stays searchable, selectable, and legible at any zoom.
* **Genuinely pictorial** -- a geometry diagram, a graph, a number line. No
  LaTeX will reproduce it, so the region is cropped out of the page image and
  referenced from the statement.
* **Decorative** -- HMMT's Theme round floats a cartoon beside every problem.
  It carries no information; keeping it would just be noise.

So the model classifies and places the figures, and ``cemc_convert.figures``
independently finds how many diagram regions the image actually contains. If
the model asks for more figures than exist, the problem is refused rather than
written with a broken image reference.
"""

import argparse
import base64
import json
import os
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import archive  # noqa: E402
import pdfpages  # noqa: E402
import latexnums  # noqa: E402
import split  # noqa: E402
import verify  # noqa: E402
import sparsefig  # noqa: E402
from cemc_convert import figures  # noqa: E402

MODEL = 'claude-opus-5'
MAX_TOKENS = 8000
ANSWER_MAX_TOKENS = 16000

REPO_ROOT = Path(__file__).resolve().parents[3]
STATIC_ROOT = REPO_ROOT / 'data' / 'static'
DEFAULT_KEY_FILE = Path.home() / 'Downloads' / 'antkey.txt'


def load_api_key(path=None):
    """Read the API key from the environment, else a local file."""
    key = os.environ.get('ANTHROPIC_API_KEY')
    if key:
        return key.strip()
    return Path(path or DEFAULT_KEY_FILE).read_text(encoding='utf-8').strip()


STATEMENT_PROMPT = """\
You transcribe mathematics competition problems from images into Markdown with \
LaTeX, for display on an online judge.

Transcribe exactly what is printed. Do not fix, reword, simplify, or solve \
anything, and do not add commentary. Getting every number, exponent, subscript \
and sign right matters more than anything else here.

Rules:
- Omit the leading problem number ("3.", "21."), and omit the bracketed point \
value some rounds print before the statement (e.g. "[17]"). Start at the text.
- Wrap every mathematical expression in $...$ inline math, or $$...$$ for \
display. Ordinary prose stays outside the delimiters.
- EVERY number is a mathematical quantity and must be wrapped, including bare \
ones in prose. "a regular 6-sided die" is wrong; write "a regular \
$6$-sided die". "If she gets a 1 or 2" is wrong; write "If she gets a $1$ or \
$2$". Do not wrap some numbers in a sentence and leave others bare.
- Single variables are the same: write $n$, not a bare n.
- Words and units inside maths must be wrapped in \\text{...}. Writing \
"$31 cm$" renders "cm" as italic c times m; write "$31\\text{ cm}$". The same \
goes for words like "and" or "or" appearing inside a formula.
- The renderer is KaTeX. Never use \\hdots, \\mbox, \\textdollar, \\multicolumn, \
tabular, or any align environment. Use \\cdots, \\ldots, \\text{...}, \\$, and \
the array environment instead. An array's column spec may contain only l, c, r \
and | -- KaTeX rejects @{...} spacing specs.
- Every \\left must have a matching \\right. Where nesting is elided by an \
ellipsis and they cannot be paired, write plain | ... | instead.
- The papers italicise a term where they define it. Use raw HTML \
<em>...</em> for that, never single asterisks -- asterisks are not emphasis in \
this renderer and would render literally.

Figures -- classify what you see and set figure_kind:
- "latex": content that looks like a picture but is really tabular -- a grid \
or triangle of numbers, a column addition, a small table. Write it inline as a \
$$\\begin{array}...\\end{array}$$ block in the statement. Prefer this whenever \
it is faithful; it reads far better than an image.
- "raster": a genuine diagram -- a geometry figure, graph, coordinate grid, or \
number line -- that no LaTeX would reproduce. Put a [[FIG1]] marker (then \
[[FIG2]], ...) in the statement exactly where each belongs in reading order, \
and set figure_count to how many you used.
- "none": there is no diagram, OR the only picture is a decorative \
illustration that carries no information the statement depends on. Some rounds \
print a small cartoon beside every problem purely as decoration -- if the \
statement still makes complete sense without the picture, it is decoration. \
Set "none" and do not reference it.\
"""

STATEMENT_SCHEMA = {
    'type': 'object',
    'properties': {
        'md': {
            'type': 'string',
            'description': 'The statement in Markdown with $...$ maths, '
            'including any [[FIGn]] markers or array blocks.',
        },
        'figure_kind': {
            'type': 'string',
            'enum': ['none', 'raster', 'latex'],
        },
        'figure_count': {
            'type': 'integer',
            'description': 'Number of [[FIGn]] markers used; 0 unless '
            'figure_kind is "raster".',
        },
    },
    'required': ['md', 'figure_kind', 'figure_count'],
    'additionalProperties': False,
}

ANSWER_PROMPT = """\
These pages are the official solutions to a competition maths paper. Each \
problem shows its answer in a box after the word "Answer:".

Extract only the answers; ignore the solution text entirely. Give each \
problem's number as printed and its boxed answer as LaTeX, exactly as printed \
-- no surrounding $ delimiters and no words.

Keep the paper's own form: if it prints \\frac{3}{40}, give \\frac{3}{40}, not \
0.075. Do not evaluate, simplify, or rationalise. Where the paper prints a \
value and then its decimal expansion (e.g. \\frac{158}{5} = 31.6), give only \
the exact value. Use only KaTeX-supported LaTeX.

If a problem has no single short answer -- the solutions say "see below", the \
answer is a proof, or it is an estimation problem scored on a formula -- give \
the empty string.

Every problem on these pages must appear exactly once.\
"""

ANSWER_SCHEMA = {
    'type': 'object',
    'properties': {
        'answers': {
            'type': 'array',
            'items': {
                'type': 'object',
                'properties': {
                    'num': {'type': 'integer'},
                    'answer': {'type': 'string'},
                },
                'required': ['num', 'answer'],
                'additionalProperties': False,
            },
        },
    },
    'required': ['answers'],
    'additionalProperties': False,
}


def _image_block(path):
    data = base64.standard_b64encode(Path(path).read_bytes()).decode('ascii')
    return {
        'type': 'image',
        'source': {'type': 'base64', 'media_type': 'image/png', 'data': data},
    }


def _ask(client, system, blocks, schema, max_tokens, effort='high'):
    response = client.messages.create(
        model=MODEL,
        max_tokens=max_tokens,
        thinking={'type': 'adaptive'},
        # The instructions are identical on every call, so caching them turns
        # the per-problem prompt cost into a cache read.
        system=[{'type': 'text', 'text': system, 'cache_control': {'type': 'ephemeral'}}],
        output_config={
            'effort': effort,
            'format': {'type': 'json_schema', 'schema': schema},
        },
        messages=[{'role': 'user', 'content': blocks}],
    )
    if response.stop_reason == 'refusal':
        raise RuntimeError('refused by the model')
    if response.stop_reason == 'max_tokens':
        raise RuntimeError(f'hit max_tokens ({max_tokens})')
    text = next(b.text for b in response.content if b.type == 'text')
    return json.loads(text), response.usage


def transcribe_statement(client, image_path, effort='high'):
    return _ask(
        client,
        STATEMENT_PROMPT,
        [_image_block(image_path), {'type': 'text', 'text': 'Transcribe this problem.'}],
        STATEMENT_SCHEMA,
        MAX_TOKENS,
        effort,
    )


def transcribe_answers(client, solutions_pdf, effort='high'):
    pages = pdfpages.render_pages(solutions_pdf)
    blocks = [_image_block(page) for page in pages]
    blocks.append({'type': 'text', 'text': 'Extract the answers.'})
    return _ask(client, ANSWER_PROMPT, blocks, ANSWER_SCHEMA, ANSWER_MAX_TOKENS, effort)


def crop_dir(year, season, round_slug):
    return STATIC_ROOT / f"hmmt_{season}_{round_slug}" / str(year) / 'crops'


def crop_url(year, season, round_slug, problem_id, index):
    name = f"{problem_id}_fig.png" if index == 1 else f"{problem_id}_fig{index}.png"
    return f"/static/hmmt_{season}_{round_slug}/{year}/crops/{name}"


def place_figures(statement, image_path, problem_id, year, season, round_slug):
    """Crop the diagrams a statement asks for and link them in.

    Raises when the model asks for more figures than the image actually
    contains: a statement referencing an image that was never cropped is worse
    than no statement, because nothing downstream would notice.
    """
    markers = sorted(set(re.findall(r'\[\[FIG(\d+)\]\]', statement)), key=int)
    if not markers:
        return statement, 0
    boxes, how = sparsefig.detect(str(image_path), len(markers))
    if len(boxes) < len(markers):
        raise ValueError(
            f"{len(markers)} figure marker(s) but the detector "
            f"found {len(boxes)} region(s)"
        )
    destinations = [
        crop_dir(year, season, round_slug)
        / (f"{problem_id}_fig.png" if i == 1 else f"{problem_id}_fig{i}.png")
        for i in range(1, len(markers) + 1)
    ]
    figures.crop_figures(str(image_path), boxes[: len(markers)], destinations)
    for index, marker in enumerate(markers, start=1):
        url = crop_url(year, season, round_slug, problem_id, index)
        statement = statement.replace(f"[[FIG{marker}]]", f'<img src="{url}">')
    return statement, len(markers)


def transcribe_round(
    client, year, season, round_slug, workdir, effort='high', progress=None
):
    """Transcribe one round into an import manifest. Returns (manifest, errors)."""
    from fetch_hmmt import cache_path

    problems_pdf = cache_path(year, season, round_slug, 'problems')
    solutions_pdf = cache_path(year, season, round_slug, 'solutions')
    for path in (problems_pdf, solutions_pdf):
        if not os.path.exists(path):
            raise FileNotFoundError(f"{path} is missing; run fetch_hmmt.py first")

    identifier = f"{year % 100:02d}_hmmt_{season}_{round_slug}_p{{nn}}"
    images_dir = os.path.join(workdir, f"{year}_{season}_{round_slug}")
    written, split_warning = split.split_round(problems_pdf, images_dir, identifier)
    if not written:
        raise RuntimeError('splitting produced no problems')

    answers, answer_usage = transcribe_answers(client, solutions_pdf, effort)
    by_number = {
        entry['num']: (entry['answer'] or '').strip() for entry in answers['answers']
    }

    warnings = [split_warning] if split_warning else []
    problems, kinds = [], {'none': 0, 'raster': 0, 'latex': 0}
    unresolved, numbered = [], []
    tokens_in = answer_usage.input_tokens
    tokens_out = answer_usage.output_tokens

    for index, (problem_id, image_path, page_text) in enumerate(written, start=1):
        result, usage = transcribe_statement(client, image_path, effort)
        tokens_in += usage.input_tokens
        tokens_out += usage.output_tokens
        kinds[result['figure_kind']] = kinds.get(result['figure_kind'], 0) + 1
        try:
            statement, figure_count = place_figures(
                result['md'], image_path, problem_id, year, season, round_slug
            )
        except ValueError as error:
            # One problem's figures being unresolvable is not a reason to throw
            # away the other 35 in the round, which have already been paid for.
            # It is held back with its reason instead, for a second pass.
            warnings.append(f"problem {index}: held back -- {error}")
            unresolved.append(index)
            numbered.append({'num': index, 'md': result['md'], 'answer': ''})
            continue
        statement = latexnums.wrap_numbers(statement)
        answer = by_number.get(index, '')
        if index not in by_number:
            warnings.append(f"problem {index}: no answer in the solutions")
        problems.append(
            {
                'num': index,
                'md': statement,
                'answer': answer,
                'figure_kind': result['figure_kind'],
                'figures': figure_count,
                'source_text': page_text,
            }
        )
        if progress:
            progress(index, len(written), result['figure_kind'])

    numbered = sorted(numbered + list(problems), key=lambda p: p['num'])
    dropped = [p['num'] for p in problems if not p['answer']]
    problems = [p for p in problems if p['answer']]
    if dropped:
        warnings.append(
            f"dropped {len(dropped)} problem(s) with no short answer: {dropped}"
        )

    errors, parse_warnings = verify.verify_per_problem(problems, numbered=numbered)
    warnings += parse_warnings

    manifest = {
        'contest_key': f"hmmt_{season}_{round_slug}",
        'year': year,
        'source_problems_pdf': archive.problems_url(year, season, round_slug),
        'source_solutions_pdf': archive.solutions_url(year, season, round_slug),
        'model': MODEL,
        'figure_kinds': kinds,
        'unresolved_figures': unresolved,
        'warnings': warnings,
        'usage': {'input_tokens': tokens_in, 'output_tokens': tokens_out},
        'problems': [
            {k: v for k, v in p.items() if k != 'source_text'} for p in problems
        ],
    }
    return manifest, errors


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--season', choices=('nov', 'feb'), required=True)
    parser.add_argument('--year', type=int)
    parser.add_argument('--round', dest='round_slug')
    parser.add_argument('--out', default='manifests')
    parser.add_argument('--workdir', default='pages')
    parser.add_argument(
        '--effort', default='high', choices=('low', 'medium', 'high', 'xhigh', 'max')
    )
    parser.add_argument('--limit', type=int)
    args = parser.parse_args(argv)

    import anthropic

    selected = archive.rounds(
        season=args.season, first_year=args.year, last_year=args.year
    )
    if args.round_slug:
        selected = [e for e in selected if e[2] == args.round_slug]
    if args.limit:
        selected = selected[: args.limit]
    if not selected:
        print('no rounds matched')
        return 1

    os.makedirs(args.out, exist_ok=True)
    client = anthropic.Anthropic(api_key=load_api_key())
    failures, total, tokens_in, tokens_out = [], 0, 0, 0

    for year, season, round_slug in selected:
        label = f"{year} {season} {round_slug}"
        destination = os.path.join(
            args.out, f"{year % 100:02d}_hmmt_{season}_{round_slug}.json"
        )
        if os.path.exists(destination):
            print(f"{label}: already transcribed, skipping")
            continue
        started = time.time()
        try:
            manifest, errors = transcribe_round(
                client, year, season, round_slug, args.workdir, args.effort
            )
        except Exception as error:  # noqa: BLE001 - reported, batch continues
            print(f"{label}: FAILED ({type(error).__name__}: {error})")
            failures.append(label)
            continue

        tokens_in += manifest['usage']['input_tokens']
        tokens_out += manifest['usage']['output_tokens']
        total += len(manifest['problems'])
        kinds = manifest['figure_kinds']
        print(
            f"{label}: {'OK ' if not errors else 'ERRORS'} "
            f"{len(manifest['problems'])} problems  "
            f"(figures: {kinds['none']} none / {kinds['latex']} latex / "
            f"{kinds['raster']} raster)  {time.time() - started:.0f}s"
        )
        for warning in manifest['warnings']:
            print(f"    warning: {warning}")
        for error in errors:
            print(f"    ERROR: {error}")
        if errors:
            failures.append(label)
            manifest['blocked_by'] = errors
        with open(destination, 'w', encoding='utf-8') as handle:
            json.dump(manifest, handle, indent=1, ensure_ascii=False)
            handle.write('\n')

    cost = tokens_in / 1e6 * 5 + tokens_out / 1e6 * 25
    print(f"\n{total} problems, {tokens_in} in / {tokens_out} out (~${cost:.2f})")
    if failures:
        print(f"{len(failures)} round(s) need attention: {', '.join(failures)}")
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
