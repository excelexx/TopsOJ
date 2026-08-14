import os
import socket
import time

import pytest
import requests

# ====== CONFIG ======
BASE_URL = "http://127.0.0.1:5000/api/rankings"
LOGIN_URL = "http://127.0.0.1:5000/api/login"

TEST_USER = "Jerrychenjikai"

# /api/rankings is capped at 5 requests per minute for anonymous callers, and
# this file makes about a dozen distinct calls -- so run unauthenticated it
# cannot pass, however it is ordered: the sixth request onwards gets a 429.
# That is not a flaky test, it is arithmetic, and it is why these failed
# whenever a dev server happened to be running.
#
# An authenticated caller is exempt (views.api.not_count_limit returns None
# once api_logged_in() is true), so the fast path is a bearer token in
# TOPSOJ_API_KEY. Without one the file still passes, by waiting out the
# limiter's window when it hits it -- correct, just slower.
RATE_LIMIT_WINDOW = 60
API_KEY = os.environ.get("TOPSOJ_API_KEY")
# ====================


def _server_up(host="127.0.0.1", port=5000):
    try:
        with socket.create_connection((host, port), timeout=0.25):
            return True
    except OSError:
        return False


# These are integration tests that hit a live server on :5000 (via requests),
# not the Flask test client. Skip the whole module when no server is running
# so they don't fail the unit suite / CI.
pytestmark = pytest.mark.skipif(
    not _server_up(), reason="requires a live TopsOJ server on 127.0.0.1:5000"
)

session = requests.Session()
if API_KEY:
    session.headers["Authorization"] = f"Bearer {API_KEY}"

# Several tests ask the API the same question, and the rate limit makes a
# repeat call cost as much as a new one. Answers do not change during a run,
# so each distinct payload is fetched once.
_responses = {}


def call_api(payload):
    key = tuple(sorted(payload.items()))
    if key not in _responses:
        _responses[key] = _call_once(payload)
    return _responses[key]


def _call_once(payload, attempts=3):
    """POST once, waiting out the rate limiter rather than failing on it.

    A 429 here says nothing about the endpoint under test -- it says this file
    asked more than five times in a minute. The limiter sends no Retry-After,
    so there is nothing to read: the window is a fixed minute and the only
    thing to do is outlast it.
    """
    for attempt in range(attempts):
        response = session.post(BASE_URL, data=payload, timeout=5)
        if response.status_code != 429:
            return response
        if attempt < attempts - 1:
            time.sleep(RATE_LIMIT_WINDOW)
    return response


def assert_success_structure(resp):
    assert resp.status_code == 200
    j = resp.json()
    assert j["status"] == "success"
    assert "users" in j["data"]
    assert "length" in j["data"]
    return j["data"]


# ---------------------------------------------------------
# 1. 针对 Page 参数的边界测试
# ---------------------------------------------------------
@pytest.mark.parametrize(
    "page_input, expected_effective_page",
    [
        ("0", 1),  # 代码中有 max(1, page)
        ("-5", 1),  # 负数应被纠正为 1
        ("abc", 1),  # 非数字触发 except -> page = 1
        ("", 1),  # 空字符串触发 except -> page = 1
        ("999999", 999999),  # 极大页码应返回空列表但结构正确
    ],
)
def test_page_parameter_boundaries(page_input, expected_effective_page):
    """测试各种非法的 page 输入是否能被后端健壮处理"""
    data = {"page": page_input}
    res_data = assert_success_structure(call_api(data))

    # 如果是前几个非法输入，应该等同于访问第一页
    # 注意：这里假设第一页是有数据的
    if expected_effective_page == 1 and res_data["length"] > 0:
        assert len(res_data["users"]) > 0
        assert res_data["users"][0]["ranking"] == 1


# ---------------------------------------------------------
# 2. 针对 Username 模式的“窗口”边界测试
# ---------------------------------------------------------
def test_username_neighborhood_logic():
    """
    专门测试代码中如下逻辑：
    if before >= 3 and after >= 3: ... elif before < 3: ... else: ...
    """
    payload = {"username": TEST_USER, "leaderboard_type": "total points"}
    res_data = assert_success_structure(call_api(payload))
    users = res_data["users"]
    total = res_data["length"]

    if not users:
        pytest.skip(f"用户 {TEST_USER} 不在排行榜中，无法测试窗口逻辑")

    # 找到目标用户在返回列表中的索引
    target_idx = next(i for i, u in enumerate(users) if u["username"] == TEST_USER)
    target_rank = users[target_idx]["ranking"]

    # 边界情况 A：如果你是前三名 (before < 3)
    if target_rank <= 3:
        assert users[0]["ranking"] == 1
        assert len(users) == min(7, total)
        print(f"Verified: {TEST_USER} is at Top. Showing top 7.")

    # 边界情况 B：如果你快垫底了 (after < 3)
    elif target_rank > (total - 3):
        assert users[-1]["ranking"] == total
        assert len(users) == min(7, total)
        print(f"Verified: {TEST_USER} is at Bottom. Showing last 7.")

    # 边界情况 C：你在中间 (before >= 3 and after >= 3)
    else:
        assert len(users) == 7
        assert target_idx == 3  # 他应该正好在返回列表的正中间（索引3）
        print(f"Verified: {TEST_USER} is in middle. 3 before and 3 after.")


# ---------------------------------------------------------
# 3. 针对 Leaderboard Type 的边界测试
# ---------------------------------------------------------
def test_invalid_leaderboard_type_fallback():
    """测试当 leaderboard_type 错误时，是否默认回退到 'total points'"""
    invalid_payload = {"leaderboard_type": "hack_the_ranking_system"}
    res_invalid = assert_success_structure(call_api(invalid_payload))

    default_payload = {"leaderboard_type": "total points"}
    res_default = assert_success_structure(call_api(default_payload))

    # 比较两者的用户 ID 列表是否完全一致
    uids_invalid = [u["uid"] for u in res_invalid["users"]]
    uids_default = [u["uid"] for u in res_default["users"]]
    assert uids_invalid == uids_default


# ---------------------------------------------------------
# 4. 排序一致性边界测试 (升序 vs 降序)
# ---------------------------------------------------------
@pytest.mark.parametrize(
    "lb_type, expected_order",
    [
        ("total points", "DESC"),
        ("rating", "DESC"),
        ("triangulate", "ASC"),
        ("mental math", "ASC"),
    ],
)
def test_sorting_direction_edge_cases(lb_type, expected_order):
    """测试不同游戏类型的排序方向是否严格执行"""
    res_data = assert_success_structure(call_api({"leaderboard_type": lb_type}))
    points = [u["points"] for u in res_data["users"]]

    if len(points) < 2:
        pytest.skip("数据不足，无法验证排序")

    if expected_order == "DESC":
        assert all(points[i] >= points[i + 1] for i in range(len(points) - 1))
    else:
        assert all(points[i] <= points[i + 1] for i in range(len(points) - 1))


# ---------------------------------------------------------
# 5. 安全与过滤边界测试
# ---------------------------------------------------------
def test_exclusion_of_banned_users():
    """
    验证 modifier = "WHERE verified=1 AND banned=0"
    这个测试需要你已知一个被封禁用户的 username
    """
    BANNED_USER = "some_banned_guy"
    payload = {"username": BANNED_USER}
    res_data = assert_success_structure(call_api(payload))

    # 如果用户被封禁，哪怕数据库里有，API 也应该返回空列表
    assert len(res_data["users"]) == 0
