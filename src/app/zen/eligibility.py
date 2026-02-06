from __future__ import annotations

import os
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Dict, Optional


DEFAULT_MIN_ALNUM_CHARS = 20
DEFAULT_CACHE_TABLE = "zen_description_cache"


@dataclass(frozen=True)
class DescriptionScanResult:
    missing: bool
    image_only: bool
    alnum_count: int
    scanned_at: Optional[str] = None


class DescriptionEligibilityScanner:
    def __init__(
        self,
        base_dir: Optional[str] = None,
        *,
        db=None,
        cache_table: str = DEFAULT_CACHE_TABLE,
        min_alnum_chars: int = DEFAULT_MIN_ALNUM_CHARS,
    ) -> None:
        self.base_dir = base_dir or os.path.join(os.getcwd(), "metadata", "problems")
        self.db = db
        self.cache_table = cache_table
        self.min_alnum_chars = min_alnum_chars
        self._cache: Dict[str, DescriptionScanResult] = {}
        self._db_cache_ready = False
        self._db_cache_columns = set()
        if self.db is not None:
            self._init_db_cache()

    def is_eligible(self, problem_id: str, *, allow_missing: bool = False) -> bool:
        result = self.scan(problem_id)
        if result.missing:
            return allow_missing
        return not result.image_only

    def scan(self, problem_id: str) -> DescriptionScanResult:
        problem_key = str(problem_id)
        if problem_key in self._cache:
            return self._cache[problem_key]

        cached = self._load_db_cache(problem_key)
        if cached is not None:
            self._cache[problem_key] = cached
            return cached

        result = self._scan_file(problem_key)
        self._cache[problem_key] = result
        self._store_db_cache(problem_key, result)
        return result

    def _scan_file(self, problem_id: str) -> DescriptionScanResult:
        path = os.path.join(self.base_dir, problem_id, "description.md")
        if not os.path.exists(path):
            return DescriptionScanResult(missing=True, image_only=False, alnum_count=0)

        with open(path, "r", encoding="utf-8", errors="ignore") as handle:
            content = handle.read()

        stripped = _strip_markdown_and_latex(content)
        alnum_count = sum(1 for ch in stripped if ch.isalnum())
        image_only = alnum_count < self.min_alnum_chars
        scanned_at = datetime.now(timezone.utc).isoformat()
        return DescriptionScanResult(
            missing=False,
            image_only=image_only,
            alnum_count=alnum_count,
            scanned_at=scanned_at,
        )

    def _init_db_cache(self) -> None:
        if not self._table_exists(self.cache_table):
            return
        columns = self._table_columns(self.cache_table)
        required = {"problem_id", "missing", "image_only", "alnum_count"}
        if not required.issubset(columns):
            return
        self._db_cache_ready = True
        self._db_cache_columns = columns

    def _load_db_cache(self, problem_id: str) -> Optional[DescriptionScanResult]:
        if not self._db_cache_ready:
            return None
        rows = self.db.execute(
            (
                "SELECT problem_id, missing, image_only, alnum_count, scanned_at "
                "FROM " + self.cache_table + " WHERE problem_id = :pid"
            ),
            pid=problem_id,
        )
        if not rows:
            return None
        row = rows[0]
        return DescriptionScanResult(
            missing=bool(row.get("missing")),
            image_only=bool(row.get("image_only")),
            alnum_count=int(row.get("alnum_count", 0)),
            scanned_at=row.get("scanned_at"),
        )

    def _store_db_cache(self, problem_id: str, result: DescriptionScanResult) -> None:
        if not self._db_cache_ready:
            return
        payload = {
            "pid": problem_id,
            "missing": int(result.missing),
            "image_only": int(result.image_only),
            "alnum_count": int(result.alnum_count),
            "scanned_at": result.scanned_at,
        }
        if "scanned_at" in self._db_cache_columns:
            query = (
                "INSERT INTO "
                + self.cache_table
                + " (problem_id, missing, image_only, alnum_count, scanned_at) "
                + "VALUES (:pid, :missing, :image_only, :alnum_count, :scanned_at) "
                + "ON CONFLICT(problem_id) DO UPDATE SET "
                + "missing=excluded.missing, image_only=excluded.image_only, "
                + "alnum_count=excluded.alnum_count, scanned_at=excluded.scanned_at"
            )
            self.db.execute(query, **payload)
            return

        query = (
            "INSERT INTO "
            + self.cache_table
            + " (problem_id, missing, image_only, alnum_count) "
            + "VALUES (:pid, :missing, :image_only, :alnum_count) "
            + "ON CONFLICT(problem_id) DO UPDATE SET "
            + "missing=excluded.missing, image_only=excluded.image_only, "
            + "alnum_count=excluded.alnum_count"
        )
        self.db.execute(query, **payload)

    def _table_exists(self, table: str) -> bool:
        rows = self.db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name=:name",
            name=table,
        )
        return bool(rows)

    def _table_columns(self, table: str) -> set:
        rows = self.db.execute(f"SELECT name FROM pragma_table_info('{table}')")
        return {row["name"] for row in rows}


def _strip_markdown_and_latex(text: str) -> str:
    text = re.sub(r"```[\s\S]*?```", " ", text)
    text = re.sub(r"`[^`]*`", " ", text)
    text = re.sub(r"!\[[^\]]*\]\([^\)]*\)", " ", text)
    text = re.sub(r"\[([^\]]+)\]\([^\)]*\)", r"\1", text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\$\$[\s\S]*?\$\$", " ", text)
    text = re.sub(r"\$(?:[^$\\]|\\.)*\$", " ", text)
    text = re.sub(r"\\\((?:[^\\)]|\\.)*\\\)", " ", text)
    text = re.sub(r"\\\[(?:[^\\\]]|\\.)*\\\]", " ", text)
    text = re.sub(
        r"\\begin\{[^}]+\}[\s\S]*?\\end\{[^}]+\}", " ", text
    )
    text = re.sub(r"[_#>*~-]+", " ", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


__all__ = [
    "DescriptionEligibilityScanner",
    "DescriptionScanResult",
    "DEFAULT_MIN_ALNUM_CHARS",
    "DEFAULT_CACHE_TABLE",
]
