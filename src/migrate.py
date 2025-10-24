"""Create placeholder POTD problems through October 23, 2025.

This migration inspects the existing POTD naming conventions and
automatically seeds empty placeholder problems (and their metadata files)
from November 4, 2024 through October 23, 2025. Each placeholder contains
basic markdown/HTML content so that editors can fill them in later.
"""

from __future__ import annotations

import re
import shutil
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Optional, Tuple

import cs50
from tqdm import tqdm

START_DATE = date(2024, 11, 4)
END_DATE = date(2025, 10, 23)

ID_PATTERN = re.compile(r"^(?P<prefix>.*?)(?P<number>\d+)(?P<suffix>.*)$")
NUMBER_PATTERN = re.compile(r"(#\s*)(\d+)")


class PotdIdBuilder:
    """Reproduce the existing POTD identifier format for new sequential POTDs."""

    def __init__(self, template_id: Optional[str]) -> None:
        sample = template_id or "potd_0000"
        match = ID_PATTERN.match(sample)
        if not match:
            raise RuntimeError("Unable to infer POTD identifier format.")

        self._prefix = match.group("prefix")
        self._suffix = match.group("suffix")
        self._width = len(match.group("number"))
        self._current = int(match.group("number"))

    def next(self) -> Tuple[str, int]:
        self._current += 1
        number = self._current
        identifier = f"{self._prefix}{number:0{self._width}d}{self._suffix}"
        return identifier, number


def humanize(target: date) -> str:
    return f"{target.strftime('%B')} {target.day}, {target.year}"


def build_problem_name(template_name: Optional[str], number: int) -> str:
    """Reuse the previous POTD naming style when possible."""

    if template_name:
        if "{number}" in template_name:
            return template_name.format(number=number)
        match = NUMBER_PATTERN.search(template_name)
        if match:
            prefix = match.group(1)
            return NUMBER_PATTERN.sub(f"{prefix}{number}", template_name, count=1)
        digits = re.search(r"\d+", template_name)
        if digits:
            start, end = digits.span()
            return f"{template_name[:start]}{number}{template_name[end:]}"

    return f"Problem of the Day #{number}"


def ensure_metadata_directory() -> Path:
    metadata_root = Path("metadata/problems")
    metadata_root.mkdir(parents=True, exist_ok=True)
    return metadata_root


def write_metadata(problem_id: str, number: int, target: date, base_dir: Path) -> str:
    label = humanize(target)
    title = f"Problem of the Day #{number}"
    directory = base_dir / problem_id
    directory.mkdir(parents=True, exist_ok=True)

    description_md = (
        f"# {title}\n\n_POTD {label}_\n\n_Content coming soon._\n"
    )
    description_html = (
        f"<h1>{title}</h1>\n"
        f"<p><em>POTD {label}</em></p>\n"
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


def add_keywords(
    problem_db: Optional[cs50.SQL],
    problem_id: str,
    description_md: str,
    previous_id: Optional[str] = None,
) -> None:
    if problem_db is None:
        return

    problem_db.execute(
        "CREATE TABLE IF NOT EXISTS problems (problem_id TEXT NOT NULL, keyword TEXT NOT NULL,"
        " UNIQUE(problem_id, keyword) ON CONFLICT IGNORE)"
    )

    if previous_id and previous_id != problem_id:
        problem_db.execute(
            "UPDATE problems SET problem_id = :new_id WHERE problem_id = :old_id",
            new_id=problem_id,
            old_id=previous_id,
        )

    problem_db.execute(
        "DELETE FROM problems WHERE problem_id = :pid",
        pid=problem_id,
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
        problem_id, number = builder.next()
        name = build_problem_name(name_template, number)

        existing = db.execute("SELECT id FROM problems WHERE id = :pid", pid=problem_id)
        legacy_id = f"potd{target:%Y}{target:%m}{target:%d}"
        legacy_record = db.execute("SELECT id FROM problems WHERE id = :legacy", legacy=legacy_id)

        previous_id: Optional[str] = None

        if existing:
            db.execute(
                "UPDATE problems SET name = :name WHERE id = :pid",
                name=name,
                pid=problem_id,
            )
            skipped.append(problem_id)
        elif legacy_record:
            previous_id = legacy_id
            placeholder_flag = f"POTD_PLACEHOLDER_{problem_id.upper()}"
            db.execute(
                (
                    "UPDATE problems SET id = :new_id, name = :name, flag = :flag "
                    "WHERE id = :old_id"
                ),
                new_id=problem_id,
                name=name,
                flag=placeholder_flag,
                old_id=legacy_id,
            )
            created.append(problem_id)
        else:
            insert_problem(db, problem_id, name, point_value, category, flag_hint, instanced)
            created.append(problem_id)

        old_dir = metadata_root / legacy_id
        new_dir = metadata_root / problem_id
        if previous_id and old_dir.exists():
            if new_dir.exists():
                shutil.rmtree(new_dir)
            old_dir.rename(new_dir)
        elif old_dir.exists() and old_dir != new_dir:
            shutil.rmtree(old_dir)

        description_md = write_metadata(problem_id, number, target, metadata_root)
        add_keywords(problem_db, problem_id, description_md, previous_id=previous_id)

    print(
        "Processed {total} POTD placeholders. Created/updated: {created}; already correct: {skipped}.".format(
            total=len(targets), created=len(created), skipped=len(skipped)
        )
    )
    if skipped:
        print(f"Skipped {len(skipped)} existing POTDs (already present).")


if __name__ == "__main__":
    main()
