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

contests = db.execute("SELECT * FROM contests")

data = db.execute("SELECT * FROM rating_updates WHERE contest_id='sprint5'")
users = [row['user_id'] for row in data]
db.execute("DELETE FROM rating_updates WHERE contest_id='sprint5'")

for id in users:
    last_rating = db.execute("SELECT rating FROM rating_updates WHERE user_id=:uid ORDER BY date DESC", uid=id)[0]['rating']
    db.execute("UPDATE users SET rating=:rating WHERE id=:uid", rating=last_rating, uid=id)
            

db.execute("COMMIT")

print('Migration completed.')
