"""Render archive PDFs to page images, and read their text layer.

Two views of the same page, used together. The image is what a vision model
transcribes; the text layer is the cross-check that catches it inventing a
number. Neither is sufficient alone:

* The text layer is unusable as a statement. These are pdfTeX outputs, and
  pdftotext flattens the maths -- ``ax^2 - bx + c`` comes out ``ax2 - bx + c``,
  ``\\{1^1, 2^2, 3^3\\}`` comes out ``{11, 22, 33}``, and relations like
  ``\\le`` and ``\\angle`` vanish entirely.
* But it does preserve every digit and word. So if a transcription claims a
  quantity the text layer has never heard of, the transcription is wrong.

Rendering and extraction both shell out to poppler (``pdftoppm``,
``pdftotext``), which the repo already depends on for the CEMC import, rather
than adding a Python PDF library.
"""

import glob
import os
import shutil
import subprocess

# 170 dpi renders HMMT's 10pt body text at roughly 24px, which is comfortably
# legible; higher resolutions cost tokens without improving transcription.
RENDER_DPI = 170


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


def text_layer(pdf_path, layout=True):
    """The PDF's embedded text. Mangled maths, but every digit is present."""
    command = [_require('pdftotext')]
    if layout:
        command.append('-layout')
    command += [pdf_path, '-']
    completed = subprocess.run(command, capture_output=True, timeout=120)
    return completed.stdout.decode('utf-8', 'replace')


def page_count(pdf_path):
    """Number of pages, via pdfinfo when available, else by rendering."""
    info = shutil.which('pdfinfo')
    if info:
        completed = subprocess.run([info, pdf_path], capture_output=True, timeout=60)
        for line in completed.stdout.decode('utf-8', 'replace').splitlines():
            if line.startswith('Pages:'):
                return int(line.split(':', 1)[1].strip())
    return len(render_pages(pdf_path))


def render_pages(pdf_path, output_dir=None, dpi=RENDER_DPI):
    """Render every page to PNG, returning the paths in page order.

    Existing renders are reused; the archive PDFs never change, so a second
    run of the pipeline should not repeat the work.
    """
    _require('pdftoppm')
    if output_dir is None:
        base = os.path.splitext(pdf_path)[0]
        output_dir = base + '_pages'
    os.makedirs(output_dir, exist_ok=True)
    stem = os.path.join(output_dir, 'page')

    existing = sorted(glob.glob(stem + '-*.png'))
    if existing:
        return existing

    subprocess.run(
        [_require('pdftoppm'), '-r', str(dpi), '-png', pdf_path, stem],
        capture_output=True,
        timeout=600,
        check=True,
    )
    rendered = sorted(glob.glob(stem + '-*.png'))
    if not rendered:
        raise RuntimeError(f"pdftoppm produced no pages for {pdf_path}")
    return rendered
