"""Which source document fills which problem ids.

The mapping is written out by hand rather than inferred from filenames because
the filenames lie. The zip's ``Holiday Contest`` folder holds a document titled
"Christmas Contest", but its answers are those of the DB's *Holiday Contest
2025* (``christmas2_*``); the DB's ``Mock AMC 10`` is the **2024** mock, while
the similarly named file in the zip is the 2025 one. Every mapping here was
confirmed by matching the source's boxed answers against the ``flag`` column,
and ``verify.py`` re-checks that on each run so a re-import cannot drift.
"""

import os

# The extracted zip. Override with TOPSOJ_CONTEST_SOURCES when the archive
# lives elsewhere.
ZIP_ROOT = os.environ.get(
    "TOPSOJ_CONTEST_SOURCES",
    os.path.join(os.path.expanduser("~"), "Downloads", "Problems-main"),
)
PDF_ROOT = os.environ.get(
    "TOPSOJ_CONTEST_PDFS", os.path.join(os.path.expanduser("~"), "Downloads")
)


def ids(pattern, lo, hi):
    return [pattern % n for n in range(lo, hi + 1)]


def guts_ids(prefix, sets, per_set=3):
    out = []
    for s in range(1, sets + 1):
        for p in range(1, per_set + 1):
            out.append("%s-s%dp%d" % (prefix, s, p))
    return out


# Number of lettered parts in each Mock Euclid problem, in order.
EUCLID_PARTS = [3, 3, 3, 2, 2, 2, 2, 2, 3, 3]


# ---------------------------------------------------------------------------
# Sources that already have problem rows in the DB and only lack statements.
# ---------------------------------------------------------------------------

TEX_SPECS = [
    {
        "key": "christmas2_individual",
        "source": "Holiday Contest/Individual Round WITH SOLUTIONS/indivs-with-solns.tex",
        "parser": "problem_env",
        "ids": ids("christmas2_individual-p%02d", 1, 10),
    },
    {
        "key": "christmas2_team",
        "source": "Holiday Contest/Team Round WITH SOLUTIONS/team-with-solns.tex",
        "parser": "problem_env",
        "ids": ids("christmas2_team-p%02d", 1, 20),
    },
    {
        "key": "christmas2_guts",
        "source": "Holiday Contest/Guts Round WITH SOLUTIONS/guts-with-solns.tex",
        "parser": "problem_env",
        "ids": guts_ids("christmas2_guts", 8),
    },
    {
        "key": "mockeuclid2025",
        "source": "Euclid Mock/Euclid TopsOJ Mock.tex",
        "parser": "euclid",
        # Each Euclid problem is split into lettered parts, one DB row per
        # part. Problems 1-3 and 9-10 have three, 4-8 have two.
        "parts": EUCLID_PARTS,
        "ids": [
            "mockeuclid2025-p%02d%s" % (number, "abc"[index])
            for number, count in enumerate(EUCLID_PARTS, start=1)
            for index in range(count)
        ],
    },
]

# PDF-sourced rounds. One problem per page, offset by any front matter.
PDF_SPECS = [
    {
        "key": "txo2024indivsA",
        "pdf": "TxO_Individual_round_A_QAS.pdf",
        "ids": ids("txo2024indivsA-p%02d", 1, 15),
        "first_page": 1,
    },
    {
        "key": "txo2024indivsB",
        "pdf": "TxO_Individual_round_B_QAS.pdf",
        "ids": ids("txo2024indivsB-p%02d", 1, 15),
        "first_page": 1,
    },
    {
        "key": "txo2024team",
        "pdf": "TxO_team_round_QAS.pdf",
        "ids": ids("txo2024team-p%02d", 1, 30),
        "first_page": 1,
    },
    {
        "key": "txo2024guts",
        "pdf": "TxO_Guts_Round.pdf",
        "ids": guts_ids("txo2024guts", 9),
        # Not a fixed offset: problem 8.1's solution overflows onto page 23,
        # so the last five problems sit one page later than their index.
        "pages": list(range(1, 23)) + [24, 25, 26, 27, 28],
    },
    {
        "key": "2024_mock_amc10",
        "pdf": "TopsOJ_Mock_AMC_10__Solutions_.pdf",
        "ids": ids("2024_mock_amc10-p%02d", 1, 25),
        "first_page": 1,
    },
    {
        "key": "2024_mock_amc12",
        "pdf": "TopsOJ_Mock_AMC_12_2024.pdf",
        "ids": ids("2024_mock_amc12-p%02d", 1, 25),
        "first_page": 1,
    },
]

# ---------------------------------------------------------------------------
# Diagrams. Keyed by problem id -> (static filename, source image path or None).
# A None source means the render is already staged under data/static.
# ---------------------------------------------------------------------------

FIGURES = {
    "christmas2_team-p12": (
        "christmas2_team_p12.png",
        None,
    ),
    "christmas2_team-p19": (
        "christmas2_team_p19.png",
        "Holiday Contest/Team Round WITH SOLUTIONS/image.png",
    ),
    "txo2024guts-s9p1": ("txoguts-s9p1.png", None),
}

STATIC_SUBDIR = ""  # figures for these contests sit at the root of /static


def figure_html(problem_id):
    """Return the ``<img>`` block for a problem, or None."""
    entry = FIGURES.get(problem_id)
    if not entry:
        return None
    return '<img src="/static/%s" width="500px">' % entry[0]
