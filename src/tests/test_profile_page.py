"""The profile page leads with identity and the figures that define a profile.

It used to open with a banner and an <h1> repeating the same username, show the
streak in both, and hide the core numbers behind a collapsed "Basic Stats"
accordion built from an empty <details> driving a Bootstrap collapse on a
sibling -- two toggle mechanisms fighting over one section.
"""

import ratings

PW_HASH = ("pbkdf2:sha256:150000$XoLKRd3I$2dbdacb6a37de2168298e419c6c54e768d2"
           "42aee475aadf1fa9e6c30aa02997f")  # 'CTFOJadmin'


def _user(database, username="viewer", rating=None, admin=0, user_id=1,
          points=0, solved=0, streak=0):
    database.execute(
        "INSERT INTO users (id, username, password, email, verified, admin, "
        "rating, total_points, problems_solved, streak, join_date) "
        "VALUES (?, ?, ?, ?, 1, ?, ?, ?, ?, ?, '2026-01-02')",
        user_id, username, PW_HASH, f"{username}@e.test", admin, rating,
        points, solved, streak)


def _page(client, username="viewer"):
    resp = client.get(f"/users/{username}/profile")
    assert resp.status_code == 200
    return resp.data.decode("utf-8", errors="replace")


# ---------------------------------------------------------------------------
# Rating tiers
# ---------------------------------------------------------------------------
def test_tier_boundaries_match_the_username_colouring():
    assert ratings.tier(1000)["name"] == "Bronze"
    assert ratings.tier(1001)["name"] == "Gold"
    assert ratings.tier(2600)["name"] == "Amethyst"
    assert ratings.tier(2601)["name"] == "Obsidian"


def test_an_unrated_user_is_unrated_not_bronze():
    """"No rating yet" and "the lowest rating" are different things."""
    assert ratings.tier(None)["name"] == "Unrated"
    assert ratings.tier(None)["code"] is None
    assert ratings.tier("")["name"] == "Unrated"
    assert ratings.tier("nonsense")["name"] == "Unrated"


def test_progress_is_within_the_current_tier():
    assert ratings.progress(1100) == 50   # halfway through Gold (1000-1200)
    assert ratings.progress(1200) == 100
    assert ratings.progress(None) is None
    assert ratings.progress(9000) is None  # Obsidian is open-ended


def test_next_tier_reports_what_is_still_needed():
    nxt = ratings.next_tier(1150)
    assert nxt["name"] == "Emerald"
    assert nxt["needed"] == 51  # 1201 - 1150
    assert ratings.next_tier(9000) is None
    assert ratings.next_tier(None) is None


# ---------------------------------------------------------------------------
# The page
# ---------------------------------------------------------------------------
def test_the_headline_figures_are_visible_without_expanding_anything(client, database):
    _user(database, rating=1500, points=1234, solved=42, streak=7)
    body = _page(client)
    # Not inside a collapsed panel any more.
    assert "pf-figures" in body
    assert "1,234" in body      # points, thousands-separated
    assert "42" in body         # problems solved
    assert "pf-section" not in body      # the broken hybrid accordion is gone
    assert "account-banner" not in body  # ...and so is the duplicate banner


def test_the_rank_is_named_not_just_numbered(client, database):
    _user(database, rating=1500)
    body = _page(client)
    assert "Diamond" in body
    assert "1500" in body


def test_an_unrated_profile_says_so(client, database):
    _user(database, rating=None)
    body = _page(client)
    assert "Unrated" in body
    # No progress bar to draw when there is no rating.
    assert "pf-figure__bar" not in body


def test_the_username_appears_once_as_the_title(client, database):
    _user(database, username="solouser", rating=1500)
    body = _page(client, "solouser")
    # The old page rendered a banner title and then "<name>'s Profile".
    assert "'s Profile" not in body
    assert body.count('class="pf-id__name"') == 1


def test_streak_detail_is_not_repeated(client, database):
    _user(database, streak=5)
    body = _page(client)
    # "Streak restores" was shown in the banner and again in Basic Stats.
    assert body.count("Streak restores") == 1


def test_account_details_are_hidden_from_other_users(client, database):
    _user(database, username="subject", rating=1500, user_id=1)
    body = _page(client, "subject")
    assert "subject@e.test" not in body
    assert "Account details" not in body


def test_account_details_are_shown_to_the_owner(client, database):
    _user(database, username="owner", rating=1500, user_id=1)
    client.post("/login", data={"username": "owner", "password": "CTFOJadmin"})
    body = _page(client, "owner")
    assert "Account details" in body
    assert "owner@e.test" in body


def test_an_admin_is_badged(client, database):
    _user(database, username="theboss", admin=1)
    assert "pf-tag--admin" in _page(client, "theboss")


def test_a_missing_user_is_a_404(client):
    assert client.get("/users/nobody-here/profile").status_code == 404
