import logging

from services.team_notifications import deliver_team_notification


def test_notification_delivery_uses_individual_recipient_without_secrets():
    sent = []

    def sender(subject, from_address, recipients, html):
        sent.append((subject, from_address, recipients, html))
        return True

    assert deliver_team_notification(
        sender,
        sender="TopsOJ <noreply@example.test>",
        recipient="member@example.test",
        subject="Team changed",
        html="Open your dashboard",
        logger=logging.getLogger("test"),
        team_id=7,
        event="member.role_changed",
        recipient_user_id=2,
    ) is True
    assert sent == [(
        "Team changed",
        "TopsOJ <noreply@example.test>",
        ["member@example.test"],
        "Open your dashboard",
    )]


def test_notification_failure_never_raises_after_commit(caplog):
    def broken_sender(*args, **kwargs):
        raise RuntimeError("mail offline")

    with caplog.at_level(logging.ERROR):
        assert deliver_team_notification(
            broken_sender,
            sender="noreply@example.test",
            recipient="member@example.test",
            subject="Team changed",
            html="Open your dashboard",
            logger=logging.getLogger("test"),
            team_id=7,
            event="member.removed",
            recipient_user_id=2,
        ) is False
    assert "member.removed" in caplog.text
    assert "member@example.test" not in caplog.text
