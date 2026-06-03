def test_security_headers_present(client):
    """Every response should carry the hardened security headers + CSP."""
    result = client.get('/teapot')

    assert result.headers['X-Content-Type-Options'] == 'nosniff'
    assert result.headers['X-Frame-Options'] == 'SAMEORIGIN'
    # Legacy XSS auditor explicitly disabled (OWASP guidance); CSP replaces it.
    assert result.headers['X-XSS-Protection'] == '0'
    assert result.headers['Referrer-Policy'] == 'strict-origin-when-cross-origin'
    assert 'camera=()' in result.headers['Permissions-Policy']

    csp = result.headers.get('Content-Security-Policy', '')
    assert "default-src 'self'" in csp
    assert "object-src 'none'" in csp
    assert "base-uri 'self'" in csp
    assert "frame-ancestors 'self'" in csp
    # External script CDNs the templates rely on must remain allowed.
    assert "https://cdnjs.cloudflare.com" in csp
