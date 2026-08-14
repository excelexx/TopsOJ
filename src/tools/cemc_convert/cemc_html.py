"""Import CEMC contests published as HTML rather than PDF.

From 2026 CEMC publishes the papers as structured HTML, which is a better
source than the PDFs: the mathematics is the author's own LaTeX rather than
something recovered from pixels, the diagrams are embedded as base64 PNGs with
descriptive alt text, and the answer choices are marked up as a list. So these
years skip transcription entirely — nothing is guessed.

Document shape:

    <h2>Part A: ...</h2>
    <ol start="1">
      <li><p>statement, with <span class="math inline">\\(x\\)</span></p>
        <ol class="horizontal">      <!-- absent in Part C: numeric answer -->
          <li><span class="math inline">\\(4\\)</span></li> ...
        </ol></li>

Only `<img class="static">` is a problem diagram; the banner and university
logo carry no class and are skipped.
"""

import base64
import re
import urllib.request
from pathlib import Path

from bs4 import BeautifulSoup, NavigableString, Tag

BASE_URL = (
    'https://www.cemc.uwaterloo.ca/sites/default/files/documents/'
    '{folder}/{year}{name}{kind}.html'
)
INLINE_MATH = re.compile(r'^\s*\\\((.*)\\\)\s*$', re.S)
DISPLAY_MATH = re.compile(r'^\s*\\\[(.*)\\\]\s*$', re.S)
DATA_URI = re.compile(r'^data:image/(?P<ext>png|jpe?g|gif);base64,(?P<data>.+)$', re.S)


def document_url(year, name, kind='Contest', folder=None):
    return BASE_URL.format(folder=folder or year, year=year, name=name, kind=kind)


def download(year, name, destination, kind='Contest', folder=None):
    destination = Path(destination)
    if destination.exists() and destination.stat().st_size > 0:
        return destination
    request = urllib.request.Request(
        document_url(year, name, kind, folder),
        headers={'User-Agent': 'Mozilla/5.0 (TopsOJ contest importer)'},
    )
    with urllib.request.urlopen(request, timeout=120) as response:
        data = response.read()
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(data)
    return destination


MATH_GROUP = re.compile(r'\\\[(.+?)\\\]|\\\((.+?)\\\)', re.S)


def _math(tag):
    """LaTeX for a MathJax span, or None if the tag is not one.

    A single span often holds *several* delimited groups with prose between
    them -- `\\(A\\), \\(B\\), and \\(C\\)` is one span, not three. Each group
    is converted separately and the text between is passed through, so the
    connecting words stay outside maths mode instead of being swallowed into
    one malformed expression.
    """
    classes = tag.get('class') or []
    if 'math' not in classes:
        return None
    text = tag.get_text()

    pieces, position = [], 0
    for match in MATH_GROUP.finditer(text):
        pieces.append(text[position : match.start()])
        body = (match.group(1) or match.group(2)).strip()
        wrapper = '$$' if match.group(1) else '$'
        pieces.append(f'{wrapper}{body}{wrapper}')
        position = match.end()

    if position == 0:
        # No delimiters at all; fall back on the declared class.
        body = text.strip()
        return f'$${body}$$' if 'display' in classes else f'${body}$'

    pieces.append(text[position:])
    return ''.join(pieces)


def render(node, save_image):
    """Convert a parsed fragment to Markdown with LaTeX.

    `save_image(data, extension, alt)` is called for each diagram and must
    return the URL to reference it by.
    """
    if isinstance(node, NavigableString):
        # Collapse source line wrapping; the HTML is pretty-printed.
        return re.sub(r'\s+', ' ', str(node))
    if not isinstance(node, Tag):
        return ''

    name = node.name
    classes = node.get('class') or []

    if name == 'span':
        math = _math(node)
        if math is not None:
            return math
    if name == 'img':
        if 'static' not in classes:
            return ''  # banner / logo, not a problem diagram
        match = DATA_URI.match(node.get('src', ''))
        if not match:
            return ''
        url = save_image(
            base64.b64decode(match.group('data')),
            match.group('ext').replace('jpeg', 'jpg'),
            node.get('alt', ''),
        )
        return f'<img src="{url}">'
    if name == 'br':
        return '\n'

    inner = ''.join(render(child, save_image) for child in node.children)

    if name in ('em', 'i'):
        return f'*{inner.strip()}*' if inner.strip() else ''
    if name in ('strong', 'b'):
        return f'**{inner.strip()}**' if inner.strip() else ''
    if name == 'li':
        # Only an item of an unordered list is a bullet. Items of an ordered
        # list are the problems themselves and their answer choices, whose
        # numbering and lettering the caller supplies.
        parent = node.parent.name if node.parent else None
        if parent == 'ul':
            return f'- {inner.strip()}\n'
        return inner.strip() + '\n'
    if name in ('ul', 'ol'):
        return '\n\n' + inner.strip() + '\n\n'
    if name in ('p', 'div'):
        return '\n\n' + inner.strip() + '\n\n'
    return inner


def _tidy(markdown):
    markdown = re.sub(r'[ \t]+', ' ', markdown)
    markdown = re.sub(r' *\n *', '\n', markdown)
    markdown = re.sub(r'\n{3,}', '\n\n', markdown)
    return markdown.strip()


def parse_problems(html, save_image_for):
    """Yield (number, statement_markdown, choices) for each problem.

    `save_image_for(number)` returns the `save_image` callback for that
    problem, so crops land under a per-problem name.
    """
    soup = BeautifulSoup(html, 'html.parser')
    problems = []

    for ordered in soup.find_all('ol', start=True):
        try:
            start = int(ordered['start'])
        except (TypeError, ValueError):
            continue
        # Only the three question lists carry a numeric start; the instruction
        # list has none, and nested scoring lists use class="nostyle".
        for offset, item in enumerate(ordered.find_all('li', recursive=False)):
            number = start + offset
            save_image = save_image_for(number)

            choice_list = item.find('ol', class_='horizontal')
            choices = []
            if choice_list is not None:
                for choice in choice_list.find_all('li', recursive=False):
                    rendered = _tidy(render(choice, save_image))
                    # Values arrive as their own $...$ spans; strip so
                    # build.render_choices can format them consistently.
                    single = re.fullmatch(r'\$([^$]+)\$', rendered)
                    choices.append(single.group(1) if single else rendered)
                choice_list.extract()

            statement = _tidy(render(item, save_image))
            problems.append((number, statement, choices))

    return problems
