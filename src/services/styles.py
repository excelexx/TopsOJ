"""Contest style helpers.

A contest's ``style`` controls how it is presented and scored. ``euclid`` is a
legacy alias kept in old rows/exports; it is treated everywhere as the
``full_solution`` style. Centralising the alias here removes the
copy-pasted ``if style == 'euclid': style = 'full_solution'`` blocks that were
scattered (and sometimes triplicated) through the contest view, where a missed
spot silently reintroduced the old behaviour.
"""

# Canonical styles the application understands.
CONTEST_STYLES = ("standard", "guts", "full_solution", "amc", "aime")

# Map of legacy/alias style names to their canonical equivalent.
STYLE_ALIASES = {"euclid": "full_solution"}


def normalize_style(style):
    """Return the canonical style name for ``style`` (resolving aliases)."""
    return STYLE_ALIASES.get(style, style)
