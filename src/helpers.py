import hashlib
import json
import jwt
import logging
import os
import secrets
import re
import requests
import socket
import time
import urllib.parse
from typing import Optional
from datetime import datetime, timedelta, timezone, date, UTC
from functools import wraps

from services.scoring import dynamic_score
from services.answers import (
    answers_match,
    is_mcq_problem,
    submission_is_correct,
    uses_math_answers,
)
from services.problem_feedback import (
    ensure_problem_upvotes_table,
    ensure_difficulty_votes_table,
)
from services.search import problem_ids_for_keywords, index_problem_keywords


from flask import (
    redirect,
    request,
    session,
    flash,
    make_response,
    render_template,
    current_app,
)
from flask_mail import Message
from werkzeug.security import check_password_hash, generate_password_hash

# A valid password hash used to equalise login response timing when a username
# does not exist, preventing timing-based username enumeration. Computed once at
# import so the comparison does real PBKDF2 work (a malformed hash would return
# instantly and defeat the purpose).
_DUMMY_PW_HASH = generate_password_hash("topsoj-timing-equaliser")


USER_PERM = {
    "SUPERADMIN": 0,
    "ADMIN": 1,
    "PROBLEM_MANAGER": 2,
    "CONTENT_MANAGER": 3,
    "SITE_TESTER": 4,
}

_STREAK_COLUMNS_READY = False
_SUBMISSION_LOCKS_READY = False
STREAK_RESTORES_PER_MONTH = 2
STREAK_GRACE_END = date(2026, 1, 27)
MCQ_MAX_INCORRECT = 2
MCQ_LOCK_HOURS = 24
MCQ_LOCK_TYPE = "mcq_incorrect_limit"
NON_MCQ_WINDOW_SECONDS = 60
NON_MCQ_MAX_SUBMISSIONS = 8
NON_MCQ_LOCK_MINUTES = 30
NON_MCQ_LOCK_TYPE = "non_mcq_rate_limit"


def _coerce_datetime(value):
    if isinstance(value, datetime):
        result = value
    elif isinstance(value, str):
        raw = value.strip()
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        try:
            result = datetime.fromisoformat(raw)
        except ValueError:
            return None
    else:
        return None

    if result.tzinfo is None:
        result = result.replace(tzinfo=timezone.utc)
    return result


def get_submission_lock_message(returned):
    if returned.get("lock_type") == NON_MCQ_LOCK_TYPE:
        return (
            "You have submitted too many times in a short period. "
            f"You will not gain point by submitting to this question in {NON_MCQ_LOCK_MINUTES} minutes."
        )

    message = (
        "You are locked from gaining points by submitting to this problem for "
        f"{MCQ_LOCK_HOURS} hours after {MCQ_MAX_INCORRECT} incorrect attempts."
    )
    lock_until = _coerce_datetime(returned.get("lock_until"))
    if lock_until is not None and lock_until > datetime.now(UTC):
        message += (
            f" You can try again after {lock_until.strftime('%Y-%m-%d %H:%M:%S')} UTC."
        )
    return message

def get_filtered_problems(
    db, 
    problem_db, 
    user_id: int | None, 
    is_admin: bool, 
    organizations: list, 
    offset: int = 0,
    limit: int = 50,
    silly: bool = False,
    bookmarked: bool = False,
    keywords: list | None = None,
    category: str | None = None,
    title: str | None = None,
    points_lb: int | None = None,
    points_ub: int | None = None,
    nosolve: bool = False,
    tags: list | None = None,
    solved_status: bool | None = None,
    order_type: str | None = None,
    include_browser_data: bool = True,
):
    args = []
    query = "SELECT p.*, COUNT(DISTINCT problem_solved.user_id) AS sols FROM problems p LEFT JOIN problem_solved ON p.id=problem_solved.problem_id"
    
    # 【修复 2A】：使用 COUNT(DISTINCT p.id) 替代 COUNT(*) 防止 JOIN 产生的笛卡尔积导致总数虚高
    count_query = "SELECT COUNT(DISTINCT p.id) AS cnt FROM problems p"
    
    selectable_query = "SELECT DISTINCT p.id FROM problems p"
    CTE = []
    modifier = " WHERE (draft=0"

    # 1. 组合过滤条件
    if silly and user_id:
        CTE.insert(0, """wrong AS (SELECT user_id, problem_id, correct, submitted, MIN(date) AS min_date FROM submissions GROUP BY user_id, problem_id)""")
        query += " LEFT JOIN wrong ON p.id=wrong.problem_id"
        count_query += " LEFT JOIN wrong ON p.id=wrong.problem_id"
        selectable_query += " LEFT JOIN wrong ON p.id=wrong.problem_id"
        args.append(user_id)
        modifier += " AND wrong.correct=0 AND wrong.user_id=?"

    if bookmarked and user_id:
        CTE.insert(0, "bm AS (SELECT pid FROM bookmarks WHERE uid=?)")
        query += " INNER JOIN bm ON bm.pid=p.id"
        count_query += " INNER JOIN bm ON bm.pid=p.id"
        selectable_query += " INNER JOIN bm ON bm.pid=p.id"
        args.insert(0, user_id)

    if keywords:
        problems = problem_ids_for_keywords(problem_db, keywords)
        # 【修复 1】：如果关键词查不到任何题目，直接返回空结果，避免造成 p.id IN () 的 SQL 语法崩溃
        if not problems:
            return {
                "data": [],
                "total_count": 0,
                "selectable_problems": []
            }
        modifier += " AND p.id IN (?)"
        args.append(problems)

    if category is not None:
        modifier += " AND category=?"
        args.append(category)
        
    if title is not None:
        modifier += " AND (LOWER(p.name) LIKE ? OR LOWER(p.id) LIKE ?)"
        processed = '%' + title.lower() + '%'
        args += [processed, processed]
        
    if points_ub is not None and points_lb is not None:
        modifier += " AND p.point_value BETWEEN ? AND ?"
        args += [points_lb, points_ub]
        
    if tags is not None:
        query += " LEFT JOIN problem_tags pt ON p.id = pt.problem_id"
        query += " LEFT JOIN tags t ON pt.tag_id = t.id"
        count_query += " LEFT JOIN problem_tags pt ON p.id = pt.problem_id"
        count_query += " LEFT JOIN tags t ON pt.tag_id = t.id"
        selectable_query += " LEFT JOIN problem_tags pt ON p.id = pt.problem_id"
        selectable_query += " LEFT JOIN tags t ON pt.tag_id = t.id"
        modifier += " AND t.name IN (?)"
        args.append(tags)
        
    if solved_status is not None and user_id:
        CTE.insert(0, "user_solved AS (SELECT problem_id FROM problem_solved WHERE user_id=?)")
        args.insert(0, user_id)
        count_query += " LEFT JOIN user_solved ON user_solved.problem_id=p.id"
        query += " LEFT JOIN user_solved ON user_solved.problem_id=p.id"
        selectable_query += " LEFT JOIN user_solved ON user_solved.problem_id=p.id"
        
        if solved_status is True:
            modifier += " AND user_solved.problem_id IS NOT NULL"
        else:
            modifier += " AND user_solved.problem_id IS NULL"

    if nosolve:
        count_query += " LEFT JOIN problem_solved ON p.id=problem_solved.problem_id"
        selectable_query += " LEFT JOIN problem_solved ON p.id=problem_solved.problem_id"
        modifier += " AND problem_solved.problem_id IS NULL"

    # 权限过滤
    if not is_admin:
        modifier += " AND (p.private=0"
        if organizations:
            modifier += " OR p.private_org IN (?))"
            args.append(list(organizations))
        else:
            modifier += ")"

    query += modifier + ')'
    count_query += modifier + ')'
    selectable_query += modifier + ')'
    query += " GROUP BY p.id"
    
    # 拼接 CTE
    string_CTE = "WITH"
    if len(CTE) > 0:
        for i in CTE:
            string_CTE += ' ' + i
            if i != CTE[-1]:
                string_CTE += ','
            string_CTE += ' '
        count_query = string_CTE + count_query
        query = string_CTE + query
        selectable_query = string_CTE + selectable_query

    # 2. 排序
    order_clause = None
    if order_type:
        reverse = order_type[0] == '-'
        order_key = order_type[1:] if reverse else order_type
        if order_key == "name":
            order_clause = "ORDER BY p.name"
        elif order_key == "category":
            order_clause = "ORDER BY category"
        elif order_key == "points":
            order_clause = "ORDER BY p.point_value"
        elif order_key == "solves":
            order_clause = "ORDER BY sols"
        elif order_key == "upvotes":
            ensure_problem_upvotes_table(db)
            order_clause = "ORDER BY (SELECT COUNT(*) FROM problem_upvotes WHERE problem_id=p.id)"
        elif order_key == "difficulty":
            ensure_difficulty_votes_table(db)
            order_clause = "ORDER BY (SELECT AVG(difficulty) FROM problem_difficulty_votes WHERE problem_id=p.id)"
        if order_clause:
            query += f" {order_clause} {'DESC' if reverse else 'ASC'}"
    if not order_clause:
        query += " ORDER BY p.id ASC"

    # 3. 执行
    selectable_problems = []
    if include_browser_data:
        selectable_problems = [
            row['id'] for row in db.execute(selectable_query, *args)
        ]

    query += " LIMIT ? OFFSET ?"
    paged_args = list(args)
    paged_args.extend([limit, offset])
    
    data = db.execute(query, *paged_args)
    length = db.execute(count_query, *args)[0]['cnt']

    # 4. 获取附加数据（批量避免 N+1）
    if data and include_browser_data:
        problem_ids = [row['id'] for row in data]
        
        tag_rows = db.execute(
            "SELECT pt.problem_id, t.name FROM problem_tags pt JOIN tags t ON pt.tag_id = t.id WHERE pt.problem_id IN (?)",
            problem_ids,
        )
        tag_map = {}
        for row in tag_rows:
            tag_map.setdefault(row['problem_id'], []).append(row['name'])

        ensure_difficulty_votes_table(db)
        ensure_problem_upvotes_table(db)
        
        diff_map = {r['problem_id']: (r['avg'], r['cnt']) for r in db.execute("SELECT problem_id, AVG(difficulty) AS avg, COUNT(*) AS cnt FROM problem_difficulty_votes WHERE problem_id IN (?) GROUP BY problem_id", problem_ids)}
        upvote_map = {r['problem_id']: r['cnt'] for r in db.execute("SELECT problem_id, COUNT(*) AS cnt FROM problem_upvotes WHERE problem_id IN (?) GROUP BY problem_id", problem_ids)}
        
        for row in data:
            row['tags'] = sorted(tag_map.get(row['id'], []))
            avg, cnt = diff_map.get(row['id'], (None, 0))
            row['difficulty_avg'] = round(avg, 1) if avg is not None else None
            row['difficulty_count'] = cnt
            row['upvotes'] = upvote_map.get(row['id'], 0)
    return {
        "data": data,
        "total_count": length,
        "selectable_problems": selectable_problems
    }

def ensure_streak_columns(db):
    global _STREAK_COLUMNS_READY
    if _STREAK_COLUMNS_READY:
        return
    columns = {
        column["name"]
        for column in db.execute("SELECT name FROM pragma_table_info('users')")
    }
    if "streak" not in columns:
        db.execute("ALTER TABLE users ADD COLUMN streak integer NOT NULL DEFAULT 0")
    if "streak_last_date" not in columns:
        db.execute("ALTER TABLE users ADD COLUMN streak_last_date text")
    if "streak_restores" not in columns:
        db.execute(
            "ALTER TABLE users ADD COLUMN streak_restores integer NOT NULL DEFAULT 2"
        )
    if "streak_restore_month" not in columns:
        db.execute("ALTER TABLE users ADD COLUMN streak_restore_month text")
    _STREAK_COLUMNS_READY = True


def ensure_submission_locks_table(db):
    # Run the DDL once per process instead of on every submission; CREATE
    # TABLE/INDEX IF NOT EXISTS still hits the schema on each call otherwise.
    global _SUBMISSION_LOCKS_READY
    if _SUBMISSION_LOCKS_READY:
        return
    db.execute(
        (
            "CREATE TABLE IF NOT EXISTS submission_locks ("
            "user_id integer NOT NULL, "
            "problem_id text NOT NULL, "
            "lock_type text NOT NULL, "
            "lock_until text NOT NULL, "
            "created_at text NOT NULL DEFAULT (datetime('now')), "
            "PRIMARY KEY (user_id, problem_id, lock_type))"
        )
    )
    db.execute(
        (
            "CREATE INDEX IF NOT EXISTS idx_submission_locks_lookup "
            "ON submission_locks(user_id, problem_id, lock_type, lock_until)"
        )
    )
    _SUBMISSION_LOCKS_READY = True


def refresh_streak_restores(db, user_id, today=None):
    ensure_streak_columns(db)
    if today is None:
        today = datetime.now(timezone.utc).date()
    month_key = today.strftime("%Y-%m")
    streak_data = db.execute(
        "SELECT streak_restores, streak_restore_month FROM users WHERE id=:uid",
        uid=user_id,
    )[0]
    current_restores = streak_data.get("streak_restores")
    stored_month = streak_data.get("streak_restore_month")
    if current_restores is None:
        current_restores = STREAK_RESTORES_PER_MONTH
    if stored_month != month_key:
        db.execute(
            (
                "UPDATE users SET streak_restores=:count, streak_restore_month=:month "
                "WHERE id=:uid"
            ),
            count=STREAK_RESTORES_PER_MONTH,
            month=month_key,
            uid=user_id,
        )
        return STREAK_RESTORES_PER_MONTH
    return current_restores


def record_problem_submission(  # data = db.execute("SELECT * FROM problems WHERE id=:problem_id",problem_id=problem_id)
    data,
    user_id,
    problem_id,
    ans,
    mobile=False,
    zen=False,
):
    """return format:
    check: True/False -> indicates if user answered correctly
    locked: True/False -> indicates if user is locked from gaining points from this question
    returned:  {
        'streak_broken':streak_broken, -> only when check = True
        'streak_added':streak_added,
        'first_streak':first_streak,
        'new_streak':new_streak,
        'points_awarded': points_awarded,

        'lock_type' -> only when locked = True
        'locked_until'
    } -> indicates user's streak information
    """

    # =========1. check if correct==========
    from application import db

    # Both the semantics (which comparison applies) and the comparison itself
    # live in services.answers, so that rejudge grades exactly the way live
    # submission does. Categories that ask for a value rather than a label
    # accept any equivalent way of writing it, so 1/24 and \frac{1}{24} both
    # score.
    problem_data = data[0]
    is_mcq = is_mcq_problem(problem_data)
    check = submission_is_correct(ans, problem_data)
    db.execute(
        (
            "INSERT INTO submissions (date, user_id, problem_id, correct, submitted, mobile, zen) "
            "VALUES (datetime('now'), :user_id, :problem_id, :check, :flag, :mobile, :zen)"
        ),
        user_id=user_id,
        problem_id=problem_id,
        check=check,
        flag=ans,
        mobile=mobile,
        zen=zen,
    )

    # =========2. check if locked==========
    ensure_streak_columns(db)
    ensure_submission_locks_table(db)

    locked = False
    returned = {}

    non_mcq_lock = db.execute(
        (
            "SELECT lock_until FROM submission_locks WHERE user_id=:uid AND problem_id=:pid "
            "AND lock_type=:lock_type LIMIT 1"
        ),
        uid=user_id,
        pid=problem_id,
        lock_type=NON_MCQ_LOCK_TYPE,
    )
    if len(non_mcq_lock) == 1:
        lock_until = _coerce_datetime(non_mcq_lock[0]["lock_until"])
        if lock_until is not None and datetime.now(UTC) < lock_until:
            locked = True
        else:
            db.execute(
                (
                    "DELETE FROM submission_locks WHERE user_id=:uid AND problem_id=:pid "
                    "AND lock_type=:lock_type"
                ),
                uid=user_id,
                pid=problem_id,
                lock_type=NON_MCQ_LOCK_TYPE,
            )

    if not is_mcq:
        recent_submissions = db.execute(
            (
                "SELECT COUNT(*) AS cnt FROM submissions WHERE user_id=:uid AND problem_id=:pid "
                "AND date >= datetime('now', '-60 seconds')"
            ),
            uid=user_id,
            pid=problem_id,
        )[0]["cnt"]
        if recent_submissions >= (NON_MCQ_MAX_SUBMISSIONS - 1):
            db.execute(
                (
                    "INSERT INTO submission_locks (user_id, problem_id, lock_type, lock_until) "
                    "VALUES (:uid, :pid, :lock_type, datetime('now', '+30 minutes')) "
                    "ON CONFLICT(user_id, problem_id, lock_type) "
                    "DO UPDATE SET lock_until=datetime('now', '+30 minutes'), created_at=datetime('now')"
                ),
                uid=user_id,
                pid=problem_id,
                lock_type=NON_MCQ_LOCK_TYPE,
            )
            locked = True
            returned = returned | {"lock_type": NON_MCQ_LOCK_TYPE}

    exempt_from_mcq_lock = check_perm(
        ["ADMIN", "SUPERADMIN", "PROBLEM_MANAGER", "CONTENT_MANAGER"],
        api_get_perms(),
    )
    if not exempt_from_mcq_lock:
        if is_mcq:
            # 1. check for MCQ limits
            mcq_lock = db.execute(
                (
                    "SELECT lock_until FROM submission_locks WHERE user_id=:uid AND problem_id=:pid "
                    "AND lock_type=:lock_type LIMIT 1"
                ),
                uid=user_id,
                pid=problem_id,
                lock_type=MCQ_LOCK_TYPE,
            )
            if len(mcq_lock) == 1:
                lock_until = _coerce_datetime(mcq_lock[0]["lock_until"])
                if lock_until is not None and datetime.now(UTC) < lock_until:
                    locked = True
                    iso_until = lock_until.isoformat()
                    returned = returned | {
                        "lock_type": MCQ_LOCK_TYPE,
                        "lock_until": iso_until
                        if iso_until.endswith("Z")
                        else iso_until + "Z",
                    }
                # Keep an expired row as the boundary for the next attempt
                # cycle. Deleting it makes the rolling time window exploitable
                # by spacing guesses just outside that window.

            # 2. currently not locked. check if needs lock
            if not locked:
                cycle_boundary = mcq_lock[0]["lock_until"] if mcq_lock else None
                recent_wrong = db.execute(
                    (
                        "SELECT date FROM submissions WHERE user_id=:uid AND problem_id=:pid "
                        "AND correct=0 AND (:boundary IS NULL OR date > :boundary) "
                        "ORDER BY date DESC LIMIT :limit"
                    ),
                    uid=user_id,
                    pid=problem_id,
                    boundary=cycle_boundary,
                    limit=MCQ_MAX_INCORRECT,
                )
                has_solved = db.execute(
                    (
                        "SELECT 1 FROM submissions WHERE user_id=:uid AND problem_id=:pid "
                        "AND correct=1 LIMIT 1"
                    ),
                    uid=user_id,
                    pid=problem_id,
                )
                if len(recent_wrong) >= MCQ_MAX_INCORRECT and len(has_solved) == 0:
                    lock_duration = f"+{MCQ_LOCK_HOURS} hours"
                    db.execute(
                        (
                            "INSERT INTO submission_locks (user_id, problem_id, lock_type, lock_until) "
                            "VALUES (:uid, :pid, :lock_type, datetime('now', :lock_duration)) "
                            "ON CONFLICT(user_id, problem_id, lock_type) "
                            "DO UPDATE SET lock_until=datetime('now', :lock_duration), created_at=datetime('now')"
                        ),
                        uid=user_id,
                        pid=problem_id,
                        lock_type=MCQ_LOCK_TYPE,
                        lock_duration=lock_duration,
                    )

                    # 重新查询获取最新落盘的 lock_until 时间
                    new_lock = db.execute(
                        (
                            "SELECT lock_until FROM submission_locks WHERE user_id=:uid AND problem_id=:pid "
                            "AND lock_type=:lock_type LIMIT 1"
                        ),
                        uid=user_id,
                        pid=problem_id,
                        lock_type=MCQ_LOCK_TYPE,
                    )
                    lock_until_str = ""
                    if len(new_lock) == 1:
                        parsed_until = _coerce_datetime(new_lock[0]["lock_until"])
                        if parsed_until:
                            iso_str = parsed_until.isoformat()
                            lock_until_str = (
                                iso_str if iso_str.endswith("Z") else iso_str + "Z"
                            )

                    locked = True
                    returned = returned | {
                        "lock_type": MCQ_LOCK_TYPE,
                        "lock_until": lock_until_str,
                    }

    # =========3. modify database==========
    if not check:
        return False, locked, returned  # wrong answer

    # A correct answer received while a submission lock is active must not
    # mutate solved/streak/points state. The caller still gets the lock details
    # and can tell the user when submissions reopen.
    if locked:
        return True, True, returned

    # Check if user already solved this problem
    check = db.execute(
        "SELECT * FROM problem_solved WHERE user_id=:uid AND problem_id=:pid",
        uid=user_id,
        pid=problem_id,
    )
    streak_broken, streak_added, first_streak = False, False, False
    new_streak = 0
    points_awarded = 0
    if len(check) == 0:
        points_awarded = int(data[0]["point_value"])
        # Get difference in days between the most recent submission and the current submission
        streak_data = db.execute(
            "SELECT streak, streak_last_date FROM users WHERE id=:uid", uid=user_id
        )[0]
        current_streak = streak_data["streak"]
        last_streak_date = streak_data.get("streak_last_date")
        today = datetime.now(timezone.utc).date()
        today_str = today.isoformat()
        streak_restores = refresh_streak_restores(db, user_id, today=today)
        if last_streak_date == today_str:
            new_streak = current_streak
        elif last_streak_date:
            last_date = datetime.strptime(last_streak_date, "%Y-%m-%d").date()
            diff = (today - last_date).days
            if diff == 1:
                streak_added = True
                db.execute(
                    "UPDATE users SET streak=streak+1, streak_last_date=:today WHERE id=:uid",
                    uid=user_id,
                    today=today_str,
                )
            elif diff > 1 and today <= STREAK_GRACE_END:
                streak_added = True
                db.execute(
                    "UPDATE users SET streak=streak+1, streak_last_date=:today WHERE id=:uid",
                    uid=user_id,
                    today=today_str,
                )
            elif diff > 1 and streak_restores > 0:
                db.execute(
                    (
                        "UPDATE users SET streak_last_date=:today, "
                        "streak_restores=:restores WHERE id=:uid"
                    ),
                    today=today_str,
                    restores=streak_restores - 1,
                    uid=user_id,
                )
            elif diff > 1:
                streak_broken = True
                db.execute(
                    "UPDATE users SET streak=1, streak_last_date=:today WHERE id=:uid",
                    uid=user_id,
                    today=today_str,
                )
            new_streak = db.execute(
                "SELECT streak FROM users WHERE id=:uid", uid=user_id
            )[0]['streak']
        else:
            if current_streak == 0:
                db.execute(
                    "UPDATE users SET streak=1, streak_last_date=:today WHERE id=:uid",
                    uid=user_id,
                    today=today_str,
                )
                first_streak = True
                new_streak = 1
            else:
                db.execute(
                    "UPDATE users SET streak_last_date=:today WHERE id=:uid",
                    uid=user_id,
                    today=today_str,
                )
                new_streak = current_streak

        db.execute(
            "INSERT INTO problem_solved(user_id, problem_id) VALUES(:uid, :pid)",
            uid=user_id,
            pid=problem_id,
        )

        # Update total points and problems solved
        db.execute(
            (
                "UPDATE users SET total_points=total_points+:pv, "
                "problems_solved=problems_solved+1 WHERE id=:uid"
            ),
            pv=points_awarded if not locked else 0,
            uid=user_id,
        )

    return (
        True,
        locked,
        returned
        | {
            'streak_broken': streak_broken,
            'streak_added': streak_added,
            'first_streak': first_streak,
            'new_streak': new_streak,
            'points_awarded': points_awarded if not locked else 0,
        },
    )  # correct answer


def get_nxt_prev(
    data, problem_id
):  # data = db.execute("SELECT * FROM problems WHERE id=:problem_id",problem_id=problem_id)
    from application import db

    can_next, can_prev = False, False
    nxt, prev = "", ""
    if not data:
        return can_next, can_prev, nxt, prev
    contest_rows = db.execute(
        "SELECT contest_problem AS cp FROM problems WHERE id=:pid", pid=problem_id
    )
    contest_problem = bool(contest_rows[0]['cp']) if contest_rows else False

    if contest_problem:
        p_number = int(data[0]['name'].split()[-1])

        def increment(s):
            return re.sub(r'(\d+)$', lambda m: str(int(m.group()) + 1).zfill(2), s)

        def decrement(s):
            return re.sub(r'(\d+)$', lambda m: str(int(m.group()) - 1).zfill(2), s)

        if p_number > 1:
            can_prev = True
            prev = "/problem/" + decrement(data[0]['id'])
        contest_num_rows = db.execute(
            "SELECT contest_problem_num AS cpn FROM problems WHERE id=:pid",
            pid=problem_id,
        )
        if contest_num_rows and p_number < int(contest_num_rows[0]['cpn']):
            can_next = True
            nxt = "/problem/" + increment(data[0]['id'])

    return can_next, can_prev, nxt, prev


def sha256sum(string):
    return hashlib.sha256(string.encode("utf-8")).hexdigest()


def check_perm(required_perms: list, user_perms: Optional[set] = None) -> bool:
    """
    Check if the user has sufficient permissions to perform an action
    Alternatively, check if user_perms matches any of the required_perms
    """
    required_perms = set([USER_PERM[x] for x in required_perms])
    if user_perms is None:
        if session.get("perms"):
            user_perms = session["perms"]
        else:
            user_perms = set()
    return bool(user_perms.intersection(required_perms))


def json_fail(message: str, http_code: int):
    """
    Return the fail message as a JSON response with the specified http code
    """
    resp = make_response((json.dumps({"status": "fail", "message": message}), http_code))
    logging.getLogger("TOPSOJ").debug("API fail (%s): %s", http_code, message)
    resp.headers['Content-Type'] = 'application/json; charset=utf-8'
    return resp


def json_success(data: dict) -> str:
    """
    Return the requested information with status: success
    """
    resp = make_response(json.dumps({"status": "success", "data": data}))
    resp.headers['Content-Type'] = 'application/json; charset=utf-8'
    return resp


def get_api_key():

    # get key from header
    auth_header = request.headers.get("Authorization")
    if auth_header and auth_header.startswith("Bearer "):
        return auth_header[7:]

    # API keys in URLs or form bodies leak through browser history, proxy logs,
    # analytics, and referrer headers. Only accept the standard bearer header.
    return None


def _valid_api_key_row():
    """Return the current bearer-key row only while it is unexpired."""
    key = get_api_key()
    if key is None:
        return None
    from application import db

    rows = db.execute(
        (
            "SELECT api_keys.* FROM api_keys "
            "JOIN users ON users.id=api_keys.id "
            "WHERE api_keys.apikey=? AND users.account_status='active' "
            "AND users.banned=0 AND users.verified=1 AND users.team_account=0"
        ),
        sha256sum(key),
    )
    if len(rows) != 1:
        return None
    created_at = rows[0]['apikeycreationdate']
    if isinstance(created_at, str):
        try:
            created_at = datetime.strptime(created_at, "%Y-%m-%d %H:%M:%S")
        except ValueError:
            return None
    expiry_days = current_app.config.get("API_KEY_EXPIRY_DAYS", 14)
    if datetime.now() - created_at >= timedelta(days=expiry_days):
        return None
    return rows[0]


def get_user_id():  # to be used in both session and api login
    if session and "user_id" in session and session["user_id"] > 0:
        return session['user_id']
    key_row = _valid_api_key_row()
    if key_row:
        return key_row['id']
    return None


def api_logged_in() -> bool:
    """
    Check whether the user is logged in, using API key or session
    """
    # Check session
    if session and "user_id" in session and session["user_id"] > 0:
        return True

    return _valid_api_key_row() is not None


def validate_session_account():
    """Reject disabled or authorization-stale browser sessions.

    Sessions created before auth-version tracking are upgraded once. After an
    auth version is present, any password or team-permission mutation revokes
    the session on its next request.
    """
    user_id = session.get("user_id")
    if not user_id:
        return False
    from application import db

    rows = db.execute(
        (
            "SELECT id,username,banned,verified,team_account,account_status,auth_version "
            "FROM users WHERE id=?"
        ),
        user_id,
    )
    if len(rows) != 1:
        session.clear()
        return False
    user = rows[0]
    if (
        user["account_status"] != "active"
        or user["banned"]
        or not user["verified"]
        or user["team_account"]
    ):
        session.clear()
        return False
    session_version = session.get("auth_version")
    if session_version is None:
        session["auth_version"] = user["auth_version"]
    elif int(session_version) != int(user["auth_version"]):
        session.clear()
        return False
    session["username"] = user["username"]
    return True


NEW_JOIN_CODE_SESSION_KEY = "new_team_join_code"


def stash_new_join_code(code):
    """Hold a freshly minted join code for the next page render."""
    if code:
        session[NEW_JOIN_CODE_SESSION_KEY] = code


def pop_new_join_code():
    """Return the pending plaintext join code, clearing it.

    Only a digest is stored, so this is the single opportunity to show the
    value. Every page that can follow a mint must call this, or the captain
    lands somewhere that quietly swallows their code.
    """
    return session.pop(NEW_JOIN_CODE_SESSION_KEY, None)


def reauth_required_response(next_url=None):
    """Send a browser somewhere useful when a sensitive action needs a password.

    Answering a form post with a bare "Recent password confirmation required"
    string left captains on a white page with no link and no back button --
    the most common dead end in the team flow. The 428 is kept because it is
    the honest status and API clients test for it; only the body gains a way
    out.
    """
    if not is_safe_next_url(next_url or ""):
        next_url = "/teams/"
    return make_response(
        render_template("teams/reauth_required.html", next_url=next_url), 428
    )


def password_confirmation_is_recent(max_age=None):
    confirmed_at = session.get("password_confirmed_at")
    if not isinstance(confirmed_at, (int, float)):
        return False
    if max_age is None:
        max_age = current_app.config.get("TEAM_REAUTH_SECONDS", 900)
    age = time.time() - confirmed_at
    return 0 <= age <= max(0, int(max_age))


def confirm_password_for_session(password):
    user_id = session.get("user_id")
    if not user_id or not isinstance(password, str):
        return False
    from application import db

    rows = db.execute(
        (
            "SELECT password,account_status,auth_version FROM users "
            "WHERE id=? AND banned=0 AND verified=1 AND team_account=0"
        ),
        user_id,
    )
    if (
        len(rows) != 1
        or rows[0]["account_status"] != "active"
        or not check_password_hash(rows[0]["password"], password)
    ):
        return False
    session["password_confirmed_at"] = int(time.time())
    session["auth_version"] = rows[0]["auth_version"]
    current_app.session_interface.regenerate(session)
    return True


def recent_password_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not validate_session_account():
            if request.path.startswith("/api/"):
                return json_fail("Unauthorized", 401)
            return redirect("/login-required?next=" + urllib.parse.quote(request.path))
        if not password_confirmation_is_recent():
            if request.path.startswith("/api/"):
                return json_fail("Recent password confirmation required", 403)
            return reauth_required_response(request.full_path if request.method == "GET" else None)
        return f(*args, **kwargs)

    return decorated_function


def api_perm(perms) -> bool:
    """
    Check whether the API user matches any given permission, using API key or session
    """
    return check_perm(perms, api_get_perms())


def api_login_required(f):
    """
    Decorate API routes to require login.
    """

    @wraps(f)
    def decorated_function(*args, **kwargs):
        if api_logged_in():
            return f(*args, **kwargs)
        else:
            return json_fail("Unauthorized", 401)

    return decorated_function


def zen_login_required(f):
    """
    Decorate zen routes to require login.
    """

    @wraps(f)
    def decorated_function(*args, **kwargs):
        if api_logged_in():
            return f(*args, **kwargs)
        if request.path.startswith("/api/"):
            return json_fail("Unauthorized", 401)
        message = "Create a free account to unlock infinite practice."
        next_url = request.full_path
        if next_url.endswith("?"):
            next_url = request.path
        return render_template(
            "zen/login_required.html",
            message=message,
            next_url=next_url,
        ), 401

    return decorated_function


def api_get_perms() -> set:
    """
    Get the permissions of the session or API key holder
    """
    if session and "perms" in session:
        return session["perms"]

    user = _valid_api_key_row()
    if user is None:
        return set()
    from application import db

    perms = db.execute("SELECT * FROM user_perms WHERE user_id=?", user["id"])
    return set([x["perm_id"] for x in perms])


def api_admin() -> bool:
    """
    Check whether the user is an admin, using API key or session
    """
    return check_perm(["ADMIN", "SUPERADMIN"], api_get_perms())


def login_required(f):
    """
    Decorate routes to require login.

    http://flask.pocoo.org/docs/1.0/patterns/viewdecorators/
    """

    @wraps(f)
    def decorated_function(*args, **kwargs):
        if session.get("user_id") is None:
            next_url = request.full_path
            if next_url.endswith("?"):
                next_url = request.path
            return redirect("/login-required?next=" + urllib.parse.quote(next_url))
        return f(*args, **kwargs)

    return decorated_function


def admin_required(f):
    """
    Decorate routes to require admin login.
    """

    @wraps(f)
    def decorated_function(*args, **kwargs):
        if session.get("user_id") is None:
            next_url = request.full_path
            if next_url.endswith("?"):
                next_url = request.path
            return redirect("/login-required?next=" + urllib.parse.quote(next_url))
        if not check_perm(["ADMIN", "SUPERADMIN"]):
            return redirect("/")
        return f(*args, **kwargs)

    return decorated_function


def org_admin_required(f):
    """
    Decorate routes to require organization ownership or site admin perms.
    """

    @wraps(f)
    def decorated_function(*args, **kwargs):
        if session.get("user_id") is None:
            next_url = request.full_path
            if next_url.endswith("?"):
                next_url = request.path
            return redirect("/login-required?next=" + urllib.parse.quote(next_url))
        if not has_org_perms(request.view_args["org_id"]):
            return redirect("/")
        return f(*args, **kwargs)

    return decorated_function


def perm_required(perms):
    """
    Decorate routes to require admin login.
    """

    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            if session.get("user_id") is None:
                next_url = request.full_path
                if next_url.endswith("?"):
                    next_url = request.path
                return redirect("/login-required?next=" + urllib.parse.quote(next_url))
            if not check_perm(perms):
                return redirect("/")
            return f(*args, **kwargs)

        return decorated_function

    return decorator


def cadmin_perm_required(perms):
    """
    Decorate routes to require admin login or contest admin
    """

    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            if session.get("user_id") is None:
                next_url = request.full_path
                if next_url.endswith("?"):
                    next_url = request.path
                return redirect("/login-required?next=" + urllib.parse.quote(next_url))
            if not check_perm(perms) and not has_contest_perms(
                request.view_args["contest_id"]
            ):
                return redirect("/")
            return f(*args, **kwargs)

        return decorated_function

    return decorator


def generate_password():
    """
    Generates a random 16-character password.

    used on Users page to manually reset passwords.
    """
    password = secrets.token_urlsafe(16)
    return password


def email_disabled():
    """Whether this deployment sends no mail at all.

    Set TOPSOJ_DISABLE_EMAIL=1 where SMTP credentials are absent or broken.
    Without it a dead mail server turns every send into a logged traceback,
    which buries real errors. Team events do not use mail at all -- they are
    delivered in-app -- so this only affects password reset and contest mail,
    which degrade to a visible failure rather than a silent one.
    """
    return os.environ.get("TOPSOJ_DISABLE_EMAIL", "").strip().lower() in (
        "1", "true", "yes", "on")


def send_email(subject, sender, recipients, text, bcc=None):
    from application import app, mail

    logger = logging.getLogger("TOPSOJ")
    if email_disabled():
        logger.info(
            "Email suppressed (TOPSOJ_DISABLE_EMAIL): %s", subject,
            extra={"section": "general"})
        return False
    message = Message(subject, sender=sender, recipients=recipients, html=text, bcc=bcc)
    # flask-mail opens its SMTP connection with smtplib's default (no) timeout,
    # so an unreachable or slow mail server would block the calling worker
    # indefinitely -- hanging request handlers (e.g. password reset) until
    # gunicorn kills the worker and the proxy returns 502. Bound the socket with
    # a default timeout for the duration of the send so it fails fast instead.
    timeout = app.config.get("EXTERNAL_REQUEST_TIMEOUT", 8)
    previous_timeout = socket.getdefaulttimeout()
    try:
        socket.setdefaulttimeout(timeout)
        mail.send(message)
    except Exception:
        logger.exception("Email send failed")
        return False
    finally:
        socket.setdefaulttimeout(previous_timeout)
    return True


import bleach

# Tags/attributes allowed in user-authored HTML (Markdown output + KaTeX
# markup). bleach strips everything else, including <script>, event handlers,
# inline styles, and dangerous URL schemes.
_SANITIZE_TAGS = set(bleach.sanitizer.ALLOWED_TAGS) | {
    'p',
    'br',
    'hr',
    'h1',
    'h2',
    'h3',
    'h4',
    'h5',
    'h6',
    'pre',
    'span',
    'div',
    'img',
    'del',
    'ins',
    'sup',
    'sub',
    'u',
    's',
    'dl',
    'dt',
    'dd',
    'table',
    'thead',
    'tbody',
    'tr',
    'th',
    'td',
}
_SANITIZE_ATTRS = {
    '*': ['class'],
    'a': ['href', 'title', 'target', 'rel'],
    'img': ['src', 'alt', 'title', 'width', 'height'],
    'td': ['colspan', 'rowspan', 'align'],
    'th': ['colspan', 'rowspan', 'align'],
}
_SANITIZE_PROTOCOLS = ['http', 'https', 'mailto']


def sanitize_html(html):
    """Sanitize user-supplied HTML, preserving Markdown and KaTeX markup.

    Returns falsy input (None / "") unchanged so callers that expect those
    keep working.
    """
    if not html:
        return html
    return bleach.clean(
        html,
        tags=_SANITIZE_TAGS,
        attributes=_SANITIZE_ATTRS,
        protocols=_SANITIZE_PROTOCOLS,
        strip=True,
    )


def is_safe_next_url(target):
    """Return True only for same-site relative redirect targets.

    Requires a single leading slash and rejects protocol-relative forms like
    //host and /\\host (which browsers treat as absolute), preventing open
    redirects.
    """
    if not target or not target.startswith('/'):
        return False
    if target.startswith('//') or target.startswith('/\\'):
        return False
    return True


def read_file(filename, default=None):
    """Return the contents of ``filename``.

    Passing ``default`` returns it instead of raising when the file is absent.
    Problem metadata files are genuinely optional -- a problem with no
    editorial simply has no editorial.md -- so callers reading them should not
    turn a missing file into a 500.
    """
    try:
        # Explicit utf-8: the importers write metadata as utf-8, but Python
        # picks the locale codec by default, which is cp1252 on Windows. Without
        # this a non-ASCII statement or credit line reads back as mojibake
        # ("Náboj" -> "NÃ¡boj").
        with open(filename, 'r', encoding='utf-8', errors='replace') as file:
            return file.read()
    except FileNotFoundError:
        if default is None:
            raise
        return default


def parse_page(value, default=1):
    """Return a 1-based page number from an untrusted query-string value.

    ``?page=`` is user-controlled, so ``int(page)`` on it turned a junk value
    (crawlers routinely probe things like ``?page=wp-admin``) into a 500. Any
    non-numeric or out-of-range value falls back to the first page.
    """
    try:
        return max(int(value), 1)
    except (TypeError, ValueError):
        return default


def escape_bind_colons(value):
    """Escape ``:`` in a string bound into a cs50 SQL query.

    cs50's SQL.execute inlines already-escaped values into the statement text
    and then hands the whole string to ``sqlalchemy.text()``, which re-parses
    ``:name`` as a bind parameter -- so a user-supplied value containing a colon
    (searching the leaderboard for ``a:b``) raised StatementError instead of
    returning results. SQLAlchemy honours a backslash escape and strips it back
    out before the driver sees it, so the compared text is unchanged.
    """
    return value.replace(":", "\\:") if isinstance(value, str) else value


def rank_window(r, total, span=3, size=7):
    """Window bounds for showing a ranked row together with its neighbors.

    Given a 1-based rank ``r`` within ``total`` rows, return
    ``(start_rank, fetch_limit)`` for a window of up to ``size`` rows centered
    on ``r`` and clamped to the top/bottom of the list. Used by /api/rankings
    "username mode" and kept as a pure function so it can be unit-tested without
    a database. ``start_rank`` is 1-based (callers pass ``start_rank - 1`` as the
    SQL OFFSET).
    """
    before = r - 1
    after = total - r
    if before >= span and after >= span:
        return r - span, size
    if before < span:
        return 1, min(size, total)
    return total - min(size, total) + 1, min(size, total)


def is_org_member(org_id, user_id):
    """Return True if user_id is a member of organization org_id.

    Centralizes the membership existence check that was inlined across the
    problem/contest/organization handlers.
    """
    from application import db  # local import avoids a circular import

    return bool(
        db.execute(
            "SELECT 1 FROM organization_members WHERE org_id=? AND user_id=?",
            org_id,
            user_id,
        )
    )


def read_problem_metadata(problem_id):
    """Return a problem's description/hints/editorial markdown and HTML.

    Consolidates the block that was copy-pasted across the problem API routes.
    editorial_html falls back to '' when the file doesn't exist.
    """
    # Defense in depth: problem_id is interpolated into a filesystem path.
    # Current callers DB-validate it, but guard here too so a future caller
    # can't trigger a path escape (e.g. problem_id == "..").
    if not verify_text(str(problem_id)):
        return {
            key: ""
            for key in (
                "description_md",
                "description_html",
                "hints_md",
                "hints_html",
                "editorial_md",
                "editorial_html",
            )
        }
    base = f"metadata/problems/{problem_id}"
    editorial_html_path = f"{base}/editorial.html"
    return {
        "description_md": read_file(f"{base}/description.md", default=""),
        "description_html": read_file(f"{base}/description.html", default=""),
        "hints_md": read_file(f"{base}/hints.md", default=""),
        "hints_html": read_file(f"{base}/hints.html", default=""),
        "editorial_md": read_file(f"{base}/editorial.md", default=""),
        "editorial_html": (
            read_file(editorial_html_path) if os.path.exists(editorial_html_path) else ""
        ),
    }


def write_file(filename, text):
    # Must match read_file: writing in the locale codec would fail outright on
    # any character cp1252 cannot represent.
    with open(filename, 'w', encoding='utf-8') as file:
        file.write(text)
    return


def verify_text(text):
    """
    Check if text only contains A-Z, a-z, 0-9, underscores, and dashes
    """
    return bool(re.match(r'^[\w\-]+$', text))


def verify_flag(flag):
    """
    Check if flag contains only up to 1024 printable ASCII characters
    """
    return bool(re.fullmatch(r'[ -~]{0,1024}', flag))


def check_captcha(secret, response, sitekey):
    """
    Verify the site captcha
    """
    if not response:  # No captcha, possibly if the request is made by a naive script
        flash('CAPTCHA invalid', 'danger')
        return False
    logger = logging.getLogger("TOPSOJ")
    try:
        captcha = requests.post(
            'https://hcaptcha.com/siteverify',
            data={'secret': secret, 'response': response, 'sitekey': sitekey},
            timeout=current_app.config.get("EXTERNAL_REQUEST_TIMEOUT", 8),
        )
        captcha.raise_for_status()
        captcha_payload = captcha.json()
    except (requests.RequestException, ValueError) as exc:
        logger.warning("hCaptcha verification failed: %s", exc)
        flash('CAPTCHA invalid', 'danger')
        return False
    if not captcha_payload.get('success'):
        flash('CAPTCHA invalid', 'danger')
        return False
    return True


def create_jwt(data, secret_key, time=1800):
    """
    Creates a JWT token containing data and encrypted using secret_key
    """
    data['expiration'] = (
        datetime.now(timezone.utc) + timedelta(seconds=time)
    ).isoformat()
    return jwt.encode(data, secret_key, algorithm='HS256')


def update_dyn_score(contest_id, problem_id, update_curr_user=True):
    from application import db

    """
    Updates the dynamic scoring of contest_id/problem_id, using the db object
    For details see: https://www.desmos.com/calculator/eifeir81wk
                     https://github.com/jdabtieu/CTFOJ/issues/2
    """
    db.execute("BEGIN")
    if update_curr_user:
        db.execute(
            (
                "INSERT INTO contest_solved(contest_id, user_id, problem_id) "
                "VALUES(:cid, :uid, :pid)"
            ),
            cid=contest_id,
            pid=problem_id,
            uid=session["user_id"],
        )
    check = db.execute(
        ("SELECT * FROM contest_problems WHERE contest_id=:cid AND problem_id=:pid"),
        cid=contest_id,
        pid=problem_id,
    )
    solves = len(
        db.execute(
            "SELECT user_id FROM contest_solved WHERE contest_id=:cid AND problem_id=:pid",
            cid=contest_id,
            pid=problem_id,
        )
    )
    N_min = check[0]["score_min"]
    N_max = check[0]["score_max"]
    N_users = check[0]["score_users"]
    old_points = dynamic_score(N_min, N_max, N_users, solves - 1)
    new_points = dynamic_score(N_min, N_max, N_users, solves)
    point_diff = new_points - old_points

    # Set new point value of problem
    db.execute(
        (
            "UPDATE contest_problems SET point_value=:pv WHERE "
            "contest_id=:cid AND problem_id=:pid"
        ),
        pv=new_points,
        cid=contest_id,
        pid=problem_id,
    )

    if update_curr_user:
        db.execute(
            (
                "UPDATE contest_users SET lastAC=datetime('now'), "
                "points=points+:points WHERE contest_id=:cid AND user_id=:uid"
            ),
            cid=contest_id,
            points=old_points,
            uid=session["user_id"],
        )
    # Update points of all users who previously solved the problem
    db.execute(
        (
            "UPDATE contest_users SET points=points+:point_change "
            "WHERE contest_id=:cid AND user_id IN "
            "(SELECT user_id FROM contest_solved WHERE "
            "contest_id=:cid AND problem_id=:pid)"
        ),
        point_change=point_diff,
        cid=contest_id,
        pid=problem_id,
    )
    db.execute("COMMIT")


def contest_exists(contest_id):
    from application import db

    """
    Checks if the contest with contest_id exists
    """
    return len(db.execute("SELECT id FROM contests WHERE id=:id", id=contest_id)) == 1


def org_exists(org_id):
    from application import db

    """
    Checks if the organization with org_id exists
    """
    return len(db.execute("SELECT id FROM organizations WHERE id=:id", id=org_id)) == 1


def has_org_perms(org_id):
    from application import db

    """
    Checks if the current user has admin perms in an organization (owner or admin)
    """
    owner_rows = (
        db.execute("SELECT owner_id FROM organizations WHERE id=:oid", oid=org_id)
        if session.get("user_id")
        else []
    )
    is_owner = bool(owner_rows and session["user_id"] == owner_rows[0]["owner_id"])
    cache = (
        db.execute(
            "SELECT admin FROM organization_members WHERE org_id=:oid AND user_id=:uid",
            oid=org_id,
            uid=session["user_id"],
        )
        if session.get("user_id")
        else []
    )
    if len(cache) == 0:
        ans = False
    else:
        ans = cache[0]['admin']

    is_owner = is_owner or ans
    return is_owner or check_perm(["ADMIN", "SUPERADMIN"])


def can_view_private_entity(private, private_org, extra_perms=None):
    """Whether the current session user may view a private problem/contest.

    Centralises the visibility rule that was copy-pasted ~14 times across the
    problem and contest views (fetch the user's orgs, then check
    ``private and private_org not in orgs and not admin``). Public entities are
    always visible; private ones require membership in the owning org, a
    site admin/superadmin, or one of ``extra_perms`` if given.

    Returns ``True`` when access is allowed. Uses a single membership lookup
    instead of fetching every org the user belongs to.
    """
    from application import db

    if not private:
        return True
    perms = ["ADMIN", "SUPERADMIN"]
    if extra_perms:
        perms = list(dict.fromkeys(perms + list(extra_perms)))
    if check_perm(perms):
        return True
    if not session.get("user_id"):
        return False
    return (
        len(
            db.execute(
                "SELECT 1 FROM organization_members WHERE user_id=:uid AND org_id=:oid",
                uid=session["user_id"],
                oid=private_org,
            )
        )
        > 0
    )


def has_contest_perms(contest_id) -> bool:
    from application import db

    # checks if the user has admin perms in a contest

    is_owner = db.execute(
        "SELECT * FROM contest_users WHERE contest_id=? AND user_id=?",
        contest_id,
        session['user_id'],
    )
    if len(is_owner) == 0:
        return False
    return int(is_owner[0]['admin'])


def login_chk(rows):
    """
    Determines if the user is allowed to login
    Used by login() in application.py
    rows is a result of a db query for the user
    """
    logger = logging.getLogger("TOPSOJ")
    submitted = request.form.get("password") or ""
    # Always run a hash comparison (against a dummy when the user is missing) so
    # response timing can't reveal whether a username exists.
    if len(rows) != 1:
        check_password_hash(_DUMMY_PW_HASH, submitted)
        password_ok = False
    else:
        password_ok = check_password_hash(rows[0]["password"], submitted)
    if not password_ok:
        flash('Incorrect username/password', 'danger')
        logger.info(
            f"Incorrect login attempt from IP {request.remote_addr}",
            extra={"section": "auth"},
        )
        return 401

    # Check if user is banned
    if rows[0]["banned"]:
        flash('You are banned! Please message an admin to appeal the ban', 'danger')
        logger.info(
            (
                f"User #{rows[0]['id']} ({rows[0]['username']}) tried to login "
                "but is banned"
            ),
            extra={"section": "auth"},
        )
        return 403

    # Check if user's account is confirmed
    if not rows[0]["verified"]:
        flash(
            'You have not confirmed your account yet. Please check your email', 'danger'
        )  # noqa
        logger.info(
            (
                f"User #{rows[0]['id']} ({rows[0]['username']}) tried to login "
                "but has not comfirmed their account"
            ),
            extra={"section": "auth"},
        )
        return 403

    if rows[0].get("account_status", "active") != "active" or rows[0].get(
        "team_account", 0
    ):
        flash('This account is disabled', 'danger')
        logger.info(
            "Disabled account login attempt for user #%s",
            rows[0]["id"],
            extra={"section": "auth"},
        )
        return 403

    return 0


def api_login_chk(rows):
    """
    Determines if the user is allowed to login
    Used in api.py
    rows is a result of a db query for the user
    """
    logger = logging.getLogger("TOPSOJ")
    # Check if username and password match db entry
    if len(rows) != 1:
        # Equalise timing with a real hash comparison (a malformed hash string
        # would return instantly and not mask the missing-user case).
        check_password_hash(_DUMMY_PW_HASH, request.form.get("password") or "")
        return "Incorrect username/password", 401

    if not check_password_hash(rows[0]["password"], request.form.get("password")):
        logger.info(
            f"Incorrect login attempt from IP {request.remote_addr}",
            extra={"section": "auth"},
        )
        return "Incorrect username/password", 401

    # Check if user is banned
    if rows[0]["banned"]:
        logger.info(
            (
                f"User #{rows[0]['id']} ({rows[0]['username']}) tried to login "
                "but is banned"
            ),
            extra={"section": "auth"},
        )
        return "You are banned! Please message an admin to appeal the ban", 403

    # Check if user's account is confirmed
    if not rows[0]["verified"]:
        logger.info(
            (
                f"User #{rows[0]['id']} ({rows[0]['username']}) tried to login "
                "but has not comfirmed their account"
            ),
            extra={"section": "auth"},
        )
        return "You have not confirmed your account yet. Please check your email", 403

    if rows[0].get("account_status", "active") != "active" or rows[0].get(
        "team_account", 0
    ):
        logger.info(
            "Disabled API login attempt for user #%s",
            rows[0]["id"],
            extra={"section": "auth"},
        )
        return "This account is disabled", 403

    return "login success", 0


def register_chk(username, password, confirmation, email):
    """
    Determines if the user is allowed to register
    Used by register() in application.py
    """
    if not username or not verify_text(username):
        flash('Invalid username', 'danger')
        return 400

    if not password or len(password) < 8:
        flash('Password must be at least 8 characters', 'danger')
        return 400

    if not confirmation or password != confirmation:
        flash('Passwords do not match', 'danger')
        return 400

    email_value = (email or "").strip()
    if not email_value:
        flash('Email is required', 'danger')
        return 400

    if "@" not in email_value or "." not in email_value.split("@")[-1]:
        flash('Invalid email address', 'danger')
        return 400

    if "+" in email_value:
        flash('Plus character not allowed in email', 'danger')
        return 400

    return 0


def contest_ended(info):
    """
    Determine if the contest from db query info has ended
    Returns whether the contest is over or not
    info should be an array (len 1) of a dict representing the contest data from the db
    """
    end = datetime.strptime(info[0]["end"], "%Y-%m-%d %H:%M:%S").replace(
        tzinfo=timezone.utc
    )
    return datetime.now(timezone.utc) > end


def rejudge_contest_problem(contest_id, problem_id, new_flag):
    from application import db

    """
    Rejudges a contest problem
    """
    data = db.execute(
        "SELECT * FROM contest_problems WHERE contest_id=:cid AND problem_id=:pid",
        cid=contest_id,
        pid=problem_id,
    )[0]

    # Reset all previously correct submissions
    db.execute(
        (
            "UPDATE contest_users SET points=points-:points WHERE user_id IN (SELECT "
            "user_id FROM contest_solved WHERE contest_id=:cid AND problem_id=:pid)"
        ),
        points=data["point_value"],
        cid=contest_id,
        pid=problem_id,
    )
    db.execute(
        "UPDATE submissions SET correct=0 WHERE contest_id=:cid AND problem_id=:pid",
        cid=contest_id,
        pid=problem_id,
    )
    db.execute(
        "DELETE FROM contest_solved WHERE contest_id=:cid AND problem_id=:pid",
        cid=contest_id,
        pid=problem_id,
    )
    if data["score_users"] >= 0:  # Reset dynamic scoring
        update_dyn_score(contest_id, problem_id, update_curr_user=False)

    # Set all new correct submissions, using the same comparison the live
    # contest submit path uses (views/contest.py) rather than a byte-exact SQL
    # `submitted = flag`. The SQL form ignored the normalization answers_match
    # applies, so a submission differing only by surrounding whitespace was
    # marked wrong on rejudge and its solver lost the points.
    submitted_values = [
        row["submitted"]
        for row in db.execute(
            (
                "SELECT DISTINCT submitted FROM submissions "
                "WHERE contest_id=:cid AND problem_id=:pid"
            ),
            cid=contest_id,
            pid=problem_id,
        )
    ]
    correct_values = [
        value for value in submitted_values if answers_match(value, new_flag)
    ]
    if correct_values:
        db.execute(
            (
                "UPDATE submissions SET correct=1 WHERE contest_id=? AND "
                "problem_id=? AND submitted IN (?)"
            ),
            contest_id,
            problem_id,
            correct_values,
        )
    db.execute(
        (
            "INSERT INTO contest_solved (user_id, contest_id, problem_id) "
            "SELECT DISTINCT user_id, contest_id, problem_id FROM submissions WHERE "
            "contest_id=:cid AND problem_id=:pid AND correct=1"
        ),
        cid=contest_id,
        pid=problem_id,
    )
    if data["score_users"] == -1:  # Instructions for static scoring
        old_points = data["point_value"]
    else:  # Instructions for dynamic scoring
        old_points = data["score_max"]
        update_dyn_score(contest_id, problem_id, update_curr_user=False)
    db.execute(
        (
            "UPDATE contest_users SET points=points+:points WHERE user_id IN (SELECT "
            "user_id FROM contest_solved WHERE contest_id=:cid AND problem_id=:pid)"
        ),
        points=old_points,
        cid=contest_id,
        pid=problem_id,
    )


def debug(obj):
    """
    Debugging function to print out objects
    """
    write_file("test.txt", str(obj))


class bit_array:
    def __init__(self, a=0):
        self.a = int(a)
        self.max_size = 20

    def __getitem__(self, index):
        if index < 0 or index > self.max_size:
            raise IndexError("Bit Index Out of Range")
        return (self.a >> index) & 1

    def __setitem__(self, index, value):
        if index < 0 or index > self.max_size:
            raise IndexError("Bit Index Out of Range")
        if value:
            self.a |= 1 << index
        else:
            self.a &= ~(1 << index)

    def zero(self):
        self.a = 0

    def one(self):
        self.a = (2**self.max_size) - 1
