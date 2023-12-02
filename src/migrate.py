import cs50
import uuid
import sys

from helpers import USER_PERM

msg = """
Before migrating, please confirm the following:
 - You are on v4.0.x (older version please update to one of these first, new version no migrate necessary)
 - You have write permissions in the current directory
Please note that migration is a one-way operation. Once it is completed, you will not be able to revert to the previous version without a database backup.

Are you sure you wish to migrate? [y/n] """

confirm = input(msg)
if confirm != 'y':
    print('Aborting...')
    sys.exit()

db = cs50.SQL("sqlite:///database.db")

db.execute("BEGIN")

# Create new columns
db.execute("ALTER TABLE contests ADD COLUMN default_submission_limit integer NOT NULL DEFAULT(-1);")
db.execute("ALTER TABLE contest_problems ADD COLUMN submission_limit integer NOT NULL DEFAULT(-1);")

db.execute("COMMIT")

print('Migration completed.')
