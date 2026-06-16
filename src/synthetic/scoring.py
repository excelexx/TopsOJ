"""Dynamic-scoring helper, mirroring ``services/scoring.py`` exactly.

Vendored into the synthetic package so the generator finalises contest problem
point values with the *same* CTFOJ decay curve the live app uses
(``helpers.update_dyn_score`` -> ``services.scoring.dynamic_score``), without
depending on the app being importable.
"""

from __future__ import annotations

import math


def dynamic_score(n_min, n_max, n_users, solves):
    """Point value of a dynamically-scored problem after ``solves`` solves.

    Identical to services.scoring.dynamic_score: the value decays from
    ``n_max`` toward ``n_min`` along the CTFOJ curve as solves accrue, clamped
    to ``[n_min, n_max]``.  A misconfigured ``n_max <= n_min`` degrades to the
    flat ``n_max`` instead of raising.
    """
    if n_max <= n_min:
        return n_max
    solves = max(solves, 0)
    d = 11 * math.log(n_max - n_min) + n_users
    value = math.ceil(math.e ** ((d - solves) / 11) + n_min)
    return max(min(value, n_max), n_min)
