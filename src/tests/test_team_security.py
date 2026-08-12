import hashlib
import hmac

import pytest

from services.team_security import (
    InvalidTeamNameError,
    digest_network_value,
    digest_team_token,
    new_team_token,
    normalize_team_name,
    verify_team_token,
)


def test_team_tokens_are_high_entropy_digests_and_constant_time(monkeypatch):
    token = new_team_token()
    assert len(token) >= 40
    digest = digest_team_token(token, "pepper-for-tests")
    assert token not in digest
    assert digest == hmac.new(
        b"pepper-for-tests", token.encode(), hashlib.sha256
    ).hexdigest()

    comparisons = []
    monkeypatch.setattr(
        "services.team_security.hmac.compare_digest",
        lambda left, right: comparisons.append((left, right)) or left == right,
    )
    assert verify_team_token(token, digest, "pepper-for-tests") is True
    assert comparisons == [(digest, digest)]


@pytest.mark.parametrize(
    "raw,display,normalized",
    [
        ("  Alpha   Team  ", "Alpha Team", "alpha team"),
        ("Euler's Crew", "Euler's Crew", "euler's crew"),
        ("AIME-1", "AIME-1", "aime-1"),
    ],
)
def test_team_name_normalization(raw, display, normalized):
    assert normalize_team_name(raw) == (display, normalized)


@pytest.mark.parametrize(
    "value",
    ["", "ab", "x" * 49, "admin/team", "Alpha\nTeam", "Аlpha", "<script>"],
)
def test_team_names_reject_unsafe_or_confusable_values(value):
    with pytest.raises(InvalidTeamNameError):
        normalize_team_name(value)


def test_network_digest_never_contains_plaintext():
    digest = digest_network_value("203.0.113.14", "pepper-for-tests")
    assert "203.0.113.14" not in digest
    assert len(digest) == 64
