"""Split an HMMT problems PDF into one image per problem.

Per-problem images are what make figures tractable. ``cemc_convert.figures``
can find a diagram inside a problem, but only when the image *is* one problem:
its whole method is separating text lines from non-text ink, and a page holding
ten problems has ten statements' worth of text and no way to say which diagram
belongs to which. So the page is cut first, here, and figure detection runs on
the pieces.

Splitting reads the PDF's text layer rather than pixels -- these are pdfTeX
outputs, so PyMuPDF reports the exact coordinates of every glyph and the split
points come off the document instead of being inferred. The same pass yields
each problem's own text, which is a far tighter cross-check for the
transcription than the whole page's text (see ``verify``).

The one HMMT-specific wrinkle is that LaTeX's ``enumerate`` *right-aligns* its
labels, so "10." begins about one digit-width to the LEFT of "1.". A fixed
left-margin test -- which is what the CEMC splitter can use, because CEMC
numbers are left-aligned -- silently drops every two-digit problem. Hence the
band below rather than a margin.
"""

import os
import re
import sys

import pymupdf

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from cemc_convert.cemc_pdf import _trim  # noqa: E402  (rendering, unchanged)

RENDER_DPI = 150

# How far left of the single-digit margin a two-digit label may start. One
# digit is ~5pt at HMMT's body size; 12 leaves room without reaching the
# decoy numbers, which sit at x > 150 in every paper checked.
BAND_LEFT = 12
BAND_RIGHT = 4

TOP_PAD = 10
SIDE_PAD = 8
BOTTOM_MARGIN = 36

# Words that begin a footer or a between-page banner. A problem that is last on
# its page otherwise runs to the page bottom and swallows these. Guts prints a
# team-ID banner between every page of four problems.
BOUNDARY_WORDS = frozenset({'Organization', 'GUTS', 'ROUND'})


def _candidates(document):
    """Every line-initial "<n>." word, as (page, y, x, number).

    Line-initial is the whole test. A problem's number is the first thing on
    its line; a number inside prose ("...at most 20. Compute...") always has
    text to its left. That distinction holds regardless of where the label
    column happens to sit, which matters because it does move:

    * LaTeX right-aligns enumerate labels, so "10." starts a digit-width left
      of "1.";
    * HMMT's Theme round floats a decorative illustration to the left or right
      of each problem, so the text block -- number included -- shifts between
      two columns from one problem to the next.

    A left-margin test, or even a band, fails both. This does not.
    """
    found = []
    for page_number, page in enumerate(document):
        words = page.get_text('words')
        # Bucket by line so the "anything to my left?" test is O(line), not
        # O(page), per candidate.
        lines = {}
        for word in words:
            lines.setdefault(round(word[1] / 2.0), []).append(word)
        for x0, y0, _x1, _y1, text, *_ in words:
            if not re.fullmatch(r'\d{1,2}\.', text):
                continue
            row = lines.get(round(y0 / 2.0), [])
            if any(
                other[2] <= x0 and other[4] != text
                for other in row
                if other[1] < _y1 and y0 < other[3]
            ):
                continue  # something sits to its left: prose, not a label
            found.append((page_number, y0, x0, int(text[:-1])))
    found.sort(key=lambda item: (item[0], item[1]))
    return found


SECTION_MIN = 3  # a themed section is at least this long

# Several papers append a tear-off answer sheet that repeats the numbering as
# bare "1. [3]  2. [3] ..." markers with blank space to write in. Structurally
# it is indistinguishable from a second section -- same column, same ascending
# run -- so it is rejected on content: a real problem has a statement after its
# number, an answer-sheet slot has nothing.
MIN_PROBLEM_TEXT = 40  # characters between one marker and the next


def _median_text_length(document, run):
    """Median characters of statement text following each mark in a run."""
    lengths = []
    for index, (page_number, y0, _x0, _number) in enumerate(run):
        page = document[page_number]
        if index + 1 < len(run) and run[index + 1][0] == page_number:
            y1 = run[index + 1][1]
        else:
            y1 = page.rect.y1
        text = ' '.join(word[4] for word in page.get_text('words') if y0 <= word[1] < y1)
        lengths.append(len(text))
    lengths.sort()
    return lengths[len(lengths) // 2] if lengths else 0


def _longest_run(marks):
    """The longest 1,2,3,... run, grown from every candidate start.

    Growing from each start rejects a nested list inside a problem body: such
    a list restarts at 1 and is short, so it can only match a prefix of the
    real sequence and never beats it.
    """
    best = []
    for start, mark in enumerate(marks):
        if mark[3] != 1:
            continue
        run, expected = [], 1
        for candidate in marks[start:]:
            if candidate[3] == expected:
                run.append(candidate)
                expected += 1
        if len(run) > len(best):
            best = run
    return best


def problem_marks(document):
    """The document's problems, in order, renumbered 1..N.

    The early November papers (2008) group their problems under themed
    headings -- "Triangular Areas [25]", then "Chessboards [25]" -- and restart
    at 1 in each. Taking a single ascending run would silently keep only the
    first section and drop half the paper, with contiguous numbering that looks
    perfectly healthy. So consecutive sections in the same label column are
    joined and renumbered end to end.

    Requiring each section to be SECTION_MIN long is what keeps this from
    re-admitting the nested lists the run search exists to reject.
    """
    marks = _candidates(document)
    sections, remaining = [], marks
    while remaining:
        run = _longest_run(remaining)
        if len(run) < SECTION_MIN:
            break
        if _median_text_length(document, run) >= MIN_PROBLEM_TEXT:
            sections.append(run)
        last = run[-1]
        remaining = [
            mark
            for mark in remaining
            if (mark[0], mark[1]) > (last[0], last[1])
            and abs(mark[2] - run[0][2]) <= BAND_LEFT
        ]
    ordered = [mark for section in sections for mark in section]
    # Renumber globally so a sectioned paper yields problems 1..N.
    return [
        (page, y, x, index + 1) for index, (page, y, x, _number) in enumerate(ordered)
    ]


def _boundaries(document):
    """y positions of footers/banners that a problem must not run past."""
    stops = {}
    for page_number, page in enumerate(document):
        for _x0, y0, _x1, _y1, text, *_ in page.get_text('words'):
            if text in BOUNDARY_WORDS:
                stops.setdefault(page_number, []).append(y0)
    return stops


def problem_spans(document):
    """Each problem as (page, y_top, y_bottom, number), in order."""
    marks = problem_marks(document)
    stops = _boundaries(document)
    spans = []
    for index, (page_number, y0, _x0, number) in enumerate(marks):
        page = document[page_number]
        if index + 1 < len(marks) and marks[index + 1][0] == page_number:
            y1 = marks[index + 1][1]
        else:
            y1 = page.rect.y1 - BOTTOM_MARGIN
        for stop in stops.get(page_number, []):
            if y0 < stop < y1:
                y1 = stop
        spans.append((page_number, max(0, y0 - TOP_PAD), y1, number))
    return spans


def render_problems(document, spans, out_dir, id_template, dpi=RENDER_DPI):
    """Write one PNG per problem. Returns [(problem_id, path, text), ...]."""
    from PIL import Image

    os.makedirs(out_dir, exist_ok=True)
    zoom = dpi / 72.0
    written = []
    for page_number, y0, y1, number in spans:
        page = document[page_number]
        # Full page width: HMMT centres display maths and floats diagrams to
        # the right of a paragraph, so a margin-relative clip would cut them.
        clip = pymupdf.Rect(0, y0, page.rect.x1, y1)
        pixmap = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), clip=clip)
        image = Image.frombytes('RGB', (pixmap.width, pixmap.height), pixmap.samples)
        image = _trim(image)
        problem_id = id_template.format(nn=f"{number:02d}")
        path = os.path.join(out_dir, f"{problem_id}.png")
        image.save(path)
        text = ' '.join(word[4] for word in page.get_text('words') if y0 <= word[1] < y1)
        written.append((problem_id, path, text))
    return written


def split_round(pdf_path, out_dir, id_template, dpi=RENDER_DPI):
    """Split one problems PDF. Returns (written, warning_or_None)."""
    document = pymupdf.open(pdf_path)
    try:
        spans = problem_spans(document)
        if not spans:
            return [], 'no problem markers found'
        numbers = [span[3] for span in spans]
        warning = None
        if numbers != list(range(1, len(numbers) + 1)):
            warning = f"numbering is not contiguous: {numbers}"
        written = render_problems(document, spans, out_dir, id_template, dpi)
    finally:
        document.close()
    return written, warning
