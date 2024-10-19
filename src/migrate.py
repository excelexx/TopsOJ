import cs50
import sys
import json
import os
from tqdm import tqdm
import pytz
from datetime import datetime, timedelta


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

contest_users = db.execute("SELECT * FROM contest_users WHERE contest_id='2024_mock_amc12'")
for row in contest_users:
    submissions = db.execute(f"SELECT * FROM submissions WHERE user_id='{row['user_id']}' AND contest_id='{row['contest_id']}'")
    new_score = 0.0
    for sub in submissions:
        if sub['correct'] == 1:
            new_score += 6.0
        elif sub['submitted'] == 'blank':
            new_score += 1.5
    db.execute(f"UPDATE contest_users SET points={new_score} WHERE contest_id='2024_mock_amc12' AND user_id={row['user_id']}")

db.execute("COMMIT")

print('Migration completed.')
