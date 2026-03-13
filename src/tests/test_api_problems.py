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
    apikey=None,
    maxPoints=None,  # int or None
    minPoints=None   # int or None
):
    headers = {}
    if apikey:
        headers["Authorization"] = f"Bearer {apikey}"

    # only include fields that are not None to simulate not-sent
    form = {
        "page": str(page),
        "title": title,
        "solved": solved
    }
    if maxPoints is not None:
        form["maxPoints"] = str(maxPoints)
    if minPoints is not None:
        form["minPoints"] = str(minPoints)

    resp = requests.post(
        API_PROBLEMS,
        headers=headers,
        data=form
    )
    print(
        f"[page={page}, title='{title}', solved={solved}, "
        f"maxPoints={maxPoints}, minPoints={minPoints}, login={apikey is not None}]",
        resp.status_code
    )
    try:
        print(resp.json())
    except Exception:
        print(resp.text)
    print()
    return resp

if __name__ == "__main__":
    # login and get api key
    APIKEY = login("test", "jerry102788")

    # --- basic / previous tests (unchanged) ---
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

    get_problems(solved="true", title="amc", apikey=APIKEY)
    get_problems(solved="false", title="12A", apikey=APIKEY)
    get_problems(page=1, solved="true", apikey=APIKEY)
    get_problems(page=2, solved="true", apikey=APIKEY)

    get_problems(page=0)
    get_problems(page=-3)
    get_problems(page="abc")

    get_problems(solved="True", apikey=APIKEY)
    get_problems(solved="1", apikey=APIKEY)
    get_problems(solved="xxx", apikey=APIKEY)

    # --- NEW: points filtering tests ---

    # 1) default behavior (no points sent) — should behave same as before
    get_problems(apikey=APIKEY)

    # 2) set only maxPoints
    get_problems(maxPoints=7)                   # unauthenticated
    get_problems(maxPoints=7, apikey=APIKEY)    # authenticated

    # 3) set only minPoints
    get_problems(minPoints=3)
    get_problems(minPoints=3, apikey=APIKEY)

    # 4) set both min and max (normal)
    get_problems(minPoints=3, maxPoints=7)
    get_problems(minPoints=3, maxPoints=7, apikey=APIKEY)

    # 5) min > max (server should clamp to max per your code) — test behavior
    get_problems(minPoints=8, maxPoints=5)
    get_problems(minPoints=8, maxPoints=5, apikey=APIKEY)

    # 6) out-of-range values: 0 and 11 (server should clamp to [1,10])
    get_problems(minPoints=0, maxPoints=11)
    get_problems(minPoints=0, maxPoints=11, apikey=APIKEY)

    # 7) negative and large negative
    get_problems(minPoints=-5, maxPoints=100)
    get_problems(minPoints=-5, maxPoints=100, apikey=APIKEY)

    # 8) non-integer values — server should handle and fallback to defaults
    get_problems(minPoints="abc", maxPoints="xyz")
    get_problems(minPoints="abc", maxPoints="xyz", apikey=APIKEY)

    # 9) boundary values: 1 and 10
    get_problems(minPoints=1, maxPoints=10)
    get_problems(minPoints=1, maxPoints=10, apikey=APIKEY)

    # 10) combine with solved/title/page
    get_problems(page=1, solved="true", title="amc", minPoints=5, maxPoints=9, apikey=APIKEY)
    get_problems(page=2, solved="false", title="12A", minPoints=2, maxPoints=4, apikey=APIKEY)
