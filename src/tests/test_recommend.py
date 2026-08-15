from problem_recommend import fetch_user_interest


def test_tag_based_fallback(database):
    """Ensure tag based fallback returns problems when interest table is empty."""
    # tags / problem_tags / interest are created by the `database` fixture.
    database.execute(
        "INSERT INTO users (id, username, password, email, join_date) "
        "VALUES (1, 'user', 'pw', 'e@example.com', datetime('now'))")
    for pid, name in (("p1", "prob1"), ("p2", "prob2")):
        database.execute(
            "INSERT INTO problems (id, name, point_value, category, flag) "
            "VALUES (:pid, :name, 0, 'cat', 'flag')", pid=pid, name=name)
    database.execute("INSERT INTO tags (id, name) VALUES (1, 'math')")
    database.execute(
        "INSERT INTO problem_tags (id, tag_id, problem_id) VALUES (1, 1, 'p1')")
    database.execute(
        "INSERT INTO problem_tags (id, tag_id, problem_id) VALUES (2, 1, 'p2')")

    # The user solved p1; p2 shares its tag and should be recommended.
    database.execute(
        "INSERT INTO problem_solved (user_id, problem_id) VALUES (1, 'p1')")

    recs = fetch_user_interest(1, k=5)
    assert recs and recs[0]['pid'] == 'p2'
