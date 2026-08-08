from services import course


class CourseDB:
    def __init__(self, *, stale=False, fail_rename=False, progress=None):
        self.stale = stale
        self.fail_rename = fail_rename
        self.progress = progress or []
        self.calls = []

    def execute(self, query, *args):
        self.calls.append((query, args))
        if "pragma_foreign_key_list" in query:
            return [{"from": "lesson_id"}] if self.stale else []
        if query.startswith("ALTER TABLE course_progress RENAME") and self.fail_rename:
            raise RuntimeError("concurrent migration")
        if query.startswith("SELECT id, status FROM course_progress"):
            return self.progress
        return []


def test_progress_schema_rebuilds_stale_foreign_key_table():
    db = CourseDB(stale=True)
    course._ensure_progress_schema(db)
    statements = [query for query, _ in db.calls]
    assert "ALTER TABLE course_progress RENAME TO course_progress_old" in statements
    assert any(query.startswith("CREATE TABLE course_progress") for query in statements)
    assert "DROP TABLE course_progress_old" in statements


def test_progress_schema_tolerates_concurrent_migration_winner():
    db = CourseDB(stale=True, fail_rename=True)
    course._ensure_progress_schema(db)
    assert len(db.calls) == 2


def test_course_unenroll_and_completed_lesson_downgrade_guard():
    db = CourseDB(progress=[{"id": 4, "status": "completed"}])
    course.unenroll(db, "c", 7)
    course.mark_lesson(db, "c", 7, "l", "in_progress")
    statements = [query for query, _ in db.calls]
    assert any(query.startswith("DELETE FROM course_enrollments") for query in statements)
    assert not any(query.startswith("UPDATE course_progress") for query in statements)

    updating = CourseDB(progress=[{"id": 5, "status": "in_progress"}])
    course.mark_lesson(updating, "c", 7, "l", "completed")
    assert any(query.startswith("UPDATE course_progress") for query, _ in updating.calls)


def test_enrolled_courses_requires_user():
    db = CourseDB()
    assert course.enrolled_courses(db, None) == []
    assert db.calls == []
