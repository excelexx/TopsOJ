"""Gym ranking pages: the 'ongoing contest' banner now actually renders.

The three gym ranking templates gate a banner on is_ongoing_contest, but the
routes never passed it, so it was dead. They now compute and pass it.
"""


def _add_ongoing_contest(database):
    database.execute(
        "INSERT INTO contests (id, name, start, end, private) VALUES "
        "('live', 'Live', datetime('now','-1 hour'), datetime('now','+1 hour'), 0)")


def test_potd_rankings_render(client, database):
    assert client.get("/mathgym/potdrankings").status_code == 200


def test_mentalmath_rankings_render(client, database):
    assert client.get("/mathgym/mentalmathrankings").status_code == 200


def test_triangulate_leaderboard_render(client, database):
    assert client.get("/mathgym/triangulate/leaderboard").status_code == 200


def test_banner_absent_without_ongoing_contest(client, database):
    body = client.get("/mathgym/potdrankings").data.decode()
    assert "ongoing contest" not in body


def test_banner_shows_with_ongoing_contest(client, database):
    _add_ongoing_contest(database)
    body = client.get("/mathgym/potdrankings").data.decode()
    assert "ongoing contest" in body
