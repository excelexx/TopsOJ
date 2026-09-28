from cs50 import SQL
from sqlalchemy import event
import sys
import os

# Under pytest, bind to the *_test.db files explicitly instead of falling back
# to them only when the real ones are missing. On a deployed server the live
# database.db and problemdatabase.db do exist, so the old "try the real files,
# except: it must be a test run" pattern silently pointed the whole suite at
# production data.
_TESTING = bool(os.getenv("TOPSOJ_TESTING")) or "pytest" in sys.modules

if _TESTING:
    for _path in ("database_test.db", "problemdatabase_test.db"):
        if not os.path.exists(_path):
            open(_path, "w").close()
    db = SQL("sqlite:///database_test.db")
    problem_db = SQL("sqlite:///problemdatabase_test.db")
else:
    db = SQL("sqlite:///database.db")
    problem_db = SQL("sqlite:///problemdatabase.db")


def _tune_sqlite(sql):
    """Apply scaling-friendly PRAGMAs to every connection of a cs50 SQL handle.

    SQLite defaults to a rollback journal, where a writer takes an exclusive
    lock that blocks all readers; under concurrent web traffic this serializes
    requests and surfaces "database is locked" errors. These PRAGMAs fix that
    and tune read performance:

      * journal_mode=WAL    - readers run concurrently with a single writer.
      * busy_timeout=5000   - wait up to 5s for a lock instead of failing fast.
      * synchronous=NORMAL  - the safe, faster fsync level for WAL.
      * cache_size=-64000   - 64 MB page cache per connection (default ~2 MB),
                              keeping hot pages (users, submissions) in memory.
      * temp_store=FILE     - bound attacker-amplified sort temp memory.
      * mmap_size=256 MB    - memory-map reads to cut syscall overhead.

    They're set via a SQLAlchemy "connect" listener so each pooled connection
    (per process/worker) gets them; dispose() recycles any connection opened
    before the listener was attached. WAL persists in the database file, so it
    also benefits other workers immediately.
    """
    engine = sql._engine

    @event.listens_for(engine, "connect")
    def _set_sqlite_pragmas(dbapi_connection, connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.execute("PRAGMA busy_timeout=5000")
        cursor.execute("PRAGMA cache_size=-64000")
        cursor.execute("PRAGMA temp_store=FILE")
        cursor.execute("PRAGMA mmap_size=268435456")
        cursor.close()

    engine.dispose()


def _guard_execute(sql):
    """Drop a wedged connection when execute() fails unexpectedly.

    cs50's SQL.execute wraps each statement in an explicit BEGIN/COMMIT and only
    cleans up after IntegrityError (ROLLBACK) and OperationalError /
    ProgrammingError (disconnect). Any other failure -- notably StatementError,
    which sqlalchemy.text() raises when an escaped value contains a colon --
    propagates with the BEGIN still open on the thread-local connection, so
    *every later request reusing it* died with "cannot start a transaction
    within a transaction". Disconnecting forces a clean connection next time,
    turning a wedged worker into a single failed request.
    """
    inner = sql.execute

    def execute(*args, **kwargs):
        try:
            return inner(*args, **kwargs)
        except Exception:
            try:
                sql._disconnect()
            except Exception:
                pass
            raise

    sql.execute = execute


for _sql in (db, problem_db):
    try:
        _tune_sqlite(_sql)
    except Exception as e:  # never let connection tuning break startup
        sys.stderr.write(f"Failed to tune SQLite pragmas: {e}\n")
    # Cached-parse, parameter-binding execute (see fastsql.py); ~20x less
    # per-query overhead than cs50's. TOPSOJ_FAST_SQL=0 restores stock cs50.
    if os.getenv("TOPSOJ_FAST_SQL", "1") != "0":
        try:
            import fastsql
            fastsql.install(_sql)
        except Exception as e:
            sys.stderr.write(f"Failed to install fast SQL path: {e}\n")
    try:
        _guard_execute(_sql)
    except Exception as e:
        sys.stderr.write(f"Failed to install execute guard: {e}\n")


def ensure_performance_indexes(sql):
    """Best-effort indexes for hot read paths.

    Covers queries that otherwise scan + sort a whole table on every request:
    the total-points/rating leaderboards (/api/rankings, homepage top-3) order
    the users table, and the contest scoreboards filter contest_users by
    contest and order by points/lastAC. Each statement is guarded so a
    fresh/test database whose schema isn't created until later doesn't break
    startup -- these are pure performance helpers, never correctness-critical.
    """
    statements = (
        "CREATE INDEX IF NOT EXISTS idx_users_total_points "
        "ON users(total_points DESC, id ASC)",
        "CREATE INDEX IF NOT EXISTS idx_users_rating "
        "ON users(rating DESC, id ASC)",
        # Contest scoreboards: WHERE contest_id=? ORDER BY points DESC, lastAC ASC
        "CREATE INDEX IF NOT EXISTS idx_contest_users_scoreboard "
        "ON contest_users(contest_id, points DESC, lastAC ASC)",
        # Weekly/annual aggregates: WHERE correct=1 AND date >= ... selecting
        # DISTINCT problem_id, user_id. Covering, so no table lookups.
        "CREATE INDEX IF NOT EXISTS idx_submissions_correct_date "
        "ON submissions(correct, date, user_id, problem_id)",
        # /problems listing: LEFT JOIN problem_solved for the per-problem solve
        # count and the nosolves filter, plus the per-user solved-set lookup.
        "CREATE INDEX IF NOT EXISTS idx_problem_solved_problem "
        "ON problem_solved(problem_id)",
        "CREATE INDEX IF NOT EXISTS idx_problem_solved_user "
        "ON problem_solved(user_id)",
        # /problems?bookmarked=true joins bookmarks by user; profile pages read
        # a user's bookmarks.
        "CREATE INDEX IF NOT EXISTS idx_bookmarks_uid "
        "ON bookmarks(uid)",
        # Login / register / password reset look users up by email or username
        # on every attempt; without these they full-scan the users table.
        "CREATE INDEX IF NOT EXISTS idx_users_email ON users(email)",
        "CREATE INDEX IF NOT EXISTS idx_users_username ON users(username)",
        # Admin "submissions for contest X" filter and the scoreboard-freeze
        # recompute filter submissions by contest_id (+ correct/date); no
        # existing index leads with contest_id.
        "CREATE INDEX IF NOT EXISTS idx_submissions_contest "
        "ON submissions(contest_id, correct, date)",
        # Contest problem pages count a user's submissions to one problem to
        # enforce per-problem submission limits and show the remaining counter:
        # WHERE user_id=? AND contest_id=? AND problem_id=? AND date > ?. The
        # contest-led index above can't satisfy this user-led lookup.
        "CREATE INDEX IF NOT EXISTS idx_submissions_user_contest_problem "
        "ON submissions(user_id, contest_id, problem_id, date)",
        # Contest pages compute per-problem solve counts (GROUP BY problem_id)
        # and a user's solved set; contest_solved only has a composite UNIQUE
        # constraint that doesn't lead with contest_id alone.
        "CREATE INDEX IF NOT EXISTS idx_contest_solved_contest "
        "ON contest_solved(contest_id, problem_id)",
        "CREATE INDEX IF NOT EXISTS idx_contest_solved_user "
        "ON contest_solved(contest_id, user_id, problem_id)",
        # /rankings streak board: ORDER BY streak DESC, streak_last_date DESC
        # read in index order instead of sorting every user.
        "CREATE INDEX IF NOT EXISTS idx_users_streak "
        "ON users(streak DESC, streak_last_date DESC)",
        # Leaderboards and profile ranks filter verified=1 AND banned=0 and
        # order or count by one column; with these a page read or a rank is an
        # index range, not a pass over every user.
        "CREATE INDEX IF NOT EXISTS idx_users_board_points "
        "ON users(verified, banned, total_points DESC)",
        "CREATE INDEX IF NOT EXISTS idx_users_board_rating "
        "ON users(verified, banned, rating DESC)",
        "CREATE INDEX IF NOT EXISTS idx_users_board_streak "
        "ON users(verified, banned, streak DESC, streak_last_date DESC)",
        "CREATE INDEX IF NOT EXISTS idx_users_board_solved "
        "ON users(verified, banned, problems_solved)",
    )
    for statement in statements:
        try:
            sql.execute(statement)
        except Exception:
            pass


# The helper already catches each individual CREATE INDEX failure, so startup
# remains best-effort without a redundant, unreachable outer exception path.
ensure_performance_indexes(db)
