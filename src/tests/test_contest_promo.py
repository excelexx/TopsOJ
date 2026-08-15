"""The contest promotion must be reachable without an account.

The whole point of this feature is that someone who has never signed up can
find out what the contest is and how to enter. /contest/<id> is login-gated, so
these tests pin the public surfaces: the logged-out homepage and /backtoschool.
"""

import html

import contest_promo


def _text(response):
    """Decoded page text with entities resolved.

    Jinja autoescapes, so copy containing an apostrophe ("TopsOJ's") arrives as
    &#39; and would not match the raw config string.
    """
    return html.unescape(response.data.decode("utf-8", errors="replace"))


def test_backtoschool_is_reachable_without_logging_in(client):
    response = client.get("/backtoschool")
    assert response.status_code == 200
    body = _text(response)
    assert contest_promo.PROMO["name"] in body
    # The three things a prospective competitor needs.
    assert contest_promo.PROMO["summary"][:40] in body
    assert contest_promo.PROMO["register_url"] in body
    assert contest_promo.PROMO["discord_url"] in body


def test_backtoschool_lists_every_registration_step(client):
    body = _text(client.get("/backtoschool"))
    for step in contest_promo.PROMO["how_to_register"]:
        assert step["title"] in body


def test_logged_out_homepage_advertises_the_contest(client):
    response = client.get("/")
    assert response.status_code == 200
    body = _text(response)
    assert contest_promo.PROMO["name"] in body
    assert "/backtoschool" in body
    # Both calls to action are present for a visitor with no account.
    assert contest_promo.PROMO["register_url"] in body
    assert contest_promo.PROMO["discord_url"] in body


def test_disabling_the_promo_removes_it_everywhere(client, monkeypatch):
    monkeypatch.setattr(contest_promo, "ENABLED", False)

    home = _text(client.get("/"))
    assert contest_promo.PROMO["name"] not in home
    assert "/backtoschool" not in home

    # The page itself 404s rather than advertising a contest that is switched off.
    assert client.get("/backtoschool").status_code == 404


def test_placeholder_values_render_as_tba_rather_than_a_made_up_date(client):
    """A field that has not been decided must not be invented in the markup."""
    body = _text(client.get("/backtoschool"))
    for fact in contest_promo.PROMO["facts"]:
        assert fact["value"] in body


def test_nav_label_falls_back_to_the_contest_name(monkeypatch):
    """A promo authored without nav_label must still render a nav link."""
    promo = dict(contest_promo.PROMO)
    promo.pop("nav_label", None)
    monkeypatch.setattr(contest_promo, "PROMO", promo)

    active = contest_promo.active()
    assert active["nav_label"] == contest_promo.PROMO["name"]
    # active() must not mutate the module-level config.
    assert "nav_label" not in contest_promo.PROMO


def test_nav_link_is_shown_to_logged_out_visitors_on_other_pages(client):
    """The nav link is how the contest is found from anywhere on the site."""
    body = _text(client.get("/changelog"))
    assert "/backtoschool" in body
    assert contest_promo.PROMO["nav_label"] in body
