import os
import sqlite3
import json

def convert(id_str):
    year, contest, problem_num = id_str.split("_")
    year = "20" + year
    mp = {"amc12A": "AMC 12A", "amc12B" : "AMC 12B", "amc10A": "AMC 10A", "amc10B" : "AMC 10B", "amc8" : "AMC 8"}
    return f"{year} {mp[contest]} Problem {problem_num[1:]}"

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
answer_data = [mp["answer"] for mp in json.load(open("/root/TopsOJ/src/static/out.json"))]
for mp in json.load(open("/root/TopsOJ/src/static/out.json")):
    if (len(mp["answer"]) != 1):
        print(mp)
for root, dirs, files in os.walk("/root/TopsOJ/src/static/AMC"):
    for filename in files:
        raw = os.path.join(root, filename).split('/')
        path = '/' + '/'.join(raw[raw.index('static'):])
        con = sqlite3.connect("database.db")
        cur = con.cursor()

        id = raw[-1][:-4]
        description_md = f'<img src="{path}" width = "800px">'
        description_html = f'<img src="{path}" width="800px" style="border-radius: 17px;">'
        name = convert(id)
        points = get_point(id)
        

        # cur.execute("INSERT INTO problems (id, name, point_value, category, flag, draft, flag_hint, instanced) "
        #     "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        #     (id, name, point_value, category, ans, draft, flag_hint, instanced))
        cnt += 1
        exit()

