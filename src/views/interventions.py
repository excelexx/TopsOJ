"""Routes for displaying prebuilt interventions.

This blueprint exposes a simple page at ``/interventions`` which renders the
prebuilt interventions grouped by category.  Each intervention is presented as a
card with equal height to maintain a consistent layout.
"""

from flask import Blueprint, render_template

from interventions import get_prebuilt, list_categories


api = Blueprint("interventions", __name__)


@api.route("/interventions")
def interventions_view():
    """Render a page displaying all prebuilt interventions."""

    categories = {cat: get_prebuilt(cat) for cat in list_categories()}
    return render_template("interventions.html", categories=categories)

