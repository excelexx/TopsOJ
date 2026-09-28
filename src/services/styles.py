"""Contest style helpers.

A contest's ``style`` controls how it is presented and scored. ``euclid`` is a
legacy alias kept in old rows/exports; it is treated everywhere as the
``full_solution`` style. Centralising the alias here removes the
copy-pasted ``if style == 'euclid': style = 'full_solution'`` blocks that were
scattered (and sometimes triplicated) through the contest view, where a missed
spot silently reintroduced the old behaviour.
"""

# Canonical styles the application understands.
#
# ``blitz`` is a speed format: every problem on one page, no per-problem
# submit, a personal window that counts up to a hard cap, and a scoreboard
# ranked by score then finish time. It shares the ``standard`` entry,
# draft-save and finalize machinery and differs only in presentation, so
# anywhere that asks "is this the answer-everything-then-submit flow?" should
# accept both -- use ``uses_bulk_answer_flow`` rather than testing for
# ``standard`` by hand.
CONTEST_STYLES = ("standard", "guts", "full_solution", "amc", "aime", "blitz")

# Styles whose answers are typed on one page and graded in a single finalize.
BULK_ANSWER_STYLES = ("standard", "blitz")


def uses_bulk_answer_flow(style):
    """True when this style answers every problem on one page, then finalizes."""
    return normalize_style(style) in BULK_ANSWER_STYLES

# Map of legacy/alias style names to their canonical equivalent.
STYLE_ALIASES = {"euclid": "full_solution"}


def normalize_style(style):
    """Return the canonical style name for ``style`` (resolving aliases)."""
    return STYLE_ALIASES.get(style, style)
