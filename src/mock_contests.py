"""Registry of the contests the mock generator can build.

This is the ONE place to edit to add, remove or retune a mock contest.

Why this exists
---------------
Each contest used to be spelled out in six places: ``time_map``, ``year_map``,
``problem_cnt_map`` and ``contest_types`` in application.py, an ``if/elif``
chain in the unique-mock branch, another in the by-year branch, and a
hardcoded ``<option>`` list in the template. They drifted apart, silently:

  * Gauss 7 and Gauss 8 were listed in the dropdown and had full image sets,
    but no branch handled them, so picking one produced an empty mock.
  * AMC 12 was listed although no AMC 12 images existed on the server at all.

Everything is now derived from the problems table instead, so a contest is
offered exactly when its problems exist and never when they do not.

Statements, not screenshots
---------------------------
Mocks render each problem's LaTeX statement (metadata/problems/<id>), the same
source the problem pages use. The generator no longer touches ``static/``, so
a contest needs no page images — which is what makes AMC 12 (fully written up,
never screenshotted) work.

Adding a contest
----------------
Append a spec below. The fields:

    key               URL/form value. Stable; saved mocks reference it.
    label             Display name in the picker.
    family            Optgroup heading, so the picker stays scannable.
    duration          Clock as "HH:MM:SS".
    categories        Category values in the problems table that make up this
                      contest. This is the join to real data.
    id_pattern        Regex over problem ids with named groups ``yy`` (2-digit
                      year), ``num`` (problem number) and optionally
                      ``variant`` (A/B paper, AIME I/II).
    century_pivot     A 2-digit year >= this is 19xx, below it is 20xx. Use
                      100 for contests that only ever ran in the 2000s.
    points            Points per correct answer, used for the max score. The
                      max is points x the paper's actual length, so a contest
                      whose length changed between years (AHSME ran 50
                      questions in the 1950s and 30 later) needs nothing
                      special.
    block_size        The unique mock shuffles within consecutive blocks of
                      this many problems so difficulty still ramps up. Use the
                      paper's natural grouping (5 for a 25-question paper).

Answer format is NOT configured: it is read off each problem's stored answer
(a single letter A-E is multiple choice, anything else is fill-in-the-blank).
That matches the old hardcoded rule exactly -- including CEMC moving Pascal
questions 21-25 to fill-in from 2022 -- and cannot fall out of step with the
data.
"""

from __future__ import annotations

import re

# --------------------------------------------------------------------------
# Contest specs, in the order the picker shows them.
# --------------------------------------------------------------------------
CONTESTS = (
    {
        "key": "amc8",
        "label": "AMC 8",
        "family": "AMC",
        "duration": "00:40:00",
        "categories": ("AMC 8",),
        "id_pattern": r"^(?P<yy>\d{2})_amc8_p(?P<num>\d+)$",
        "century_pivot": 99,
        "points": 1,
        "block_size": 5,
    },
    {
        "key": "amc10",
        "label": "AMC 10",
        "family": "AMC",
        "duration": "01:15:00",
        "categories": ("AMC 10", "AMC 10A", "AMC 10B"),
        "id_pattern": r"^(?P<yy>\d{2})_amc10(?P<variant>[AB]?(?:_fall)?)_p(?P<num>\d+)$",
        "century_pivot": 100,
        "points": 6,
        "block_size": 5,
    },
    {
        "key": "amc12",
        "label": "AMC 12",
        "family": "AMC",
        "duration": "01:15:00",
        # 12P is the 2002 "P" paper; it is a real AMC 12 and belongs here.
        "categories": ("AMC 12", "AMC 12A", "AMC 12B", "AMC 12P"),
        "id_pattern": r"^(?P<yy>\d{2})_amc12(?P<variant>[ABP]?(?:_fall)?)_p(?P<num>\d+)$",
        "century_pivot": 100,
        "points": 6,
        "block_size": 5,
    },
    {
        "key": "aime",
        "label": "AIME",
        "family": "AIME",
        "duration": "03:00:00",
        "categories": ("AIME", "AIME I", "AIME II"),
        "id_pattern": r"^(?P<yy>\d{2})_aime(?:_(?P<variant>I{1,2}))?_p(?P<num>\d+)$",
        "century_pivot": 83,
        "points": 1,
        "block_size": 3,
    },
    {
        "key": "ahsme",
        "label": "AHSME",
        "family": "AHSME / AJHSME",
        "duration": "01:15:00",
        "categories": ("AHSME",),
        "id_pattern": r"^(?P<yy>\d{2})_ahsme_p(?P<num>\d+)$",
        "century_pivot": 50,
        "points": 6,
        "block_size": 5,
    },
    {
        "key": "ajhsme",
        "label": "AJHSME",
        "family": "AHSME / AJHSME",
        "duration": "00:40:00",
        "categories": ("AJHSME",),
        "id_pattern": r"^(?P<yy>\d{2})_ajhsme_p(?P<num>\d+)$",
        "century_pivot": 50,
        "points": 1,
        "block_size": 5,
    },
    {
        "key": "pascal",
        "label": "Pascal",
        "family": "CEMC (Waterloo)",
        "duration": "01:00:00",
        "categories": ("Pascal",),
        "id_pattern": r"^(?P<yy>\d{2})_pascal_p(?P<num>\d+)$",
        "century_pivot": 97,
        "points": 6,
        "block_size": 5,
    },
    {
        "key": "cayley",
        "label": "Cayley",
        "family": "CEMC (Waterloo)",
        "duration": "01:00:00",
        "categories": ("Cayley",),
        "id_pattern": r"^(?P<yy>\d{2})_cayley_p(?P<num>\d+)$",
        "century_pivot": 97,
        "points": 6,
        "block_size": 5,
    },
    {
        "key": "fermat",
        "label": "Fermat",
        "family": "CEMC (Waterloo)",
        "duration": "01:00:00",
        "categories": ("Fermat",),
        "id_pattern": r"^(?P<yy>\d{2})_fermat_p(?P<num>\d+)$",
        "century_pivot": 97,
        "points": 6,
        "block_size": 5,
    },
    {
        "key": "gauss7",
        "label": "Gauss 7",
        "family": "CEMC (Waterloo)",
        "duration": "01:00:00",
        "categories": ("Gauss 7",),
        "id_pattern": r"^(?P<yy>\d{2})_gauss7_p(?P<num>\d+)$",
        "century_pivot": 98,
        "points": 6,
        "block_size": 5,
    },
    {
        "key": "gauss8",
        "label": "Gauss 8",
        "family": "CEMC (Waterloo)",
        "duration": "01:00:00",
        "categories": ("Gauss 8",),
        "id_pattern": r"^(?P<yy>\d{2})_gauss8_p(?P<num>\d+)$",
        "century_pivot": 98,
        "points": 6,
        "block_size": 5,
    },
    {
        "key": "hmmt_nov_gen",
        "label": "HMMT November General",
        "family": "HMMT November",
        "duration": "00:50:00",
        # The 2008-2010 papers were split into General 1 and General 2 before
        # settling into a single General round.
        "categories": (
            "HMMT November General",
            "HMMT November General 1",
            "HMMT November General 2",
        ),
        "id_pattern": r"^(?P<yy>\d{2})_hmmt_nov_(?P<variant>gen\d?)_p(?P<num>\d+)$",
        "century_pivot": 100,
        "points": 1,
        "block_size": 5,
    },
    {
        "key": "hmmt_nov_thm",
        "label": "HMMT November Theme",
        "family": "HMMT November",
        "duration": "00:50:00",
        "categories": ("HMMT November Theme",),
        "id_pattern": r"^(?P<yy>\d{2})_hmmt_nov_thm_p(?P<num>\d+)$",
        "century_pivot": 100,
        "points": 1,
        "block_size": 5,
    },
    {
        "key": "hmmt_nov_team",
        "label": "HMMT November Team",
        "family": "HMMT November",
        "duration": "01:00:00",
        "categories": ("HMMT November Team",),
        "id_pattern": r"^(?P<yy>\d{2})_hmmt_nov_team_p(?P<num>\d+)$",
        "century_pivot": 100,
        "points": 1,
        "block_size": 5,
    },
    {
        "key": "hmmt_nov_guts",
        "label": "HMMT November Guts",
        "family": "HMMT November",
        "duration": "01:20:00",
        "categories": ("HMMT November Guts",),
        "id_pattern": r"^(?P<yy>\d{2})_hmmt_nov_guts_p(?P<num>\d+)$",
        "century_pivot": 100,
        "points": 1,
        "block_size": 4,
    },
)

BY_KEY = {spec["key"]: spec for spec in CONTESTS}

_COMPILED = {spec["key"]: re.compile(spec["id_pattern"]) for spec in CONTESTS}

# A single letter A-E is a multiple-choice selection; everything else is typed.
_MC_ANSWER = re.compile(r"^[A-E]$")


def get(key):
    """Return the spec for ``key``, or None if it is not a known contest."""
    return BY_KEY.get(key)


def answer_kind(flag):
    """'mc' or 'fb', read off a problem's stored answer.

    Deriving this beats configuring it: CEMC moved Pascal questions 21-25 to
    fill-in from 2022, and that shows up here automatically.
    """
    return "mc" if _MC_ANSWER.match((flag or "").strip()) else "fb"


def resolve_year(spec, yy):
    """Turn a 2-digit id prefix into a full year for this contest."""
    yy = int(yy)
    return 1900 + yy if yy >= spec["century_pivot"] else 2000 + yy


def parse_id(spec, problem_id):
    """``(year, variant, number)`` for an id, or None if it does not belong.

    Ids that do not match are skipped rather than raising: a category can pick
    up a one-off problem (a mock, a renamed import) whose id does not follow
    the contest's scheme, and one stray row must not break the whole picker.
    """
    match = _COMPILED[spec["key"]].match(problem_id or "")
    if match is None:
        return None
    groups = match.groupdict()
    return (
        resolve_year(spec, groups["yy"]),
        groups.get("variant") or "",
        int(groups["num"]),
    )


def variant_label(spec, variant):
    """How a paper variant is shown in the picker."""
    if not variant:
        return ""
    if spec["key"] == "aime":
        return variant  # I / II
    if spec["key"] == "hmmt_nov_gen":
        return {"gen": "General", "gen1": "General 1", "gen2": "General 2"}.get(
            variant, variant
        )
    # 2021 held a second AMC sitting in the autumn; both are real papers and
    # have to stay distinguishable in the picker.
    if variant.endswith("_fall"):
        return f"{variant[:-len('_fall')]} (Fall)".lstrip()
    return variant  # AMC A / B / P


def families():
    """Ordered ``[(family, [spec, ...])]`` for the picker's optgroups."""
    ordered = []
    for spec in CONTESTS:
        for name, specs in ordered:
            if name == spec["family"]:
                specs.append(spec)
                break
        else:
            ordered.append((spec["family"], [spec]))
    return ordered
