"""Guts-round problem naming rules.

Pure logic for resolving how a guts-round contest validates problem ids and
categories, decoupled from the contest view/DB layer.
"""

import re

# Default patterns a guts-round problem id / category must match when naming
# enforcement is enabled.
DEFAULT_PROBLEM_ID_REGEX = r"^(?:basic|set_bonus|s\d+p\d+)$"
DEFAULT_CATEGORY_REGEX = r"^(?:Basic|Set \d+)$"


def compile_safe_guts_regex(pattern):
    """Compile the deliberately small regex subset allowed for naming rules."""
    if not isinstance(pattern, str) or len(pattern) > 128:
        raise ValueError("pattern is too long")
    if (re.search(r"\\[1-9]", pattern) or "(?=" in pattern or "(?<" in pattern
            or "(?!" in pattern
            or re.search(r"\([^)]*[+*{][^)]*\)[+*{]", pattern)):
        raise ValueError("unsafe regex construct")
    return re.compile(pattern)


def get_guts_rules(defaults):
    """Resolve effective guts naming rules from a contest_problem_defaults row.

    ``defaults`` is the row dict (or None). Missing rows or unset fields fall
    back to naming-enforced with the default regexes. Returns
    ``(enforce_naming, problem_id_regex, category_regex)``.
    """
    enforce_naming = True
    problem_id_regex = DEFAULT_PROBLEM_ID_REGEX
    category_regex = DEFAULT_CATEGORY_REGEX
    if defaults:
        if defaults.get("guts_enforce_naming") is not None:
            enforce_naming = bool(defaults.get("guts_enforce_naming"))
        problem_id_regex = defaults.get("guts_problem_id_regex") or problem_id_regex
        category_regex = defaults.get("guts_category_regex") or category_regex
    return enforce_naming, problem_id_regex, category_regex
