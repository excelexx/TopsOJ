"""Security primitives for self-service competition teams."""

import hashlib
import hmac
import re
import secrets
import unicodedata


class InvalidTeamNameError(ValueError):
    pass


_TEAM_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9 '&+,.\-_]*")


def new_team_token():
    """Return a high-entropy credential suitable for one-time display."""
    return secrets.token_urlsafe(32)


def digest_team_token(token, pepper):
    if not isinstance(token, str) or not token or not pepper:
        raise ValueError("A token and server-side pepper are required.")
    return hmac.new(
        pepper.encode("utf-8"), token.encode("utf-8"), hashlib.sha256
    ).hexdigest()


def verify_team_token(token, expected_digest, pepper):
    if not isinstance(expected_digest, str) or len(expected_digest) != 64:
        return False
    candidate = digest_team_token(token, pepper)
    return hmac.compare_digest(candidate, expected_digest)


def digest_network_value(value, pepper):
    """Pseudonymize request metadata before it reaches the audit log."""
    return digest_team_token(f"network:{value or ''}", pepper)


def normalize_team_name(value):
    """Return a safe display name and a collision-resistant lookup form.

    Team names intentionally use a conservative ASCII set. This prevents
    visually confusable names from being used for impersonation in rosters.
    """
    if not isinstance(value, str) or any(ord(character) < 32 for character in value):
        raise InvalidTeamNameError("Team names cannot contain control characters.")
    normalized_unicode = unicodedata.normalize("NFKC", value)
    display = " ".join(normalized_unicode.split())
    if not 3 <= len(display) <= 48 or not _TEAM_NAME_RE.fullmatch(display):
        raise InvalidTeamNameError(
            "Team names must be 3-48 characters and use letters, numbers, "
            "spaces, or basic punctuation."
        )
    return display, display.casefold()
