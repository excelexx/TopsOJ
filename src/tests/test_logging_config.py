"""Regression test: the app log is size-rotated so it can't fill the disk."""

import logging
from logging.handlers import RotatingFileHandler


def test_log_handler_is_rotating():
    from application import LOG_HANDLER
    assert isinstance(LOG_HANDLER, RotatingFileHandler)
    assert LOG_HANDLER.maxBytes > 0
    assert LOG_HANDLER.backupCount > 0


def test_root_logger_uses_the_rotating_handler():
    # Library/root logs share the rotating handler rather than an unbounded one.
    from application import LOG_HANDLER
    root = logging.getLogger()
    assert LOG_HANDLER in root.handlers
    assert not any(
        type(h) is logging.FileHandler for h in root.handlers), \
        "a non-rotating FileHandler would leave the log unbounded"
