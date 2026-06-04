def test_oversized_request_rejected(client):
    """Requests larger than MAX_CONTENT_LENGTH get a 413 instead of unbounded
    resource use."""
    app = client.application
    original = app.config.get('MAX_CONTENT_LENGTH')
    try:
        app.config['MAX_CONTENT_LENGTH'] = 100
        result = client.post('/login', data={'username': 'a' * 1000, 'password': 'b'})
        assert result.status_code == 413
    finally:
        app.config['MAX_CONTENT_LENGTH'] = original


def test_default_upload_limit_configured():
    from importlib import import_module
    settings = import_module('default_settings')
    assert settings.MAX_CONTENT_LENGTH == settings.MAX_UPLOAD_MB * 1024 * 1024
    assert settings.MAX_CONTENT_LENGTH > 10 * 1024 * 1024  # allows 10MB contest files
