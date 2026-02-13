# test_rankings_advanced.py
import math
import itertools
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
import warnings
import time

import pytest
import requests

# ====== CONFIG ======
BASE_URL = "http://127.0.0.1:5000/api/rankings"  # <-- 改成你的地址
REQUEST_TIMEOUT = 5  # seconds
MAX_PAGES_TO_SCAN = 5  # 跨页重复检测时最多抓取多少页以免耗时过长
CONCURRENT_REQUESTS_FOR_RATE_TEST = 10
# ====================

# Parameter choices (和你之前的基础版一致，但可以扩展)
PAGE_CASES = [None, 1, 2, 0, -1, "abc", 9999]
LEADERBOARD_TYPES = [None, "total points", "rating", "triangulate", "mental math", "invalid_type"]

session = requests.Session()


def call_rankings_api(page=None, leaderboard_type=None):
    data = {}
    if page is not None:
        data["page"] = str(page)
    if leaderboard_type is not None:
        data["leaderboard_type"] = leaderboard_type
    resp = session.post(BASE_URL, data=data, timeout=REQUEST_TIMEOUT)
    return resp


def assert_basic_structure(resp_json):
    assert isinstance(resp_json, dict), "response is not a json object"
    assert "status" in resp_json, "missing 'status'"
    assert resp_json["status"] == "success", f"status not success: {resp_json.get('status')}"
    assert "data" in resp_json, "missing 'data'"
    data = resp_json["data"]
    assert "users" in data and isinstance(data["users"], list), "missing or invalid 'users'"
    assert "length" in data and isinstance(data["length"], int), "missing or invalid 'length'"
    # validate each user
    for u in data["users"]:
        assert isinstance(u, dict), "user entry not object"
        for k in ("username", "uid", "points"):
            assert k in u, f"user missing key: {k}"


def is_non_increasing(seq):
    return all(seq[i] >= seq[i + 1] for i in range(len(seq) - 1))


def is_non_decreasing(seq):
    return all(seq[i] <= seq[i + 1] for i in range(len(seq) - 1))


@pytest.mark.parametrize("page, lb_type", itertools.product(PAGE_CASES, LEADERBOARD_TYPES))
def test_response_and_basic_validations(page, lb_type):
    """
    基础输入覆盖 + 响应结构验证
    """
    resp = call_rankings_api(page=page, leaderboard_type=lb_type)
    assert resp.status_code == 200, f"HTTP {resp.status_code} for page={page} type={lb_type}: {resp.text}"
    j = resp.json()
    assert_basic_structure(j)
    users = j["data"]["users"]
    assert len(users) <= 30, "more than 30 users returned"
    # check fields types
    for u in users:
        assert isinstance(u["username"], str)
        # uid and points should be ints (or convertible)
        assert isinstance(u["uid"], int), f"uid not int: {u}"
        assert isinstance(u["points"], (int, float)), f"points not numeric: {u}"


@pytest.mark.parametrize("lb_type", ["total points", "rating", "triangulate", "mental math"])
def test_sorting_uniqueness_and_page_continuity(lb_type):
    """
    针对每种排行榜类型：
    - 确保 page=1 返回的数据在排序上是一致的（降序或升序）
    - page 内 uid 唯一
    - page1 的末条与 page2 的首条符合排序方向（即分页连续性）
    """
    # fetch page 1
    resp1 = call_rankings_api(page=1, leaderboard_type=lb_type)
    assert resp1.status_code == 200, f"page1 HTTP {resp1.status_code}"
    j1 = resp1.json()
    assert_basic_structure(j1)
    users1 = j1["data"]["users"]
    points1 = [u["points"] for u in users1]

    # uid uniqueness on page 1
    uids1 = [u["uid"] for u in users1]
    assert len(uids1) == len(set(uids1)), "duplicate uid on page 1"

    # Determine/verify ordering:
    # For total points and rating we expect non-increasing (DESC)
    if lb_type in ("total points", "rating"):
        assert is_non_increasing(points1) or len(points1) <= 1, f"{lb_type} not sorted desc on page1: {points1[:10]}"
        order = "desc"
    else:
        # For triangulate / mental math we allow either asc or desc but must be consistent.
        # Determine by checking first 2 values (or treating single-entry as valid).
        if len(points1) <= 1:
            order = "unknown"
        else:
            if points1[0] <= points1[-1]:
                # likely non-decreasing
                assert is_non_decreasing(points1), f"{lb_type} expected non-decreasing but isn't: {points1[:10]}"
                order = "asc"
            else:
                # likely non-increasing
                assert is_non_increasing(points1), f"{lb_type} expected non-increasing but isn't: {points1[:10]}"
                order = "desc"

    # If page 2 exists, check continuity
    resp2 = call_rankings_api(page=2, leaderboard_type=lb_type)
    assert resp2.status_code == 200, "page2 bad status"
    j2 = resp2.json()
    assert_basic_structure(j2)
    users2 = j2["data"]["users"]
    # uid uniqueness on page 2
    uids2 = [u["uid"] for u in users2]
    assert len(uids2) == len(set(uids2)), "duplicate uid on page 2"

    # Cross-page duplicate detection for these two pages (same user appearing on both pages is suspicious)
    overlap = set(uids1) & set(uids2)
    assert len(overlap) == 0, f"same uids appear in page1 and page2: {overlap}"

    # Continuity by points depending on order
    if users1 and users2 and order in ("desc", "asc"):
        last1 = users1[-1]["points"]
        first2 = users2[0]["points"]
        if order == "desc":
            assert last1 >= first2, f"pagination continuity violated for {lb_type}: last(page1)={last1} < first(page2)={first2}"
        else:
            assert last1 <= first2, f"pagination continuity violated for {lb_type} (asc): last(page1)={last1} > first(page2)={first2}"


def test_count_and_last_page_behavior():
    """
    检查 data['length'] 与最后一页返回数量的一致性；检查超出最大页返回空列表或合理结果
    """
    # get page1 to obtain length
    resp = call_rankings_api(page=1, leaderboard_type="total points")
    assert resp.status_code == 200, "failed to fetch page1 for count test"
    j = resp.json()
    assert_basic_structure(j)
    total = j["data"]["length"]
    assert total >= 0
    max_page = max(1, math.ceil(total / 30)) if total > 0 else 1

    # fetch last page
    resp_last = call_rankings_api(page=max_page, leaderboard_type="total points")
    assert resp_last.status_code == 200
    j_last = resp_last.json()
    assert_basic_structure(j_last)
    users_last = j_last["data"]["users"]
    expected_on_last = total - (max_page - 1) * 30
    if expected_on_last == 0:
        # when total is multiple of 30, last page should return 30 entries
        expected_on_last = 30
    assert len(users_last) == expected_on_last, f"last page count mismatch: expected {expected_on_last}, got {len(users_last)}"

    # fetch beyond last page (max_page + 1) -> expect empty users list OR same as last (some implementations return empty)
    resp_beyond = call_rankings_api(page=max_page + 1, leaderboard_type="total points")
    assert resp_beyond.status_code == 200
    j_beyond = resp_beyond.json()
    assert_basic_structure(j_beyond)
    users_beyond = j_beyond["data"]["users"]
    # permissive: allow empty list OR a list with 0..30 items but must not be same items as last page (no infinite loop)
    assert isinstance(users_beyond, list)
    # If it's non-empty, ensure those users are not duplicates of users_last (to avoid repeating pages)
    if users_beyond:
        uids_last = {u["uid"] for u in users_last}
        uids_beyond = {u["uid"] for u in users_beyond}
        assert uids_last.isdisjoint(uids_beyond), "page beyond last reuses same uids as last page"


def test_cross_page_duplicate_scan():
    """
    拉取前几页（最大 MAX_PAGES_TO_SCAN 页），确保 uid 在这些页面间不重复（若出现，记录为失败）
    目的：检测 game_leaderboard 中是否允许重复记录导致同一用户多次出现在排行榜中。
    """
    lb_type = "total points"
    # first get total pages
    resp = call_rankings_api(page=1, leaderboard_type=lb_type)
    assert resp.status_code == 200
    j = resp.json()
    total = j["data"]["length"]
    max_page = max(1, math.ceil(total / 30)) if total > 0 else 1
    pages_to_check = min(max_page, MAX_PAGES_TO_SCAN)

    seen = set()
    for p in range(1, pages_to_check + 1):
        r = call_rankings_api(page=p, leaderboard_type=lb_type)
        assert r.status_code == 200
        jr = r.json()
        users = jr["data"]["users"]
        for u in users:
            uid = u["uid"]
            assert uid not in seen, f"uid {uid} appears on multiple pages (scan up to {pages_to_check})"
            seen.add(uid)


def test_rate_limiter_behavior():
    """
    并发发送 CONCURRENT_REQUESTS_FOR_RATE_TEST 次请求，统计状态码分布。
    断言（较宽容）：
      - 如果服务确实有限流，应返回一些 429；
      - 如果没有 429 则发出警告（不会直接导致测试失败），以便人工确认 limiter 是否按预期生效。
    注：Limiter 的 key_func 可能会把请求标记为不同 key，从而导致看不到 429。
    """
    futures = []
    statuses = []
    with ThreadPoolExecutor(max_workers=CONCURRENT_REQUESTS_FOR_RATE_TEST) as ex:
        for _ in range(CONCURRENT_REQUESTS_FOR_RATE_TEST):
            futures.append(ex.submit(call_rankings_api, 1, "total points"))
        for fut in as_completed(futures, timeout=15):
            try:
                r = fut.result()
            except Exception as e:
                # 网络错误也记录为 failed
                statuses.append(("error", str(e)))
                continue
            statuses.append((r.status_code, getattr(r, "text", "")[:200]))

    code_counts = {}
    for st, _ in statuses:
        code_counts[st] = code_counts.get(st, 0) + 1

    # If we observed any 429 responses, assert that at most 5 requests returned 200 (since limiter is "5 per minute")
    num_200 = code_counts.get(200, 0)
    num_429 = code_counts.get(429, 0)
    if num_429 > 0:
        # Expect that not all requests passed — try to assert some rate limiting in effect
        assert num_200 <= 5 + 1, f"More than expected successful requests: {num_200} (429 observed: {num_429})"
    else:
        # 没有观察到 429 —— 这可能是因为 key_func=not_count_limit 导致某些请求不计数，或测试环境不同
        warnings.warn("No 429 observed in concurrent requests; limiter may be disabled or key_func exempts these requests.")


if __name__ == "__main__":
    # 便于直接运行（非 pytest）时快速执行所有测试函数 in sequence for debugging.
    # 推荐用 pytest 运行: pytest -q test_rankings_advanced.py
    for fn in [
        test_response_and_basic_validations,
        test_sorting_uniqueness_and_page_continuity,
        test_count_and_last_page_behavior,
        test_cross_page_duplicate_scan,
        test_rate_limiter_behavior,
    ]:
        # Some pytest parametrized tests won't run through this __main__ runner;
        # this block is primarily for quick interactive debugging.
        print(f"Running {fn.__name__} ...")
        try:
            if fn is test_response_and_basic_validations:
                # run a few representative combinations
                for page, lb in itertools.product([None, 1, "abc", 9999], ["total points", "invalid_type"]):
                    fn(page, lb)
            elif fn is test_sorting_uniqueness_and_page_continuity:
                for lb in ["total points", "rating", "triangulate", "mental math"]:
                    fn(lb)
            else:
                fn()
            print("OK")
        except AssertionError as e:
            print("ASSERTION FAILED:", e)
        except Exception as e:
            print("ERROR:", e)
