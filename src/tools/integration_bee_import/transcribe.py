"""Transcribe Integration Bee problems into LaTeX with their answers.

The Bee is the easiest kind of paper to transcribe and the least forgiving.
Easy, because there is no prose, no diagram and no answer choice: every
problem is one integral, and every answer is one expression. Unforgiving,
because that means the entire problem is notation -- a missed exponent or a
dropped limit of integration changes the problem into a different, usually
still plausible, one. There is no surrounding sentence to make the error
obvious later, so the checks in ``verify.py`` matter more here than they would
on a worded contest.

Two shapes, matching the two in ``split.py``:

* **Deck problems** are transcribed one at a time from the pair of slides
  ``split.py`` identified. Both slides go in the same request: the statement
  slide is the clean copy of the integral, and the answer slide repeats it
  with the answer underneath, which makes the answer slide a free second
  reading of the integrand.
* **Qualifier problems** come from two documents that must be read together
  but cannot be read at the same time -- the paper has 20-25 integrals and the
  key has 20-25 answers, in matching printed order. Each is transcribed in one
  pass over its own pages and the two are joined on the printed number, which
  is checked to be a bijection.

Answers are captured in the paper's own notation rather than normalised.
``services.math_answers`` compares by value, so a solver who writes an
equivalent form is still marked correct, and rewriting here would only lose
the form the Bee itself printed.
"""

import argparse
import base64
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import archive  # noqa: E402
import pdfpages  # noqa: E402
import split  # noqa: E402
from fetch_bee import main_path, qualifier_path  # noqa: E402

MODEL = 'claude-opus-5'
PROBLEM_MAX_TOKENS = 4000
PAGE_MAX_TOKENS = 16000

WORK_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'work')
MANIFEST_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'raw')
DEFAULT_KEY_FILE = Path.home() / 'Downloads' / 'antkey.txt'


def load_api_key(path=None):
    """Read the API key from the environment, else a local file."""
    key = os.environ.get('ANTHROPIC_API_KEY')
    if key:
        return key.strip()
    return Path(path or DEFAULT_KEY_FILE).read_text(encoding='utf-8').strip()


# The notation rules are the same for both prompts and are the whole job, so
# they live in one place and are quoted into each.
_NOTATION_RULES = """\
- The renderer is KaTeX. Do not use \\hdots, \\mbox, \\textdollar, \\multicolumn, \
tabular, \\begin{align}, or \\operatorname*. Use \\cdots, \\ldots, \\text{...} \
and \\operatorname{...} instead.
- Every \\left must have a matching \\right. Where an ellipsis elides the \
nesting so they cannot be paired -- a tower of absolute values written \
||||x|-a|-b|-c|-\\cdots| -- use plain | bars throughout instead, which need \
no pairing. \\left|...\\cdots\\right| does not render.
- Transcribe exactly what is printed. Do not evaluate, simplify, rationalise, \
re-order, or "correct" anything, and do not solve the integral.
- These papers write \\log for the natural logarithm. Keep \\log; never change \
it to \\ln.
- Reproduce the integration variable and the differential as printed \
(\\,dx, \\,dt, ...), and reproduce both limits of a definite integral exactly, \
including \\infty and negative limits.
- Watch exponents and subscripts specifically. x^2, x_2, x^{2n} and 2^x are \
four different things and the difference is a few pixels.\
"""

PROBLEM_PROMPT = f"""\
You transcribe integrals from MIT Integration Bee competition slides into \
LaTeX, for display on an online judge.

You are given two slides for the same problem: first the integral alone, then \
the same integral with its official answer printed after an equals sign. Read \
the integral from both slides and transcribe the reading they agree on.

{_NOTATION_RULES}

Return two things.

"statement": the integral alone, as a display-math block, i.e. exactly \
"$$...$$" with nothing before or after it. Do not include the slide title, \
the problem number, or the answer.

"answer": the official answer as a bare LaTeX expression -- no $ delimiters, \
no "=", no surrounding words, and no "+C" constant of integration even if the \
slide prints one. Keep the answer in the form the slide prints it: if it \
shows \\frac{{326}}{{e}}, give \\frac{{326}}{{e}}, not 119.9. If the slide \
shows no answer, or the answer is a remark rather than a value, return an \
empty string.\
"""

PROBLEM_SCHEMA = {
    'type': 'object',
    'properties': {
        'statement': {'type': 'string'},
        'answer': {'type': 'string'},
    },
    'required': ['statement', 'answer'],
    'additionalProperties': False,
}

PAPER_PROMPT = f"""\
You transcribe the MIT Integration Bee qualifying exam into LaTeX, for display \
on an online judge.

These pages are one printed exam: a numbered list of integrals, usually set in \
two columns. Read the columns in the order the numbering runs, not in visual \
left-to-right order, and return every numbered problem on these pages exactly \
once, with the number as printed.

Ignore the header, the instructions paragraph, the name and email fields, and \
any "Good luck" line. Those are not problems.

{_NOTATION_RULES}

For each problem give "num" (the printed number) and "statement": the integral \
alone as a display-math block, i.e. exactly "$$...$$" with nothing before or \
after it, and without the problem number.\
"""

PAPER_SCHEMA = {
    'type': 'object',
    'properties': {
        'problems': {
            'type': 'array',
            'items': {
                'type': 'object',
                'properties': {
                    'num': {'type': 'integer'},
                    'statement': {'type': 'string'},
                },
                'required': ['num', 'statement'],
                'additionalProperties': False,
            },
        },
    },
    'required': ['problems'],
    'additionalProperties': False,
}

KEY_PROMPT = f"""\
These pages are the official answer key to an MIT Integration Bee qualifying \
exam: a numbered list of answers, one per problem, sometimes in two columns.

Return every numbered answer on these pages exactly once, as a bare LaTeX \
expression -- no $ delimiters, no "=", no surrounding words, and no "+C" \
constant of integration even if the key prints one.

{_NOTATION_RULES}

Keep each answer in the form the key prints it; do not evaluate it to a \
decimal. Where the key prints a value and then its decimal expansion, give \
only the exact value. If an entry is a remark rather than a value (for \
example "diverges"), return an empty string for it.\
"""

KEY_SCHEMA = {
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


def _ask(client, system, blocks, schema, max_tokens, effort='high', retries=3):
    last_error = None
    for attempt in range(retries):
        try:
            response = client.messages.create(
                model=MODEL,
                max_tokens=max_tokens,
                thinking={'type': 'adaptive'},
                # The instructions are identical on every call, so caching
                # them turns the per-problem prompt into a cache read.
                system=[
                    {
                        'type': 'text',
                        'text': system,
                        'cache_control': {'type': 'ephemeral'},
                    }
                ],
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
        except Exception as error:  # noqa: BLE001 - retried, then reported
            last_error = error
            if attempt < retries - 1:
                time.sleep(2.0 * (attempt + 1))
    raise RuntimeError(f"transcription failed after {retries} attempts: {last_error}")


def transcribe_deck(client, year, round_slug, effort='high', progress=None):
    """Transcribe one main-competition deck. Returns (record, errors)."""
    pdf_path = main_path(year, round_slug)
    if not os.path.exists(pdf_path):
        raise FileNotFoundError(f"{pdf_path} is missing; run fetch_bee.py first")

    problems = split.split_deck(pdfpages.page_headers(pdf_path))
    images = pdfpages.render_pages(
        pdf_path, os.path.join(WORK_DIR, f"{year}_{round_slug}")
    )

    entries, errors = [], []
    tokens_in = tokens_out = 0
    for position, problem in enumerate(problems, start=1):
        statement_image = images[problem['statement_page'] - 1]
        answer_image = images[problem['answer_page'] - 1]
        blocks = [
            {'type': 'text', 'text': 'Slide 1 of 2 -- the integral:'},
            _image_block(statement_image),
            {'type': 'text', 'text': 'Slide 2 of 2 -- the same integral, answered:'},
            _image_block(answer_image),
        ]
        try:
            result, usage = _ask(
                client,
                PROBLEM_PROMPT,
                blocks,
                PROBLEM_SCHEMA,
                PROBLEM_MAX_TOKENS,
                effort,
            )
        except RuntimeError as error:
            errors.append(
                f"{year} {round_slug} slide {problem['statement_page']}: {error}"
            )
            continue
        tokens_in += usage.input_tokens
        tokens_out += usage.output_tokens
        entries.append(
            {
                **problem,
                'position': position,
                'md': (result['statement'] or '').strip(),
                'answer': (result['answer'] or '').strip(),
            }
        )
        if progress:
            progress(position, len(problems), entries[-1])

    record = {
        'source': 'deck',
        'year': year,
        'round_slug': round_slug,
        'pdf': os.path.basename(pdf_path),
        'url': archive.main_url(year, round_slug),
        'problems': entries,
        'tokens': {'input': tokens_in, 'output': tokens_out},
    }
    return record, errors


def transcribe_qualifier(client, year, effort='high'):
    """Transcribe one qualifying exam and its key. Returns (record, errors)."""
    test_pdf = qualifier_path(year, 'test')
    key_pdf = qualifier_path(year, 'answers')
    for path in (test_pdf, key_pdf):
        if not os.path.exists(path):
            raise FileNotFoundError(f"{path} is missing; run fetch_bee.py first")

    test_images = pdfpages.render_pages(
        test_pdf, os.path.join(WORK_DIR, f"qual_{year}_test"), pdfpages.QUALIFIER_DPI
    )
    key_images = pdfpages.render_pages(
        key_pdf, os.path.join(WORK_DIR, f"qual_{year}_answers"), pdfpages.QUALIFIER_DPI
    )

    paper, paper_usage = _ask(
        client,
        PAPER_PROMPT,
        [_image_block(page) for page in test_images]
        + [{'type': 'text', 'text': 'Transcribe every problem on this exam.'}],
        PAPER_SCHEMA,
        PAGE_MAX_TOKENS,
        effort,
    )
    key, key_usage = _ask(
        client,
        KEY_PROMPT,
        [_image_block(page) for page in key_images]
        + [{'type': 'text', 'text': 'Extract every answer.'}],
        KEY_SCHEMA,
        PAGE_MAX_TOKENS,
        effort,
    )

    answers = {entry['num']: (entry['answer'] or '').strip() for entry in key['answers']}
    errors = []
    numbers = [entry['num'] for entry in paper['problems']]
    if len(numbers) != len(set(numbers)):
        errors.append(f"{year} qualifier: the paper transcription repeats a number")
    if sorted(numbers) != list(range(1, len(numbers) + 1)):
        errors.append(
            f"{year} qualifier: paper numbering is {sorted(numbers)}, "
            f"expected 1..{len(numbers)}"
        )
    # The key is the only independent statement of how many problems the paper
    # had, so a mismatch means one of the two transcriptions dropped or
    # invented an entry -- which is exactly the failure that would otherwise
    # slide every later answer onto the wrong problem.
    if set(answers) != set(numbers):
        errors.append(
            f"{year} qualifier: paper has problems {sorted(numbers)} but the key "
            f"has {sorted(answers)}"
        )

    entries = [
        {
            'printed_num': entry['num'],
            'position': entry['num'],
            'label': 'Qualifying Exam',
            'round': 'qualifier',
            'md': (entry['statement'] or '').strip(),
            'answer': answers.get(entry['num'], ''),
        }
        for entry in sorted(paper['problems'], key=lambda item: item['num'])
    ]

    record = {
        'source': 'qualifier',
        'year': year,
        'round_slug': 'qualifier',
        'pdf': os.path.basename(test_pdf),
        'url': archive.qualifier_url(year, 'test'),
        'answers_url': archive.qualifier_url(year, 'answers'),
        'problems': entries,
        'tokens': {
            'input': paper_usage.input_tokens + key_usage.input_tokens,
            'output': paper_usage.output_tokens + key_usage.output_tokens,
        },
    }
    return record, errors


def record_path(year, round_slug, directory=MANIFEST_DIR):
    return os.path.join(directory, f"{year}_{round_slug}.json")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--year', type=int, action='append', help='repeatable')
    parser.add_argument(
        '--round',
        action='append',
        help="repeatable: qualifier, or one of " + ', '.join(archive.MAIN_ROUNDS),
    )
    parser.add_argument('--effort', default='high')
    parser.add_argument('--out', default=MANIFEST_DIR)
    parser.add_argument(
        '--force', action='store_true', help='re-transcribe documents already done'
    )
    parser.add_argument('--key-file', default=None)
    args = parser.parse_args(argv)

    import anthropic

    client = anthropic.Anthropic(api_key=load_api_key(args.key_file))
    os.makedirs(args.out, exist_ok=True)
    os.makedirs(WORK_DIR, exist_ok=True)

    jobs = []
    for year in args.year or sorted(
        set(archive.QUALIFIER_YEARS) | set(archive.MAIN_YEARS)
    ):
        wanted = args.round or ['qualifier', *archive.MAIN_ROUNDS]
        for round_slug in wanted:
            if round_slug == 'qualifier':
                if year in archive.QUALIFIER_YEARS:
                    jobs.append((year, 'qualifier'))
            elif year in archive.MAIN_YEARS:
                jobs.append((year, round_slug))

    failures, done = [], 0
    for year, round_slug in jobs:
        destination = record_path(year, round_slug, args.out)
        if os.path.exists(destination) and not args.force:
            print(f"{year} {round_slug}: already transcribed")
            continue
        print(f"{year} {round_slug}: transcribing...", flush=True)
        try:
            if round_slug == 'qualifier':
                record, errors = transcribe_qualifier(client, year, args.effort)
            else:
                record, errors = transcribe_deck(client, year, round_slug, args.effort)
        except (FileNotFoundError, RuntimeError, split.SplitError) as error:
            print(f"  FAILED: {error}")
            failures.append(f"{year} {round_slug}: {error}")
            continue
        with open(destination, 'w', encoding='utf-8') as handle:
            json.dump(record, handle, ensure_ascii=False, indent=1)
        blank = sum(1 for entry in record['problems'] if not entry['answer'])
        print(
            f"  {len(record['problems'])} problems, {blank} without an answer, "
            f"{record['tokens']['output']} output tokens -> "
            f"{os.path.basename(destination)}"
        )
        for error in errors:
            print(f"  WARNING: {error}")
            failures.append(error)
        done += 1

    print(f"\ntranscribed {done} documents")
    for failure in failures:
        print(f"  {failure}")
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
