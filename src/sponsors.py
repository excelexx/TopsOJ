"""Sponsors and partners shown on the public site.

This is the ONE file to edit when a sponsor is added, changed, or removed.
Nothing here comes from the database, so a change takes effect on the next app
restart -- there is no reloader in production (see docs/operations).

Where this content appears, all of it visible WITHOUT logging in:

  * the "Our Sponsors / Partners" section of the logged-out homepage,
  * a compact strip at the bottom of the contest page (``/summer``).

Logo sizes
----------
The sponsorship package sells a different logo size per tier -- Bronze buys a
"small logo" -- so the tier drives how large the logo renders rather than every
sponsor being given the same slot. ``TIERS`` below is the whole of that
mapping; change a size there and every surface follows.

Partners are organizations we work with rather than tiered sponsors, so they
keep the full-size slot.

Fields
------
    name    Organization name, shown under the logo.
    url     Where the logo links to. Opens in a new tab.
    logo    Either a site-relative path under ``/assets`` (preferred: the file
            is ours and cannot be moved out from under us) or an absolute
            ``https://`` URL that is hot-linked as-is.
    alt     Alt text for the logo image. Say what the image IS, not "logo of".
    tier    A key of ``TIERS``. Unknown values fall back to ``partner``.
    blurb   Optional one-line message from the sponsor, shown under the name.
            Use their own approved wording. "" hides it.
    plate   True when the logo is dark ink on a transparent background, which
            would all but vanish against the dark-mode card. Those get a white
            plate behind them in dark mode. Leave it off for a logo that
            carries its own background (the 3Blue1Brown and OCMC marks are
            fully opaque, so a plate would only box them in).

Order in ``SPONSORS`` is the order shown -- there is deliberately no automatic
ranking by tier, so the display order stays something a human decides.
"""

# Tier -> how it is labelled and how big its logo renders. The suffix is a CSS
# modifier: ``sponsor-logo--sm`` etc. in homepage_styles.css.
TIERS = {
    "platinum": {"label": "Platinum Sponsor", "logo_size": "lg"},
    "gold": {"label": "Gold Sponsor", "logo_size": "lg"},
    "silver": {"label": "Silver Sponsor", "logo_size": "md"},
    "bronze": {"label": "Bronze Sponsor", "logo_size": "sm"},
    "partner": {"label": "Partner", "logo_size": "lg"},
}

DEFAULT_TIER = "partner"

SPONSORS = [
    {
        "name": "3Blue1Brown",
        "url": "https://www.3blue1brown.com/",
        "logo": (
            "https://yt3.googleusercontent.com/ytc/AIdro_nFzZFPLxPZRHcE3SSwzdrbu"
            "WqfoWYwLAu0_2iO6blQYAU=s900-c-k-c0x00ffffff-no-rj"
        ),
        "alt": "3Blue1Brown",
        "tier": "partner",
        "blurb": "",
    },
    {
        "name": "Ontario Competitive Mathematics Committee",
        "url": "https://www.ontariocmc.ca/",
        "logo": (
            "https://media.licdn.com/dms/image/v2/D4E0BAQFLJz4ktxFNBw/company-logo_200_200"
            "/company-logo_200_200/0/1705205818570/ontario_competitive_mathematics_committee_logo"
            "?e=2147483647&v=beta&t=s0ptYNZAAa2zn_yVNkYfGgnmhc7EvbKff995JSTg13A"
        ),
        "alt": "Ontario Competitive Mathematics Committee",
        "tier": "partner",
        "blurb": "",
    },
    {
        "name": "Non-Trivial Fellowship",
        "url": "https://www.non-trivial.org/",
        "logo": "/assets/images/sponsors/non-trivial.svg",
        "alt": "Non-Trivial",
        "tier": "partner",
        "blurb": "",
        # Black wordmark on transparency.
        "plate": True,
    },
    {
        # Logo is AoPS's own wordmark (artofproblemsolving.com
        # /assets/images/logos/aops-online.svg), hosted here like the others.
        "name": "Art of Problem Solving",
        "url": "https://artofproblemsolving.com/",
        "logo": "/assets/images/sponsors/aops.svg",
        "alt": "Art of Problem Solving",
        "tier": "partner",
        "blurb": "",
        # Dark green wordmark on transparency.
        "plate": True,
    },
    {
        # Bronze sponsor of Summer Contest 2026. Logo, link and wording all
        # supplied by the SOA (Sally Xu, August 2026); keep their key message
        # verbatim unless they send new copy.
        "name": "Society of Actuaries",
        "url": "https://www.soa.org/",
        "logo": "/assets/images/sponsors/soa.png",
        "alt": "Society of Actuaries",
        "tier": "bronze",
        "blurb": "Empower Your Actuarial Journey.",
        # Dark type on transparency; 73% of the file is transparent.
        "plate": True,
    },
]


def _resolved(sponsor):
    """One sponsor with its tier label and logo size filled in."""
    tier = TIERS.get(sponsor.get("tier"), TIERS[DEFAULT_TIER])
    resolved = dict(sponsor)
    resolved["tier_label"] = tier["label"]
    resolved["logo_size"] = tier["logo_size"]
    resolved.setdefault("blurb", "")
    resolved["plate"] = bool(sponsor.get("plate"))
    return resolved


def active():
    """Every sponsor, in display order, ready for a template.

    Returns a list so templates can test it directly -- an empty list hides the
    whole section rather than leaving an empty heading behind.
    """
    return [_resolved(sponsor) for sponsor in SPONSORS]
