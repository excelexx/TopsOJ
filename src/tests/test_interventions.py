from interventions import customise, get_prebuilt, list_categories
from default_settings import INTERVENTION_DEFAULTS


def test_prebuilt_categories_exist():
    """Ensure each category exposes at least one intervention."""

    categories = list_categories()
    # Sanity check that known categories exist
    assert "mindfulness" in categories
    assert "cognitive" in categories
    assert "behavioral" in categories

    for category in categories:
        assert get_prebuilt(category), f"No interventions for {category}"


def test_customisation_merges_settings():
    """Customise should merge defaults, existing settings and overrides."""

    base = get_prebuilt("mindfulness")[0]
    customised = customise(base, duration=20, intensity="low")
    assert customised.settings["duration"] == 20
    assert customised.settings["intensity"] == "low"
    # Ensure other default values are present
    for key in INTERVENTION_DEFAULTS:
        assert key in customised.settings

