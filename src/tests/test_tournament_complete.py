import json

from views import tournament as view
from test_tournament_edit import _login_admin


def test_tournament_identifier_resolution_and_lazy_columns(monkeypatch):
    class FakeDB:
        def __init__(self):
            self.calls = []
        def execute(self, query, *args, **kwargs):
            self.calls.append(query)
            if "pragma_table_info" in query:
                return []
            if query.startswith("SELECT id, username"):
                return [{"id": 1, "username": " [TEAM]-Red "}, {"id": 2, "username": "Alice"}]
            return []
    fake = FakeDB()
    monkeypatch.setattr(view, "db", fake)
    view.ensure_tournament_contest_columns()
    assert sum(q.startswith("ALTER TABLE") for q in fake.calls) == 2
    lookup, ids = view.build_user_lookup(team_only=True)
    # Order-independent: build_user_lookup also consults the legacy-name
    # snapshot afterwards, so the team query is no longer the last call.
    assert any(" WHERE team_account=1" in q for q in fake.calls)
    assert lookup["[team]-red"] == 1 and ids == {1, 2}
    resolved, missing, invalid = view.resolve_user_inputs(
        ["", "1", "Alice (2)", "999", "plain", "[team]-red", "[team]-missing"],
        lookup, ids, require_team_prefix=True)
    assert resolved == {1, 2}
    assert set(missing) == {"999", "[team]-missing"}
    assert invalid == ["plain"]


def test_create_tournament_route_decisions(client, database):
    _login_admin(client, database)
    response = client.get("/tournament/create")
    assert response.status_code == 302
    assert database.execute("SELECT COUNT(*) AS c FROM tournaments")[0]["c"] == 1
    assert client.get("/tournament/create").headers["Location"].endswith("/tournament/edit")
    database.execute("UPDATE tournaments SET status=0")
    assert client.get("/tournament/create").headers["Location"].endswith("/tournament/edit")


def _seed_editor(database):
    database.execute("INSERT INTO tournaments (id,name,status) VALUES (1,'T',2)")
    database.execute(
        "INSERT INTO contests (id,name,start,end) VALUES ('c1','Contest 1','2026-01-01','2026-01-02')")
    for uid, name, team in ((10, "[team]-red", 1), (11, "Alice", 0), (12, "Bob", 0)):
        database.execute(
            "INSERT INTO users (id,username,password,email,verified,team_account) VALUES (?,?, 'x', ?,1,?)",
            uid, name, f"{uid}@e.com", team)


def test_edit_tournament_all_validation_and_update_paths(client, database):
    _login_admin(client, database)
    _seed_editor(database)
    assert client.get("/tournament/edit").status_code == 200
    assert client.post("/tournament/edit", data={"status": "bad"}).status_code == 200
    assert client.post("/tournament/edit", data={"name": "T", "status": "99"}).status_code == 302

    bad_contest = client.post("/tournament/edit", data={
        "name": "T", "status": "0", "cidlist[]": json.dumps(["missing"]),
        "tidlist[]": json.dumps([])})
    assert bad_contest.status_code == 200
    response = client.post("/tournament/edit", data={
        "name": "Started", "status": "0", "cidlist[]": json.dumps(["c1"]),
        "tidlist[]": json.dumps(["[team]-red", "plain", "[team]-missing"])})
    assert response.status_code == 302
    assert database.execute("SELECT COUNT(*) AS c FROM tournament_contests")[0]["c"] == 1
    assert database.execute("SELECT COUNT(*) AS c FROM tournament_teams")[0]["c"] == 1

    # Re-submit with nothing linked to exercise both deletion paths and end state.
    response = client.post("/tournament/edit", data={
        "name": "Ended", "status": "1", "cidlist[]": "[]", "tidlist[]": "[]"})
    assert response.status_code == 302
    assert database.execute("SELECT COUNT(*) AS c FROM tournament_contests")[0]["c"] == 0
    assert database.execute("SELECT COUNT(*) AS c FROM tournament_teams")[0]["c"] == 0


def test_edit_team_users_get_post_add_remove_and_missing(client, database):
    _login_admin(client, database)
    _seed_editor(database)
    database.execute("INSERT INTO tournament_teams (team_user_id,tournament_id) VALUES (10,1)")
    database.execute("INSERT INTO tournament_team_users (team_user_id,user_id,tournament_id) VALUES (10,11,1)")
    assert client.get("/tournament/edit/teamusers").status_code == 200
    response = client.post("/tournament/edit/teamusers", data={
        "userinput-10[]": json.dumps(["Bob (12)", "missing-user"])
    })
    assert response.status_code == 302
    rows = database.execute("SELECT user_id FROM tournament_team_users")
    assert [row["user_id"] for row in rows] == [12]


def test_edit_multipliers_get_and_validation_paths(client, database):
    _login_admin(client, database)
    _seed_editor(database)
    database.execute(
        "INSERT INTO tournament_contests (contest_id,tournament_id,score_multiplier) VALUES ('c1',1,1)")
    assert client.get("/tournament/edit/multipliers").status_code == 200
    assert client.post("/tournament/edit/multipliers", data={}).status_code == 200
    assert client.post("/tournament/edit/multipliers", data={"multiplier-c1": "bad"}).status_code == 200
    for category, bonus in (("team", "yes"), ("guts", "no"), ("bad", "auto")):
        response = client.post("/tournament/edit/multipliers", data={
            "multiplier-c1": "2.5", "category-c1": category, "bonus-c1": bonus})
        assert response.status_code == 302
    row = database.execute("SELECT * FROM tournament_contests WHERE contest_id='c1'")[0]
    assert row["score_multiplier"] == 2.5 and row["category"] is None and row["is_bonus"] is None


def test_running_tournament_requires_permission(client, database):
    database.execute("INSERT INTO tournaments (id,name,status) VALUES (1,'Running',0)")
    assert client.get("/tournament/1").status_code == 302
