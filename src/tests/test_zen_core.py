import json
import os

from app.zen import db as zen_db
from app.zen.eligibility import DescriptionEligibilityScanner, _strip_markdown_and_latex
from synthetic.scoring import dynamic_score
import zen


class FakeDB:
    def __init__(self, tables=None, columns=None, cached=None):
        self.tables = set(tables or [])
        self.columns = set(columns or [])
        self.cached = cached
        self.calls = []

    def execute(self, query, *args, **kwargs):
        self.calls.append((query, args, kwargs))
        if "sqlite_master" in query:
            return [{"name": kwargs["name"]}] if kwargs["name"] in self.tables else []
        if "pragma_table_info" in query:
            return [{"name": name} for name in self.columns]
        if query.startswith("SELECT problem_id, missing"):
            return [self.cached] if self.cached else []
        if "SELECT id FROM tags" in query:
            return [{"id": 7}] if kwargs["name"] == "algebra" else []
        if "SELECT id, name FROM tags" in query:
            return [{"id": 7, "name": "algebra"}]
        if "JOIN tags" in query:
            return [
                {"problem_id": "p1", "tag_id": 7, "tag_name": "algebra"},
                {"problem_id": "p2", "tag_id": 7, "tag_name": "algebra"},
                {"problem_id": "p2", "tag_id": 8, "tag_name": "geometry"},
            ]
        if query == "SELECT * FROM problems":
            return [{"id": "p1"}]
        return []


def test_zen_db_queries_and_builds_both_cache_directions():
    connection = FakeDB()
    assert zen_db.get_tag_id_by_name("algebra", connection=connection) == 7
    assert zen_db.get_tag_id_by_name("missing", connection=connection) is None
    assert zen_db.list_canonical_tags(connection=connection)[0]["name"] == "algebra"
    assert zen_db.fetch_problem_metadata(connection=connection) == [{"id": "p1"}]

    zen_db._tag_problem_map = None
    zen_db._problem_tags_map = None
    assert zen_db.get_cached_tag_problem_map(connection=connection) == {
        "algebra": ["p1", "p2"], "geometry": ["p2"]
    }
    assert zen_db.get_cached_problem_tags_map(connection=connection) == {
        "p1": ["algebra"], "p2": ["algebra", "geometry"]
    }

    zen_db._tag_problem_map = None
    zen_db._problem_tags_map = None
    assert zen_db.get_cached_problem_tags_map(connection=connection)["p2"] == [
        "algebra", "geometry"
    ]

    class RacingLock:
        def __enter__(self):
            zen_db._problem_tags_map = {"already": ["warm"]}

        def __exit__(self, *args):
            return False

    zen_db._problem_tags_map = None
    original_lock = zen_db._cache_lock
    zen_db._cache_lock = RacingLock()
    try:
        assert zen_db.get_cached_problem_tags_map(connection=connection) == {"already": ["warm"]}
    finally:
        zen_db._cache_lock = original_lock


def test_description_scanner_handles_missing_image_text_and_memory_cache(tmp_path):
    root = tmp_path / "problems"
    (root / "image").mkdir(parents=True)
    (root / "image" / "description.md").write_text("![diagram](x.png) $x$", encoding="utf-8")
    (root / "text").mkdir()
    (root / "text" / "description.md").write_text(
        "This statement has more than twenty useful alphanumeric characters.", encoding="utf-8"
    )
    scanner = DescriptionEligibilityScanner(str(root), min_alnum_chars=20)
    assert scanner.scan("missing").missing
    assert not scanner.is_eligible("missing")
    assert scanner.is_eligible("missing", allow_missing=True)
    assert scanner.scan("image").image_only
    assert not scanner.is_eligible("image")
    first = scanner.scan("text")
    assert not first.image_only and first.alnum_count >= 20 and first.scanned_at
    assert scanner.is_eligible("text")
    os.remove(root / "text" / "description.md")
    assert scanner.scan("text") == first
    assert DescriptionEligibilityScanner().base_dir.endswith(os.path.join("metadata", "problems"))


def test_description_scanner_reads_and_writes_supported_database_caches(tmp_path):
    cached = {"missing": 0, "image_only": 0, "alnum_count": 42, "scanned_at": "now"}
    connection = FakeDB(
        tables={"zen_description_cache"},
        columns={"problem_id", "missing", "image_only", "alnum_count", "scanned_at"},
        cached=cached,
    )
    scanner = DescriptionEligibilityScanner(str(tmp_path), db=connection)
    assert scanner.scan("cached").alnum_count == 42

    connection.cached = None
    result = scanner.scan("new")
    assert result.missing
    assert any(query.startswith("INSERT INTO zen_description_cache") for query, _, _ in connection.calls)

    no_timestamp = FakeDB(
        tables={"zen_description_cache"},
        columns={"problem_id", "missing", "image_only", "alnum_count"},
    )
    DescriptionEligibilityScanner(str(tmp_path), db=no_timestamp).scan("new")
    assert any("(problem_id, missing, image_only, alnum_count)" in query for query, _, _ in no_timestamp.calls)

    invalid = FakeDB(tables={"zen_description_cache"}, columns={"problem_id"})
    assert DescriptionEligibilityScanner(str(tmp_path), db=invalid).scan("x").missing
    absent = FakeDB()
    assert DescriptionEligibilityScanner(str(tmp_path), db=absent).scan("x").missing


def test_markdown_stripping_removes_non_statement_markup():
    text = "# [Words](url) ![img](x) `code` ```block``` <b>tag</b> $$x$$ \\(y\\)"
    stripped = _strip_markdown_and_latex(text)
    assert stripped == "Words tag"


def test_zen_pool_cache_selection_and_statement_resolution(tmp_path, monkeypatch):
    pool_file = tmp_path / "pool.json"
    pool_file.write_text(json.dumps([{"problem_id": "p1"}, "p2"]), encoding="utf-8")
    zen._POOL_CACHE.update({"path": None, "mtime": None, "pool": None})
    assert zen.load_cached_eligible_pool(None) == []
    assert zen.load_cached_eligible_pool(str(tmp_path / "missing.json")) == []
    pool = zen.load_cached_eligible_pool(str(pool_file))
    assert zen.load_cached_eligible_pool(str(pool_file)) is pool
    monkeypatch.setattr(zen.random, "choice", lambda candidates: candidates[0])
    selected, state = zen.select_zen_item(pool, None)
    assert selected == {"problem_id": "p1"} and "p1" in state["seen_ids"]
    selected, state = zen.select_zen_item(["p1"], {"seen_ids": ["p1"]})
    assert selected == "p1"
    assert zen.select_zen_item([], {}) == (None, {})
    assert zen.resolve_statement_path({"statement_path": "custom.html"}, "root") == "custom.html"
    assert zen.resolve_statement_path("p2", "root") == os.path.join("root", "p2", "description.html")
    assert zen.resolve_statement_path({}, "root") is None
    assert zen._get_item_id(123) is None

    pool_file.write_text(json.dumps({"not": "a list"}), encoding="utf-8")
    os.utime(pool_file, (os.path.getatime(pool_file), os.path.getmtime(pool_file) + 2))
    assert zen.load_cached_eligible_pool(str(pool_file)) == []


def test_synthetic_dynamic_score_bounds_and_flat_configuration():
    assert dynamic_score(100, 100, 10, 2) == 100
    assert dynamic_score(100, 1000, 50, -1) == 1000
    assert 100 <= dynamic_score(100, 1000, 50, 500) <= 1000
