"""Turn a transcribed CEMC statement into description.md / description.html.

The existing files are uniform: exactly four blocks, of which the first is the
`<img>` of the whole problem and the last three are boilerplate (the numeric
answer note, a rule, and the per-contest credit line). Conversion replaces only
the first block and copies the boilerplate through verbatim, so the licensing
text and any per-contest wording survive untouched.

Diagrams that survive as raster are cropped out of the source page by
`figures.detect_figures` and referenced from the statement; diagrams that are
really tabular (number triangles, column addition) are expected to arrive as
LaTeX in the transcription and produce no crop at all.
"""

import re
from pathlib import Path

from aops_import.md2html import md2html

REPO_ROOT = Path(__file__).resolve().parents[3]
METADATA_ROOT = REPO_ROOT / 'src' / 'metadata' / 'problems'
STATIC_ROOT = REPO_ROOT / 'data' / 'static'

PROBLEM_ID = re.compile(
    r'^(?P<yy>\d{2})_(?P<contest>cayley|fermat|pascal|gauss7|gauss8)'
    r'_p(?P<n>\d{2})$'
)

# KaTeX 0.18.4 ships everything the CEMC corpus needs except these. Keeping the
# list here rather than in the prompt means a bad transcription fails loudly
# instead of rendering as raw text on the problem page.
UNSUPPORTED = {
    r'\hdots': r'\cdots',
    r'\textdollar': r'\$',
    r'\mbox': r'\text',
    r'\begin{tabular}': r'\begin{array}',
    # KaTeX has no \multicolumn; a spanning header has to be faked with an
    # extra array column or dropped.
    r'\multicolumn': 'an extra array column',
    # LaTeX's @{...} inter-column material is not implemented either. It shows
    # up in column-addition layouts as {r@{\;}r@{\;}r}; plain {rrr} renders.
    '@{': 'a plain column spec such as {rrr}',
}


def parse_problem_id(problem_id):
    match = PROBLEM_ID.match(problem_id)
    if not match:
        raise ValueError(f'not a CEMC problem id: {problem_id!r}')
    yy = int(match.group('yy'))
    year = 1900 + yy if yy >= 90 else 2000 + yy
    return match.group('contest'), year, int(match.group('n'))


def page_image(problem_id):
    contest, year, _ = parse_problem_id(problem_id)
    return STATIC_ROOT / contest / str(year) / f'{problem_id}.png'


def crop_path(problem_id, index):
    contest, year, _ = parse_problem_id(problem_id)
    name = f'{problem_id}_fig.png' if index == 1 else f'{problem_id}_fig{index}.png'
    return STATIC_ROOT / contest / str(year) / 'crops' / name


def crop_url(problem_id, index):
    contest, year, _ = parse_problem_id(problem_id)
    return f'/static/{contest}/{year}/crops/{crop_path(problem_id, index).name}'


CEMC_NOTE_PREFIX = 'If there are no answer choices shown'


def boilerplate(problem_id):
    """The trailing blocks of the current description.md, verbatim.

    Located by finding the numeric-answer note rather than by assuming the
    statement is a single leading block. That way a problem can be reconverted
    after it has already been converted once — the statement may by then be any
    number of blocks, but the boilerplate still starts at the note.
    """
    path = METADATA_ROOT / problem_id / 'description.md'
    text = path.read_text(encoding='utf-8').replace('\r\n', '\n').strip()
    blocks = [b.strip() for b in re.split(r'\n\s*\n', text) if b.strip()]
    for index, block in enumerate(blocks):
        if block.startswith(CEMC_NOTE_PREFIX):
            return blocks[index:]
    raise ValueError(f'{problem_id}: no CEMC boilerplate found in description.md')


def check_katex(statement_md):
    """Constructs the site's KaTeX cannot render. Returns a list of problems."""
    found = []
    for bad, replacement in UNSUPPORTED.items():
        if bad in statement_md:
            found.append(f'{bad} is unsupported; use {replacement}')
    return found


def check_structure(problem_id, statement_md, expected_answer=None):
    """Cheap sanity checks that catch a mangled transcription."""
    issues = []
    if re.search(
        r'<img[^>]*src="[^"]*/\d{4}/%s\.png"' % re.escape(problem_id), statement_md
    ):
        issues.append('statement still embeds the whole-problem image')

    choices = re.findall(r'\\textbf\{\((?P<letter>[A-E])\)\}', statement_md)
    if choices:
        if choices != sorted(set(choices)) or len(choices) != 5:
            issues.append(f'answer choices are {choices}, expected A-E once each')
        if expected_answer and expected_answer not in choices:
            issues.append(f'stored answer {expected_answer} is not among the choices')

    for referenced in re.findall(r'<img[^>]*src="([^"]+)"', statement_md):
        local = REPO_ROOT / 'data' / referenced.lstrip('/')
        if not local.exists():
            issues.append(f'referenced image missing on disk: {referenced}')

    if not statement_md.strip():
        issues.append('empty statement')
    return issues


_WORD_CHOICE = re.compile(r'^[A-Za-z][A-Za-z .,\'-]*$')
_UNESCAPED_DOLLAR = re.compile(r'(?<!\\)\$')


def render_choices(choices):
    """Render answer choices as one inline-math span each, so the row wraps.

    A choice whose value is a word rather than a formula — a person's name, a
    day of the week — must stay outside math mode: KaTeX sets bare letters in
    italic mathvariant, so `$\\textbf{(A)}\\ Andy$` renders "Andy" as the
    product of four variables. Those choices get the label in math and the
    value as plain text.
    """
    parts = []
    for index, (letter, value) in enumerate(zip('ABCDE', choices)):
        tail = r'\quad' if index < len(choices) - 1 else ''
        value = value.strip()
        # A choice that carries its own $...$ is prose with inline maths — a
        # whole sentence, or a compound value like "$79\%$ and $82\%$".
        # Wrapping it again nests delimiters and tokenises into garbage. Emit
        # the label as maths and leave the payload outside, where its own
        # delimiters work and the words stay upright.
        if _UNESCAPED_DOLLAR.search(value):
            parts.append(rf'$\textbf{{({letter})}}$ {value}')
            continue
        if _WORD_CHOICE.match(value):
            parts.append(rf'$\textbf{{({letter})}}$ {value}')
        else:
            parts.append(rf'$\textbf{{({letter})}}\ {value}{tail}$')
    return ' '.join(parts)


def build_markdown(problem_id, statement_md):
    """Statement + the file's own preserved boilerplate."""
    blocks = [statement_md.strip()] + boilerplate(problem_id)
    return '\n\n'.join(blocks) + '\n'


def write_problem(problem_id, statement_md, dry_run=False):
    """Write description.md and the regenerated description.html.

    Returns the markdown that was written (or would be, when `dry_run`).
    """
    markdown = build_markdown(problem_id, statement_md)
    if not dry_run:
        directory = METADATA_ROOT / problem_id
        (directory / 'description.md').write_text(markdown, encoding='utf-8')
        (directory / 'description.html').write_text(md2html(markdown), encoding='utf-8')
    return markdown
