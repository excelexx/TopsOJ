from helpers import sha256sum

KEY = '00000000-0000-0000-0000-0000000000aa'


def _make_user_with_old_key(database, age_days):
    database.execute(
        ("INSERT INTO 'users' (id, username, password, email, join_date, banned, verified, "
         "twofa, api, total_points, contests_completed, problems_solved) VALUES(1, 'admin', "
         "'pw', 'e1', datetime('now'), 0, 1, 0, NULL, 0, 0, 0)"))
    database.execute(
        ("INSERT INTO api_keys VALUES(?, datetime('now', ?), 1, 'Extension')"),
        sha256sum(KEY), f'-{age_days} days')


def test_api_key_expiry_is_configurable(client, database):
    """API keys expire after API_KEY_EXPIRY_DAYS (default 14)."""
    _make_user_with_old_key(database, age_days=15)
    app = client.application
    try:
        # Default 14-day expiry -> a 15-day-old key is rejected.
        app.config.pop('API_KEY_EXPIRY_DAYS', None)
        result = client.get('/api/instancer/query', headers={'Authorization': f'Bearer {KEY}'})
        assert result.status_code == 401

        # Raising the window to 30 days makes the same key valid (it then
        # fails later on the missing 'id' arg, not on auth).
        app.config['API_KEY_EXPIRY_DAYS'] = 30
        result = client.get('/api/instancer/query', headers={'Authorization': f'Bearer {KEY}'})
        assert result.status_code != 401

        # Secrets in URLs are deliberately ignored to avoid log/referrer leaks.
        result = client.get(f'/api/instancer/query?key={KEY}')
        assert result.status_code == 401
    finally:
        app.config['API_KEY_EXPIRY_DAYS'] = 14
