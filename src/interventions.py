"""Utility classes and helpers for user interventions.

This module defines a simple :class:`Intervention` data structure along with a
collection of prebuilt interventions organised by category.  It also provides
helpers for customising intervention settings at runtime.

The goal is to keep the implementation lightweight while allowing callers to
easily extend or override default behaviour.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List

from default_settings import INTERVENTION_DEFAULTS


@dataclass
class Intervention:
    """Represents a user-facing intervention.

    Attributes
    ----------
    name:
        Human readable name of the intervention.
    category:
        Category that the intervention belongs to.
    description:
        Short description displayed to the user.
    settings:
        Customisable settings for the intervention.  Values supplied here will
        override those from :data:`INTERVENTION_DEFAULTS` when
        :func:`customise` is used.
    """

    name: str
    category: str
    description: str
    settings: Dict[str, object] = field(default_factory=dict)


# Prebuilt interventions grouped by category.  These serve as sensible defaults
# that site owners can use out of the box.
_PREBUILT: Dict[str, List[Intervention]] = {
    "mindfulness": [
        Intervention(
            name="Deep Breathing",
            category="mindfulness",
            description="Focus on slow, deep breaths to calm the mind.",
        ),
        Intervention(
            name="Body Scan",
            category="mindfulness",
            description="Mentally scan your body and observe sensations.",
        ),
    ],
    "cognitive": [
        Intervention(
            name="Thought Record",
            category="cognitive",
            description="Track automatic thoughts and challenge distortions.",
        ),
        Intervention(
            name="Gratitude List",
            category="cognitive",
            description="List a few things you are grateful for today.",
        ),
    ],
    "behavioral": [
        Intervention(
            name="Short Walk",
            category="behavioral",
            description="Take a brief walk to reset and energise yourself.",
        ),
        Intervention(
            name="Stretching",
            category="behavioral",
            description="Perform gentle stretches focusing on major muscles.",
        ),
    ],
}


def list_categories() -> List[str]:
    """Return a list of available intervention categories."""

    return list(_PREBUILT.keys())


def get_prebuilt(category: str) -> List[Intervention]:
    """Return prebuilt interventions for ``category``.

    Parameters
    ----------
    category:
        Name of the category to lookup.  If the category does not exist an
        empty list is returned.
    """

    return _PREBUILT.get(category, [])


def customise(intervention: Intervention, **settings: object) -> Intervention:
    """Return a customised copy of ``intervention``.

    Provided ``settings`` will override both the default settings from
    :data:`INTERVENTION_DEFAULTS` and any settings stored on the intervention
    itself.
    """

    merged = {**INTERVENTION_DEFAULTS, **intervention.settings, **settings}
    return Intervention(
        name=intervention.name,
        category=intervention.category,
        description=intervention.description,
        settings=merged,
    )


__all__ = [
    "Intervention",
    "list_categories",
    "get_prebuilt",
    "customise",
]

