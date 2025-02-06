import cs50
import sys
import json
import os
from tqdm import tqdm
import pytz
from datetime import datetime, timedelta
from random import randint, random


msg = """
Before migrating, please confirm the following:
 - You are on v4.1.x (older version please update to one of these first, new version no migrate necessary)
 - You have write permissions in the current directory
 - The site is shut down. For this migration, maintenance mode is not enough. The site should be completely down.
 - You have made a full database backup. This is a significant migration that can result in unexpected errors.
 
Please note that migration is a one-way operation. Once it is completed, you will not be able to revert to the previous version without a database backup.

Are you sure you wish to migrate? [y/n] """

confirm = input(msg)
if confirm != 'y':
    print('Aborting...')
    sys.exit()

db=cs50.SQL("sqlite:///database.db")
db.execute("BEGIN")

#db.execute("""CREATE TABLE IF NOT EXISTS tournaments (
#           id INTEGER PRIMARY KEY,
#           name VARCHAR(256),
#           status INT,
#           score REAL)""")
#db.execute("""CREATE TABLE IF NOT EXISTS tournament_teams (
#           id INTEGER PRIMARY KEY,
#           team_user_id INT,
#           tournament_id INT)""")
#db.execute("""CREATE TABLE IF NOT EXISTS tournament_contests (
#           id INTEGER PRIMARY KEY,
#           contest_id varchar(32),
#           tournament_id INT,
#           score_multiplier REAL NOT NULL DEFAULT(1.0))""")
#db.execute("""CREATE TABLE IF NOT EXISTS tournament_team_users (
#           id INTEGER PRIMARY KEY,
#           team_user_id INT,
#           user_id INT,
#           tournament_id INT)""")

cid = "christmas2_team"
users = db.execute("SELECT * FROM contest_users WHERE contest_id=:cid", cid=cid)
for user in users:
    correct = db.execute("SELECT COUNT(*) as cnt FROM submissions WHERE contest_id=:cid AND user_id=:uid AND correct=1", cid=cid, uid=user['user_id'])[0]['cnt']
    db.execute("UPDATE contest_users SET points=:pts WHERE contest_id=:cid AND user_id=:uid", pts=correct, cid=cid, uid=user['user_id'])
    


# insert a dummy tournament for testing purposes, DO NOT RUN THIS ON THE REAL SERVER

"""db.execute(("INSERT INTO tournament_contests(contest_id, tournament_id, score_multiplier) "
           "VALUES(?, 1, ?)"), "test-team-1", 7)
db.execute(("INSERT INTO tournament_contests(contest_id, tournament_id, score_multiplier) "
           "VALUES(?, 1, ?)"), "test-indiv-1", 10)
db.execute(("INSERT INTO tournament_contests(contest_id, tournament_id, score_multiplier) "
           "VALUES(?, 1, ?)"), "test-guts-1", 1)

for i in tqdm(range(1, 21)):
    team_name = f"t-{i}"
    db.execute(("INSERT INTO users(username, password, email, join_date, verified, team_account) "
                "VALUES(?, ?, ?, datetime('now'), 1, 1)"),
               team_name, "1", f"{team_name}@gmail.com")
    team_id = db.execute("SELECT * FROM users WHERE username=?", team_name)[0]['id']
    db.execute(("INSERT INTO tournament_teams(team_user_id, tournament_id) "
               "VALUES(?, 1)"), team_id)
    db.execute(("INSERT INTO contest_users(contest_id, user_id, points, lastAC) "
                "VALUES(?, ?, ?, ?)"), "test-team-1", team_id, randint(1, 20), datetime.now(pytz.UTC)-timedelta(randint(1, 100000)))
    db.execute(("INSERT INTO contest_users(contest_id, user_id, points, lastAC) "
                "VALUES(?, ?, ?, ?)"), "test-guts-1", team_id, randint(1, 140), datetime.now(pytz.UTC)-timedelta(randint(1, 100000)))
    for j in range(1, 5):
        user_name = f"{team_name}-user-{j}"
        db.execute(("INSERT INTO users(username, password, email, join_date, verified) "
                    "VALUES(?, ?, ?, datetime('now'), 1)"),
                user_name, "1", f"{user_name}@gmail.com")
        user_id = db.execute("SELECT * FROM users WHERE username=?", user_name)[0]['id']
        db.execute(("INSERT INTO tournament_team_users(team_user_id, user_id, tournament_id) "
                    "VALUES(?, ?, 1)"), team_id, user_id)
        db.execute(("INSERT INTO contest_users(contest_id, user_id, points, lastAC) "
                    "VALUES(?, ?, ?, ?)"), "test-indiv-1", user_id, randint(1, 14), datetime.now(pytz.UTC)-timedelta(randint(1, 100000)))"""
    

db.execute("COMMIT")

print('Migration completed.')
