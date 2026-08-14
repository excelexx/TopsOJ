"""Fetch CEMC contest PDFs and split them into per-problem images.

CEMC trimmed its browsable archive to the last ten years, but never removed the
files: every contest back to 1998 is still served from a predictable URL under
/sites/default/files/documents/<year>/. So acquisition is URL construction, not
scraping, and needs no archive service.

Splitting uses the PDF's own text layer rather than OCR. Each problem is
introduced by a number at the page's left margin, and PyMuPDF reports the exact
coordinates of every glyph, so the split points are read off the document
instead of being inferred from pixels. That also yields the text of each problem
for free, which the transcription step can check its own output against.

Two things the coordinates disambiguate that pixels would not: the cover page's
numbered instructions (a different left margin, and the numbering restarts), and
nested lists inside a problem body (indented past the margin).
"""

import re
import time
import urllib.request
from pathlib import Path

import pymupdf

BASE_URL = (
    'https://www.cemc.uwaterloo.ca/sites/default/files/documents/'
    '{year}/{year}{name}{suffix}.pdf'
)
RENDER_DPI = 150  # ~975px of content width, matching the existing corpus
MARGIN_TOLERANCE = 4  # points; a marker must sit this close to the margin
TOP_PAD = 10  # points of whitespace kept above a problem
SIDE_PAD = 8
PROBLEM_COUNT = 25


def pdf_url(year, name, suffix='Contest'):
    """`name` is the CEMC document name: Gauss7, Gauss8, Pascal, Cayley...

    `suffix` selects the paper: 'Contest' for the problems, 'Solution' for the
    published solutions (which carry the answer key).
    """
    return BASE_URL.format(year=year, name=name, suffix=suffix)


def download(year, name, destination, force=False, suffix='Contest'):
    """Fetch one contest PDF, skipping the request if it is already on disk."""
    destination = Path(destination)
    if destination.exists() and destination.stat().st_size > 0 and not force:
        return destination
    destination.parent.mkdir(parents=True, exist_ok=True)
    request = urllib.request.Request(
        pdf_url(year, name, suffix),
        headers={'User-Agent': 'Mozilla/5.0 (TopsOJ contest importer)'},
    )
    with urllib.request.urlopen(request, timeout=90) as response:
        data = response.read()
    if not data.startswith(b'%PDF'):
        raise ValueError(f'{year} {name}: response is not a PDF')
    destination.write_bytes(data)
    return destination


def _page_margin(words):
    """The page's left text margin, as the most common left edge."""
    counts = {}
    for word in words:
        key = round(word[0])
        counts[key] = counts.get(key, 0) + 1
    # the margin is the leftmost edge that many words share, not simply the min:
    # a stray glyph can sit further left than the body text.
    common = [x for x, n in counts.items() if n >= 3]
    return min(common) if common else min(round(w[0]) for w in words)


def document_margin(document):
    """The body text margin, decided across pages rather than per page.

    A page carrying only the last question or two has too few words at the
    margin for a per-page estimate to find it, and would fall back to some
    indented block instead. The body margin is the same on every problem page,
    so it is voted on by the text-heavy pages and then applied everywhere.
    """
    votes = {}
    for page in document:
        words = page.get_text('words')
        if len(words) < 100:
            continue
        margin = _page_margin(words)
        votes[margin] = votes.get(margin, 0) + 1
    if not votes:
        return None
    return min(votes, key=lambda m: (-votes[m], m))


def problem_marks(document):
    """Every '<n>.' marker at the body left margin, as (page, y, number).

    Returned in document order. Markers are not yet filtered to a valid
    sequence — `problem_spans` does that.
    """
    marks = []
    body_margin = document_margin(document)
    for number, page in enumerate(document):
        words = page.get_text('words')
        if not words:
            continue
        margin = body_margin if body_margin is not None else _page_margin(words)
        for x0, y0, _x1, _y1, text, *_ in words:
            if not re.fullmatch(r'\d{1,2}\.', text):
                continue
            if abs(x0 - margin) <= MARGIN_TOLERANCE:
                marks.append((number, y0, int(text[:-1])))
    marks.sort(key=lambda m: (m[0], m[1]))
    return marks


def problem_spans(document, count=PROBLEM_COUNT):
    """Locate problems 1..count as (page, y_top, y_bottom, number).

    The cover page is rejected by looking for the longest run of markers that
    counts 1, 2, 3, ... in document order: the cover's numbered instructions
    restart the count, so they cannot extend the real sequence.
    """
    marks = problem_marks(document)

    # Candidate sequences start at a marker numbered 1. The cover's instruction
    # list also starts at 1 and, because the count continues onto the first
    # problem page, a greedy run from the cover can reach `count` too. The real
    # sequence is the later one: the cover always precedes the problems. So
    # among equally long runs, take the one that starts latest.
    best = []
    for start, mark in enumerate(marks):
        if mark[2] != 1:
            continue
        run = []
        expected = 1
        for candidate in marks[start:]:
            if candidate[2] == expected:
                run.append(candidate)
                expected += 1
                if expected > count:
                    break
        if len(run) >= len(best):
            best = run

    # "Part B (6 credits each)" headers sit between problems. Without stopping
    # at them, the last problem before a header runs to the page bottom and
    # swallows the header and its rule.
    section_tops = {}
    for page_no, page in enumerate(document):
        for _x0, y0, _x1, _y1, text, *_ in page.get_text('words'):
            if text == 'Part':
                section_tops.setdefault(page_no, []).append(y0)

    spans = []
    for index, (page_no, y0, number) in enumerate(best):
        page = document[page_no]
        if index + 1 < len(best) and best[index + 1][0] == page_no:
            y1 = best[index + 1][1]  # next problem on the same page
        else:
            y1 = page.rect.y1 - 36  # run to the page's bottom margin
        for top in section_tops.get(page_no, []):
            if y0 < top < y1:
                y1 = top  # stop at the section header instead
        spans.append((page_no, max(0, y0 - TOP_PAD), y1, number))
    return spans


def _strip_slivers(image, max_band=14, gap=6, ink_fraction=0.02):
    """Drop a thin, sparse band of ink stranded at the very top or bottom.

    A crop boundary set just above a problem's number can clip the descenders
    of the line above it, leaving a few disconnected marks separated from the
    real content by clear whitespace. Such a band is thin, holds very little
    ink, and is followed by a gap — content never looks like that.
    """
    import numpy as np

    ink = np.asarray(image.convert('L')) < 200
    if not ink.any():
        return image
    rows = ink.sum(axis=1)
    threshold = max(1, int(ink_fraction * ink.shape[1]))
    top, bottom = 0, ink.shape[0]

    filled = np.flatnonzero(rows > 0)
    if filled.size:
        first, last = filled[0], filled[-1]
        band_end = first
        while band_end < bottom and rows[band_end] > 0:
            band_end += 1
        blank = band_end
        while blank < bottom and rows[blank] == 0:
            blank += 1
        if (
            (band_end - first) <= max_band
            and (blank - band_end) >= gap
            and rows[first:band_end].max() <= threshold
        ):
            top = blank

        band_start = last
        while band_start >= top and rows[band_start] > 0:
            band_start -= 1
        blank_up = band_start
        while blank_up >= top and rows[blank_up] == 0:
            blank_up -= 1
        if (
            (last - band_start) <= max_band
            and (band_start - blank_up) >= gap
            and rows[band_start + 1 : last + 1].max() <= threshold
        ):
            bottom = blank_up + 1

    if top == 0 and bottom == ink.shape[0]:
        return image
    return image.crop((0, top, image.width, max(bottom, top + 1)))


def _trim(pixmap_image):
    """Crop surrounding whitespace, then re-pad slightly."""
    from PIL import Image, ImageChops, ImageOps

    pixmap_image = _strip_slivers(pixmap_image)

    background = Image.new('RGB', pixmap_image.size, (255, 255, 255))
    difference = ImageChops.difference(pixmap_image.convert('RGB'), background)
    box = difference.getbbox()
    if not box:
        return pixmap_image
    return ImageOps.expand(pixmap_image.crop(box), border=12, fill='white')


def render_problems(document, spans, out_dir, id_template):
    """Write one PNG per span. Returns [(problem_id, path, text), ...]."""
    from PIL import Image

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    zoom = RENDER_DPI / 72.0
    written = []
    body_margin = document_margin(document)

    for page_no, y0, y1, number in spans:
        page = document[page_no]
        words = page.get_text('words')
        margin = (
            body_margin
            if body_margin is not None
            else (_page_margin(words) if words else 72)
        )
        clip = pymupdf.Rect(
            max(0, margin - SIDE_PAD), y0, page.rect.x1 - margin + SIDE_PAD, y1
        )
        pixmap = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), clip=clip)
        image = Image.frombytes('RGB', (pixmap.width, pixmap.height), pixmap.samples)
        image = _trim(image)

        problem_id = id_template.format(nn=f'{number:02d}')
        path = out_dir / f'{problem_id}.png'
        image.save(path)
        text = ' '.join(w[4] for w in words if y0 <= w[1] < y1)
        written.append((problem_id, path, text))
    return written


def fetch_and_split(year, name, pdf_dir, image_dir, id_template, count=PROBLEM_COUNT):
    """Download one contest and split it. Returns (written, warning_or_None)."""
    pdf_path = download(year, name, Path(pdf_dir) / f'{year}{name}.pdf')
    document = pymupdf.open(pdf_path)
    spans = problem_spans(document, count)
    warning = None
    if len(spans) != count:
        warning = f'found {len(spans)}/{count} problems'
    written = render_problems(document, spans, image_dir, id_template)
    document.close()
    return written, warning
