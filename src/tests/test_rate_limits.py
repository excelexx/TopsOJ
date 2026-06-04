"""Behavioral tests for the rate limits on register / changepassword.

The client fixture disables the limiter, so these tests re-enable it (resetting
the in-memory store for isolation) and confirm the endpoint starts returning 429
once its per-hour budget is exceeded. The limiter sits outside @login_required,
so unauthenticated POSTs still count toward the limit.
"""

import contextlib


@contextlib.contextmanager
def _limiter_enabled():
    from application import app, limiter
    limiter.reset()
    limiter.enabled = True
    app.config['RATELIMIT_ENABLED'] = True
    try:
        yield
    finally:
        limiter.enabled = False
        app.config['RATELIMIT_ENABLED'] = False
        limiter.reset()


def test_changepassword_post_is_rate_limited(client, database):
    with _limiter_enabled():
        statuses = [client.post("/settings/changepassword", data={}).status_code
                    for _ in range(12)]
    # "10 per hour" -> the 11th+ POST is blocked.
    assert 429 in statuses
    assert statuses.count(429) >= 1


def test_register_post_is_rate_limited(client, database):
    with _limiter_enabled():
        statuses = [client.post("/register", data={}).status_code
                    for _ in range(52)]
    # "50 per hour" -> blocked after 50.
    assert 429 in statuses


def test_limits_do_not_apply_to_get(client, database):
    # GET requests aren't limited (methods=["POST"]).
    with _limiter_enabled():
        statuses = [client.get("/register").status_code for _ in range(60)]
    assert 429 not in statuses
