"""The 500 error handler must log the traceback server-side.

Previously the traceback was only rendered on the admin-facing 500 page and
never written to the log, so server errors were invisible to operators.
"""

import logging


def test_errorhandler_logs_server_errors():
    from application import app, errorhandler

    logger = logging.getLogger("TOPSOJ")
    captured = []

    class _Capture(logging.Handler):
        def emit(self, record):
            captured.append(record)

    handler = _Capture()
    logger.addHandler(handler)
    try:
        with app.test_request_context("/boom"):
            try:
                raise RuntimeError("kaboom")
            except RuntimeError as exc:
                errorhandler(exc)
    finally:
        logger.removeHandler(handler)

    messages = [r.getMessage() for r in captured if r.levelno >= logging.ERROR]
    assert any("kaboom" in m for m in messages), messages
    assert any("/boom" in m for m in messages), messages


def test_errorhandler_does_not_log_404_as_error():
    from application import app, errorhandler
    from werkzeug.exceptions import NotFound

    logger = logging.getLogger("TOPSOJ")
    captured = []

    class _Capture(logging.Handler):
        def emit(self, record):
            captured.append(record)

    handler = _Capture()
    logger.addHandler(handler)
    try:
        with app.test_request_context("/missing"):
            errorhandler(NotFound())
    finally:
        logger.removeHandler(handler)

    assert not [r for r in captured if r.levelno >= logging.ERROR]
