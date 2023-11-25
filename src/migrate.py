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
db.execute("CREATE TABLE 'tags' ('id' integer PRIMARY KEY NOT NULL, 'name' varchar(256) NOT NULL);")
db.execute("CREATE TABLE 'problem_tags' ('id' integer PRIMARY KEY NOT NULL, 'tag_id' integer NOT NULL, 'problem_id' varchar(64) NOT NULL);")
db.execute("CREATE TABLE 'contest_lock' ('id' integer PRIMARY KEY NOT NULL, 'contest_id' varchar(32) NOT NULL, 'problem_id' varchar(64) NOT NULL, 'required_id' varchar(64) NOT NULL);")


db.execute("COMMIT")

with open("settings.py", "a") as f:
    f.write('''"""
If you would like to use CTFOJ-managed instances (see CTFOJ-Instancer on GitHub for setup,
add your Bearer token to the INSTANCER_TOKEN variable.
Then, update INSTANCER_HOST with the http(s) hostname of the instancer server
"""
INSTANCER_TOKEN = "Your token here"
INSTANCER_HOST = "http://localhost:5000"''')

print('Migration completed.')
