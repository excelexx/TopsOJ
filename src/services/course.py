"""Course enrollment and progress tracking.

Course *content* (modules, lessons, resources) lives in the per-course
``metadata/courses/<id>/structure.json`` file that the editor writes -- that is
the authoritative content model. Per-user *enrollment* and *progress* live in
the relational tables created here, keyed by the string lesson ids from the
structure file.

Tables are created lazily with CREATE TABLE IF NOT EXISTS so a fresh or
un-migrated database still works (the same approach used elsewhere for newer
feature tables).
"""

_PROGRESS_COLUMNS = (
    "id integer PRIMARY KEY AUTOINCREMENT NOT NULL, "
    "course_id varchar(64) NOT NULL, "
    "module_id varchar(128), "
    "lesson_id varchar(128), "
    "user_id integer NOT NULL, "
    "status varchar(32) NOT NULL DEFAULT('not_started'), "
    "progress_percent integer NOT NULL DEFAULT(0), "
    "last_viewed datetime, "
    "updated_at datetime NOT NULL DEFAULT(datetime('now'))"
)

_PROGRESS_FIELDS = ("course_id, module_id, lesson_id, user_id, status, "
                    "progress_percent, last_viewed, updated_at")


def _ensure_progress_schema(db):
    """Rebuild course_progress if it predates the string-id content model.

    An older schema typed module_id/lesson_id as integers with foreign keys into
    course_modules/course_lessons. Lesson ids now come from structure.json and
    are strings, so every write from a course page failed the FK check with
    "FOREIGN KEY constraint failed" -- progress tracking was dead on any
    database carrying the old table. CREATE TABLE IF NOT EXISTS cannot fix an
    existing table, so migrate it here, preserving whatever rows are present.
    """
    stale = {row["from"] for row in db.execute(
        'SELECT "from" FROM pragma_foreign_key_list(?)', "course_progress")}
    if not stale & {"lesson_id", "module_id"}:
        return
    # Workers call this concurrently, so one can lose the race to rename the
    # table. Swallow that: the winner's migration is what matters, and this
    # runs again on the next course request if anything was left half-done.
    try:
        db.execute("ALTER TABLE course_progress RENAME TO course_progress_old")
        db.execute(f"CREATE TABLE course_progress ({_PROGRESS_COLUMNS})")
        db.execute(
            f"INSERT INTO course_progress ({_PROGRESS_FIELDS}) "
            "SELECT course_id, CAST(module_id AS text), CAST(lesson_id AS text), "
            "user_id, status, progress_percent, last_viewed, updated_at "
            "FROM course_progress_old")
        db.execute("DROP TABLE course_progress_old")
    except Exception:
        pass


def _ensure_columns(db, table, columns):
    """Add any missing ``columns`` ({name: decl}) to ``table`` (idempotent)."""
    # pragma_table_info() is a table-valued function, so cs50 returns rows for
    # it (a bare PRAGMA returns a bool instead).
    existing = {row["name"] for row in
                db.execute("SELECT name FROM pragma_table_info(?)", table)}
    for name, decl in columns.items():
        if name not in existing:
            db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")


def ensure_course_tables(db):
    """Create the course tables if they don't exist yet.

    Cheap and idempotent (CREATE TABLE IF NOT EXISTS), so it's safe to call at
    the top of every course route -- matching the lazy-table pattern used for
    other newer feature tables. The ``courses`` table is created here too (no
    production migration defines it), including the description/summary columns
    the templates read.
    """
    db.execute(
        "CREATE TABLE IF NOT EXISTS courses ("
        "id varchar(64) PRIMARY KEY NOT NULL, "
        "name varchar(256) NOT NULL, "
        "slug varchar(128), "
        "public boolean NOT NULL DEFAULT(0), "
        "summary text, "
        "description_md text, "
        "description_html text, "
        "date_created datetime NOT NULL DEFAULT(datetime('now')), "
        "date_updated datetime)")
    # A pre-existing courses table (e.g. the test schema) may lack these.
    _ensure_columns(db, "courses", {
        "summary": "text",
        "description_md": "text",
        "description_html": "text",
    })
    db.execute(
        "CREATE TABLE IF NOT EXISTS course_enrollments ("
        "id integer PRIMARY KEY AUTOINCREMENT NOT NULL, "
        "course_id varchar(64) NOT NULL, "
        "user_id integer NOT NULL, "
        "status varchar(32) NOT NULL DEFAULT('active'), "
        "date_enrolled datetime NOT NULL DEFAULT(datetime('now')), "
        "UNIQUE (course_id, user_id) ON CONFLICT IGNORE)")
    db.execute(f"CREATE TABLE IF NOT EXISTS course_progress ({_PROGRESS_COLUMNS})")
    _ensure_progress_schema(db)
    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_course_progress_user_course "
        "ON course_progress(user_id, course_id)")
    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_course_enrollments_user "
        "ON course_enrollments(user_id)")


# --- Enrollment --------------------------------------------------------------

def is_enrolled(db, course_id, user_id):
    if not user_id:
        return False
    return len(db.execute(
        "SELECT 1 FROM course_enrollments WHERE course_id=? AND user_id=?",
        course_id, user_id)) > 0


def enroll(db, course_id, user_id):
    """Enroll a user; idempotent (UNIQUE ... ON CONFLICT IGNORE)."""
    db.execute(
        "INSERT INTO course_enrollments (course_id, user_id) VALUES (?, ?)",
        course_id, user_id)


def unenroll(db, course_id, user_id):
    db.execute(
        "DELETE FROM course_enrollments WHERE course_id=? AND user_id=?",
        course_id, user_id)


# --- Progress ----------------------------------------------------------------

def completed_lesson_ids(db, course_id, user_id):
    """Set of lesson ids the user has marked complete in this course."""
    if not user_id:
        return set()
    return {row["lesson_id"] for row in db.execute(
        "SELECT lesson_id FROM course_progress "
        "WHERE course_id=? AND user_id=? AND status='completed'",
        course_id, user_id)}


def mark_lesson(db, course_id, user_id, lesson_id, status, module_id=None):
    """Upsert the (user, course, lesson) progress row to ``status``.

    'completed' rows are never silently downgraded to 'in_progress' by a later
    view, so revisiting a finished lesson doesn't lose completion.
    """
    existing = db.execute(
        "SELECT id, status FROM course_progress "
        "WHERE course_id=? AND user_id=? AND lesson_id=?",
        course_id, user_id, lesson_id)
    percent = 100 if status == "completed" else 0
    if existing:
        if existing[0]["status"] == "completed" and status != "completed":
            return  # don't downgrade a completed lesson
        db.execute(
            "UPDATE course_progress SET status=?, progress_percent=?, "
            "last_viewed=datetime('now'), updated_at=datetime('now') WHERE id=?",
            status, percent, existing[0]["id"])
    else:
        db.execute(
            "INSERT INTO course_progress "
            "(course_id, module_id, lesson_id, user_id, status, "
            "progress_percent, last_viewed) "
            "VALUES (?, ?, ?, ?, ?, ?, datetime('now'))",
            course_id, module_id, lesson_id, user_id, status, percent)


def progress_summary(completed_ids, lesson_ids):
    """Summarize completion given the completed set and all trackable lesson ids.

    Returns {"completed": int, "total": int, "percent": int, "done": bool}.
    """
    total = len(lesson_ids)
    completed = len([lid for lid in lesson_ids if lid in completed_ids])
    percent = int(round(completed * 100 / total)) if total else 0
    return {
        "completed": completed,
        "total": total,
        "percent": percent,
        "done": total > 0 and completed >= total,
    }


def enrolled_courses(db, user_id):
    """Rows of courses the user is enrolled in, newest enrollment first."""
    if not user_id:
        return []
    return db.execute(
        "SELECT c.id, c.name, c.public, e.date_enrolled AS enrolled_at "
        "FROM course_enrollments e JOIN courses c ON e.course_id=c.id "
        "WHERE e.user_id=? ORDER BY e.date_enrolled DESC",
        user_id)
