"""Single source of truth for public submission visibility."""

import re


_ALIAS = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")


def public_submission_predicate(submission_alias="submissions", contest_alias="c"):
    if not _ALIAS.fullmatch(submission_alias) or not _ALIAS.fullmatch(contest_alias):
        raise ValueError("Unsafe SQL alias")
    return (
        f"({submission_alias}.contest_id IS NULL OR "
        f"{contest_alias}.id IS NULL OR "
        f"{contest_alias}.end <= datetime('now') OR "
        f"{contest_alias}.scoreboard_visible = 1)"
    )
