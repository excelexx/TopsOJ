import cs50
import sys
import os
import json
from tqdm import tqdm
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

"""answers = json.load(open("/root/TopsOJ/src/static/fermat_answers.json"))
def convert(pid):
    # 98 fermat p05
    year, _, problem = pid.split("_")
    year = "19"+year if year[0] == '9' else "20"+year
    problem = int(problem[1:])
    return f"{year} Fermat Problem {problem}"

def get_answer(pid):
    year, _, problem = pid.split("_")
    return answers[year+'_'+problem[1:]]

def write_file(filename, text):
    with open(filename, 'w') as file:
        file.write(text)
    return"""
    
"""directory = "static/problemlists/amc8"
for root, dirs, files in os.walk(directory):
    for file in files:
        if "amc8" not in file:
            file_path = os.path.join(root, file)
            os.remove(file_path)
            
directory = "static/problemlists/amc10"
for root, dirs, files in os.walk(directory):
    for file in files:
        if "amc10" not in file:
            file_path = os.path.join(root, file)
            os.remove(file_path)

directory = "static/problemlists/amc12"
for root, dirs, files in os.walk(directory):
    for file in files:
        if "amc12" not in file:
            file_path = os.path.join(root, file)
            os.remove(file_path)"""

db.execute("BEGIN")

search_terms = ["cayley", "fermat", "pascal"]
metadata_folder = "../data/metadata/"

for root, dirs, files in os.walk(metadata_folder):
    for dir_name in dirs:
        if any(term in dir_name.lower() for term in search_terms):
            dir_path = os.path.join(root, dir_name)
            description_md_path = os.path.join(dir_path, "description.md")
            description_html_path = os.path.join(dir_path, "description.html")
            with open(description_md_path, "r+") as file:
                content = file.read()
                content = content.replace("**Full credit to this problem is given to the [CEMC](https://cemc.uwaterloo.ca/), you may view all Pascal contests [here](https://www.cemc.uwaterloo.ca/contests/past_contests.html#pcf).**", "**[Pascal](https://www.cemc.uwaterloo.ca/contests/past_contests.html#pcf), by [CEMC](https://cemc.uwaterloo.ca/), is licensed under the [CC BY-NC 3.0 DEED](https://creativecommons.org/licenses/by-nc/3.0/), they do not endorse TopsOJ in any way.**")
                content = content.replace("**Full credit to this problem is given to the [CEMC](https://cemc.uwaterloo.ca/), you may view all Cayley contests [here](https://www.cemc.uwaterloo.ca/contests/past_contests.html#pcf).**", "**[Cayley](https://www.cemc.uwaterloo.ca/contests/past_contests.html#pcf), by [CEMC](https://cemc.uwaterloo.ca/), is licensed under the [CC BY-NC 3.0 DEED](https://creativecommons.org/licenses/by-nc/3.0/), they do not endorse TopsOJ in any way.**")
                content = content.replace("**Full credit to this problem is given to the [CEMC](https://cemc.uwaterloo.ca/), you may view all Fermat contests [here](https://www.cemc.uwaterloo.ca/contests/past_contests.html#pcf).**", "**[Fermat](https://www.cemc.uwaterloo.ca/contests/past_contests.html#pcf), by [CEMC](https://cemc.uwaterloo.ca/), is licensed under the [CC BY-NC 3.0 DEED](https://creativecommons.org/licenses/by-nc/3.0/), they do not endorse TopsOJ in any way.**")
                file.seek(0)
                file.write(content)
                file.truncate()
            with open(description_html_path, "r+") as file:
                content = file.read()
                # print the occurances of the string
                content = content.replace("<p><b>Full credit to this problem is given to the <a href=\"https://cemc.uwaterloo.ca/\">CEMC</a>, you may view all Pascal contests <a href=\"https://www.cemc.uwaterloo.ca/contests/past_contests.html#pcf\">here</a>.</b></p>", "<p><b><a href=\"https://www.cemc.uwaterloo.ca/contests/past_contests.html#pcf\">Pascal</a>, by <a href=\"https://cemc.uwaterloo.ca/\">CEMC</a>, is licensed under the <a href=\"https://creativecommons.org/licenses/by-nc/3.0/\">CC BY-NC 3.0 DEED</a>, they do not endorse TopsOJ in any way.</b></p>")
                content = content.replace("<p><b>Full credit to this problem is given to the <a href=\"https://cemc.uwaterloo.ca/\">CEMC</a>, you may view all Cayley contests <a href=\"https://www.cemc.uwaterloo.ca/contests/past_contests.html#pcf\">here</a>.</b></p>", "<p><b><a href=\"https://www.cemc.uwaterloo.ca/contests/past_contests.html#pcf\">Cayley</a>, by <a href=\"https://cemc.uwaterloo.ca/\">CEMC</a>, is licensed under the <a href=\"https://creativecommons.org/licenses/by-nc/3.0/\">CC BY-NC 3.0 DEED</a>, they do not endorse TopsOJ in any way.</b></p>")
                content = content.replace("<p><b>Full credit to this problem is given to the <a href=\"https://cemc.uwaterloo.ca/\">CEMC</a>, you may view all Fermat contests <a href=\"https://www.cemc.uwaterloo.ca/contests/past_contests.html#pcf\">here</a>.</b></p>", "<p><b><a href=\"https://www.cemc.uwaterloo.ca/contests/past_contests.html#pcf\">Fermat</a>, by <a href=\"https://cemc.uwaterloo.ca/\">CEMC</a>, is licensed under the <a href=\"https://creativecommons.org/licenses/by-nc/3.0/\">CC BY-NC 3.0 DEED</a>, they do not endorse TopsOJ in any way.</b></p>")
                file.seek(0)
                file.write(content)
                file.truncate()


"""
for year in tqdm(range(1997, 2024), desc="Adding Fermat Problems"):
    for file in os.listdir(f"static/fermat/{year}"):
        pid = file[:-4]
        print(pid, year)
        problem_number = int(pid.split('_')[-1][1:])
        points = 0
        title = convert(pid)
        answer = get_answer(pid)
        description_md = f'<img src="/static/fermat/{year}/{file}" width="800px">\n\nIf there are no answer choices shown, enter a numerical answer.\n\n___\n\n**Full credit to this problem is given to the [CEMC](https://cemc.uwaterloo.ca/), you may view all fermat contests [here](https://www.cemc.uwaterloo.ca/contests/past_contests.html#pcf).**'
        description_html = f'<img src="/static/fermat/{year}/{file}" width="800px"><p>If there are no answer choices shown, enter a numerical answer.</p><hr><p><b>Full credit to this problem is given to the <a href="https://cemc.uwaterloo.ca/">CEMC</a>, you may view all fermat contests <a href="https://www.cemc.uwaterloo.ca/contests/past_contests.html#pcf">here</a>.</b></p>'
        if (problem_number <= 15):
            points = 1
        elif (problem_number <= 20):
            points = 2
        else:
            points = 3
        os.makedirs('metadata/problems/' + pid, exist_ok=True)
        write_file('metadata/problems/' + pid + '/description.md', description_md)
        write_file('metadata/problems/' + pid + '/description.html', description_html)
        write_file('metadata/problems/' + pid + '/hints.md', "")
        write_file('metadata/problems/' + pid + '/hints.html', "")
        open('metadata/problems/' + pid + '/editorial.md', 'w').close()
        db.execute(("INSERT INTO problems (id, name, point_value, category, flag, draft, "
                    "flag_hint, instanced) VALUES (:id, :name, :point_value, :category, "
                    ":flag, :draft, :fhint, :inst)"),
                id=pid, name=title, point_value=points, category="Fermat",
                flag=answer, draft=0, fhint="", inst=False)
"""

db.execute("COMMIT")

print('Migration completed.')
