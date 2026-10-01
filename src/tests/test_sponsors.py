"""Sponsors must appear on both public surfaces, without an account.

We owe paying sponsors visible placement -- that is the thing they bought --
and the logo size is sold per tier, so both the presence of a sponsor and the
size modifier its tier resolves to are worth pinning. Neither surface is behind
a login, so these all run logged out.
"""

import pytest
import contest_promo
import html

import sponsors


@pytest.fixture(autouse=True)
def active_promotion(monkeypatch, database):
    """These tests exercise an explicitly enabled promotion."""
    monkeypatch.setattr(contest_promo, "ENABLED", True)


def _text(response):
    """Decoded page text with entities resolved.

    Jinja autoescapes, so a name containing an ampersand or apostrophe would not
    match the raw config string without this.
    """
    return html.unescape(response.data.decode("utf-8", errors="replace"))


def test_every_sponsor_resolves_a_tier_label_and_logo_size():
    for sponsor in sponsors.active():
        assert sponsor["tier_label"]
        assert sponsor["logo_size"] in {"lg", "md", "sm"}


def test_unknown_tier_falls_back_rather_than_raising(monkeypatch):
    """A typo in sponsors.py must not take down every page that renders it."""
    monkeypatch.setattr(
        sponsors,
        "SPONSORS",
        [{"name": "Test Org", "url": "https://example.com", "logo": "/x.png",
          "alt": "Test Org", "tier": "not-a-real-tier"}],
    )
    resolved = sponsors.active()[0]
    assert resolved["tier_label"] == sponsors.TIERS[sponsors.DEFAULT_TIER]["label"]
    assert resolved["blurb"] == ""


def test_bronze_buys_a_small_logo():
    """The package sells a smaller logo at Bronze; the CSS keys off this."""
    assert sponsors.TIERS["bronze"]["logo_size"] == "sm"
    assert sponsors.TIERS["partner"]["logo_size"] == "lg"


def test_logged_out_homepage_shows_every_sponsor(client, database):
    response = client.get("/")
    assert response.status_code == 200
    body = _text(response)
    for sponsor in sponsors.active():
        assert sponsor["name"] in body
        assert sponsor["url"] in body
        assert "sponsor-logo--" + sponsor["logo_size"] in body


def test_contest_page_credits_every_sponsor(client, database):
    import contest_promo

    response = client.get(contest_promo.PROMO["page_path"])
    assert response.status_code == 200
    body = _text(response)
    for sponsor in sponsors.active():
        assert sponsor["name"] in body
        assert sponsor["url"] in body


def test_the_society_of_actuaries_is_credited_as_a_bronze_sponsor(client, database):
    """Their Bronze sponsorship of Summer Contest 2026, with their own wording."""
    soa = next(s for s in sponsors.active() if s["name"] == "Society of Actuaries")
    assert soa["tier"] == "bronze"
    assert soa["url"] == "https://www.soa.org/"

    body = _text(client.get("/"))
    assert "Bronze Sponsor" in body
    assert soa["blurb"] in body


def test_local_logos_are_served(client, database):
    """A path-based logo must actually exist, or the card renders broken."""
    for sponsor in sponsors.active():
        if "://" in sponsor["logo"]:
            continue
        assert client.get(sponsor["logo"]).status_code == 200


def test_every_sponsor_resolves_a_plate_flag():
    for sponsor in sponsors.active():
        assert sponsor["plate"] in (True, False)


def test_a_dark_ink_logo_gets_a_plate_to_sit_on(client, database):
    """Dark type on transparency all but vanishes on the dark-mode card."""
    plated = [s for s in sponsors.active() if s["plate"]]
    assert plated, "expected at least one logo needing a plate"

    import contest_promo

    assert "sponsor-img--plate" in _text(client.get("/"))
    contest = _text(client.get(contest_promo.PROMO["page_path"]))
    assert "promo-sponsors__media--plate" in contest


def test_an_opaque_logo_is_left_without_a_plate():
    """A mark carrying its own background would only get boxed in."""
    by_name = {s["name"]: s for s in sponsors.active()}
    assert by_name["3Blue1Brown"]["plate"] is False
    assert by_name["Ontario Competitive Mathematics Committee"]["plate"] is False


def test_non_trivial_is_credited_as_a_partner(client, database):
    fellowship = next(
        s for s in sponsors.active() if s["name"] == "Non-Trivial Fellowship")
    assert fellowship["tier"] == "partner"
    assert fellowship["url"] == "https://www.non-trivial.org/"
    assert fellowship["plate"] is True

    body = _text(client.get("/"))
    assert "Non-Trivial Fellowship" in body
