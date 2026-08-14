"""A deployment can run with no outbound mail at all.

Production SMTP credentials are broken, so every send became a logged
traceback that buried real errors. TOPSOJ_DISABLE_EMAIL turns sending into an
explicit, quiet no-op. Team events are unaffected either way: they are
delivered in-app, never by mail.
"""

import pytest

from helpers import email_disabled, send_email


@pytest.mark.parametrize("value", ["1", "true", "TRUE", "yes", "on", " on "])
def test_recognised_truthy_values(monkeypatch, value):
    monkeypatch.setenv("TOPSOJ_DISABLE_EMAIL", value)
    assert email_disabled() is True


@pytest.mark.parametrize("value", ["0", "false", "no", "off", ""])
def test_recognised_falsey_values(monkeypatch, value):
    monkeypatch.setenv("TOPSOJ_DISABLE_EMAIL", value)
    assert email_disabled() is False


def test_absent_variable_leaves_mail_enabled(monkeypatch):
    monkeypatch.delenv("TOPSOJ_DISABLE_EMAIL", raising=False)
    assert email_disabled() is False


def test_send_email_is_a_no_op_when_disabled(client, monkeypatch):
    """It must not construct a message or touch the mail extension."""
    monkeypatch.setenv("TOPSOJ_DISABLE_EMAIL", "1")
    import application

    def explode(*args, **kwargs):
        raise AssertionError("mail.send must not be called when email is disabled")

    monkeypatch.setattr(application.mail, "send", explode)

    assert send_email("Subject", "from@e.com", ["to@e.com"], "<b>body</b>") is False
