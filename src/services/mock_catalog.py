"""What the mock generator can actually build, read from the problems table.

This replaces ``mock_available_years()``, which walked ``static/`` looking for
page images. Two things went wrong with that approach and both are fixed by
sourcing from the database instead:

  * a contest could be offered with no problems behind it (Gauss 7/8 had
    images but no code path; AMC 12 had a code path but no images), and
  * a contest that exists only as LaTeX -- which is now all of them -- could
    not be offered at all.

The index is built from problem ids, so a contest appears the moment its
problems are imported and disappears if they are removed.
"""

import os

import mock_contests

# Where a problem's rendered statement lives, the same file the problem page
# serves. Relative to the app root, like the rest of the metadata paths.
_STATEMENT = os.path.join("metadata", "problems", "{pid}", "description.html")


def _rows_for(db, spec):
    """Every published problem row belonging to ``spec``."""
    return db.execute(
        "SELECT id, flag FROM problems WHERE category IN (?) AND draft=0",
        list(spec["categories"]),
    )


def build_index(db):
    """``{key: {year: {variant: [(number, pid, flag), ...]}}}``, papers sorted.

    Only contests with at least one usable paper appear, so the picker can be
    rendered straight from this without a separate availability check.
    """
    index = {}
    for spec in mock_contests.CONTESTS:
        papers = {}
        for row in _rows_for(db, spec):
            parsed = mock_contests.parse_id(spec, row["id"])
            if parsed is None:
                continue  # a stray id in this category; skip rather than fail
            year, variant, number = parsed
            papers.setdefault(year, {}).setdefault(variant, []).append(
                (number, row["id"], row["flag"])
            )
        for variants in papers.values():
            for problems in variants.values():
                problems.sort()
        if papers:
            index[spec["key"]] = papers
    return index


def picker_options(index):
    """The contest list for the template: families, labels and year counts.

    Built from the index rather than a hardcoded ``<option>`` list, so the
    picker cannot offer a contest that would dead-end.
    """
    families = []
    for family, specs in mock_contests.families():
        entries = []
        for spec in specs:
            papers = index.get(spec["key"])
            if not papers:
                continue
            entries.append(
                {
                    "key": spec["key"],
                    "label": spec["label"],
                    "years": sorted(papers, reverse=True),
                    "problem_count": sum(
                        len(problems)
                        for variants in papers.values()
                        for problems in variants.values()
                    ),
                }
            )
        if entries:
            families.append({"name": family, "contests": entries})
    return families


def years_payload(index):
    """``{key: {year: [variant labels]}}`` for the picker's client-side script."""
    payload = {}
    for key, papers in index.items():
        spec = mock_contests.get(key)
        payload[key] = {
            str(year): [
                mock_contests.variant_label(spec, variant)
                for variant in sorted(variants)
            ]
            for year, variants in papers.items()
        }
    return payload


def paper(index, spec, year, variant_label=None):
    """One real paper's problems in order, or ``[]`` if there is no such paper.

    ``variant_label`` is what the picker showed (``I``, ``A``, ``General 1``);
    it is matched back to the stored variant so the template never has to know
    the internal form.
    """
    variants = index.get(spec["key"], {}).get(year)
    if not variants:
        return []
    if variant_label:
        for variant in variants:
            if mock_contests.variant_label(spec, variant) == variant_label:
                return list(variants[variant])
        return []
    if len(variants) == 1:
        return list(next(iter(variants.values())))
    # Several papers that year and no choice made: fall back to the first, so a
    # missing form field degrades to a real paper instead of an empty mock.
    return list(variants[sorted(variants)[0]])


def typical_length(index, spec):
    """How many problems a paper of this contest usually has.

    Taken as the most common paper length rather than a configured number,
    because some contests changed length: AHSME ran 50 questions in the 1950s
    and 30 from 1974, and HMMT Guts papers vary. The mode keeps a unique mock
    the length of a paper a competitor would actually sit.
    """
    lengths = {}
    for variants in index.get(spec["key"], {}).values():
        for problems in variants.values():
            lengths[len(problems)] = lengths.get(len(problems), 0) + 1
    if not lengths:
        return 0
    # Ties break toward the longer paper so a mock is never short by accident.
    return max(lengths, key=lambda n: (lengths[n], n))


def sample_unique(index, spec, rng, length):
    """Draw ``length`` problems for a unique mock.

    One problem is taken per position from a randomly chosen paper, so the mock
    keeps the shape of a real paper (question 1 is an easy one, question 25 a
    hard one) while never repeating a whole year. Positions are shuffled within
    blocks so the difficulty ramp survives without the order being predictable.
    """
    by_number = {}
    for variants in index.get(spec["key"], {}).values():
        for problems in variants.values():
            for number, pid, flag in problems:
                by_number.setdefault(number, []).append((pid, flag))
    if not by_number:
        return []

    positions = sorted(by_number)[:length]
    block = max(1, spec.get("block_size", 5))
    ordered = []
    for start in range(0, len(positions), block):
        group = positions[start:start + block]
        rng.shuffle(group)
        ordered.extend(group)

    picked = []
    seen = set()
    for number in ordered:
        choices = [c for c in by_number[number] if c[0] not in seen]
        if not choices:
            continue
        pid, flag = rng.choice(choices)
        seen.add(pid)
        picked.append((number, pid, flag))
    return picked


def statement_html(pid, read_file):
    """The problem's rendered statement, or '' when it has no metadata file.

    ``read_file`` is injected so this stays testable and so the caller's
    utf-8-aware reader is used -- reading these with the platform codec turns
    every non-ASCII statement into mojibake on Windows.
    """
    return read_file(_STATEMENT.format(pid=pid), default="")


def build_problems(picked, read_file):
    """Turn picked ``(number, pid, flag)`` rows into what the runner renders."""
    return [
        {
            "pid": pid,
            "statement": statement_html(pid, read_file),
            "kind": mock_contests.answer_kind(flag),
        }
        for _number, pid, flag in picked
    ]
