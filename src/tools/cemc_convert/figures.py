"""Detect and crop diagram regions out of a CEMC problem PNG.

The source images are crisp vector renders (black line art + text on white), one
problem per file, produced by the ImgSplit pipeline. A problem is laid out as a
left-hand text column with an optional diagram either to its right or below the
statement.

Strategy: label connected ink components, learn the glyph height from the
population itself, then reconstruct the *text lines*. Anything that is not part
of a text line is diagram ink. Working from an explicit model of the text is
what keeps a diagram sitting beside a paragraph from swallowing that paragraph:
a region may absorb stray marks, but never a component belonging to a text line.

Only geometry lives here. Whether a figure is semantically required, and where
it belongs in the statement's reading order, is decided during transcription.
"""

import numpy as np
from PIL import Image

INK_THRESHOLD = 200  # 0-255; below this counts as ink
MIN_COMPONENT_PIXELS = 4  # drop speckle / antialiasing crumbs

# All multiples of the learned median glyph height.
GLYPH_HEIGHT_FACTOR = 2.0  # a component taller than this is not a glyph
GLYPH_WIDTH_FACTOR = 9.0  # ... nor is a very wide one
LINE_XGAP_FACTOR = 3.0  # horizontal gutter that ends a text line
MIN_LINE_GLYPHS = 4  # fewer marks than this is a diagram label, not text
MIN_LINE_WIDTH_FACTOR = 4.5  # ... and a text line is not tiny. Low enough that
# a single answer choice ("(A) 13", ~5.8 glyph
# heights wide) still reads as text rather than as
# a diagram sitting in the choice row.
MERGE_GAP_FACTOR = 1.6  # diagram parts closer than this are one diagram
ABSORB_MARGIN_FACTOR = 1.2  # how far a region reaches for stray labels
MIN_FIGURE_HEIGHT_FACTOR = 1.6  # reject specks that are not really diagrams
MIN_FIGURE_AREA_FACTOR = 12.0  # in units of glyph_height^2
PAD_FACTOR = 0.45  # whitespace kept around the final crop


def load_ink(path):
    """Return a boolean array, True where the page has ink."""
    grey = np.asarray(Image.open(path).convert('L'))
    return grey < INK_THRESHOLD


def label_components(ink):
    """8-connected component labelling over horizontal runs.

    Runs keep this fast in pure numpy/python: a page has a few thousand runs but
    hundreds of thousands of pixels, and scipy is not a project dependency.
    Returns a list of (y0, x0, y1, x1, pixel_count) with exclusive y1/x1.
    """
    height, width = ink.shape
    parent = []

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)

    runs = []  # (row, x_start, x_end_exclusive) parallel to `parent`
    previous_row = []  # indices of runs on the row above

    for y in range(height):
        row = ink[y]
        if not row.any():
            previous_row = []
            continue
        padded = np.concatenate(([False], row, [False]))
        edges = np.flatnonzero(padded[1:] != padded[:-1])
        starts, ends = edges[0::2], edges[1::2]

        current_row = []
        for x0, x1 in zip(starts, ends):
            index = len(runs)
            runs.append((y, int(x0), int(x1)))
            parent.append(index)
            current_row.append(index)
            # 8-connectivity: touching or diagonally adjacent runs overlap once
            # each span is widened by one pixel.
            for above in previous_row:
                _, ax0, ax1 = runs[above]
                if ax0 - 1 < x1 and x0 - 1 < ax1:
                    union(index, above)
        previous_row = current_row

    boxes = {}
    for index, (y, x0, x1) in enumerate(runs):
        root = find(index)
        if root in boxes:
            b = boxes[root]
            b[0] = min(b[0], y)
            b[1] = min(b[1], x0)
            b[2] = max(b[2], y + 1)
            b[3] = max(b[3], x1)
            b[4] += x1 - x0
        else:
            boxes[root] = [y, x0, y + 1, x1, x1 - x0]

    return [tuple(b) for b in boxes.values() if b[4] >= MIN_COMPONENT_PIXELS]


def _median_glyph_height(components):
    """Median height of the small components, i.e. the body text glyphs.

    Taking the median over *all* components would be skewed by a large diagram,
    so the estimate is restricted to the lower part of the height distribution.
    """
    heights = np.array([c[2] - c[0] for c in components])
    if heights.size == 0:
        return 0.0
    lower = heights[heights <= np.percentile(heights, 75)]
    return float(np.median(lower)) if lower.size else float(np.median(heights))


def _glyph_like(component, glyph_height):
    h = component[2] - component[0]
    w = component[3] - component[1]
    return (
        h <= GLYPH_HEIGHT_FACTOR * glyph_height and w <= GLYPH_WIDTH_FACTOR * glyph_height
    )


def text_line_indices(components, glyph_height):
    """Indices of components that belong to a run of body text.

    Glyph-sized components are grouped into rows by vertical overlap, then each
    row is split at wide horizontal gutters. A resulting run counts as text only
    if it holds several glyphs and is reasonably long, so a diagram's two or
    three numeric labels are never mistaken for a line of prose even when they
    sit at the same height as one.
    """
    candidates = [i for i, c in enumerate(components) if _glyph_like(c, glyph_height)]
    if not candidates:
        return set()

    # Group by vertical overlap, walking down the page.
    candidates.sort(key=lambda i: (components[i][0] + components[i][2]) / 2.0)
    rows, current, current_span = [], [], None
    for i in candidates:
        y0, _, y1, _, _ = components[i]
        if current_span is None:
            current, current_span = [i], [y0, y1]
            continue
        # overlap test against the row's running vertical extent
        if y0 < current_span[1] and current_span[0] < y1:
            current.append(i)
            current_span[0] = min(current_span[0], y0)
            current_span[1] = max(current_span[1], y1)
        else:
            rows.append(current)
            current, current_span = [i], [y0, y1]
    if current:
        rows.append(current)

    text = set()
    x_gap = LINE_XGAP_FACTOR * glyph_height
    min_width = MIN_LINE_WIDTH_FACTOR * glyph_height
    for row in rows:
        row.sort(key=lambda i: components[i][1])
        run = [row[0]]
        for i in row[1:]:
            if components[i][1] - components[run[-1]][3] > x_gap:
                _commit_run(run, components, text, min_width)
                run = [i]
            else:
                run.append(i)
        _commit_run(run, components, text, min_width)
    return text


def _commit_run(run, components, text, min_width):
    if len(run) < MIN_LINE_GLYPHS:
        return
    width = components[run[-1]][3] - components[run[0]][1]
    if width >= min_width:
        text.update(run)


def _boxes_touch(a, b, gap):
    return (
        a[0] - gap < b[2]
        and b[0] - gap < a[2]
        and a[1] - gap < b[3]
        and b[1] - gap < a[3]
    )


def _merge(a, b):
    return (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))


def _cluster(regions, gap):
    """Repeatedly union overlapping/nearby boxes."""
    regions = list(regions)
    changed = True
    while changed:
        changed = False
        merged = []
        for region in regions:
            for i, existing in enumerate(merged):
                if _boxes_touch(region, existing, gap):
                    merged[i] = _merge(region, existing)
                    changed = True
                    break
            else:
                merged.append(region)
        regions = merged
    return regions


def detect_figures(path):
    """Return diagram bounding boxes as (left, top, right, bottom) tuples.

    Boxes are in PIL crop order and already padded. An empty list means the
    problem is pure text.
    """
    ink = load_ink(path)
    components = label_components(ink)
    if not components:
        return []

    glyph_height = _median_glyph_height(components)
    if glyph_height <= 0:
        return []

    text = text_line_indices(components, glyph_height)
    non_text = [i for i in range(len(components)) if i not in text]
    if not non_text:
        return []

    regions = _cluster(
        [components[i][:4] for i in non_text], MERGE_GAP_FACTOR * glyph_height
    )

    # Absorb stray marks (diagram labels, tick marks) that sit inside or just
    # outside a region. Text-line components are deliberately excluded, so a
    # region cannot creep sideways into the statement.
    absorb_gap = ABSORB_MARGIN_FACTOR * glyph_height
    changed = True
    while changed:
        changed = False
        for index, region in enumerate(regions):
            for i in non_text:
                box = components[i][:4]
                if _boxes_touch(box, region, absorb_gap):
                    grown = _merge(box, region)
                    if grown != region:
                        regions[index] = region = grown
                        changed = True
        regions = _cluster(regions, MERGE_GAP_FACTOR * glyph_height)

    min_height = MIN_FIGURE_HEIGHT_FACTOR * glyph_height
    min_area = MIN_FIGURE_AREA_FACTOR * glyph_height * glyph_height
    pad = int(round(PAD_FACTOR * glyph_height))
    height, width = ink.shape

    out = []
    for y0, x0, y1, x1 in regions:
        if (y1 - y0) < min_height or (y1 - y0) * (x1 - x0) < min_area:
            continue
        out.append(
            (
                max(0, x0 - pad),
                max(0, y0 - pad),
                min(width, x1 + pad),
                min(height, y1 + pad),
            )
        )
    # Reading order: top to bottom, then left to right.
    return sorted(out, key=lambda b: (b[1], b[0]))


def crop_figures(path, boxes, destination_paths):
    """Write each box of `path` out to the matching destination path."""
    image = Image.open(path)
    written = []
    for box, destination in zip(boxes, destination_paths):
        destination.parent.mkdir(parents=True, exist_ok=True)
        image.crop(box).save(destination)
        written.append(destination)
    return written
