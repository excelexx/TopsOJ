"""Render Bee PDFs to page images, and read their text layer.

Two views of the same page, used together -- the same split the HMMT import
relies on, and for the same reason: neither is sufficient alone.

* The text layer is unusable as a statement. These are pdfTeX outputs and
  ``pdftotext`` flattens the maths: ``\\int_0^{\\pi/2}`` comes out ``/2`` with
  the integral sign gone entirely, ``x^2`` comes out ``x2``, and a fraction
  becomes its numerator and denominator on separate lines.
* But it preserves the slide headers verbatim, which is exactly what the
  deck-splitting in ``split.py`` needs, and it preserves every digit, which is
  what ``verify.py`` cross-checks a transcription against.

Rendering and extraction shell out to poppler (``pdftoppm``, ``pdftotext``),
which the repo already depends on for the CEMC and HMMT imports.
"""

import glob
import os
import shutil
import subprocess

# The Bee's slides are 10pt body text on a 4:3 frame; 200 dpi renders the
# integrands at roughly 30px, which is enough for a transcription to tell
# a subscript from a superscript without paying for a larger image. The
# qualifier papers are denser (two columns, 20+ integrals per page) and are
# rendered at QUALIFIER_DPI instead.
RENDER_DPI = 200
QUALIFIER_DPI = 260


class PopplerMissing(RuntimeError):
    """Raised when pdftoppm/pdftotext are not on PATH."""


def _require(program):
    path = shutil.which(program)
    if path is None:
        raise PopplerMissing(
            f"{program} not found on PATH. It ships with poppler-utils; on "
            f"Windows it also comes with MiKTeX and Git Bash's mingw64."
        )
    return path


def text_layer(pdf_path, first=None, last=None, layout=True):
    """The PDF's embedded text, optionally for a single page range."""
    command = [_require('pdftotext')]
    if layout:
        command.append('-layout')
    if first is not None:
        command += ['-f', str(first)]
    if last is not None:
        command += ['-l', str(last)]
    command += [pdf_path, '-']
    completed = subprocess.run(command, capture_output=True, timeout=120)
    return completed.stdout.decode('utf-8', 'replace')


def page_count(pdf_path):
    info = shutil.which('pdfinfo')
    if info:
        completed = subprocess.run([info, pdf_path], capture_output=True, timeout=60)
        for line in completed.stdout.decode('utf-8', 'replace').splitlines():
            if line.startswith('Pages:'):
                return int(line.split(':', 1)[1].strip())
    return len(render_pages(pdf_path))


def page_headers(pdf_path):
    """The first non-blank line of each page, in page order.

    This is the deck's own slide title ("Quarterfinal #1 Problem 2"), and it
    survives the text layer intact because it is prose, not maths.
    """
    headers = []
    for page in range(1, page_count(pdf_path) + 1):
        lines = [
            line.strip()
            for line in text_layer(pdf_path, first=page, last=page).splitlines()
            if line.strip()
        ]
        headers.append(lines[0] if lines else '')
    return headers


def render_pages(pdf_path, output_dir=None, dpi=RENDER_DPI):
    """Render every page to PNG, returning the paths in page order.

    Existing renders are reused: the archive PDFs are static once posted, so a
    second run of the pipeline should not repeat the work.
    """
    _require('pdftoppm')
    if output_dir is None:
        output_dir = os.path.splitext(pdf_path)[0] + '_pages'
    os.makedirs(output_dir, exist_ok=True)
    stem = os.path.join(output_dir, 'page')

    existing = sorted(glob.glob(stem + '-*.png'))
    if existing:
        return existing

    subprocess.run(
        [_require('pdftoppm'), '-r', str(dpi), '-png', pdf_path, stem],
        capture_output=True,
        timeout=900,
        check=True,
    )
    rendered = sorted(glob.glob(stem + '-*.png'))
    if not rendered:
        raise RuntimeError(f"pdftoppm produced no pages for {pdf_path}")
    return rendered
