import requests

BASE_URL = "http://127.0.0.1:5000"
API_LOGIN = f"{BASE_URL}/api/login"
API_PROBLEMS = f"{BASE_URL}/api/problems"

def login(username, password):
    resp = requests.post(API_LOGIN, data={
        "username": username,
        "password": password,
        "platform": "Mobile"
    })
    print("LOGIN:", resp.status_code, resp.text)
    resp.raise_for_status()
    data = resp.json()["data"]
    return data["key"]

def get_problems(
    page=1,
    title="",
    solved="none",   # "true" | "false" | "none"
    apikey=None
):
    headers = {}
    if apikey:
        headers["Authorization"] = f"Bearer {apikey}"

    resp = requests.post(
        API_PROBLEMS,
        headers=headers,
        data={
            "page": str(page),
            "title": title,
            "solved": solved
        }
    )
    print(
        f"[page={page}, title='{title}', solved={solved}, login={apikey is not None}]",
        resp.status_code
    )
    try:
        print(resp.json())
    except:
        print(resp.text)
    print()
    return resp


APIKEY = login("test", "jerry102788")

get_problems(apikey=APIKEY)
get_problems(solved="none", apikey=APIKEY)

get_problems()
get_problems(apikey="fake_key")
get_problems(page=1)
get_problems(page=2)
get_problems(title="amc")
get_problems(title="02_amc10A")

get_problems(solved="true")
get_problems(solved="false")



get_problems(solved="true", apikey=APIKEY)
get_problems(solved="false", apikey=APIKEY)

get_problems(
    solved="true",
    title="amc",
    apikey=APIKEY
)

get_problems(
    solved="false",
    title="12A",
    apikey=APIKEY
)
get_problems(page=1, solved="true", apikey=APIKEY)
get_problems(page=2, solved="true", apikey=APIKEY)

get_problems(page=0)
get_problems(page=-3)
get_problems(page="abc")

get_problems(solved="True", apikey=APIKEY)
get_problems(solved="1", apikey=APIKEY)
get_problems(solved="xxx", apikey=APIKEY)
