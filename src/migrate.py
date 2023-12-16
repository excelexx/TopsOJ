import cs50
import sys
import os

msg = """
Before migrating, please confirm the following:
 - You are on v4.1.x (older version please update to one of these first, new version no migrate necessary)
 - You have write permissions in the current directory
 - The site is shut down. For this migration, maintenance mode is not enough. The site should be completely down.
 - You have made a full database backup. This is a significant migration that can result in unexpected errors.
 - All API keys will be invalidated. You should tell API users to regenerate API keys after the migration.
Please note that migration is a one-way operation. Once it is completed, you will not be able to revert to the previous version without a database backup.

Are you sure you wish to migrate? [y/n] """

confirm = input(msg)
if confirm != 'y':
    print('Aborting...')
    sys.exit()

db = cs50.SQL("sqlite:///database.db")
user_data = db.execute("SELECT * FROM users")
for user in user_data:
    user_id = str(user["id"])
    user_folder = 'metadata/users/' + user_id


    # Rename existing description.md to profile.md
    md_old_path = os.path.join(user_folder, 'description.md')
    md_new_path = os.path.join(user_folder, 'profile.md')
    os.rename(md_old_path, md_new_path)

    # Rename existing description.html to profile.html
    html_old_path = os.path.join(user_folder, 'description.html')
    html_new_path = os.path.join(user_folder, 'profile.html')
    os.rename(html_old_path, html_new_path)

db.execute("BEGIN")
db.execute("COMMIT")

print('Migration completed.')
