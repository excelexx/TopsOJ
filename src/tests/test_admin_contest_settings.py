"""The contest promotion must be editable by an admin, without a restart.

Everything the public surfaces show used to live in contest_promo.py, so a date
change meant editing a file and restarting the container. These pin that the
stored copy wins, that the shipped values remain the fallback, and that the
editor is admin-only.
"""

import contest_promo
from application import db
from services import site_config

PW_HASH = ("pbkdf2:sha256:150000$XoLKRd3I$2dbdacb6a37de2168298e419c6c54e768d2"
           "42aee475aadf1fa9e6c30aa02997f")  # 'CTFOJadmin'


def _user(database, user_id, username, admin=0):
    database.execute(
        "INSERT INTO users (id, username, password, email, verified, admin) "
        "VALUES (?, ?, ?, ?, 1, ?)",
        user_id, username, PW_HASH, f"{username}@example.test", admin)


def _admin(client, database):
    _user(database, 1, "admin1", admin=1)
    database.execute("INSERT INTO user_perms (user_id, perm_id) VALUES (1, 0)")
    client.post("/login", data={"username": "admin1", "password": "CTFOJadmin"})


def _form(**overrides):
    promo = contest_promo.defaults()
    data = {
        "enabled": "on",
        "name": promo["name"],
        "nav_label": promo["nav_label"],
        "eyebrow": promo["eyebrow"],
        "tagline": promo["tagline"],
        "summary": promo["summary"],
        "status_label": promo["status_label"],
        "date_display": promo["date_display"],
        "time_display": promo["time_display"],
        "starts_at_iso": promo["starts_at_iso"] or "",
        "register_url": promo["register_url"],
        "discord_url": promo["discord_url"],
        "discord_invite": promo["discord_invite"],
        "contest_url": "",
        "page_path": promo["page_path"],
        "contest_id": promo["contest_id"],
        "rules_note": promo["rules_note"],
        "facts": "Date | TBA\nPrize pool | $500",
        "schedule": "Round 1 | Opening",
        "how_to_register": "Sign up | Make an account",
        "faq": "Is it free? | Yes.",
    }
    data.update(overrides)
    return data


# ---------------------------------------------------------------------------
# Resolution
# ---------------------------------------------------------------------------
def test_without_any_edit_the_shipped_values_apply(database):
    promo = contest_promo.resolve(db)
    assert promo["name"] == contest_promo.PROMO["name"]


def test_a_stored_edit_wins_over_the_shipped_value(database):
    site_config.set(db, contest_promo.CONFIG_KEY, {"name": "Winter Cup 2027"})
    assert contest_promo.resolve(db)["name"] == "Winter Cup 2027"


def test_keys_the_admin_never_touched_keep_their_shipped_value(database):
    """A new field added in code must not need a re-save to appear."""
    site_config.set(db, contest_promo.CONFIG_KEY, {"name": "Only the name"})
    promo = contest_promo.resolve(db)
    assert promo["name"] == "Only the name"
    assert promo["discord_url"] == contest_promo.PROMO["discord_url"]


def test_disabling_through_config_hides_the_promotion(database):
    site_config.set(db, contest_promo.CONFIG_KEY, {"enabled": False})
    assert contest_promo.active(db) is None


def test_a_corrupt_stored_document_falls_back_to_defaults(database):
    database.execute(
        "INSERT INTO site_config (key, value) VALUES (?, ?)",
        contest_promo.CONFIG_KEY, "{not json")
    assert contest_promo.resolve(db)["name"] == contest_promo.PROMO["name"]


def test_resolving_without_a_database_still_works():
    assert contest_promo.resolve(None)["name"] == contest_promo.PROMO["name"]


# ---------------------------------------------------------------------------
# The editor
# ---------------------------------------------------------------------------
def test_admin_can_edit_the_contest(client, database):
    _admin(client, database)
    client.post("/admin/contest",
                data=_form(name="Autumn Open 2026", status_label="Closed"),
                follow_redirects=True)
    promo = contest_promo.resolve(db)
    assert promo["name"] == "Autumn Open 2026"
    assert promo["status_label"] == "Closed"


def test_edits_show_on_the_public_page_immediately(client, database):
    _admin(client, database)
    client.post("/admin/contest", data=_form(name="Autumn Open 2026"),
                follow_redirects=True)
    body = client.get("/summer").data.decode("utf-8", errors="replace")
    assert "Autumn Open 2026" in body


def test_list_fields_round_trip_through_the_form(client, database):
    _admin(client, database)
    client.post("/admin/contest",
                data=_form(facts="Date | Aug 30\nEntry fee | Free"),
                follow_redirects=True)
    facts = contest_promo.resolve(db)["facts"]
    assert facts == [
        {"label": "Date", "value": "Aug 30"},
        {"label": "Entry fee", "value": "Free"},
    ]
    # And they come back to the form in the same shape.
    page = client.get("/admin/contest").data.decode("utf-8", errors="replace")
    assert "Date | Aug 30" in page


def test_clearing_the_schedule_hides_the_section(client, database):
    _admin(client, database)
    client.post("/admin/contest", data=_form(schedule=""), follow_redirects=True)
    assert contest_promo.resolve(db)["schedule"] == []


def test_turning_the_promotion_off_removes_it_and_404s_the_page(client, database):
    _admin(client, database)
    form = _form()
    form.pop("enabled")  # an unchecked checkbox is simply absent
    client.post("/admin/contest", data=form, follow_redirects=True)
    assert contest_promo.active(db) is None
    assert client.get("/summer").status_code == 404
    home = client.get("/").data.decode("utf-8", errors="replace")
    assert contest_promo.PROMO["name"] not in home


def test_blank_start_time_turns_the_countdown_off(client, database):
    _admin(client, database)
    client.post("/admin/contest", data=_form(starts_at_iso=""),
                follow_redirects=True)
    assert contest_promo.resolve(db)["starts_at_iso"] is None


def test_reset_restores_the_shipped_defaults(client, database):
    _admin(client, database)
    client.post("/admin/contest", data=_form(name="Temporary"),
                follow_redirects=True)
    assert contest_promo.resolve(db)["name"] == "Temporary"
    client.post("/admin/contest", data={"action": "reset"},
                follow_redirects=True)
    assert contest_promo.resolve(db)["name"] == contest_promo.PROMO["name"]


def test_the_editor_is_admin_only(client, database):
    _user(database, 2, "plain")
    client.post("/login", data={"username": "plain", "password": "CTFOJadmin"})
    assert client.get("/admin/contest").status_code in (302, 403)
    assert client.post("/admin/contest", data=_form(name="Hijacked")).status_code \
        in (302, 403)
    assert contest_promo.resolve(db)["name"] == contest_promo.PROMO["name"]


# ---------------------------------------------------------------------------
# Form helpers
# ---------------------------------------------------------------------------
def test_pair_text_round_trips():
    items = [{"label": "A", "value": "1"}, {"label": "B", "value": "2"}]
    text = site_config.pairs_to_text(items, "label", "value")
    assert site_config.text_to_pairs(text, "label", "value") == items


def test_a_line_without_a_separator_is_kept_not_dropped():
    parsed = site_config.text_to_pairs("Just a label", "label", "value")
    assert parsed == [{"label": "Just a label", "value": ""}]


def test_blank_lines_are_ignored():
    assert site_config.text_to_pairs("\n\n  \n", "label", "value") == []
