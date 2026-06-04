"""Contest scoring formulas.

Pure functions, no database or request state, so they can be unit-tested in
isolation. The orchestration that reads/writes scores lives in
helpers.update_dyn_score; the math lives here.
"""

import math


def dynamic_score(n_min, n_max, n_users, solves):
    """Point value of a dynamically-scored problem after ``solves`` solves.

    As more users solve a problem its value decays from ``n_max`` toward
    ``n_min`` along the CTFOJ curve, with ``n_users`` controlling how quickly
    the decay sets in. The result is clamped to at most ``n_max``.

    See:
        https://www.desmos.com/calculator/eifeir81wk
        https://github.com/jdabtieu/CTFOJ/issues/2
    """
    d = 11 * math.log(n_max - n_min) + n_users
    return min(math.ceil(math.e ** ((d - solves) / 11) + n_min), n_max)
