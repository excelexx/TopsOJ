"""Extract Pascal/Cayley/Fermat answer keys from CEMC solution PDFs.

Unlike the Gauss documents, each of these covers one contest. They also changed
shape: from 2024 the last five questions are numeric-answer rather than
multiple choice, so a paper's key is 20 letters followed by 5 numbers. Both
forms are matched in one pass so position still maps to problem number --
counting only the lettered answers would silently stop at question 20.

  ANSWER:  (C)      questions 1-20
  Answer: 81        questions 21-25
"""

import re
import urllib.request
from pathlib import Path

import pymupdf

# CEMC refiles older documents under later years' folders, so a solution can
# live anywhere from its own year up to the current one.
CURRENT_DOC_YEAR = 2026

# One alternation so finditer yields both kinds in document order. The numeric
# form must not swallow the lettered one, hence the explicit "not a paren".
ANSWER = re.compile(
    r'ANSWER\s*:\s*\(\s*(?P<letter>[A-E])\s*\)'
    # No end-of-line anchor on the numeric branch: in the HTML solutions the
    # value sits mid-line once the markup is flattened. "Answer:" immediately
    # followed by a number is specific enough on its own -- prose that mentions
    # an answer does not carry the colon.
    r'|Answer\s*:\s*(?P<number>-?\d[\d.,/]*)\b',
    re.I | re.M,
)

MC_COUNT = 20  # questions 1-20 are multiple choice from 2024 on


TAG = re.compile(r'<[^>]+>')
ENTITY = re.compile(r'&[a-zA-Z#0-9]+;')
MATHJAX_DELIM = re.compile(r'\\[()]')


def html_to_text(html):
    """Flatten a CEMC HTML solution to the text the PDF form would give.

    Answers appear as `<span class="smallcaps">Answer</span>: (B)` for the
    multiple-choice part and, for the numeric part, with the value inside a
    MathJax span: `Answer</span>: <span class="math inline">\\(22\\)</span>`.
    Dropping the tags and the \\( \\) delimiters leaves both in the same shape
    the PDF text layer produces, so one pattern reads either source.
    """
    text = TAG.sub(' ', html)
    text = ENTITY.sub(' ', text)
    return MATHJAX_DELIM.sub(' ', text)


def extract(path, count=25):
    """Return {problem_number: answer} for one contest.

    Accepts either a solution PDF or the HTML rendering CEMC publishes for
    some years. Answers are positional: the nth match is question n. Values
    are single letters for the multiple-choice part, digit strings for the
    numeric-answer part.
    """
    path = str(path)
    if path.lower().endswith('.html'):
        text = html_to_text(open(path, encoding='utf-8', errors='replace').read())
    else:
        document = pymupdf.open(path)
        text = '\n'.join((page.get_text() or '') for page in document)
        document.close()

    found = []
    for match in ANSWER.finditer(text):
        found.append(match.group('letter') or match.group('number'))
    return {i + 1: value for i, value in enumerate(found[:count])}


def fetch(year, name, pdf_dir, count=25):
    """Download (or reuse) one contest's solutions and extract its key.

    CEMC publishes solutions as a PDF under the contest's own year, and also as
    HTML — sometimes only as HTML, and filed under a *later* year's folder
    (2024's Pascal solutions live under documents/2026/). Both layouts are
    tried, newest folder first, before giving up.
    """
    attempts = [(f'{year}{name}Solution.pdf', year, 'pdf')]
    for folder in range(CURRENT_DOC_YEAR, year - 1, -1):
        attempts.append((f'{year}{name}Solution.html', folder, 'html'))

    errors = []
    for filename, folder, kind in attempts:
        destination = Path(pdf_dir) / filename
        try:
            if destination.exists() and destination.stat().st_size > 0:
                return extract(destination, count)
            _download(folder, filename, destination, kind)
            return extract(destination, count)
        except Exception as exc:  # noqa: BLE001 - try the next layout
            errors.append(f'{folder}/{filename}: {type(exc).__name__}')
    raise FileNotFoundError(f'no solutions found for {year} {name} ({"; ".join(errors)})')


def _download(folder, filename, destination, kind):
    url = (
        f'https://www.cemc.uwaterloo.ca/sites/default/files/documents/{folder}/{filename}'
    )
    request = urllib.request.Request(
        url, headers={'User-Agent': 'Mozilla/5.0 (TopsOJ contest importer)'}
    )
    with urllib.request.urlopen(request, timeout=90) as response:
        data = response.read()
    if kind == 'pdf' and not data.startswith(b'%PDF'):
        raise ValueError('not a PDF')
    if kind == 'html' and b'<' not in data[:200]:
        raise ValueError('not HTML')
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(data)


def validate(keys, count=25, mc_count=MC_COUNT):
    """Describe anything missing or of an unexpected kind."""
    issues = []
    missing = [n for n in range(1, count + 1) if n not in keys]
    if missing:
        issues.append(f'missing {missing}')
    for number, value in keys.items():
        if number <= mc_count and value not in 'ABCDE':
            issues.append(f'q{number} is {value!r}, expected a letter')
        if number > mc_count and not re.fullmatch(r'-?\d[\d.,/]*', value):
            issues.append(f'q{number} is {value!r}, expected a number')
    return issues
