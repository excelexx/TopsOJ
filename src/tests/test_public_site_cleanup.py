"""Retiring a promotion must preserve stored scores and operator access."""

import contest_promo
from services import site_config


def _summer(database):
    database.execute(
        "INSERT INTO tournaments (id, name, status) VALUES (4, 'Summer Contest 2026', 1)")


def _login(client, database, admin=False):
    from werkzeug.security import generate_password_hash

    database.execute(
        "INSERT INTO users (id, username, password, email, verified, admin) "
        "VALUES (1, 'visitor', ?, 'visitor@example.test', 1, ?)",
        generate_password_hash('test-password'), int(admin))
    if admin:
        database.execute("INSERT INTO user_perms (user_id, perm_id) VALUES (1, 0)")
    client.post('/login', data={'username': 'visitor', 'password': 'test-password'})


def test_expired_promotion_is_disabled_by_default(client, database):
    assert contest_promo.ENABLED is False
    home = client.get('/').data.decode()
    assert 'data-active="Home"' in home
    assert 'Summer Contest 2026' not in home
    assert 'Summer Results' not in home
    assert client.get('/summer').status_code == 404
    assert client.get('/backtoschool').status_code == 404


def test_future_promotion_uses_its_own_navigation_label(client, database):
    site_config.set(database, contest_promo.CONFIG_KEY, {
        'enabled': True, 'name': 'Autumn Invitational',
        'nav_label': 'Autumn Contest', 'page_path': '/summer',
    })
    body = client.get('/changelog').data.decode()
    assert 'href="/summer">Autumn Contest</a>' in body
    assert 'Summer Results' not in body
    assert 'nav-link--promo' not in body


def test_archived_tournament_is_hidden_without_deleting_records(client, database):
    _summer(database)
    site_config.set(database, 'archived_tournaments', [4])
    assert client.get('/tournament/4').status_code == 404
    assert database.execute('SELECT name FROM tournaments WHERE id=4')[0]['name'] == 'Summer Contest 2026'


def test_archived_tournament_is_hidden_for_regular_accounts(client, database):
    _summer(database)
    site_config.set(database, 'archived_tournaments', [4])
    _login(client, database)
    assert client.get('/tournament/4').status_code == 404


def test_operator_can_still_view_archived_results(client, database):
    _summer(database)
    site_config.set(database, 'archived_tournaments', [4])
    _login(client, database, admin=True)
    response = client.get('/tournament/4')
    assert response.status_code == 200
    assert b'Summer Contest 2026' in response.data


def test_archiving_one_tournament_does_not_hide_another(client, database):
    _summer(database)
    database.execute("INSERT INTO tournaments (id, name, status) VALUES (5, 'Autumn', 1)")
    site_config.set(database, 'archived_tournaments', [4])
    assert client.get('/tournament/5').status_code == 200
