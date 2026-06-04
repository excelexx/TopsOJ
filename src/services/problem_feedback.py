"""Per-problem user feedback features (difficulty votes, issue reports, notes,
upvotes).

Tables are created lazily with CREATE TABLE IF NOT EXISTS -- the same approach
contest.ensure_contest_problem_defaults_table uses -- so each feature is
self-contained and works without a separate migration and in tests without
editing the fixture schema. Pure helpers (validation, aggregation) are kept here
so they can be unit-tested without a request or database.
"""


# --- Difficulty voting -------------------------------------------------------

def ensure_difficulty_votes_table(db):
    db.execute(
        "CREATE TABLE IF NOT EXISTS problem_difficulty_votes ("
        "problem_id varchar(64) NOT NULL, "
        "user_id integer NOT NULL, "
        "difficulty integer NOT NULL, "
        "UNIQUE(problem_id, user_id) ON CONFLICT REPLACE)")


def validate_difficulty(value):
    """Return an int in 1..5, or None if the input isn't a valid rating."""
    try:
        rating = int(value)
    except (TypeError, ValueError):
        return None
    return rating if 1 <= rating <= 5 else None


def difficulty_summary(votes, your_vote=None):
    """Summarize difficulty ``votes`` (a list of ints).

    Returns {"average": float|None, "count": int, "your_vote": int|None};
    average is rounded to 2 dp and None when there are no votes.
    """
    return {
        "average": round(sum(votes) / len(votes), 2) if votes else None,
        "count": len(votes),
        "your_vote": your_vote,
    }


# --- Issue reports -----------------------------------------------------------

ISSUE_REPORT_MAX_LEN = 2000
REPORT_STATUSES = {"open", "resolved", "dismissed"}


def ensure_issue_reports_table(db):
    db.execute(
        "CREATE TABLE IF NOT EXISTS problem_issue_reports ("
        "id integer PRIMARY KEY AUTOINCREMENT, "
        "problem_id varchar(64) NOT NULL, "
        "user_id integer NOT NULL, "
        "message varchar(2000) NOT NULL, "
        "status varchar(16) NOT NULL DEFAULT('open'), "
        "created_at datetime NOT NULL DEFAULT(datetime('now')))")


def validate_report_message(message):
    """Return the stripped message if it's non-empty and within the length cap,
    else None."""
    if not message:
        return None
    cleaned = " ".join(str(message).split())
    if not cleaned or len(cleaned) > ISSUE_REPORT_MAX_LEN:
        return None
    return cleaned


# --- Private notes -----------------------------------------------------------

NOTE_MAX_LEN = 10000


def ensure_problem_notes_table(db):
    db.execute(
        "CREATE TABLE IF NOT EXISTS problem_notes ("
        "problem_id varchar(64) NOT NULL, "
        "user_id integer NOT NULL, "
        "content text NOT NULL, "
        "updated_at datetime NOT NULL DEFAULT(datetime('now')), "
        "UNIQUE(problem_id, user_id) ON CONFLICT REPLACE)")


def validate_note(content):
    """Return note content (preserved as-is) if within the length cap, else None.

    Empty/whitespace-only content is valid and signals 'clear the note'. Notes
    keep their internal formatting, so only the length is enforced.
    """
    if content is None:
        return ""
    content = str(content)
    return content if len(content) <= NOTE_MAX_LEN else None


# --- Upvotes -----------------------------------------------------------------

def ensure_problem_upvotes_table(db):
    db.execute(
        "CREATE TABLE IF NOT EXISTS problem_upvotes ("
        "problem_id varchar(64) NOT NULL, "
        "user_id integer NOT NULL, "
        "UNIQUE(problem_id, user_id) ON CONFLICT IGNORE)")
