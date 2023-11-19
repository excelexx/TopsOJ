import os
import sqlite3
import json
from tqdm import tqdm

def write_file(filename, text):
    with open(filename, 'w') as file:
        file.write(text)
    return

cat_mp = {"aime_I": "AIME I", "aime_II" : "AIME II"}
def convert(id_str):
    year, contest, type, problem_num = id_str.split("_")
    year = "20" + year
    return f"{year} {cat_mp[contest+'_'+type]} Problem {problem_num[1:]}"

def get_point(id):
    parts = id.split('_')
    num = int(parts[-1][1:])
    if (num <= 5):
        return 3
    elif (num <= 9):
        return 4
    elif (num <= 12):
        return 5
    else:
        return 6

cnt = 0

answers = {}
for mp in json.load(open("/root/TopsOJ/src/static/aime_answers.json")):
    id = mp["problem_path"].split('/')[-1][:-4]
    if (len(mp["answer"]) == 3):
        answers[id] = mp["answer"]
    else:
        print("INVALID ANSWER AT "+id)
        answers[id] = 1

# Initialize tqdm with the total number of iterations
total_iterations = sum(len(files) for _, _, files in os.walk("/root/TopsOJ/src/static/AIME"))
with tqdm(total=total_iterations, desc="Processing") as pbar:
    for root, dirs, files in os.walk("/root/TopsOJ/src/static/AIME"):
        for filename in files:
            try:
                raw = os.path.join(root, filename).split('/')
                path = '/' + '/'.join(raw[raw.index('static'):])
                con = sqlite3.connect("database.db")
                cur = con.cursor()

                id = raw[-1][:-4]
                description_md = f'<img src="{path}" width="800px"><br>Leading zeroes must be inputted, so if your answer is 34, then input 034'
                description_html = f'<img src="{path}" width="800px" style="border-radius: 17px;"><br><p>Leading zeroes must be inputted, so if your answer is 34, then input 034</p>'
                name = convert(id)
                points = get_point(id)
                answer = answers[id] if id in answers else 2
                topic = cat_mp[id.split('_')[1]+'_'+id.split('_')[2]]
                if (len(id.split('_')[3]) == 2):
                    id = id[:-1]+'0'+id[-1]
                if answer == 2:
                    print(f"ANSWER NOT FOUND FOR {name}.")
                cur.execute("INSERT INTO problems (id, name, point_value, category, flag, draft, flag_hint, instanced) "
                            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                            (id, name, points, topic, answer, 0, "", False))
                con.commit()
                con.close()
                os.makedirs('metadata/problems/' + id, exist_ok=True)
                write_file('metadata/problems/' + id + '/description.md', description_md)
                write_file('metadata/problems/' + id + '/description.html', description_html)
                write_file('metadata/problems/' + id + '/hints.md', "")
                write_file('metadata/problems/' + id + '/hints.html', "")
                open('metadata/problems/' + id + '/editorial.md', 'w').close()
                cnt += 1
            except Exception as e:
                print(f"ERROR: {e} at {raw[-1][:-4]}")
            pbar.update(1)  # Update the progress bar even if there's an exception


