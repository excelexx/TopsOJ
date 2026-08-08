def test_wsgi_exports_flask_application():
    import wsgi

    assert wsgi.app.name == "application"
