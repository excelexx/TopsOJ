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

db.execute("""
    CREATE TABLE IF NOT EXISTS interest (
        uid INTEGER NOT NULL,
        pid VARCHAR(64) NOT NULL,
        interest FLOAT,
        PRIMARY KEY (uid, pid)
    )""")

#not important: should delete columns api and api_creation_date from users

db.execute("""
    UPDATE contests
    SET style = 'full_solution'
    WHERE style = 'euclid'""")

db.execute("COMMIT")

print('Migration completed.')
