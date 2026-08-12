from application import db
from services.submission_visibility import public_submission_predicate
from test_team_routes import login_as, seed_user
from test_team_admin import login_admin


def seed_matrix(database):
    seed_user(1, "participant")
    database.execute(
        "INSERT INTO contests (id,name,start,end,scoreboard_visible) VALUES "
        "('restricted','Restricted',datetime('now','-1 hour'),datetime('now','+1 hour'),0),"
        "('ended','Ended',datetime('now','-2 hour'),datetime('now','-1 hour'),0),"
        "('visible','Visible',datetime('now','-1 hour'),datetime('now','+1 hour'),1)"
    )
    database.execute(
        "INSERT INTO submissions (id,user_id,problem_id,contest_id,correct,submitted) VALUES "
        "(1,1,'practice',NULL,1,'practice-answer'),"
        "(2,1,'secret-problem','restricted',1,'secret-answer'),"
        "(3,1,'ended-problem','ended',1,'ended-answer'),"
        "(4,1,'visible-problem','visible',1,'visible-answer')"
    )


def test_public_predicate_allows_practice_ended_and_visible_contest_rows(database):
    seed_matrix(database)
    predicate = public_submission_predicate("s", "c")
    rows = database.execute(
        "SELECT s.id FROM submissions s LEFT JOIN contests c ON c.id=s.contest_id "
        f"WHERE {predicate} ORDER BY s.id"
    )
    assert [row["id"] for row in rows] == [1, 3, 4]


def test_policy_rejects_untrusted_aliases():
    try:
        public_submission_predicate("s;DROP TABLE users", "c")
        assert False, "aliases must not become an injection surface"
    except ValueError:
        pass


def test_active_participant_sees_unrelated_rows_but_not_restricted_rows(client, database):
    seed_matrix(database)
    database.execute(
        "INSERT INTO contest_users (contest_id,user_id) VALUES ('restricted',1)"
    )
    login_as(client, 1, "participant")
    response = client.get("/submissions")
    assert response.status_code == 200
    assert b"practice" in response.data
    assert b"ended-problem" in response.data
    assert b"visible-problem" in response.data
    assert b"secret-problem" not in response.data
    assert b"secret-answer" not in response.data


def test_filters_and_page_count_use_same_visible_universe(client, database):
    seed_matrix(database)
    response = client.get("/submissions?username=participant&correct=AC")
    assert response.status_code == 200
    assert b'data-pages="1"' in response.data
    assert b"secret-problem" not in response.data
    response = client.get("/submissions?problem_id=secret-problem")
    assert b"secret-problem" not in response.data


def test_restricted_row_appears_automatically_after_contest_ends(client, database):
    seed_matrix(database)
    assert b"secret-problem" not in client.get("/submissions").data
    database.execute("UPDATE contests SET end=datetime('now','-1 second') WHERE id='restricted'")
    assert b"secret-problem" in client.get("/submissions").data


def test_restricted_rows_have_an_explicit_admin_only_inspection_surface(client, database):
    seed_matrix(database)
    login_admin(client, database)
    response = client.get("/admin/submissions?problem_id=secret-problem")
    assert response.status_code == 200
    assert b"secret-problem" in response.data

    seed_user(3, "ordinary")
    login_as(client, 3, "ordinary")
    assert client.get("/admin/submissions?problem_id=secret-problem").status_code == 302
