"""Front-page promotion for the current flagship contest.

This is the ONE file to edit when a contest is announced, changed, or finished.
Nothing here comes from the database, so a change takes effect on the next app
restart -- there is no reloader in production (see docs/operations).

Where this content appears, all of it visible WITHOUT logging in:

  * a slim strip across the top of the logged-out homepage,
  * a full-width band on the logged-out homepage,
  * the standalone contest page (``/summer``, with ``/backtoschool``
    kept as a redirect because that link was already shared publicly),
  * a "Summer Contest" nav link in the site header.

Turning it off
--------------
Set ``ENABLED = False``. Every surface above disappears; no other edits needed.
Do that once the contest is over.

Placeholders
------------
Anything still reading "TBA" is a placeholder that has NOT been decided yet.
The templates render "TBA" honestly rather than inventing a date, so it is safe
to ship this before the details are locked -- but replace them before you
announce, or visitors will see "TBA".

Fields
------
    eyebrow        Small uppercase kicker above the title.
    name           Contest name. Used as the headline everywhere.
    nav_label      Short label for the header nav, which already carries 8+
                   items -- keep it to roughly 15 characters so it does not
                   wrap. Falls back to ``name`` when omitted.
    tagline        One line under the name. Keep it short; it sits in the band.
    summary        Paragraph answering "what is this contest?". Plain text.
    status_label   Short state badge, e.g. "Registration open".
    date_display   Human date line, e.g. "Saturday, September 12, 2026".
    time_display   Human time line INCLUDING the timezone. Always name the zone.
    starts_at_iso  Optional ISO-8601 string with offset, e.g.
                   "2026-09-12T13:00:00-04:00". When set, the page shows a live
                   countdown. Leave None to omit the countdown entirely.
    facts          [{"label", "value"}] rendered as the hard-bordered fact grid.
    schedule       [{"label", "detail"}] rendered as the round-by-round rail.
                   Use [] to hide the schedule section.
    how_to_register [{"title", "detail"}] numbered steps. Keep to 3-4.
    faq            [{"q", "a"}] rendered at the bottom. Use [] to hide.
    register_url   Primary CTA target.
    discord_url    Secondary CTA target.
    contest_url    Set to "/contest/<id>" once the contest row exists, to add a
                   third link straight to the contest page. None hides it.
    page_path      Canonical URL of the contest page, e.g. "/summer".
    contest_id     Key registrations are filed under. Point it at the
                   contest row's id once that row exists.
    discord_invite Invite shown on the registration form for finding
                   teammates.
    rules_note     Small print under the CTAs. "" hides it.

``facts`` and ``schedule`` are plain text -- they are NOT rendered with |safe,
so markup in them will be escaped rather than executed.
"""

# Master switch. False removes the promotion from every surface.
ENABLED = False

PROMO = {
    "eyebrow": "Flagship Contest",
    "name": "Summer Contest 2026",
    "nav_label": "Summer Contest",
    "tagline": "Sunday, August 30 — solo or with a team of up to 4.",
    "summary": (
        "Summer Contest 2026 is TopsOJ's flagship math competition, and you can "
        "enter on your own or with a team of up to four. The contest runs three "
        "rounds in one afternoon — an Individual round, a Team round, and a "
        "fast-paced Guts round — covering algebra, geometry, number theory and "
        "combinatorics. Everything is graded automatically the moment you submit, "
        "entry is free, and you do not need to be an experienced competitor to "
        "take part."
    ),
    "status_label": "Registration open",
    "date_display": "Sunday, August 30, 2026",
    "time_display": "2:00 PM – 7:00 PM EDT (about 5 hours)",
    # Drives the countdown. EDT is UTC-4, so every visitor counts to the same
    # instant regardless of their own timezone.
    "starts_at_iso": "2026-08-30T14:00:00-04:00",
    "facts": [
        {"label": "Date", "value": "Sunday, August 30, 2026"},
        {"label": "Start", "value": "2:00 PM EDT"},
        {"label": "Length", "value": "About 5 hours"},
        {"label": "Team size", "value": "1 to 4 people"},
        {"label": "Eligibility", "value": "Open to everyone"},
        {"label": "Entry fee", "value": "Free"},
        {"label": "Prize pool", "value": "$100 + raffle"},
    ],
    "schedule": [
        {"label": "Individual Round", "detail": "About 10 questions, solved on your own."},
        {"label": "Team Round", "detail": "About 20 questions, solved together as a team."},
        {"label": "Guts Round", "detail": "About 12 questions, fast-paced and submitted in sets."},
    ],
    "how_to_register": [
        {
            "title": "Create a free TopsOJ account",
            "detail": (
                "Takes under a minute and needs nothing but an email address."
            ),
        },
        {
            "title": "Fill in the registration form",
            "detail": (
                "Everyone competing registers themselves at /summer/register, "
                "including team members. It asks for your name, school, grade "
                "and Discord so we can reach you about the contest and prizes."
            ),
        },
        {
            "title": "Enter solo, or confirm your team",
            "detail": (
                "Teams are 1 to 4 people, so competing on your own is "
                "completely fine. To team up, create or join a team on My "
                "Teams, then the captain confirms the team's entry on the "
                "registration page. You can only be on one team at a time."
            ),
        },
    ],
    "faq": [
        {
            "q": "Do I need a team, or can I compete alone?",
            "a": (
                "You can compete alone. Teams are 1 to 4 people, so entering as a "
                "team of one is a normal way to take part."
            ),
        },
        {
            "q": "Can I switch teams after joining one?",
            "a": (
                "Yes. Leave your current team from the My Teams page and you are "
                "free to join another. You can only be on one team at a time, and "
                "a captain has to hand captaincy to a teammate before leaving."
            ),
        },
        {
            "q": "What is a Junior team?",
            "a": (
                "A team where every member is in grade 10 or below competes in "
                "the Junior division, which is scored for its own prizes "
                "alongside the Open division. Nothing to apply for: give your "
                "grade when you register and your team is placed "
                "automatically. A team is Junior only once everyone on it has "
                "registered, so an unregistered teammate leaves you in Open "
                "until they fill the form in."
            ),
        },
        {
            "q": "What are the prizes?",
            "a": (
                "A $100 prize pool, plus free entry into a raffle for Art of "
                "Problem Solving coupons and Desmos stickers."
            ),
        },
        {
            "q": "What if I cannot find teammates?",
            "a": (
                "Ask in our Discord server — there is a channel for finding "
                "teammates. You can also just enter on your own."
            ),
        },
        {
            "q": "How much does it cost?",
            "a": "Nothing. TopsOJ is a registered not-for-profit and the contest is free to enter.",
        },
    ],
    # Canonical page path. /backtoschool stays as a redirect.
    "page_path": "/summer",
    # Key registrations are filed under. Set this to the contest row's id
    # once that row exists, so sign-ups and the contest line up.
    "contest_id": "summer2026",
    # Where people find teammates; shown on the registration form.
    "discord_invite": "https://discord.gg/zUdmCWPT3f",
    "register_url": "/register",
    "discord_url": "https://discord.gg/zUdmCWPT3f",
    # Point this at "/contest/<id>" once the contest row has been created.
    "contest_url": None,
    "rules_note": (
        "Free to enter. Teams of 1 to 4, one team per person. Schedule, question "
        "counts and prizes are provisional and may change before contest day."
    ),
}


# Key the admin-edited copy is stored under in ``site_config``.
CONFIG_KEY = "contest_promo"

# List fields, and the two names each of their records uses. The admin form
# edits these as "left | right" lines.
LIST_FIELDS = {
    "facts": ("label", "value"),
    "schedule": ("label", "detail"),
    "how_to_register": ("title", "detail"),
    "faq": ("q", "a"),
}


def defaults():
    """The shipped promotion, before any admin edits."""
    promo = dict(PROMO)
    promo["enabled"] = ENABLED
    return promo


def resolve(db=None):
    """The promotion as it should appear, admin edits applied.

    Values above are defaults; anything an admin has saved wins. Called with no
    database (or before the table exists) it returns the shipped values, so an
    un-migrated install still renders.
    """
    promo = defaults()
    if db is not None:
        try:
            from services import site_config
            stored = site_config.get(db, CONFIG_KEY)
            if stored:
                promo = site_config.merged(promo, stored)
        except Exception:
            # Never let a config read break every page; defaults are always valid.
            pass
    promo.setdefault("nav_label", promo.get("name", ""))
    return promo


def active(db=None):
    """The promo dict when it should be shown, otherwise ``None``.

    Templates use this so a disabled promotion is a single falsy check rather
    than an ``ENABLED`` test repeated on every surface.
    """
    promo = resolve(db)
    return promo if promo.get("enabled") else None
