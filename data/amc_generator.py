import os
import sqlite3
import json
from tqdm import tqdm

def write_file(filename, text):
    with open(filename, 'w') as file:
        file.write(text)
    return

cat_mp = {"amc12A": "AMC 12A", "amc12B" : "AMC 12B", "amc10A": "AMC 10A", "amc10B" : "AMC 10B", "amc8" : "AMC 8"}
def convert(id_str):
    year, contest, problem_num = id_str.split("_")
    year = "20" + year
    return f"{year} {cat_mp[contest]} Problem {problem_num[1:]}"

def get_point(id):
    parts = id.split('_')
    num = int(parts[-1][1:])
    year = parts[1][3:]
    if year == "12A" or year == "12B":
        if num <= 10:
            return 2
        elif num <= 20:
            return 3
        else:
            return 5
    elif year == "10A" or year == "10B":
        if num <= 10:
            return 1
        elif num <= 20:
            return 3
        else:
            return 4
    else:
        if num <= 12:
            return 1
        else:
            return 2

cnt = 0

answers, topics = {}, json.load(open("/root/TopsOJ/src/static/topics.json"))
for mp in json.load(open("/root/TopsOJ/src/static/out.json")):
    id = mp["problem_path"].split('/')[-1][:-4]
    if (len(mp["answer"]) == 1):
        answers[id] = mp["answer"]
    else:
        print("INVALID ANSWER AT "+id)
        answers[id] = 1

# Initialize tqdm with the total number of iterations
total_iterations = sum(len(files) for _, _, files in os.walk("/root/TopsOJ/src/static/AMC"))
with tqdm(total=total_iterations, desc="Processing") as pbar:
    for root, dirs, files in os.walk("/root/TopsOJ/src/static/AMC"):
        for filename in files:
            try:
                raw = os.path.join(root, filename).split('/')
                path = '/' + '/'.join(raw[raw.index('static'):])
                con = sqlite3.connect("database.db")
                cur = con.cursor()

                id = raw[-1][:-4]
                description_md = f'<img src="{path}" width="800px">'
                description_html = f'<img src="{path}" width="800px" style="border-radius: 17px;">'
                name = convert(id)
                points = get_point(id)
                answer = answers[id] if id in answers else 1
                topic = topics[id] if id in topics else cat_mp[id.split('_')[1]]
                if (len(id.split('_')[2]) == 2):
                    id = id[:-1]+'0'+id[-1]
                if answer == 1:
                    print(f"INVALID ANSWER AT {id}.")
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
                print(f"{e} at {raw[-1][:-4]}")
            pbar.update(1)  # Update the progress bar even if there's an exception


