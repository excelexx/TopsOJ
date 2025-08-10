from problem_recommend import fetch_user_interest


def test_tag_based_fallback(database):
    """Ensure tag based fallback returns problems when interest table is empty."""
    # Create tables used by recommendation code
    database.execute(
        ("CREATE TABLE tags (id INTEGER PRIMARY KEY NOT NULL, name VARCHAR(256)"
         " NOT NULL UNIQUE)")
    )
    database.execute(
        ("CREATE TABLE problem_tags (id INTEGER PRIMARY KEY NOT NULL, tag_id" 
         " INTEGER NOT NULL, problem_id VARCHAR(64) NOT NULL,"
         " UNIQUE(tag_id, problem_id) ON CONFLICT IGNORE)")
    )
    database.execute(
        ("CREATE TABLE interest (uid INTEGER NOT NULL, pid VARCHAR(64) NOT NULL,"
         " interest FLOAT, PRIMARY KEY (uid, pid))")
    )

    # Insert minimal data: one user and two problems sharing a tag
    database.execute(
        ("INSERT INTO users VALUES(1, 'user', 'pw', 'e', datetime('now'), 0, 1,"
         " 0, NULL, 0, 0, 0)")
    )
    database.execute(
        ("INSERT INTO problems VALUES('p1', 'prob1', 0, 'cat', 'flag', 0, '', 0)")
    )
    database.execute(
        ("INSERT INTO problems VALUES('p2', 'prob2', 0, 'cat', 'flag', 0, '', 0)")
    )
    database.execute("INSERT INTO tags VALUES(1, 'math')")
    database.execute("INSERT INTO problem_tags VALUES(1, 1, 'p1')")
    database.execute("INSERT INTO problem_tags VALUES(2, 1, 'p2')")

    # The user solved p1; p2 should be recommended via tag fallback
    database.execute("INSERT INTO problem_solved VALUES(1, 'p1')")

    recs = fetch_user_interest(1, k=5)
    assert recs and recs[0]['pid'] == 'p2'
