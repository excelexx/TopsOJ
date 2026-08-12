from test_team_routes import login_as, seed_user


def seed_api_visibility(database):
    seed_user(1, "solver")
    seed_user(2, "other")
    for problem_id, points in (("practice", 5), ("secret", 1000), ("ended", 7)):
        database.execute(
            "INSERT INTO problems (id,name,point_value,flag) VALUES (?,?,?,'x')",
            problem_id,
            problem_id,
            points,
        )
    database.execute(
        "INSERT INTO contests (id,name,start,end,scoreboard_visible) VALUES "
        "('restricted','Restricted',datetime('now','-1 hour'),datetime('now','+1 hour'),0),"
        "('ended-contest','Ended',datetime('now','-2 hour'),datetime('now','-1 hour'),0)"
    )
    database.execute(
        "INSERT INTO submissions (id,date,user_id,problem_id,contest_id,correct) VALUES "
        "(1,datetime('now'),1,'practice',NULL,1),"
        "(2,datetime('now'),1,'secret','restricted',1),"
        "(3,datetime('now'),1,'ended','ended-contest',1),"
        "(4,datetime('now'),2,'practice',NULL,1)"
    )


def test_weekly_leaderboard_excludes_active_restricted_solves(client, database):
    seed_api_visibility(database)
    payload = client.get("/api/weeklylb").get_json()["data"]["leaderboard"]
    solver = next(row for row in payload if row["username"] == "solver")
    assert solver["total_points"] == 12


def test_annual_report_rank_universe_excludes_active_restricted_solves(client, database):
    seed_api_visibility(database)
    database.execute("UPDATE submissions SET date='2025-06-01 12:00:00'")
    login_as(client, 1, "solver")
    response = client.get("/api/annualreport/2025")
    assert response.status_code == 200
    data = response.get_json()["data"]
    assert data["problem solved"] == 2
    assert data["point gained"] == 12
