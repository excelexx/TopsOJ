from cs50 import SQL
from db import db
import numpy
import math
import sys


# Columns every recommendation carries, so the widget can show a real problem
# rather than an internal id. Kept identical across the interest query and both
# fallbacks, or the two sources would render differently.
_COLUMNS = "p.id AS pid, p.name, p.category, p.point_value"


def _visibility(org_ids, params, alias="p"):
    """SQL restricting recommendations to problems this user may open.

    Recommending a draft, or a private problem belonging to an organisation the
    user is not in, sends them to a page they cannot view. The rest of the
    problems page filters on exactly this, and the recommender did not.
    """
    clause = f" AND {alias}.draft=0 AND ({alias}.private=0"
    if org_ids:
        clause += f" OR {alias}.private_org IN (:rec_orgs))"
        params["rec_orgs"] = list(org_ids)
    else:
        clause += ")"
    return clause


def _tag_fallback(uid, exclude, limit, org_ids=None):
    """Return tag-based problem recommendations.

    This helper recommends problems based on the tags a user has solved in the
    past.  If the user has no tag history, it falls back to recommending the
    most solved problems globally.  Existing recommended problem IDs can be
    excluded via ``exclude``.
    """
    if limit <= 0:
        return []

    # Problem ids are varchar(64) ("00_aime_II_p01"), not integers, so they
    # cannot be coerced with int() to make them safe to interpolate -- that
    # raised ValueError for every real id. Bind them as a parameter instead.
    exclude = list(exclude)
    # An explicit interest=0 row means the recommender scored the problem as
    # uninteresting; it stays excluded here too, or the popular-problems path
    # below would hand back the very problems the interest table ruled out.
    exclude_clause = (
        " AND p.id NOT IN (SELECT pid FROM interest WHERE uid=:uid AND interest=0)"
        # The interest query drops anything the user has submitted to, not just
        # what they solved; the fallback matches that so an attempted problem
        # does not reappear through it.
        " AND p.id NOT IN (SELECT problem_id FROM submissions WHERE user_id=:uid)"
    )
    if exclude:
        exclude_clause += " AND p.id NOT IN (:exclude_ids)"
    params = {"uid": uid, "limit": limit}
    if exclude:
        params["exclude_ids"] = exclude
    exclude_clause += _visibility(org_ids, params)

    query = (
        """
        WITH user_tags AS (
            SELECT pt.tag_id, COUNT(*) AS weight
            FROM problem_solved ps
            JOIN problem_tags pt ON ps.problem_id = pt.problem_id
            WHERE ps.user_id=:uid
            GROUP BY pt.tag_id
        ),
        tagged_problems AS (
            SELECT p.id AS pid, p.name, p.category, p.point_value, ut.weight
            FROM problems p
            JOIN problem_tags pt ON p.id = pt.problem_id
            JOIN user_tags ut ON pt.tag_id = ut.tag_id
            LEFT JOIN problem_solved ps ON ps.problem_id = p.id AND ps.user_id=:uid
            WHERE ps.problem_id IS NULL AND p.draft=0{exclude}
        )
        SELECT pid, name, category, point_value
        FROM tagged_problems
        GROUP BY pid
        ORDER BY SUM(weight) DESC, pid
        LIMIT :limit
        """.format(exclude=exclude_clause)
    )

    data = db.execute(query, **params)
    if data:
        return data

    # User has no tag history; recommend globally popular problems instead
    popular_query = (
        """
        WITH solves AS (
            SELECT problem_id, COUNT(*) AS cnt FROM problem_solved GROUP BY problem_id
        )
        SELECT p.id AS pid, p.name, p.category, p.point_value
        FROM problems p
        LEFT JOIN problem_solved ps ON ps.problem_id = p.id AND ps.user_id=:uid
        LEFT JOIN solves s ON s.problem_id = p.id
        WHERE ps.problem_id IS NULL AND p.draft=0{exclude}
        ORDER BY COALESCE(s.cnt, 0) DESC, p.id
        LIMIT :limit
        """.format(exclude=exclude_clause)
    )
    return db.execute(popular_query, **params)

#Future optimization:
#1. resolve the double for loop when calculating user similarity
#2. the interest matrix is sparce (a lot of 0s)

def fetch_user_interest(uid, k=10, org_ids=None):
    """Return up to ``k`` recommended problems for ``uid``.

    The primary source is the precomputed ``interest`` table built by
    :func:`update_interest`. When it does not yield enough rows -- a new user
    has no interest scores at all -- a tag-based fallback fills the rest, and
    failing that the globally popular unsolved problems do.

    ``org_ids`` are the organisations the user belongs to. Everything is
    filtered to problems they may actually open: drafts and other people's
    private problems are never recommended, because a recommendation the user
    cannot view is worse than no recommendation.
    """
    params = {"uid": uid, "k": k}
    ans = db.execute(
        "WITH sub AS ("
        "SELECT problem_id, user_id, correct FROM submissions "
        "WHERE user_id=:uid "
        "GROUP BY problem_id)"
        f"SELECT {_COLUMNS} FROM interest AS i "
        "LEFT JOIN sub AS s ON s.user_id=i.uid AND s.problem_id=i.pid "
        "JOIN problems AS p ON p.id=i.pid "
        "WHERE i.uid=:uid AND s.correct IS NULL AND i.interest!=0"
        + _visibility(org_ids, params) +
        " ORDER BY i.interest DESC LIMIT :k",
        **params,
    )

    if len(ans) >= k:
        return ans

    exclude = [row["pid"] for row in ans]
    seen = set(exclude)
    for row in _tag_fallback(uid, exclude, k - len(ans), org_ids):
        if row["pid"] in seen:
            continue
        seen.add(row["pid"])
        ans.append(row)
    return ans

def cosine_similarity(a,b):#where a b are one-dimensional numpy vectors with same length
    denominator = numpy.linalg.norm(a) * numpy.linalg.norm(b)
    if denominator == 0:
        return 0
    cache = numpy.dot(a, b) / denominator
    return 0 if math.isnan(cache) else cache

def get_users_pids(): #get # of users and list of pids and pids to their integer id
    users = db.execute("SELECT MAX(users.id) AS cnt FROM users")
    users = users[0]['cnt'] #userids are already consecutive integers starting from 1

    problems = db.execute("SELECT id FROM problems")
    problems = [i['id'] for i in problems] #input number, return problemid

    pid_to_num = {} #input problemid, return number

    for i in range(len(problems)):
        pid_to_num[problems[i]]=i

    return users, problems, pid_to_num

def get_users_wrongs(users, problems, pid_to_num):#return a users*problems matrix, indicating # of attempts one has on a problem
    #find the number of attemps before AC for every user and problem
    wrongs = db.execute("""
    --1. find the earliest AC submission for a question (if there doesn't exist then let it be a time infinitely far from now)
    WITH ac_time AS (
       SELECT p.id AS problem_id, s.user_id, COALESCE(MIN(CASE WHEN s.correct THEN s.date END), '9999-12-31') AS date 
       FROM problems AS p 
       INNER JOIN submissions AS s ON p.id=s.problem_id
       WHERE s.contest_id IS NULL GROUP BY s.user_id, p.id
    ),
    --2. find top 10% submissions of a user
    subs AS (
       SELECT user_id, problem_id, date, correct, contest_id 
          FROM (
              SELECT 
                  *,
                  COUNT(*) OVER (PARTITION BY user_id) AS total,  -- 计算每个用户的提交总数
                  ROW_NUMBER() OVER (
                      PARTITION BY user_id 
                      ORDER BY date DESC, problem_id DESC           -- 按日期降序（最近优先）和 pid 降序排序以处理日期相同的情况
                  ) AS rn                                   -- 为每个用户的提交分配行号（rn=1 表示最近）
              FROM submissions WHERE submissions.contest_id IS NULL 
          ) AS ranked 
          WHERE rn <= (total + 9) / 10 
    ) 
    --3. find the # of submissions before and including that
    SELECT ac_time.problem_id, ac_time.user_id, COUNT(*) AS cnt FROM ac_time 
    LEFT JOIN subs AS s ON ac_time.problem_id = s.problem_id AND ac_time.user_id = s.user_id 
    WHERE s.date<=ac_time.date AND s.contest_id IS NULL GROUP BY s.user_id, s.problem_id""")

    #turn the result to a user*problem array
    users_wrongs = numpy.zeros((users+1,len(problems)),dtype=int)

    for i in wrongs:
        users_wrongs[i['user_id']][pid_to_num[i['problem_id']]]=i['cnt']

    return users_wrongs

def write(interest, problems):
    local_db = SQL("sqlite:///database.db")
    try:
        print("Creating temporary table...")
        local_db.execute("CREATE TEMP TABLE new_interest (uid INTEGER, pid VARCHAR(64), interest REAL)")
        
        print("Inserting into temp table...")
        # insert information into temp table (does not affect main table)
        data_to_insert = []
        for i in range(len(interest)):
            for j in range(len(interest[i])):
                if(interest[i][j]!=0):
                    data_to_insert.append((i, problems[j], interest[i][j]))
        
        batch_size = 1000
        for i in range(0, len(data_to_insert), batch_size):
            batch = data_to_insert[i:i+batch_size]
            placeholders = ','.join(['(?,?,?)'] * len(batch))
            params = [item for sublist in batch for item in sublist]
            local_db.execute(f"INSERT INTO new_interest VALUES {placeholders}", *params)
        
        print("Atomic table swap...")
    
        local_db.execute("BEGIN IMMEDIATE TRANSACTION")
        local_db.execute("DELETE FROM interest")
        local_db.execute("INSERT INTO interest SELECT * FROM new_interest")
        local_db.execute("COMMIT")
    except Exception as e:
        print(f"Error occurred: {e}")
        local_db.execute("ROLLBACK")
        raise  # 重新抛出异常以便外部处理
    finally:
        local_db.execute("DROP TABLE new_interest")
        print("done writing")

def update_interest():
    print("START UPDATING USER INTEREST")
    users, problems, pid_to_num = get_users_pids()
    users_wrongs = get_users_wrongs(users, problems, pid_to_num)
    print("RAM used: ",sys.getsizeof(users_wrongs)/1024/1024,"MB")


    #calc the similarity between each user
    #vectorized cosine similarity: normalize each row, then one matrix multiply
    #replaces the previous O(users^2) Python loop of per-pair dot products
    norms = numpy.linalg.norm(users_wrongs, axis=1)
    safe_norms = numpy.where(norms == 0, 1, norms)
    normalized = users_wrongs / safe_norms[:, None]
    users_similarity = normalized @ normalized.T
    #match the old loop's behavior: self-similarity stays 0 so argpartition
    #doesn't pick the user themself as a nearest neighbor
    numpy.fill_diagonal(users_similarity, 0)


    #this indicates a user's interest to a problem
    interest = numpy.zeros((users+1,len(problems)),dtype=float)
    k=10
    #find the k most similar users for all users
    similar_users = numpy.argpartition(users_similarity, -k, axis=1)[:, -k:]

    for i in range(1,users+1):
        interest[i] = (users_wrongs[similar_users[i]] * users_similarity[i, similar_users[i]][:, None]).sum(axis=0)

    #write interest into database
    write(interest, problems)
    print("DONE UPDATING")

if __name__=="__main__":
    db.execute("DELETE FROM interest")
    print(fetch_user_interest(276))#should output []
    update_interest()
    print(fetch_user_interest(276))


'''
#predict 10 problems the user could get wrong (just for testing
users_tried = (users_wrongs!=0).astype(int)

for i in numpy.array(problems)[numpy.argpartition((interest*(1-users_tried))[276], -10)[-10:]]:
    print(i)
'''
