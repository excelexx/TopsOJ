"""Create placeholder POTD problems through October 23, 2025.

This migration inspects the existing POTD naming conventions and
automatically seeds empty placeholder problems (and their metadata files)
from November 4, 2024 through October 23, 2025. Each placeholder contains
basic markdown/HTML content so that editors can fill them in later.
"""

from __future__ import annotations

import re
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Optional

import cs50
from tqdm import tqdm

START_DATE = date(2024, 11, 4)
END_DATE = date(2025, 10, 23)

DATE_PATTERN = re.compile(r"(\d{4})([-_/]?)(\d{2})([-_/]?)(\d{2})")
MONTH_PATTERN = re.compile(
    r"(January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2},\s+\d{4}",
    re.IGNORECASE,
)
ISO_PATTERN = re.compile(r"\d{4}[-/]\d{2}[-/]\d{2}")


class PotdIdBuilder:
    """Reproduce the existing POTD identifier format for new dates."""

    def __init__(self, template_id: Optional[str]) -> None:
        sample = template_id or "potd00000000"
        match = DATE_PATTERN.search(sample)
        if not match:
            sample = "potd00000000"
            match = DATE_PATTERN.search(sample)
            if not match:
                raise RuntimeError("Unable to infer POTD identifier format.")

        self._prefix = sample[: match.start()]
        self._suffix = sample[match.end() :]
        self._sep1 = match.group(2)
        self._sep2 = match.group(4)

    def build(self, target: date) -> str:
        segment = f"{target:%Y}{self._sep1}{target:%m}{self._sep2}{target:%d}"
        return f"{self._prefix}{segment}{self._suffix}"


def humanize(target: date) -> str:
    return f"{target.strftime('%B')} {target.day}, {target.year}"


def build_problem_name(template_name: Optional[str], target: date) -> str:
    """Reuse the previous POTD naming style when possible."""

    label = humanize(target)
    if template_name:
        if "{date}" in template_name:
            return template_name.format(date=label)
        if MONTH_PATTERN.search(template_name):
            return MONTH_PATTERN.sub(label, template_name, count=1)
        iso_match = ISO_PATTERN.search(template_name)
        if iso_match:
            sep = "-" if "-" in iso_match.group(0) else "/"
            replacement = f"{target:%Y}{sep}{target:%m}{sep}{target:%d}"
            return ISO_PATTERN.sub(replacement, template_name, count=1)

    return f"Problem of the Day — {label}"


def ensure_metadata_directory() -> Path:
    metadata_root = Path("metadata/problems")
    metadata_root.mkdir(parents=True, exist_ok=True)
    return metadata_root


def write_metadata(problem_id: str, target: date, base_dir: Path) -> str:
    label = humanize(target)
    directory = base_dir / problem_id
    directory.mkdir(parents=True, exist_ok=True)

    description_md = f"# Problem of the Day — {label}\n\n_Content coming soon._\n"
    description_html = (
        f"<h1>Problem of the Day — {label}</h1>\n"
        "<p><em>Content coming soon.</em></p>\n"
    )
    hints_md = "_Hint coming soon._\n"
    hints_html = "<p><em>Hint coming soon.</em></p>\n"
    editorial_md = "_Editorial coming soon._\n"
    editorial_html = "<p><em>Editorial coming soon.</em></p>\n"

    (directory / "description.md").write_text(description_md, encoding="utf-8")
    (directory / "description.html").write_text(description_html, encoding="utf-8")
    (directory / "hints.md").write_text(hints_md, encoding="utf-8")
    (directory / "hints.html").write_text(hints_html, encoding="utf-8")
    (directory / "editorial.md").write_text(editorial_md, encoding="utf-8")
    (directory / "editorial.html").write_text(editorial_html, encoding="utf-8")

    return description_md


def load_problem_template(db: cs50.SQL) -> Optional[dict]:
    rows = db.execute("SELECT * FROM problems WHERE id LIKE 'potd%' ORDER BY id DESC LIMIT 1")
    return rows[0] if rows else None


def insert_problem(
    db: cs50.SQL,
    problem_id: str,
    name: str,
    point_value: int,
    category: str,
    flag_hint: str,
    instanced: int,
) -> None:
    placeholder_flag = f"POTD_PLACEHOLDER_{problem_id.upper()}"
    db.execute(
        (
            "INSERT INTO problems (id, name, point_value, category, flag, draft, flag_hint, instanced) "
            "VALUES (:id, :name, :point_value, :category, :flag, 0, :flag_hint, :instanced)"
        ),
        id=problem_id,
        name=name,
        point_value=point_value,
        category=category,
        flag=placeholder_flag,
        flag_hint=flag_hint or "",
        instanced=int(bool(instanced)),
    )


def add_keywords(problem_db: Optional[cs50.SQL], problem_id: str, description_md: str) -> None:
    if problem_db is None:
        return

    problem_db.execute(
        "CREATE TABLE IF NOT EXISTS problems (problem_id TEXT NOT NULL, keyword TEXT NOT NULL,"
        " UNIQUE(problem_id, keyword) ON CONFLICT IGNORE)"
    )
    words = set(word.strip().lower() for word in description_md.split())
    words.discard("")
    for word in words:
        problem_db.execute(
            "INSERT INTO problems (problem_id, keyword) VALUES (:pid, :word)",
            pid=problem_id,
            word=word,
        )


def main() -> None:
    response = input(
        "This migration will create placeholder POTDs from 2024-11-04 to 2025-10-23. Continue? [y/N] "
    ).strip().lower()
    if response != "y":
        print("Aborting…")
        sys.exit(0)

    db = cs50.SQL("sqlite:///database.db")
    try:
        problem_db = cs50.SQL("sqlite:///problemdatabase.db")
    except RuntimeError:
        problem_db = None

    template = load_problem_template(db)
    builder = PotdIdBuilder(template["id"] if template else None)
    name_template = template.get("name") if template else None
    point_value = template.get("point_value", 1) if template else 1
    category = template.get("category", "Problem of the Day") if template else "Problem of the Day"
    flag_hint = template.get("flag_hint", "") if template else ""
    instanced = template.get("instanced", 0) if template else 0

    metadata_root = ensure_metadata_directory()

    created = []
    skipped = []

    current = START_DATE
    targets = []
    while current <= END_DATE:
        targets.append(current)
        current += timedelta(days=1)

    for target in tqdm(targets, desc="Creating filler POTDs"):
        problem_id = builder.build(target)
        existing = db.execute("SELECT 1 FROM problems WHERE id = :pid", pid=problem_id)
        if existing:
            skipped.append(problem_id)
            continue

        name = build_problem_name(name_template, target)
        insert_problem(db, problem_id, name, point_value, category, flag_hint, instanced)
        description_md = write_metadata(problem_id, target, metadata_root)
        add_keywords(problem_db, problem_id, description_md)
        created.append(problem_id)

    print(f"Created {len(created)} POTD placeholders.")
    if skipped:
        print(f"Skipped {len(skipped)} existing POTDs (already present).")


if __name__ == "__main__":
    main()
