"""Transcribe a CEMC problem image into Markdown + LaTeX via the Claude API.

The model is asked for structured output rather than finished Markdown: it
returns the statement, the answer choices as bare values, and a judgement about
the diagram. Assembly into house format happens in `build.py`, so the rendering
of answer choices stays deterministic and identical across models — only the
transcription itself is being compared.

The diagram judgement is the interesting part. `figures.py` can find where a
diagram is, but not whether it is really a diagram: a number triangle or a
column addition is tabular content that belongs in a LaTeX `array`, while a
geometry figure has to stay raster. That call needs to read the problem, so the
model makes it.
"""

import base64
import os
from pathlib import Path

import anthropic

DEFAULT_KEY_FILE = Path.home() / 'Downloads' / 'antkey.txt'

# Every model in the comparison sees exactly this text.
SYSTEM_PROMPT = """\
You transcribe mathematics competition problems from images into Markdown with \
LaTeX, for display on an online judge.

Transcribe what is printed. Do not fix, reword, simplify, or solve anything, and \
do not add commentary.

Rules:
- Omit the leading problem number ("3.", "21." and so on). Start at the text.
- Wrap every mathematical expression in $...$ inline math. Ordinary prose stays \
outside the math delimiters.
- The renderer is KaTeX. Never use \\hdots, \\mbox, \\textdollar, \\multicolumn, or \
the tabular environment. Use \\cdots, \\text{...}, \\$, and the array environment \
instead. Array column specifications must be plain letters such as {rrr} or \
{c|c}: KaTeX does not implement the @{...} inter-column form, so {r@{\\;}r} \
fails to render.
- Put the answer choices in `choices`, in order, as bare values with no "(A)" \
label and no surrounding $...$ — just the LaTeX for the value itself, e.g. \
"-19" or "m<n<p" or "\\frac{1}{2}". If the problem shows no answer choices, \
return an empty list.
- Diagrams:
  * A geometric figure, graph, coordinate grid, number line, or picture cannot \
be written faithfully as LaTeX. Set figure_kind to "raster" and put a [[FIG1]] \
marker (then [[FIG2]], ...) in the statement at the point where each belongs.
  * Content that only looks like a diagram but is really tabular — a column \
addition, a triangle or grid of numbers, an array with arrows between entries — \
should be written inline as a $$\\begin{array}...\\end{array}$$ block in the \
statement. Set figure_kind to "latex". Prefer this whenever it is faithful.
  * If there is no diagram at all, set figure_kind to "none".

Getting every number, exponent, subscript, and minus sign exactly right matters \
more than anything else here."""

SCHEMA = {
    'type': 'object',
    'properties': {
        'statement': {
            'type': 'string',
            'description': 'The problem statement in Markdown with $...$ math, '
            'including any [[FIGn]] markers or array blocks. '
            'Excludes the answer choices.',
        },
        'choices': {
            'type': 'array',
            'items': {'type': 'string'},
            'description': 'Answer choices in order, bare values without labels '
            'or $ delimiters. Empty if none are shown.',
        },
        'figure_kind': {
            'type': 'string',
            'enum': ['none', 'raster', 'latex'],
            'description': 'Whether the problem has no diagram, a diagram that '
            'must stay an image, or one written out as LaTeX.',
        },
        'figure_count': {
            'type': 'integer',
            'description': 'Number of [[FIGn]] markers used; 0 unless '
            'figure_kind is "raster".',
        },
    },
    'required': ['statement', 'choices', 'figure_kind', 'figure_count'],
    'additionalProperties': False,
}


def load_api_key(path=None):
    """Read the API key from the environment or a local file."""
    key = os.environ.get('ANTHROPIC_API_KEY')
    if key:
        return key.strip()
    path = Path(path) if path else DEFAULT_KEY_FILE
    return path.read_text(encoding='utf-8').strip()


def client(api_key=None):
    return anthropic.Anthropic(api_key=api_key or load_api_key())


def image_block(image_path):
    data = base64.standard_b64encode(Path(image_path).read_bytes()).decode()
    return {
        'type': 'image',
        'source': {'type': 'base64', 'media_type': 'image/png', 'data': data},
    }


def request_params(model, image_path):
    """The request body, shared by the live and batch paths."""
    return {
        'model': model,
        'max_tokens': 4096,
        'system': [
            {
                'type': 'text',
                'text': SYSTEM_PROMPT,
                'cache_control': {'type': 'ephemeral'},
            }
        ],
        'output_config': {'format': {'type': 'json_schema', 'schema': SCHEMA}},
        'messages': [
            {
                'role': 'user',
                'content': [
                    image_block(image_path),
                    {'type': 'text', 'text': 'Transcribe this problem.'},
                ],
            }
        ],
    }


def parse(message):
    """Pull the JSON object out of a completed message."""
    import json

    text = next(b.text for b in message.content if b.type == 'text')
    return json.loads(text)


def transcribe(api, model, image_path):
    """One synchronous transcription. Returns (result_dict, usage)."""
    message = api.messages.create(**request_params(model, image_path))
    return parse(message), message.usage
