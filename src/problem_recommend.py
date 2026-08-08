from cs50 import SQL
from db import db
import numpy
import math
import sys

#Future optimization:
#1. resolve the double for loop when calculating user similarity
#2. the interest matrix is sparce (a lot of 0s)

def fetch_user_interest(uid):#this is the function that we actually use to recommend problems
    k=10

    #predict k problems the user could get wrong
    ans = db.execute("WITH sub AS ("
                        "SELECT problem_id, user_id, correct FROM submissions "
                        "WHERE user_id=:uid "
                        "GROUP BY problem_id)"
                    "SELECT i.pid, p.name FROM interest AS i "
                    "LEFT JOIN sub AS s ON s.user_id=i.uid AND s.problem_id=i.pid "
                    "JOIN problems AS p ON p.id=i.pid "
                    "WHERE i.uid=:uid AND s.correct IS NULL AND i.interest!=0 "
                    "ORDER BY i.interest DESC LIMIT :k", uid=uid,k=k)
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
