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


#clean all euclid contest submissions that doesn't have a file
submissions = db.execute("""SELECT submissions.contest_id, submissions.problem_id, submissions.user_id FROM submissions
                            LEFT JOIN contest_problems
                            ON contest_problems.contest_id = submissions.contest_id AND contest_problems.problem_id = submissions.problem_id
                            WHERE contest_problems.file_submit='on'""")

for i in submissions:
    filepath = f"dl/{i['contest_id']}/{i['user_id']}/{i['problem_id']}"

    if not os.path.exists(filepath) or not (len(os.listdir(filepath))>=1 and os.path.isfile(os.path.join(filepath,os.listdir(filepath)[0]))):
        print("deleted ",f"dl/{i['contest_id']}/{i['user_id']}/{i['problem_id']}")
        db.execute("DELETE FROM submissions WHERE contest_id=? AND problem_id=? AND user_id=?",i['contest_id'],i['problem_id'],i['user_id'])


#add a integer value in user to record their customization of homepage
default=(2**20)-1
db.execute("""ALTER TABLE users ADD profile_customize INTEGER DEFAULT ?""", default)


db.execute("COMMIT")

print('Migration completed.')
