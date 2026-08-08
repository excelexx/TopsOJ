import json

from views import zen as view
from test_zen_token import _login


def test_zen_normalization_and_filter_helpers():
    assert view._safe_load_json(None) is None
    assert view._safe_load_json({"x": 1}) == {"x": 1}
    assert view._safe_load_json(3) is None
    assert view._safe_load_json("{") is None
    assert view._coerce_int("") is None and view._coerce_int("bad") is None
    assert view._normalize_list(None) == []
    assert view._normalize_list(3) == []
    assert view._normalize_list('[" a ", ""]') == ["a"]
    assert view._normalize_list("a,b") == ["a", "b"]
    settings = view.normalize_settings({"settings": {
        "difficulty": "IMPOSSIBLE", "include_tags": "a,b",
        "exclude_tags": [" c "], "exclude_categories": "geometry",
        "hide_solved": 1, "eligible_only": 0, "allow_images": 0,
    }})
    assert settings["difficulty"] == "all" and settings["include_tags"] == ["a", "b"]
    assert not settings["eligible_only"] and not settings["allow_images"]
    assert view.normalize_settings("bad")["difficulty"] == "all"
    assert view.resolve_difficulty(None) == "Unknown"
    assert view.resolve_difficulty(-1) == "Unknown"
    assert view.resolve_difficulty(250) == "Medium"
    assert view.resolve_difficulty_label(None) == "unknown"
    assert view.resolve_difficulty_label(-1) == "unknown"
    assert view.resolve_difficulty_label(250) == "medium"

    state = view.DEFAULT_SETTINGS.copy()
    view.update_settings(state, {"settings": json.dumps({
        "category": "A", "exclude_categories": "B,C", "min_point": -2,
        "max_point": 2000, "difficulty": "HARD", "include_tags": "x",
        "exclude_tags": ["y"],
    })}, {})
    assert state == {"category": "A", "exclude_categories": ["B", "C"],
                     "min_point": 0, "max_point": 1000, "difficulty": "hard",
                     "include_tags": ["x"], "exclude_tags": ["y"]}
    view.update_settings(state, {}, {"settings": {"difficulty": "nonsense"}})
    assert state["difficulty"] == "all"
    view.update_settings(state, {"category": "direct"}, {})
    assert state["category"] == "direct"

    assert view._get_item_id({"id": "p"}) == "p"
    assert view._get_item_id("p") == "p" and view._get_item_id(1) is None
    assert view._coerce_point_value("p") is None
    assert view._coerce_point_value({"points": None}) is None
    assert view._coerce_point_value({"point": "bad"}) is None
    assert view._is_item_eligible("p") is True
    assert view._is_item_eligible({"eligible": 0}) is False

    pool = [
        {}, "plain", {"id": "solved"}, {"id": "ineligible", "eligible": 0},
        {"id": "wrongcat", "category": "G"},
        {"id": "excluded", "category": "X"},
        {"id": "low", "category": "A", "point_value": 1},
        {"id": "high", "category": "A", "point_value": 900},
        {"id": "notags", "category": "A", "point_value": 300},
        {"id": "blockedtag", "category": "A", "point_value": 300, "tags": ["bad"]},
        {"id": "keep", "category": "A", "point_value": 300, "tags": ["good"]},
    ]
    filtered = view._filter_pool_for_settings(pool, {
        "category": "A", "exclude_categories": ["X"], "min_point": 200,
        "max_point": 500, "difficulty": "medium", "eligible_only": True,
        "include_tags": ["good"], "exclude_tags": ["bad"],
    }, {"solved"})
    assert filtered == [pool[-1]]
    assert view._filter_pool_for_settings(["plain"], {"difficulty": "hard"}) == []
    assert view._filter_pool_for_settings(
        [{"id": "x", "category": "X"}], {"exclude_categories": ["X"]}) == []
    assert view._filter_pool_for_settings(
        [{"id": "x", "point_value": 1}], {"difficulty": "medium"}) == []
    assert view._filter_pool_for_settings(
        [{"id": "x", "point_value": 900}], {"difficulty": "medium"}) == []
    assert view._filter_pool_for_settings(["plain"], {"include_tags": ["x"]}) == []

    selector = view._build_selector_state(
        {"tags": ["a"], "random_seed": 1, "streaks": {"correct": 2, "wrong": 1}},
        {"mode": "focus", "exploration": 25}, [], ["p"])
    assert selector["exploration_rate"] == .25 and selector["streak_correct"] == 2


def test_zen_state_and_image_resolution(tmp_path, monkeypatch):
    view.ZEN_STATE.clear()
    state = view.get_zen_state("t")
    assert view.get_zen_state("t") is state
    state["seen"] = {str(i) for i in range(view.MAX_SEEN + 2)}
    view.trim_seen(state)
    assert len(state["seen"]) == view.MAX_SEEN
    monkeypatch.chdir(tmp_path)
    root = tmp_path / "metadata" / "problems" / "p"
    root.mkdir(parents=True)
    (root / "image_url.txt").write_text(" https://img ", encoding="utf-8")
    assert view.resolve_problem_image("p") == "https://img"
    (root / "image_url.txt").write_text("", encoding="utf-8")
    assert view.resolve_problem_image("p") is None
    (root / "image_url.txt").unlink()
    (root / "image.webp").write_bytes(b"x")
    assert view.resolve_problem_image("p").endswith("image.webp")
    assert view.resolve_problem_image("missing") is None


def test_zen_pages_onboarding_and_request_parsing(client, database):
    assert client.post("/api/zen/onboarding", json={"completed": True}).status_code == 401
    _login(client, database)
    assert client.get("/zen").status_code == 200
    assert client.get("/zen/settings").status_code == 200
    assert client.post("/api/zen/onboarding", json={"completed": True}).status_code == 200
    assert client.get("/zen").status_code == 200
    with client.application.test_request_context(
        "/", method="POST", headers={"X-Zen-Session-State": '{"x":1}'},
        json={"token": "body", "session_state": '{"y":2}'}) :
        assert view.get_session_state() == {"x": 1}
        assert view.get_zen_token() == "body"
        assert view.get_zen_payload()["token"] == "body"
    with client.application.test_request_context("/", method="POST", data={"token": "form"}):
        assert view.get_zen_token() == "form"
        assert view.get_zen_payload()["token"] == "form"
    with client.application.test_request_context("/", headers={"X-Zen-Session-Token": "x" * 129}):
        assert view.get_zen_token() is None


def test_zen_next_and_submit_rejection_paths(client, database, monkeypatch):
    _login(client, database)
    headers = {"X-Zen-Session-Token": "tok"}
    monkeypatch.setattr(view.zen_module, "load_cached_eligible_pool", lambda path: [{"id": "p"}])
    monkeypatch.setattr(view, "select_next_problem", lambda state: None)
    assert client.get("/api/zen/next", headers=headers).status_code == 404
    monkeypatch.setattr(view, "select_next_problem", lambda state: "missing")
    assert client.get("/api/zen/next", headers=headers).status_code == 404
    monkeypatch.setattr(view, "select_next_problem", lambda state: "p")
    monkeypatch.setattr(view.zen_module, "select_zen_item", lambda *args, **kwargs: (None, {}))
    assert client.get("/api/zen/next", headers=headers).status_code == 404
    monkeypatch.setattr(view.zen_module, "select_zen_item", lambda *args, **kwargs: ({"id": "p"}, {}))
    assert client.get("/api/zen/next", headers=headers).status_code == 404

    assert client.post("/api/zen/submit", json={}).status_code == 400
    fresh_headers = {"X-Zen-Session-Token": "fresh"}
    assert client.post("/api/zen/submit", headers=fresh_headers, json={}).status_code == 400
    assert client.post("/api/zen/submit", headers=headers, json={"problem_id": "x"}).status_code == 400
    database.execute("INSERT INTO problems (id,name,point_value,flag,draft,private) VALUES ('p','P',5,'42',0,0)")
    monkeypatch.setattr(view, "record_problem_submission", lambda *args, **kwargs: (False, True, {"minutes": 2}))
    assert client.post("/api/zen/submit", headers=headers, json={"problem_id": "p", "answer": "42"}).status_code == 429
    monkeypatch.setattr(view, "record_problem_submission", lambda *args, **kwargs: (True, False, {"points_awarded": 5}))
    response = client.post("/api/zen/submit", headers=headers, json={"problem_id": "p", "answer": "42"})
    assert response.status_code == 200 and response.get_json()["data"]["points_awarded"] == 5


def test_zen_next_solved_filter_descriptions_and_image(client, database, monkeypatch):
    _login(client, database)
    database.execute("INSERT INTO problems (id,name,point_value,flag,draft,private,category) VALUES ('p','P',250,'42',0,0,'A')")
    monkeypatch.setattr(view.zen_module, "load_cached_eligible_pool", lambda path: [{"id": "p", "point_value": 250}])
    monkeypatch.setattr(view, "select_next_problem", lambda state: "p")
    monkeypatch.setattr(view.zen_module, "select_zen_item", lambda *args, **kwargs: ({"id": "p"}, {"seen_ids": ["old"]}))
    monkeypatch.setattr(view, "resolve_problem_image", lambda pid: "/image.png")
    monkeypatch.setattr(view, "read_file", lambda path: "statement")
    headers = {"X-Zen-Session-Token": "success"}
    real_exists = view.os.path.exists
    monkeypatch.setattr(view.os.path, "exists", lambda path: path.endswith("description.html"))
    response = client.post("/api/zen/next", headers=headers, json={"session_state": {"settings": {"hide_solved": True}}})
    assert response.status_code == 200 and response.get_json()["data"]["image_url"] == "/image.png"
    monkeypatch.setattr(view.os.path, "exists", lambda path: path.endswith("description.md"))
    response = client.get("/api/zen/next", headers={"X-Zen-Session-Token": "markdown"})
    assert response.status_code == 200 and response.get_json()["data"]["description"] == "statement"
    monkeypatch.setattr(view.os.path, "exists", real_exists)
