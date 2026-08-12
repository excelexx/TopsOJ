"""Best-effort delivery for already-committed team events."""


def deliver_team_notification(
    send,
    *,
    sender,
    recipient,
    subject,
    html,
    logger,
    team_id,
    event,
    recipient_user_id,
):
    """Deliver without raising into the completed state transition."""
    try:
        delivered = bool(send(subject, sender, [recipient], html))
    except Exception:
        delivered = False
    if not delivered:
        logger.error(
            "Team notification failed: team=%s event=%s recipient_user=%s",
            team_id,
            event,
            recipient_user_id,
            extra={"section": "team"},
        )
    return delivered
