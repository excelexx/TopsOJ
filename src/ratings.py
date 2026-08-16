"""Rating tiers, shared by anything that has to name or colour a rating.

The thresholds lived only in an inline script in layout.html, which colours
usernames in the browser. That is fine for a username in a list, but a profile
should be able to *say* what rank someone holds, and server-rendered pages
cannot ask a client-side script. Both now read the same table.

Keep in step with the username colouring in layout.html; the boundaries and
colours here are that script's, unchanged.
"""

# (upper bound inclusive, name, short code, colour). The final tier has no
# upper bound and is matched last.
TIERS = (
    (1000, "Bronze", "BRZ", "#CD7F32"),
    (1200, "Gold", "GLD", "#D6BD38"),
    (1400, "Emerald", "EMR", "#19BE67"),
    (1600, "Diamond", "DIA", "#07B4B4"),
    (1800, "Sapphire", "SAP", "#2576F5"),
    (2200, "Crystal", "CRY", "#DB5BFF"),
    (2600, "Amethyst", "AMY", "#8B3DD9"),
    (None, "Obsidian", "OBS", "#1c1a17"),
)

UNRATED = {"name": "Unrated", "code": None, "colour": None, "rating": None}


def tier(rating):
    """``{name, code, colour, rating}`` for a rating.

    An unrated user (NULL rating, or a value that is not a number) gets the
    Unrated tier rather than being forced into Bronze -- "no rating yet" and
    "the lowest rating" are different things and a profile should not conflate
    them.
    """
    if rating is None or rating == "":
        return dict(UNRATED)
    try:
        value = int(rating)
    except (TypeError, ValueError):
        return dict(UNRATED)
    for bound, name, code, colour in TIERS:
        if bound is None or value <= bound:
            return {"name": name, "code": code, "colour": colour,
                    "rating": value}
    return dict(UNRATED)  # unreachable: the last tier has no bound


def progress(rating):
    """How far through the current tier a rating sits, as 0-100.

    Returns None when there is nothing meaningful to show -- an unrated user,
    or Obsidian, which is open-ended.
    """
    info = tier(rating)
    if info["rating"] is None or info["name"] == "Obsidian":
        return None
    value = info["rating"]
    lower = 0
    for bound, name, _code, _colour in TIERS:
        if bound is None:
            return None
        if value <= bound:
            span = bound - lower
            if span <= 0:
                return None
            return max(0, min(100, round((value - lower) * 100 / span)))
        lower = bound
    return None


def next_tier(rating):
    """The tier above this one, or None at the top / when unrated."""
    info = tier(rating)
    if info["rating"] is None:
        return None
    names = [t[1] for t in TIERS]
    try:
        index = names.index(info["name"])
    except ValueError:
        return None
    if index + 1 >= len(TIERS):
        return None
    bound, name, code, colour = TIERS[index + 1]
    # The points still needed are measured to the *current* tier's ceiling.
    current_bound = TIERS[index][0]
    return {"name": name, "code": code, "colour": colour,
            "needed": max(0, (current_bound or 0) + 1 - info["rating"])}
