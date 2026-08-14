"""Find diagrams made of sparse, disconnected marks.

``cemc_convert.figures`` is tuned for line art: it clusters non-text ink at
about 1.6 glyph-heights and then discards regions below a minimum height and
area. That is right for a geometry figure, whose strokes touch, and wrong for
a lattice of dots -- HMMT draws point grids as nineteen isolated specks, each
one far below the area floor and further apart than the merge gap, so the
whole diagram is filtered away and nothing is found at all.

This is the fallback for exactly that case, and only that case: it reuses the
same ink/component/text-line analysis and changes just the clustering policy,
reaching much further to join marks and judging the *group* rather than its
members. It is deliberately not the default -- reaching that far would let a
real diagram swallow a neighbouring paragraph, which the strict pass is
careful to prevent.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from cemc_convert import figures

# A point lattice's spacing is several glyph-heights; line art never needs
# this much reach, which is why it stays out of the strict pass.
MERGE_GAP_FACTOR = 6.0
# A group must still look like a figure rather than a stray speck: several
# marks, and a footprint bigger than a couple of characters.
MIN_MARKS = 4
MIN_SPAN_FACTOR = 2.5
PAD_FACTOR = 0.8


def detect_sparse_figures(path):
    """Diagram boxes for figures made of disconnected marks, in reading order."""
    ink = figures.load_ink(path)
    components = figures.label_components(ink)
    if not components:
        return []
    glyph_height = figures._median_glyph_height(components)
    if glyph_height <= 0:
        return []

    text = figures.text_line_indices(components, glyph_height)
    non_text = [index for index in range(len(components)) if index not in text]
    if len(non_text) < MIN_MARKS:
        return []

    boxes = [components[index][:4] for index in non_text]
    groups = figures._cluster(boxes, MERGE_GAP_FACTOR * glyph_height)

    minimum_span = MIN_SPAN_FACTOR * glyph_height
    padding = int(round(PAD_FACTOR * glyph_height))
    height, width = ink.shape

    found = []
    for y0, x0, y1, x1 in groups:
        members = [
            box
            for box in boxes
            if y0 <= box[0] and box[2] <= y1 and x0 <= box[1] and box[3] <= x1
        ]
        if len(members) < MIN_MARKS:
            continue
        if (y1 - y0) < minimum_span or (x1 - x0) < minimum_span:
            continue
        found.append(
            (
                max(0, x0 - padding),
                max(0, y0 - padding),
                min(width, x1 + padding),
                min(height, y1 + padding),
            )
        )
    return sorted(found, key=lambda box: (box[1], box[0]))


def detect(path, wanted):
    """Strict detection, falling back to the sparse pass only if it fell short."""
    boxes = figures.detect_figures(path)
    if len(boxes) >= wanted:
        return boxes, 'strict'
    sparse = detect_sparse_figures(path)
    if len(sparse) >= wanted:
        return sparse, 'sparse'
    return (boxes if len(boxes) >= len(sparse) else sparse), 'insufficient'
