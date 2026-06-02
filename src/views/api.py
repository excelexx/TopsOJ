from flask import Blueprint, redirect, current_app as app, request, session
import os
from os.path import exists
import uuid
import logging
from application import csrf
from application import limiter
from flask_limiter.util import get_remote_address

from helpers import *  # noqa
from db import db
from datetime import datetime, timedelta, timezone
from collections import defaultdict
from zoneinfo import ZoneInfo
import problem_recommend
import zen

api = Blueprint("api", __name__)

logger = logging.getLogger("TOPSOJ")

TEAM_MEMBER_ROLE_FIELDS = {"role", "roles"}
TEAM_MEMBER_STAFF_PERMS = ["ADMIN", "SUPERADMIN", "PROBLEM_MANAGER", "CONTENT_MANAGER", "SITE_TESTER"]


def team_member_columns():
    return {row["name"] for row in db.execute("SELECT name FROM pragma_table_info('team_members')")}


def ensure_team_member_user_id_column():
    columns = team_member_columns()
    if not columns:
        return
    if "user_id" not in columns:
        db.execute("ALTER TABLE team_members ADD COLUMN user_id integer")


def team_member_payload():
    payload = request.get_json(silent=True)
    if payload is None:
        payload = request.form.to_dict()
    return payload


def not_count_limit():
    if api_logged_in():
        return None
    return get_remote_address()


def _zen_tags_for_item(item):
    if isinstance(item, dict):
        tags = item.get("tags", [])
        if isinstance(tags, list):
            return tags
    return []


def _zen_statement_payload(item, contest_id=None):
    statement_root = os.path.join("metadata", "problems")
    if contest_id:
        statement_root = os.path.join("metadata", "contests", contest_id)
    statement_path = zen.resolve_statement_path(item, statement_root)
    statement_html = ""
    if statement_path and os.path.exists(statement_path):
        statement_html = read_file(statement_path)
    return statement_html, statement_path


def _zen_pool_path(contest_id=None):
    if contest_id:
        return os.path.join("metadata", "contests", contest_id, "zen_pool.json")
    return os.path.join("metadata", "zen_pool.json")


def _zen_select_payload(pool, session_state):
    anti_repeat = True
    selection, updated_state = zen.select_zen_item(pool, session_state, anti_repeat=anti_repeat)
    if selection is None:
        return None, updated_state, anti_repeat
    return selection, updated_state, anti_repeat


def _zen_response(selection, contest_id=None, anti_repeat=False):
    statement_html, statement_path = _zen_statement_payload(selection, contest_id=contest_id)
    payload = {
        "item": selection,
        "statement_html": statement_html,
        "statement_path": statement_path,
        "tags": _zen_tags_for_item(selection),
        "anti_repeat": anti_repeat,
    }
    return json_success(payload)


def _instancer_post(path, body):
    headers = {
        "Authorization": "Bearer " + app.config["INSTANCER_TOKEN"],
    }
    try:
        response = requests.post(
            app.config["INSTANCER_HOST"] + path,
            headers=headers,
            json=body,
            timeout=app.config.get("EXTERNAL_REQUEST_TIMEOUT", 8),
        )
    except requests.RequestException as exc:
        logger.warning("Instancer request failed: %s", exc)
        return json_fail("Failed to get a valid response from the instance server", 502)
    if not response.ok:
        logger.warning(
            "Instancer responded with status %s: %s",
            response.status_code,
            response.text,
        )
        return json_fail(
            "Failed to get a valid response from the instance server",
            response.status_code,
        )
    try:
        payload = response.json()
    except ValueError as exc:
        logger.warning("Instancer response parsing failed: %s", exc)
        return json_fail("Failed to get a valid response from the instance server", 502)
    return json_success(payload)


@api.route("/zen")
@api_login_required
def zen_session():
    pool_path = _zen_pool_path()
    pool = zen.load_cached_eligible_pool(pool_path)
    session_state = session.get("zen_session_state", {})
    selection, updated_state, anti_repeat = _zen_select_payload(pool, session_state)
    session["zen_session_state"] = updated_state
    if selection is None:
        return json_fail("No eligible zen items found", 404)
    return _zen_response(selection, anti_repeat=anti_repeat)


@api.route("/zen/<contest_id>")
@api_login_required
def zen_contest_session(contest_id):
    pool_path = _zen_pool_path(contest_id)
    pool = zen.load_cached_eligible_pool(pool_path)
    session_state = session.get("zen_session_state", {})
    selection, updated_state, anti_repeat = _zen_select_payload(pool, session_state)
    session["zen_session_state"] = updated_state
    if selection is None:
        return json_fail("No eligible zen items found", 404)
    return _zen_response(selection, contest_id=contest_id, anti_repeat=anti_repeat)


@api.route("/")
def api_documentation():
    return redirect("https://github.com/jdabtieu/TOPSOJ/wiki/TOPSOJ-API")

@api.route("/annualreport/<year>")
@limiter.limit("10 per 10 minutes")
@csrf.exempt
@api_login_required
#all time are eastern time
def annual_report(year):
    time_zone = "America/New_York"
    uid = get_user_id()
    supported_years = ["2025","2024"]
    if year in supported_years:
        year = int(year)
    else:
        return json_fail("Invalid year", 400)

    #construct time range
    eastern = ZoneInfo(time_zone)

    start_eastern = datetime(
        year, 1, 1, 0, 0, 0,
        tzinfo=eastern
    )

    end_eastern = datetime(
        year, 12, 31, 23, 59, 0,
        tzinfo=eastern
    )

    start_date = start_eastern.astimezone(timezone.utc)
    end_date = end_eastern.astimezone(timezone.utc)

    #count # of user with activity in the report window
    total_user_cnt = db.execute(
        """
        SELECT COUNT(DISTINCT user_id) AS total
        FROM submissions
        WHERE correct = 1 AND date >= :start_date AND date <= :end_date
        """,
        start_date=start_date,
        end_date=end_date,
    )[0]["total"]

    
    #final response form
    #% stands for better than % of user
    #       Page 1
    ans = {"problem solved": 0, #if this value is 0 then reject the user from viewing the report
           "problem solved %": 0,# for example if this value is 0.99 then the user is better than 99% of users in problem solved
           "point gained": 0,
           "point gained %": 0,
           "days spent": 0, #this is # of days with AC

           #Page 2
           "most active date": "",
           "most active date solved": 0,
           "most active date point": 0,
           "most active month": 0,#between 1 and 12
           "most active month solved": 0,
           "most active month point": 0,
           "# solved by month": [0,0,0,0,0,0,0,0,0,0,0,0],#require 12 integers

           #page 3
           "# of attempts on most attempted problem": 0,# if this value is 0 then this user has no valid submissions this year. The following three data points should be skipped
           "most attempted problem id": "",
           "most attempted problem name": "",
           #the following three data points show the earliest non-contest AC in a day.
           #for example if the user AC a problem on Jan 1st at 0:10 and another one on Jan 2nd at 0:01
           #then the latter will be the earliest AC
           #"earliest submission" gives the time of earliest submission in string format
           "earliest submission": None, #if this value is None then this user has no valid submissions this year. The following three data points should be skipped
           "earliest submit problem id": '',
           "earliest submit problem name": "",

           #Page 4
           "highest rating": -1, #if this value is -1 then this user is unrated. The following four data points should be skipped
           "highest rating ranking": 0,
           "highest rating contest id": "",
           "highest rating contest name": "",

           #since triangulate and mental math only records the best score of the user, the change in score over time could not be shown. 
           #however this could be on next year's annual report provided that we record score changes from now on
           "triangulate attempts": [],
           "highest triangulate score": 0,
           "highest triangulate ranking": 0,

           #Page 5
           "# of contest participated": 0, # if this value is 0 then user has not participated in any contests. Skip the following four data points
           "highest contest ranking": 0,
           "highest ranking contest id": "",
           "highest ranking contest name": ""
           
           #Page 6: summary: show key data
           }
    

    #1. # of problem solved and % ranking
    a = db.execute("""
            WITH per_problem AS (
                SELECT
                    s.user_id,
                    s.problem_id,
                    p.point_value AS point, 
                    MIN(s.date) AS date
                FROM submissions AS s
                LEFT JOIN problems AS p ON p.id = s.problem_id 
                WHERE
                    correct = 1
                    AND date >= :start_date
                    AND date <= :end_date
                GROUP BY user_id, problem_id
            ),
            per_user AS (
                SELECT
                    user_id,
                    COUNT(problem_id) AS cnt,
                    SUM(point) AS point
                FROM per_problem
                GROUP BY user_id
            ),
            ans AS (
            SELECT
                user_id,
                cnt,
                point,
                RANK() OVER (ORDER BY cnt DESC)   AS rank_solved,
                RANK() OVER (ORDER BY point DESC) AS rank_point
            FROM per_user)
            SELECT * FROM ans WHERE user_id = :uid
               """, start_date = start_date, end_date = end_date, uid = uid)
    
    if len(a)>0:
        ans['problem solved']=a[0]['cnt']
        ans['problem solved %'] = 1 - a[0]['rank_solved']/total_user_cnt
        ans['point gained'] = a[0]['point']
        ans['point gained %'] = 1 - a[0]['rank_point']/total_user_cnt
    else:
        return json_success(ans)

    #2. submission by day & month

    a = db.execute("""SELECT MIN(s.date) AS date, s.problem_id, p.point_value, p.name, s.contest_id 
                   FROM submissions AS s 
                   LEFT JOIN problems AS p ON p.id = s.problem_id 
                   WHERE date>=? AND date<=? AND user_id=? AND s.correct = 1 
                   GROUP BY problem_id""", 
                   start_date, end_date, uid)

    solve_day = {}
    point_day = {}
    solve_month = {}
    point_month = {}
    utc_tz = ZoneInfo("UTC")

    minn = 24*60*60 #number of seconds

    for row in a:
        dt_str = row['date']
        dt_utc = datetime.fromisoformat(dt_str.replace('Z', '+00:00') if 'Z' in dt_str else dt_str)  # Handle possible UTC suffix
        dt_utc = dt_utc.replace(tzinfo=utc_tz) #set as UTC
        dt_et = dt_utc.astimezone(eastern) #shift to ET
        time_et = dt_et.isoformat()
        time_et = datetime.fromisoformat(time_et).time()#get time
        tm = f"{time_et.hour}:{time_et.minute:02d}"
        time_et = time_et.hour*3600+time_et.minute*60+time_et.second
        if row['contest_id'] is None and minn>time_et:
            minn = time_et
            ans["earliest submission"] = tm
            ans["earliest submit problem id"] = row['problem_id']
            ans['earliest submit problem name'] = row['name']
        
        date_et_str = dt_et.date().isoformat()  # get date
        dt = datetime.fromisoformat(date_et_str)
        month_day_key = f"{dt.month}.{dt.day}"
        
        if month_day_key in solve_day:
            solve_day[month_day_key] += 1
            point_day[month_day_key] += row['point_value'] if row['point_value'] else 0
        else:
            solve_day[month_day_key] = 1
            point_day[month_day_key] = row['point_value'] if row['point_value'] else 0

        if dt.month in solve_month:
            solve_month[dt.month] += 1
            point_month[dt.month] += row['point_value'] if row['point_value'] else 0
        else:
            solve_month[dt.month] = 1
            point_month[dt.month] = row['point_value'] if row['point_value'] else 0
    
    max_solve_day = max(solve_day, key=solve_day.get) #the day with max solve
    max_day_solve = solve_day[max_solve_day] # the number of solve on that day
    max_day_point = point_day[max_solve_day] # point gained on that day

    max_solve_month = max(solve_month, key=solve_month.get)
    max_month_solve = solve_month[max_solve_month]
    max_month_point = point_month[max_solve_month]

    for key,value in solve_month.items():
        ans['# solved by month'][key-1]=value
    
    ans["days spent"] = len(solve_day)
    ans["most active date"] = max_solve_day
    ans["most active date solved"] = max_day_solve
    ans["most active date point"] = max_day_point
    ans["most active month"] = max_solve_month
    ans["most active month solved"] = max_month_solve
    ans["most active month point"] = max_month_point

    #3. most attempted problem

    a = db.execute("""
                    SELECT s.problem_id, p.name, COUNT() AS cnt 
                    FROM submissions AS s LEFT JOIN problems AS p ON p.id = s.problem_id 
                    WHERE s.contest_id IS NULL AND s.user_id = :uid AND s.date>=:start_date AND s.date<=:end_date
                    GROUP BY s.problem_id
                    ORDER BY cnt DESC
                    LIMIT 1
                   """, uid = uid, start_date = start_date, end_date = end_date)
    if len(a)>0:
        a=a[0]
        ans['most attempted problem name'] = a['name']
        ans['most attempted problem id'] = a['problem_id']
        ans['# of attempts on most attempted problem'] = a['cnt']
    else:
        ans['most attempted problem name'] = None
        ans['most attempted problem id'] = None

    #4. rankings
    #find max rating
    a = db.execute("""SELECT contest_id, rating, date, id FROM rating_updates 
                   WHERE date>=:start_date AND date<=:end_date AND user_id = :uid
                   ORDER BY rating DESC
                   LIMIT 1""", start_date = start_date, end_date = end_date, uid = uid)
    if len(a)>0:
        a=a[0]
        ans["highest rating"] = a['rating']
        ans['highest rating contest id'] = a['contest_id']
        ans['highest rating contest name'] = db.execute("SELECT name FROM contests WHERE id = ?", a['contest_id'])[0]['name']
        
        
        ans['highest rating ranking'] = db.execute("""
            WITH latest AS (
                SELECT ru.user_id, ru.rating
                FROM rating_updates ru
                JOIN (
                    SELECT user_id, MAX(date) AS max_date
                    FROM rating_updates
                    WHERE date <= :current
                    GROUP BY user_id
                ) t
                ON ru.user_id = t.user_id AND ru.date = t.max_date
                ), cach AS (
                SELECT user_id, rating,
                    RANK() OVER (ORDER BY rating DESC) AS rank
                FROM latest)
            SELECT * FROM cach WHERE user_id = :uid
            
        """, current = a['date'], uid = uid)[0]['rank']
    
    #find max triangulate
    #could not be found
    
    #5. contests
    a = db.execute("""SELECT user_id, contest_id FROM contest_users 
                   JOIN contests ON contests.id = contest_users.contest_id
                   WHERE contests.end>=:start_date AND contests.end<=:end_date AND user_id = :uid AND contest_users.hidden = 0
                   """, uid=uid, start_date = start_date, end_date = end_date)
    
    if len(a)>0:
        ans['# of contest participated'] = len(a)
        b = db.execute("""
            WITH ranked AS (
                SELECT
                    user_id,
                    contest_id,
                    points,
                    RANK() OVER (
                        PARTITION BY contest_id
                        ORDER BY points DESC
                    ) AS rank_in_contest
                FROM contest_users JOIN contests ON contests.id = contest_users.contest_id
                WHERE hidden = 0 AND contests.end>=:start_date AND contests.end<=:end_date
            )
            SELECT
                contest_id,
                rank_in_contest
            FROM ranked
            WHERE user_id = :user_id
            ORDER BY rank_in_contest ASC
            LIMIT 1;
        """, user_id = uid, start_date = start_date, end_date = end_date)
        ans['highest contest ranking'] = b[0]['rank_in_contest']
        ans['highest ranking contest id'] = b[0]['contest_id']
        ans['highest ranking contest name'] = db.execute("SELECT name FROM contests WHERE id = ?", b[0]['contest_id'])[0]['name']
    

    return json_success(ans)






@api.route("/login", methods=["POST"])
@limiter.limit("5 per 10 minutes")
@csrf.exempt
#must include in form:
#1. username
#2. password
#3. platform
def login():
    if not request.form.get("username") or not request.form.get("password") or not request.form.get("platform"):
        return json_fail("Bad request: please fill in username & password & platform", 400)

    valid_platforms = ['Mobile','Extension']
    if request.form.get('platform') not in valid_platforms:
        return json_fail("Bad request: invalid platform", 400)
    
    # Ensure user is allowed to log in
    rows = db.execute("SELECT * FROM users WHERE username=:username",
                      username=request.form.get("username"))
    msg, code = api_login_chk(rows)
    if code != 0:
        return json_fail(msg, code)
    
    logger.info((f"User #{rows[0]['id']} ({rows[0]['username']}) "
                 "logged in on {request.form.get('platform')}"), extra={"section": "api"})
    
    for i in range(5):
        new_key = str(uuid.uuid4())+str(uuid.uuid4())
        cache = db.execute("SELECT * FROM api_keys WHERE apikey = ?", sha256sum(new_key))

        if len(cache)==0:
            break

        if i==4:
            raise RuntimeError("failed to generate unique key")

    now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    db.execute("INSERT INTO api_keys (apikey, apikeycreationdate, id, platform) VALUES (?,?,?,?)", sha256sum(new_key), now, rows[0]['id'], request.form.get('platform'))
    return json_success({'key':new_key, "username":rows[0]['username']})

#TODO:
#2. add custom expiry date
#3. add revoke

@api.route("/confirmlogin")
@limiter.limit("5 per minute", key_func = not_count_limit)
@api_login_required
def confirm_login():
    key=get_api_key()
    if not key:
        return json_fail("Unauthorized", 401)
    key_rows = db.execute("SELECT id,apikey FROM api_keys WHERE apikey=?", sha256sum(key))
    if len(key_rows) == 0:
        return json_fail("Unauthorized", 401)
    userid = key_rows[0]['id']
    username = db.execute("SELECT * FROM users WHERE id=?", userid)
    if len(username) == 0:
        return json_fail("User not found", 404)
    username[0]['password']=None
    return json_success({"key": key, "username": username})

@api.route("/problemsolved")
@api_login_required
def problemsolved():
    uid = get_user_id()
    if "id" not in request.args:
        return json_fail("Must provide problem ID", 400)
    problem_id = request.args["id"]
    
    data = db.execute("SELECT * FROM problem_solved WHERE user_id=? AND problem_id=?", uid, problem_id)
    return json_success({"solved": len(data)>0})

@api.route("/weeklylb")
def weekly_leaderboard():
    uid=-1
    limit = 3
    if api_logged_in():
        uid = get_user_id()
        limit = 4
    points_last_week = db.execute("""
                            SELECT * FROM (
                                SELECT u.username, u.id, SUM(p.point_value) AS total_points,
                                    RANK() OVER (ORDER BY SUM(p.point_value) DESC) AS ranks 
                                FROM users u
                                LEFT JOIN (SELECT DISTINCT problem_id, user_id
                                    FROM submissions
                                    WHERE correct = 1
                                    AND date >= datetime('now', '-7 days')) s ON u.id = s.user_id
                                LEFT JOIN problems p ON s.problem_id = p.id
                                WHERE u.banned = 0 
                                GROUP BY u.username
                            ) AS user_rank
                            WHERE (user_rank.ranks<=3 OR user_rank.id==:uid) 
                            ORDER BY user_rank.ranks ASC
                            LIMIT :limit
                            """, uid=uid, limit=limit)
    leaderboard = []
    for row in points_last_week:
        leaderboard.append({
            "username": row["username"],
            "total_points": row["total_points"],
            "rank": row['ranks']
        })
    return json_success({"leaderboard": leaderboard})

@api.route("/submitproblem",methods=["POST"])
@limiter.limit("5 per minute", methods=["POST"], key_func = not_count_limit)
@api_login_required
@csrf.exempt
def api_submit_problem():
    user_id=get_user_id()
    if not user_id:
        return json_fail("Unauthorized", 401)
    user_rows = db.execute("SELECT * FROM users WHERE id = ?", user_id)
    if len(user_rows) == 0:
        return json_fail("User not found", 404)
    user_data = user_rows[0]

    problem_id=request.form.get("problem_id")
    if not problem_id:
        return json_fail("Invalid problem id", 404)
    data = db.execute("SELECT * FROM problems WHERE id=:problem_id", problem_id=problem_id)
    if len(data)==0:
        return json_fail("Problem not exists", 404)

    ans = request.form.get("answer")
    if not ans or not verify_flag(ans):
        return json_fail("Invalid answer", 404)

    if data[0]['private']:
        return json_fail("Cannot submit to private problem", 404)

    check, returned = record_problem_submission(data, user_id, problem_id, ans, True)
    if returned.get("locked"):
        return json_fail(get_submission_lock_message(returned), 429)
    returned['check']=check

    return json_success(returned)

@api.route("/problemrecommend",methods=["GET"])
@limiter.limit("5 per minute")
@api_login_required
@csrf.exempt
def get_recommend_problems():
    uid = get_user_id()
    ans = problem_recommend.fetch_user_interest(uid)
    return json_success(ans)


@api.route("/rankings",methods=["POST"])
@limiter.limit("5 per minute", methods=["POST"], key_func= not_count_limit)
@csrf.exempt
def rankings():
    #supported params:
    #1. page (could be null, 30 names per page)
    #2. leaderboard_type (could be null, default "total points") ["total points", "rating", "triangulate", "mental math"]
    #3. username (could be null, string). When provided, ignore page and return the user + up to 3 before/after (max 7 total). 
    #   If <3 before, return top 7 (or whole if <7). If <3 after, return bottom 7 (or whole if <7). 
    #   If username not in leaderboard, return empty users list.

    #return format:
    '''
    {
        'status': 'success', 
        'data': {
            'users': 
            [
                {'username': string, 'points': int/double, 'uid': int, 'ranking': int},  # global ranking (unique even if points tie; ties broken by id/user_id)
                ...
            ], 
            #future# 'user': {'rank': int, 'name': string, 'points': int}, #to indicate current user's position in the leaderboard
            'length': total # of users in leaderboard (used to calc max page),
        }
    }
    '''
    modifier = "WHERE verified=1 AND banned=0"
    args = []
    page = request.form.get("page")
    try:
        page = int(page)
        page = max(1, page)
    except:
        page = 1
    offset = (int(page) - 1) * 30

    leaderboard_type = request.form.get("leaderboard_type")
    if leaderboard_type not in ["total points","rating","triangulate","mental math"]:
        leaderboard_type = "total points"
    
    username = request.form.get("username")
    use_username_mode = bool(username)
    rank_offset = offset   # will be overwritten in username mode

    if leaderboard_type == "total points":
        if not use_username_mode:
            # Leaderboard ordered by total points
            leaderboard = db.execute(
                f"SELECT username, id AS uid, total_points AS points FROM users {modifier} ORDER BY total_points DESC, id ASC LIMIT 30 OFFSET ?", *args, offset)
            cnt = db.execute(f"SELECT COUNT(*) AS cnt FROM users {modifier}", *args)
        else:
            # username mode: first compute global ranking r
            r_data = db.execute("""
                SELECT ranking FROM (
                    SELECT ROW_NUMBER() OVER (ORDER BY total_points DESC, id ASC) AS ranking, username
                    FROM users 
                    WHERE verified=1 AND banned=0
                ) ranked 
                WHERE username = ?
            """, username)
            cnt = db.execute(f"SELECT COUNT(*) AS cnt FROM users {modifier}", *args)
            if not r_data:
                leaderboard = []
            else:
                r = r_data[0]['ranking']
                total = cnt[0]['cnt'] if cnt else 0
                before = r - 1
                after = total - r
                if before >= 3 and after >= 3:
                    start_rank = r - 3
                    fetch_limit = 7
                elif before < 3:
                    start_rank = 1
                    fetch_limit = min(7, total)
                else:
                    start_rank = total - min(7, total) + 1
                    fetch_limit = min(7, total)
                leaderboard = db.execute(
                    f"SELECT username, id AS uid, total_points AS points FROM users {modifier} ORDER BY total_points DESC, id ASC LIMIT ? OFFSET ?", 
                    fetch_limit, start_rank - 1)
                rank_offset = start_rank - 1

    elif leaderboard_type == "rating":
        if not use_username_mode:
            # Leaderboard ordered by rating
            leaderboard = db.execute(
                f"SELECT username, id AS uid, rating AS points FROM users {modifier} ORDER BY rating DESC, id ASC LIMIT 30 OFFSET ?", *args, offset)
            cnt = db.execute(f"SELECT COUNT(*) AS cnt FROM users {modifier}", *args)
        else:
            # username mode: first compute global ranking r
            r_data = db.execute("""
                SELECT ranking FROM (
                    SELECT ROW_NUMBER() OVER (ORDER BY rating DESC, id ASC) AS ranking, username
                    FROM users 
                    WHERE verified=1 AND banned=0
                ) ranked 
                WHERE username = ?
            """, username)
            cnt = db.execute(f"SELECT COUNT(*) AS cnt FROM users {modifier}", *args)
            if not r_data:
                leaderboard = []
            else:
                r = r_data[0]['ranking']
                total = cnt[0]['cnt'] if cnt else 0
                before = r - 1
                after = total - r
                if before >= 3 and after >= 3:
                    start_rank = r - 3
                    fetch_limit = 7
                elif before < 3:
                    start_rank = 1
                    fetch_limit = min(7, total)
                else:
                    start_rank = total - min(7, total) + 1
                    fetch_limit = min(7, total)
                leaderboard = db.execute(
                    f"SELECT username, id AS uid, rating AS points FROM users {modifier} ORDER BY rating DESC, id ASC LIMIT ? OFFSET ?", 
                    fetch_limit, start_rank - 1)
                rank_offset = start_rank - 1

    elif leaderboard_type == "triangulate":
        if not use_username_mode:
            leaderboard = db.execute("""
                SELECT gl.user_id AS uid, gl.score AS points, u.username AS username, u.rating
                FROM game_leaderboard AS gl
                JOIN users AS u ON gl.user_id = u.id
                WHERE gl.game_type = 'triangulate'
                ORDER BY gl.score ASC, gl.user_id ASC 
                LIMIT 30 OFFSET ?
            """, offset)
            cnt = db.execute("""
                SELECT COUNT(*) AS cnt 
                FROM game_leaderboard AS gl
                JOIN users AS u ON gl.user_id = u.id
                WHERE gl.game_type = 'triangulate'
            """)
        else:
            # username mode: first compute global ranking r
            r_data = db.execute("""
                SELECT ranking FROM (
                    SELECT ROW_NUMBER() OVER (ORDER BY gl.score ASC, gl.user_id ASC) AS ranking, u.username
                    FROM game_leaderboard AS gl
                    JOIN users AS u ON gl.user_id = u.id
                    WHERE gl.game_type = 'triangulate'
                ) ranked 
                WHERE username = ?
            """, username)
            cnt = db.execute("""
                SELECT COUNT(*) AS cnt 
                FROM game_leaderboard AS gl
                JOIN users AS u ON gl.user_id = u.id
                WHERE gl.game_type = 'triangulate'
            """)
            if not r_data:
                leaderboard = []
            else:
                r = r_data[0]['ranking']
                total = cnt[0]['cnt'] if cnt else 0
                before = r - 1
                after = total - r
                if before >= 3 and after >= 3:
                    start_rank = r - 3
                    fetch_limit = 7
                elif before < 3:
                    start_rank = 1
                    fetch_limit = min(7, total)
                else:
                    start_rank = total - min(7, total) + 1
                    fetch_limit = min(7, total)
                leaderboard = db.execute("""
                    SELECT gl.user_id AS uid, gl.score AS points, u.username AS username, u.rating
                    FROM game_leaderboard AS gl
                    JOIN users AS u ON gl.user_id = u.id
                    WHERE gl.game_type = 'triangulate'
                    ORDER BY gl.score ASC, gl.user_id ASC 
                    LIMIT ? OFFSET ?
                """, fetch_limit, start_rank - 1)
                rank_offset = start_rank - 1

    elif leaderboard_type == "mental math":
        if not use_username_mode:
            leaderboard = db.execute("""
                SELECT gl.user_id AS uid, gl.score AS points, u.username AS username, u.rating
                FROM game_leaderboard AS gl
                JOIN users AS u ON gl.user_id = u.id
                WHERE gl.game_type = 'mentalmath'
                ORDER BY gl.score ASC, gl.user_id ASC
                LIMIT 30 OFFSET ?
            """, offset)
            cnt = db.execute("""
                SELECT COUNT(*) AS cnt
                FROM game_leaderboard AS gl
                JOIN users AS u ON gl.user_id = u.id
                WHERE gl.game_type = 'mentalmath'
            """)
        else:
            # username mode: first compute global ranking r
            r_data = db.execute("""
                SELECT ranking FROM (
                    SELECT ROW_NUMBER() OVER (ORDER BY gl.score ASC, gl.user_id ASC) AS ranking, u.username
                    FROM game_leaderboard AS gl
                    JOIN users AS u ON gl.user_id = u.id
                    WHERE gl.game_type = 'mentalmath'
                ) ranked 
                WHERE username = ?
            """, username)
            cnt = db.execute("""
                SELECT COUNT(*) AS cnt
                FROM game_leaderboard AS gl
                JOIN users AS u ON gl.user_id = u.id
                WHERE gl.game_type = 'mentalmath'
            """)
            if not r_data:
                leaderboard = []
            else:
                r = r_data[0]['ranking']
                total = cnt[0]['cnt'] if cnt else 0
                before = r - 1
                after = total - r
                if before >= 3 and after >= 3:
                    start_rank = r - 3
                    fetch_limit = 7
                elif before < 3:
                    start_rank = 1
                    fetch_limit = min(7, total)
                else:
                    start_rank = total - min(7, total) + 1
                    fetch_limit = min(7, total)
                leaderboard = db.execute("""
                    SELECT gl.user_id AS uid, gl.score AS points, u.username AS username, u.rating
                    FROM game_leaderboard AS gl
                    JOIN users AS u ON gl.user_id = u.id
                    WHERE gl.game_type = 'mentalmath'
                    ORDER BY gl.score ASC, gl.user_id ASC
                    LIMIT ? OFFSET ?
                """, fetch_limit, start_rank - 1)
                rank_offset = start_rank - 1

    # assign unique global ranking to every returned user (works for both page mode and username mode)
    for i, user in enumerate(leaderboard):
        user['ranking'] = rank_offset + i + 1
    
    cnt = cnt[0]['cnt']
    results = {}
    results['users'] = leaderboard
    results['length'] = cnt
    return json_success(results)


@api.route('/newpvprecord', methods=['POST'])
@limiter.limit("5 per minute", methods=["POST"], key_func=not_count_limit)
@csrf.exempt
def new_pvp_record():
    winner_id = request.form.get("winner")
    loser_id = request.form.get("loser")

    try:
        winner_id = int(winner_id)
        loser_id = int(loser_id)
    except (TypeError, ValueError):
        return json_fail("Must provide valid winner and loser ID", 400)

    if winner_id == loser_id:
        return json_fail("Winner and loser cannot be the same person", 400)

    try:
        db.execute("BEGIN TRANSACTION")

        # 1. record match
        db.execute("INSERT INTO pvp_record (winner_id, loser_id) VALUES (?, ?)", winner_id, loser_id)

        # 2. ensure user exists
        db.execute("INSERT OR IGNORE INTO pvp_user (userid, root) VALUES (?, ?)", winner_id, winner_id)
        db.execute("INSERT OR IGNORE INTO pvp_user (userid, root) VALUES (?, ?)", loser_id, loser_id)

        # 3. ensure they dont already belong to the same wcc
        winner_root = db.execute("SELECT root FROM pvp_user WHERE userid = ?", winner_id)[0]['root']
        loser_root = db.execute("SELECT root FROM pvp_user WHERE userid = ?", loser_id)[0]['root']

        if winner_root != loser_root:
            # merge everyone from loser to winner
            db.execute("UPDATE pvp_user SET root = ? WHERE root = ?", winner_root, loser_root)

        db.execute("COMMIT")
        return json_success({})

    except Exception as e:
        db.execute("ROLLBACK")
        logging.getLogger("TOPSOJ").exception("Database error: %s", e)
        return json_fail("Server database error", 500)
    
@api.route('/pvpleaderboard', methods=['GET'])
@csrf.exempt
@api_login_required
def pvp_leaderboard():
    # supported parameters:
    # none. requires login to get userid

    #return format:
    '''
    {
        'status': 'success', 
        'data': {
            'users': [
                [{'id': int, 'username': string}, ...],
                ...
            ],
        }
    }
    '''
    uid = get_user_id()
    EARLIEST_DATE = "2026-05-01 00:00:00"

    try:
        # 1. 直接通过 uid 找到对应的 root
        # 2. 通过 JOIN，只拉取 winner 和 loser 的 root 都等于该 root 的记录
        # 这样就不需要把所有的 ID 先查出来放到 Python 列表里了
        query = """
            SELECT r.winner_id, r.loser_id
            FROM pvp_record r
            JOIN pvp_user u_w ON r.winner_id = u_w.userid
            JOIN pvp_user u_l ON r.loser_id = u_l.userid
            WHERE u_w.root = (SELECT root FROM pvp_user WHERE userid = ?)
              AND u_l.root = u_w.root
              AND r.match_time > ?
        """
        records = db.execute(query, uid, EARLIEST_DATE)

        # 3. 统计该分量内的人数 (用于后续 C++ 的 n 参数)
        # 同样使用 root 直接查询
        count_query = "SELECT userid FROM pvp_user WHERE root = (SELECT root FROM pvp_user WHERE userid = ?)"
        user_rows = db.execute(count_query, uid)
        user_list = [row['userid'] for row in user_rows] # 0~n-1 to userid
        
        if len(user_list) == 0:
            return json_success({'users': []})

        stats = defaultdict(lambda: defaultdict(int))
        
        for a in records:
            winner = a['winner_id']
            loser = a['loser_id']
            # 保证 key 的顺序一致，方便聚合
            pair = tuple(sorted([winner, loser]))
            stats[pair][winner] += 1
            # 确保即使没赢过的一方在字典里也有 0，方便后面比较
            if loser not in stats[pair]:
                stats[pair][loser] = 0

        # 转换为 C++ 函数需要的 (winner, loser) 元组列表[cite: 2]
        aggregated_matches = []
        for (p1, p2), win_map in stats.items():
            wins_p1 = win_map[p1]
            wins_p2 = win_map[p2]

            if wins_p1 > wins_p2:
                aggregated_matches.append((p1, p2))
            elif wins_p2 > wins_p1:
                aggregated_matches.append((p2, p1))
            else:
                # 胜场一样多，记录两条，形成互胜关系
                aggregated_matches.append((p1, p2))
                aggregated_matches.append((p2, p1))

        # 5. map userid to 0~n-1
        reverse_user_list = {} # userid to 0~n-1
        for i in range(len(user_list)):
            reverse_user_list[user_list[i]] = i
        
        for i in range(len(aggregated_matches)):
            aggregated_matches[i] = (reverse_user_list[aggregated_matches[i][0]], reverse_user_list[aggregated_matches[i][1]])
        
        # 目前先直接返回处理后的中间数据长度或摘要用于调试
        import math_pvp_leaderboard_sorter

        solver = math_pvp_leaderboard_sorter.MathPvpRanking()

        #this is a test case
        n, m = len(user_list), len(aggregated_matches)
        edges = aggregated_matches
        mapped_result = solver.mathPvpRanking(n, m, edges)

        placeholders = ','.join(['?'] * len(user_list))
        query = f"SELECT id, username FROM users WHERE id IN ({placeholders})"

        # db.execute 返回一个结果集对象，可直接迭代得到字典行
        rows = db.execute(query, *user_list)   # 假设 rows 是字典列表或可迭代的 Row 对象

        # 使用字典推导式快速构建 {id: username}
        uid_to_username = {row['id']: row['username'] for row in rows}

        for i in range(len(mapped_result)):
            for j in range(len(mapped_result[i])):
                mapped_result[i][j] = {
                    'id': user_list[mapped_result[i][j]], 
                    'username': uid_to_username[user_list[mapped_result[i][j]]],
                }
        
        return json_success({'users': mapped_result})
        

    except Exception as e:
        logging.getLogger("TOPSOJ").exception("Error generating leaderboard: %s", e)
        return json_fail("Failed to generate leaderboard", 500)


@api.route("/problems",methods=["POST"])
@limiter.limit("5 per minute", methods=["POST"], key_func= not_count_limit)
#@api_login_required
@csrf.exempt
def get_problems():
    #currently supported parameters:
    #1. title: string, could be null
    #2. page: int, could be null
    #3. solved: true/false, could be null (if not logged in: automatically null)
    #4. maxPoints: int, could be null, default 10, inclusive, should be between 1 and 10 inclusive
    #5. minPoints: int, could be null, default 1, inclusive, should be between 1 and 10 inclusive. If minPoints>maxPoints, minPoints = maxPoints

    #return format:
    '''
    {
        'status': 'success', 
        'data': {
            'problems': [
                {'id': 'helloworld', 'name': 'Hello, World!', 'solved': 1 or 0 or null when not loggin in, 'point_value': int},
                ...
            ], 
            'length': [{'cnt': 8346}]
        }
    }
    '''

    title=request.form.get("title")
    page=request.form.get("page")
    maxPoints = request.form.get("maxPoints")
    minPoints = request.form.get("minPoints")
    
    try:
        page=int(page)
        page=max(1,page)
    except:
        page=1
    page=(page-1)*10

    try:
        maxPoints = int(maxPoints)
        maxPoints = min(10, max(1, maxPoints))
    except:
        maxPoints = 10
    
    try:
        minPoints = int(minPoints)
        minPoints = min(maxPoints, max(1, minPoints))
    except:
        minPoints = 1

    solved=request.form.get("solved")
    #none -> no limit, true -> only solved, false -> only unsolved
    user_id = get_user_id()
    if user_id:
        #user_data=db.execute("SELECT * FROM users WHERE id = ?", user_id)[0]
        if solved == "true":
            solved = True
        elif solved == "false":
            solved = False
        else:
            solved = None
    else:
        solved = None

    count_query="SELECT COUNT(*) AS cnt FROM problems p"
    query="SELECT id, name, point_value, (ps.problem_id IS NOT NULL) AS solved FROM problems p" if user_id is not None else "SELECT id, name, point_value FROM problems p"
    join_args = []
    modifier = " WHERE (draft=0 AND private=0 AND point_value <= ? AND point_value >= ?"
    args=[maxPoints, minPoints]

    if user_id is not None:
        count_query+=" LEFT JOIN problem_solved ps ON ps.problem_id=p.id AND ps.user_id=?"
        query+=" LEFT JOIN problem_solved ps ON ps.problem_id=p.id AND ps.user_id=?"
        join_args.append(user_id)

    if solved is not None:
        if solved:
            modifier+=" AND ps.problem_id IS NOT NULL"
        else:
            modifier+=" AND ps.problem_id IS NULL"

    if title:
        modifier += " AND (LOWER(p.name) LIKE ? OR LOWER(p.id) LIKE ?)"
        processed = '%' + title.lower() + '%'
        args += [processed, processed]

    query+=modifier+')'
    count_query+=modifier+')'
    query+=" LIMIT 10 OFFSET ?"
    args.append(page)

    args = join_args + args

    length = db.execute(count_query, *(args[:-1]))
    problems = db.execute(query, *args)

    returned = {'problems':problems, 'length':length}

    return json_success(returned)

@api.route("/publicproblem")
def public_problem():
    if "id" not in request.args:
        return json_fail("Must provide problem ID", 400)
    problem_id = request.args["id"]

    data = db.execute("SELECT * FROM problems WHERE id=:pid", pid=problem_id)
    if len(data) == 0 or (data[0]["draft"] and not api_perm(["ADMIN", "SUPERADMIN", "PROBLEM_MANAGER", "CONTENT_MANAGER"])):
        return json_fail("Problem not found", 404)
    
    if data[0]['private']:
        return json_fail("Problem is private", 403)
    
    hints_md = read_file(f"metadata/problems/{problem_id}/hints.md")
    hints_html = read_file(f"metadata/problems/{problem_id}/hints.html")
    editorial_md = read_file(f"metadata/problems/{problem_id}/editorial.md")
    editorial_html = read_file(f"metadata/problems/{problem_id}/editorial.html") if exists(f"metadata/problems/{problem_id}/editorial.html") else ""
    description_md = read_file(f"metadata/problems/{problem_id}/description.md")
    description_html = read_file(f"metadata/problems/{problem_id}/description.html")

    can_next, can_prev, nxt, prev = get_nxt_prev(data, problem_id)

    returns = {
        "description_md": description_md,
        "description_html": description_html,
        "hints_md": hints_md,
        "hints_html": hints_html,
        "editorial_md": editorial_md,
        "editorial_html": editorial_html,
        "flag_hint": data[0]["flag_hint"],
        "point_value": data[0]["point_value"],
        "problem_name": data[0]['name'],
        'can_next': can_next,
        'can_prev': can_prev,
        'nxt': nxt,
        'prev': prev
    }
    return json_success(returns)

@api.route("/privateproblem")
@api_login_required
def private_problem():
    if "id" not in request.args:
        return json_fail("Must provide problem ID", 400)
    problem_id = request.args["id"]

    data = db.execute("SELECT * FROM problems WHERE id=:pid", pid=problem_id)
    if len(data) == 0 or (data[0]["draft"] and not api_perm(["ADMIN", "SUPERADMIN", "PROBLEM_MANAGER", "CONTENT_MANAGER"])):
        return json_fail("Problem not found", 404)
    
    if not data[0]['private']:
        return json_fail("Problem is public, please use /publicproblem path", 403)
    
    if not check_perm(["ADMIN", "SUPERADMIN"]) and not db.execute("SELECT user_id FROM organization_members WHERE org_id=:oid AND user_id=:uid", oid=data[0]["private_org"], uid=session["user_id"]):
        return json_fail("You do not have permission to view this problem", 403)
    
    hints_md = read_file(f"metadata/problems/{problem_id}/hints.md")
    hints_html = read_file(f"metadata/problems/{problem_id}/hints.html")
    editorial_md = read_file(f"metadata/problems/{problem_id}/editorial.md")
    editorial_html = read_file(f"metadata/problems/{problem_id}/editorial.html") if exists(f"metadata/problems/{problem_id}/editorial.html") else ""
    description_md = read_file(f"metadata/problems/{problem_id}/description.md")
    description_html = read_file(f"metadata/problems/{problem_id}/description.html")

    returns = {
        "description_md": description_md,
        "description_html": description_html,
        "hints_md": hints_md,
        "hints_html": hints_html,
        "editorial_md": editorial_md,
        "editorial_html": editorial_html,
        "flag_hint": data[0]["flag_hint"],
    }
    return json_success(returns)

@api.route("/problemanswer")
def problem_answer():
    # Revealing a problem's answer is privileged: require an authenticated
    # session or API key belonging to a content/problem manager or admin.
    if not api_perm(["ADMIN", "SUPERADMIN", "PROBLEM_MANAGER", "CONTENT_MANAGER"]):
        return json_fail("Unauthorized", 401)

    if "id" not in request.args:
        return json_fail("Must provide problem ID", 400)
    problem_id = request.args["id"]

    data = db.execute("SELECT flag FROM problems WHERE id=:pid", pid=problem_id)
    if len(data) == 0:
        return json_fail("Problem not found", 404)

    return json_success({"answer": data[0]["flag"]})

@api.route("/contestpublic/problem")
@api_login_required
def public_contest_problem():
    if "cid" not in request.args:
        return json_fail("Must provide contest ID", 400)
    if "pid" not in request.args:
        return json_fail("Must provide problem ID", 400)
    contest_id = request.args["cid"]
    problem_id = request.args["pid"]
    
    contest = db.execute("SELECT * FROM contests WHERE id=?", contest_id)
    if len(contest) != 1:
        return json_fail("Contest not found", 404)
    start = datetime.strptime(contest[0]["start"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    has_perm = api_perm(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER", "SITE_TESTER"])
    if datetime.now(timezone.utc) < start and not has_perm:
        return json_fail("The contest has not started", 403)
    data = db.execute(("SELECT * FROM contest_problems WHERE "
                       "contest_id=:cid AND problem_id=:pid"),
                      cid=contest_id, pid=problem_id)
    if len(data) == 0 or (data[0]["draft"] and not has_perm):
        return json_fail("Problem not found", 404)

    description_md = read_file(f"metadata/contests/{contest_id}/{problem_id}/description.md")
    description_html = read_file(f"metadata/contests/{contest_id}/{problem_id}/description.html")
    hints_md = read_file(f"metadata/contests/{contest_id}/{problem_id}/hints.md")
    hints_html = read_file(f"metadata/contests/{contest_id}/{problem_id}/hints.html")

    returns = {
        "description_md": description_md,
        "description_html": description_html,
        "hints_md": hints_md,
        "hints_html": hints_html,
        "flag_hint": data[0]["flag_hint"],
    }
    return json_success(returns)

def find_org_given_contest_id(contest_id):
    return db.execute("SELECT * FROM contests WHERE id=:contest_id",contest_id=contest_id)[0]['private_org']

@api.route("/contestprivate/problem")
@api_login_required
def private_contest_problem():
    if "cid" not in request.args:
        return json_fail("Must provide contest ID", 400)
    if "pid" not in request.args:
        return json_fail("Must provide problem ID", 400)
    contest_id = request.args["cid"]
    problem_id = request.args["pid"]

    has_perm = api_perm(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER", "SITE_TESTER"])

    contest = db.execute("SELECT * FROM contests WHERE id=?", contest_id)
    if len(contest) != 1:
        return json_fail("Contest not found", 404)
    if not contest[0]['private']:
        return json_fail("Contest is public, please use /contestpublic/problem path", 403)
    data = db.execute(("SELECT * FROM contest_problems WHERE "
                       "contest_id=:cid AND problem_id=:pid"),
                      cid=contest_id, pid=problem_id)
    if len(data) == 0 or (data[0]["draft"] and not has_perm):
        return json_fail("Problem not found", 404)
    if not check_perm(["ADMIN", "SUPERADMIN"]) and not db.execute("SELECT user_id FROM organization_members WHERE org_id=:oid AND user_id=:uid", oid=find_org_given_contest_id(data[0]["contest_id"]), uid=session["user_id"]):
        return json_fail("You do not have permission to view this contest", 403)

    start = datetime.strptime(contest[0]["start"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    if datetime.now(timezone.utc) < start and not has_perm:
        return json_fail("The contest has not started", 403)

    description_md = read_file(f"metadata/contests/{contest_id}/{problem_id}/description.md")
    description_html = read_file(f"metadata/contests/{contest_id}/{problem_id}/description.html")
    hints_md = read_file(f"metadata/contests/{contest_id}/{problem_id}/hints.md")
    hints_html = read_file(f"metadata/contests/{contest_id}/{problem_id}/hints.html")

    returns = {
        "description_md": description_md,
        "description_html": description_html,
        "hints_md": hints_md,
        "hints_html": hints_html,
        "flag_hint": data[0]["flag_hint"],
    }
    return json_success(returns)

@api.route("/contestpublic/scoreboard/<contest_id>")
def contest_scoreboard(contest_id):
    if not request.args.get("key"):
        return json_fail("Unauthorized", 401)

    # Ensure contest exists
    contest_info = db.execute("SELECT * FROM contests WHERE id=:cid", cid=contest_id)
    if len(contest_info) != 1:
        return json_fail("The contest doesn't exist", 404)

    # Ensure proper permissions
    if request.args.get("key") != contest_info[0]["scoreboard_key"]:
        return json_fail('Invalid token', 401)

    data = db.execute(
        ("SELECT user_id, points, lastAC, username FROM contest_users "
         "JOIN users on user_id=users.id WHERE contest_users.contest_id=:cid AND "
         "hidden=0 ORDER BY points DESC, lastAC ASC"),
        cid=contest_id)
    teams = db.execute("SELECT id, username FROM users")
    teams = {x["id"]: x["username"] for x in teams}
    ret = {"standings": []}
    for i in range(len(data)):
        ret["standings"].append({
            "pos": i + 1,
            "team": teams[data[i]["user_id"]],
            "score": data[i]["points"],
        })

    resp = make_response(json.dumps(ret))
    resp.headers['Content-Type'] = 'application/json; charset=utf-8'
    return resp

@api.route("/contestpublic/user/endtime")
def public_contest_user():
    if "cid" not in request.args:
        return json_fail("Must provide contest ID", 400)
    if "username" not in request.args:
        return json_fail("Must provide username", 400)
    contest_id = request.args["cid"]
    username = request.args["username"]
    user_id = db.execute("SELECT id FROM users WHERE username=:username", username=username)[0]['id']
    user_info = db.execute("SELECT end_time FROM contest_users WHERE user_id=:uid AND contest_id=:cid", uid=user_id, cid=contest_id)
    if not user_info:
        return json_fail("User not found", 404)
    return json_success(user_info[0]['end_time'])

@api.route("/contests")
def contests():
    if "id" not in request.args:
        return json_fail("Must specify ids", 400)
    ids = request.args["id"].split(",")
    res = db.execute("SELECT * FROM contests WHERE id IN (?)", ids)
    returns = {}
    for item in res:
        returns[str(item["id"])+"_md"] = read_file(f"metadata/contests/{item['id']}/description.md")
        returns[str(item["id"])+"_html"] = read_file(f"metadata/contests/{item['id']}/description.html")
    return json_success(returns)

@api.route("/announcements")
def announcement():
    if "id" not in request.args:
        return json_fail("Must specify ids", 400)
    nums = [int(e) for e in request.args["id"].split(",") if e.isdigit()][:10]
    res = db.execute("SELECT * FROM announcements WHERE id IN (?)", nums)
    returns = {}
    for item in res:
        returns[str(item["id"])+"_md"] = read_file(f"metadata/announcements/{item['id']}.md")
        returns[str(item["id"])+"_html"] = read_file(f"metadata/announcements/{item['id']}.html")
    return json_success(returns)

@api.route("/organizations")
def organization():
    if "id" not in request.args:
        return json_fail("Must specify id", 400)
    org_id = request.args["id"]
    res = db.execute("SELECT * FROM organizations WHERE id=:oid", oid=org_id)
    description_md = read_file(f"metadata/organizations/{org_id}.md")
    description_html = read_file(f"metadata/organizations/{org_id}.html")
    returns = {
        "description_md": description_md,
        "description_html": description_html
    }
    return json_success(returns)

@api.route("/profile")
def profiledata():
    if "id" not in request.args and "username" not in request.args:
        return json_fail("Must provide user ID or username", 400)
    uid = request.args["id"] if "id" in request.args else -1
    username = request.args["username"] if "username" in request.args else None
    if username:
        uid = db.execute("SELECT id FROM users WHERE username=:username", username=username)[0]['id']
    data = db.execute("SELECT * FROM users WHERE id=:uid", uid=uid)
    if len(data) == 0:
        return json_fail("User not found", 404)
    profile_md = read_file(f"metadata/users/{uid}/profile.md")
    profile_html = read_file(f"metadata/users/{uid}/profile.html")

    returns = {
        "profile_md": profile_md,
        "profile_html": profile_html,
    }
    return json_success(returns)


@api.route("/team-members/<int:member_id>", methods=["POST"])
@api_login_required
def update_team_member(member_id):
    ensure_team_member_user_id_column()
    columns = team_member_columns()
    if not columns:
        return json_fail("Team members are not configured", 404)

    member_rows = db.execute("SELECT * FROM team_members WHERE id=?", member_id)
    if len(member_rows) != 1:
        return json_fail("Team member not found", 404)
    member = member_rows[0]

    payload = team_member_payload()
    if not payload:
        return json_fail("No fields provided", 400)

    user_id = get_user_id()
    is_admin = check_perm(["ADMIN", "SUPERADMIN"], api_get_perms())

    if not is_admin:
        if not check_perm(TEAM_MEMBER_STAFF_PERMS, api_get_perms()):
            return json_fail("Unauthorized", 403)
        if user_id is None or member.get("user_id") is None:
            return json_fail("Unauthorized", 403)
        if str(member.get("user_id")) != str(user_id):
            return json_fail("Unauthorized", 403)
        if TEAM_MEMBER_ROLE_FIELDS.intersection(payload.keys()):
            return json_fail("Roles can only be updated by admins", 403)

    allowed_fields = columns - {"id"}
    if not is_admin:
        allowed_fields -= TEAM_MEMBER_ROLE_FIELDS
        allowed_fields.discard("user_id")

    updates = {key: payload[key] for key in payload if key in allowed_fields}
    if not updates:
        return json_fail("No editable fields provided", 400)

    set_clause = ", ".join([f"{field}=?" for field in updates])
    values = [updates[field] for field in updates]
    db.execute(f"UPDATE team_members SET {set_clause} WHERE id=?", *values, member_id)
    return json_success({"id": member_id})


@api.route("/team-members/<int:member_id>/roles", methods=["POST"])
@api_login_required
def update_team_member_roles(member_id):
    ensure_team_member_user_id_column()
    columns = team_member_columns()
    if not columns:
        return json_fail("Team members are not configured", 404)
    if not check_perm(["ADMIN", "SUPERADMIN"], api_get_perms()):
        return json_fail("Unauthorized", 403)

    role_fields = TEAM_MEMBER_ROLE_FIELDS.intersection(columns)
    if not role_fields:
        return json_fail("Roles are not configured for team members", 400)

    member_rows = db.execute("SELECT * FROM team_members WHERE id=?", member_id)
    if len(member_rows) != 1:
        return json_fail("Team member not found", 404)

    payload = team_member_payload()
    updates = {key: payload[key] for key in payload if key in role_fields}
    if not updates:
        return json_fail("No role fields provided", 400)

    set_clause = ", ".join([f"{field}=?" for field in updates])
    values = [updates[field] for field in updates]
    db.execute(f"UPDATE team_members SET {set_clause} WHERE id=?", *values, member_id)
    return json_success({"id": member_id})

@api.route("/rating")
def rating():
    if "id" not in request.args and "username" not in request.args:
        return json_fail("Must provide user ID or username", 400)
    uid = request.args["id"] if "id" in request.args else None
    username = request.args["username"] if "username" in request.args else None
    if username:
        uid = db.execute("SELECT id FROM users WHERE username=:username", username=username)[0]['id']
    data = db.execute("SELECT rating FROM users WHERE id=:uid", uid=uid)
    if len(data) == 0:
        return json_fail("User not found", 404)
    
    returns = {
        "rating": data[0]["rating"]
    }
    return json_success(returns)

@api.route("/homepage")
def homepage():
    if app.config["USE_HOMEPAGE"]:
        return _homepage()
    elif not api_admin():
        return json_fail("Unauthorized", 401)
    return _homepage()


def _homepage():
    returns = {
	"data_md" : read_file(f"metadata/homepage.md"),
	"data_html" : read_file(f"metadata/homepage.html")
    }
    return json_success(returns)


@api.route("/instancer/query")
@api_login_required
def query_instancer():
    if "id" not in request.args:
        return json_fail("Must provide instancer ID", 400)

    # Check perms
    key = request.args["id"].split("/", 1)
    contest_id = key[0] if len(key) == 2 else None
    problem_id = key[-1]

    if contest_id:
        contest = db.execute("SELECT * FROM contests WHERE id=?", contest_id)
        if len(contest) != 1:
            return json_fail("Contest not found", 404)
        start = datetime.strptime(contest[0]["start"], "%Y-%m-%d %H:%M:%S")
        has_perm = api_perm(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER"])
        if datetime.utcnow() < start and not has_perm:
            return json_fail("The contest has not started", 403)
        data = db.execute(("SELECT * FROM contest_problems WHERE "
                           "contest_id=:cid AND problem_id=:pid"),
                          cid=contest_id, pid=problem_id)
        if len(data) == 0 or (data[0]["draft"] and not has_perm):
            return json_fail("Problem not found", 404)
    else:
        data = db.execute("SELECT * FROM problems WHERE id=:pid", pid=problem_id)
        if len(data) == 0 or (data[0]["draft"] and not has_perm):
            return json_fail("Problem not found", 404)

    body = {
        "name": request.args["id"],
        "player": session["user_id"],
    }

    return _instancer_post("/api/v1/query", body)

@api.route("/instancer/create")
@api_login_required
def create_instancer():
    if "id" not in request.args:
        return json_fail("Must provide instancer ID", 400)

    # Check perms
    key = request.args["id"].split("/", 1)
    contest_id = key[0] if len(key) == 2 else None
    problem_id = key[-1]

    if contest_id:
        contest = db.execute("SELECT * FROM contests WHERE id=?", contest_id)
        if len(contest) != 1:
            return json_fail("Contest not found", 404)
        start = datetime.strptime(contest[0]["start"], "%Y-%m-%d %H:%M:%S")
        if datetime.utcnow() < start and not api_admin():
            return json_fail("The contest has not started", 403)
        data = db.execute(("SELECT * FROM contest_problems WHERE "
                           "contest_id=:cid AND problem_id=:pid"),
                          cid=contest_id, pid=problem_id)
        if len(data) == 0 or (data[0]["draft"] and not api_admin()):
            return json_fail("Problem not found", 404)
    else:
        data = db.execute("SELECT * FROM problems WHERE id=:pid", pid=problem_id)
        if len(data) == 0 or (data[0]["draft"] and not check_perm(["ADMIN", "SUPERADMIN", "PROBLEM_MANAGER"], api_get_perms())):
            return json_fail("Problem not found", 404)

    body = {
        "name": request.args["id"],
        "player": session["user_id"],
        "flag": data[0]["flag"],
    }

    return _instancer_post("/api/v1/create", body)

@api.route("/instancer/destroy")
@api_login_required
def destroy_instancer():
    if "id" not in request.args:
        return json_fail("Must provide instancer ID", 400)

    # Check perms
    key = request.args["id"].split("/", 1)
    contest_id = key[0] if len(key) == 2 else None
    problem_id = key[-1]

    if contest_id:
        contest = db.execute("SELECT * FROM contests WHERE id=?", contest_id)
        if len(contest) != 1:
            return json_fail("Contest not found", 404)
        start = datetime.strptime(contest[0]["start"], "%Y-%m-%d %H:%M:%S")
        if datetime.utcnow() < start and not api_admin():
            return json_fail("The contest has not started", 403)
        data = db.execute(("SELECT * FROM contest_problems WHERE "
                           "contest_id=:cid AND problem_id=:pid"),
                          cid=contest_id, pid=problem_id)
        if len(data) == 0 or (data[0]["draft"] and not api_admin()):
            return json_fail("Problem not found", 404)
    else:
        data = db.execute("SELECT * FROM problems WHERE id=:pid", pid=problem_id)
        if len(data) == 0 or (data[0]["draft"] and not check_perm(["ADMIN", "SUPERADMIN", "PROBLEM_MANAGER"], api_get_perms())):
            return json_fail("Problem not found", 404)

    body = {
        "name": request.args["id"],
        "player": session["user_id"],
    }

    return _instancer_post("/api/v1/destroy", body)
