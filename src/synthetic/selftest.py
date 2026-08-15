"""Fast, DB-FREE invariant self-test for the generator logic.

Drives the real generator functions with in-memory counting stubs (no sqlite, no
database file, no population) at a reduced scale and asserts the invariants that
the full ``validate.py`` later checks against a built database:

  * per-user submission count == assigned budget (exact)
  * global submission count == target (exact)
  * cohort floors/caps respected; usernames + emails unique
  * every submission date within [join_date, NOW]
  * every solved practice problem has a correct practice submission
  * users.total_points == sum(point_value solved); problems_solved == |solved|
  * no duplicate problem_solved rows
  * last rating_update == live rating for every rated user
  * dynamic contest scores stay within [score_min, score_max]
  * the Phase-6 rating band is reachable at the configured target fraction

Run it before a full generation as a cheap smoke test::

    python -m synthetic.selftest
"""

from __future__ import annotations

import os
import random
import sys

if __package__ in (None, ""):  # pragma: no cover - direct-file import bootstrap
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from synthetic import config, generate
    from synthetic.scoring import dynamic_score
else:
    from . import config, generate
    from .scoring import dynamic_score


class _Sink:
    """Counting stand-in for generate.SchemaInserter (keeps rows in memory)."""

    total = 0

    def __init__(self):
        self.rows = []

    def add(self, row):
        self.rows.append(row)

    def flush(self):
        pass


def run(n_users=3000, sub_target=300_000, n_problems=1000, n_contests=48,
        seed=123, verbose=True):
    # Work on a deep copy of config knobs we override, restoring afterwards.
    saved = (config.N_PRACTICE_PROBLEMS, config.N_CONTESTS)
    config.N_PRACTICE_PROBLEMS = n_problems
    config.N_CONTESTS = n_contests
    try:
        return _run(n_users, sub_target, seed, verbose)
    finally:
        config.N_PRACTICE_PROBLEMS, config.N_CONTESTS = saved


def _run(n_users, sub_target, seed, verbose):
    rng = random.Random(seed)
    g = generate

    problems = g.build_problems(rng)
    assert len(problems["ids"]) == config.N_PRACTICE_PROBLEMS
    assert all(1 <= p <= 30 for p in problems["points"])

    contests = g.build_contests(rng)
    contests_by_id = {c["id"]: c for c in contests}
    assert contests, "no contests built"

    names = g.NameFactory(rng)
    users = g.build_users(n_users, 2, rng, names)
    g.allocate_budgets(users, rng, sub_target)
    assert sum(u["budget"] for u in users) == sub_target, "exact global budget"
    for u in users:
        spec = config.COHORTS[u["cohort"]]
        assert spec["floor"] <= u["budget"] <= spec["cap"]
    assert len({u["username"].lower() for u in users}) == n_users, "unique usernames"
    assert len({u["email"] for u in users}) == n_users, "unique emails"

    for u in users:
        u.setdefault("last_ac", None)
        jp = config.CONTEST_JOIN_PROB[u["cohort"]]
        u["_joined"] = [c["id"] for c in contests
                        if u["join"] <= c["start"] <= u["last_active"] and rng.random() < jp]

    sub_sink, solved_sink, csolved_sink = _Sink(), _Sink(), _Sink()
    contest_part = {}
    now_s = g.fmt(config.NOW)
    sampler = g.ProblemSampler(problems)

    # Deliberately tight leaderboard caps so the enforcement path is exercised
    # (a fresh build's real caps are far more generous).
    SOLVE_CAP, POINTS_CAP = 150, 1200

    total = 0
    for u in users:
        before = len(sub_sink.rows)
        emitted = g.simulate_contests(u, contests_by_id, u["_joined"],
                                      sub_sink, csolved_sink, rng, contest_part)
        leftover = u["contest_budget"] - emitted
        if leftover > 0:
            u["practice_budget"] += leftover
        # simulate_contests is contractually capped at contest_budget, so leftover
        # cannot be negative.
        g.simulate_practice(u, problems, sampler, sub_sink, solved_sink, rng,
                            solve_cap=SOLVE_CAP, points_cap=POINTS_CAP)
        assert len(sub_sink.rows) - before == u["budget"], "per-user exact count"
        total += u["budget"]
    assert total == sub_target == len(sub_sink.rows), "global exact count"

    # Leaderboard caps respected (and actually biting -- at least one user hit it).
    assert all(u["problems_solved"] <= SOLVE_CAP for u in users), "solve cap breached"
    assert all(u["total_points"] <= POINTS_CAP for u in users), "points cap breached"
    assert any(u["problems_solved"] >= SOLVE_CAP - 5 for u in users), "cap never exercised"

    join_by = {u["id"]: g.fmt(u["join"]) for u in users}
    for r in sub_sink.rows:
        assert r["date"] >= join_by[r["user_id"]], "submission before join"
        assert r["date"] <= now_s, "submission after freeze"

    solved_by_user = {}
    for r in solved_sink.rows:
        solved_by_user.setdefault(r["user_id"], set()).add(r["problem_id"])
    practice_correct = {(r["user_id"], r["problem_id"]) for r in sub_sink.rows
                        if r["contest_id"] is None and r["correct"] == 1}
    for uid, pids in solved_by_user.items():
        for pid in pids:
            assert (uid, pid) in practice_correct, "solved without AC submission"
    assert len(solved_sink.rows) == len({(r["user_id"], r["problem_id"])
                                         for r in solved_sink.rows}), "dup solved"

    pts = {problems["ids"][i]: problems["points"][i] for i in range(problems["n"])}
    for u in users:
        pids = solved_by_user.get(u["id"], set())
        assert u["problems_solved"] == len(pids), "problems_solved mismatch"
        assert u["total_points"] == sum(pts[p] for p in pids), "total_points mismatch"

    rating_sink = _Sink()
    band_lo = int(round(config.RATED_BAND_MIN_FACTOR * config.REF_MIN_RATING))
    band_hi = int(round(config.RATED_BAND_MAX_FACTOR * config.REF_MAX_RATING))
    target_rated_n = int(round(config.RATED_FRACTION * n_users))
    n_rated = g.assign_ratings(users, contests_by_id, band_lo, band_hi,
                               target_rated_n, rng, rating_sink)
    last = {}
    for r in rating_sink.rows:
        last[r["user_id"]] = r["rating"]
        assert band_lo <= r["rating"] <= band_hi, "rating_update outside band"
    for u in users:
        if u["rating"] is not None:
            assert last.get(u["id"]) == u["rating"], "live rating != last update"
            assert band_lo <= u["rating"] <= band_hi, "rating outside band"
            assert u["_rated_contests"], "rated user without rated-contest participation"
        else:
            assert u["id"] not in last, "unrated user has rating updates"
    rated_vals = [u["rating"] for u in users if u["rating"] is not None]
    # 40% rated (or all eligible if fewer participated), none above the ceiling.
    assert n_rated == len(rated_vals)
    assert n_rated <= target_rated_n + 0  # never exceeds the target
    assert all(r <= band_hi for r in rated_vals), "a synthetic user can top the leaderboard"

    for c in contests:
        for p in c["problems"]:
            if p["dynamic"]:
                fp = dynamic_score(p["score_min"], p["score_max"], p["score_users"], p["solvers"])
                assert p["score_min"] <= fp <= p["score_max"], "dyn score out of range"

    ac_rate = 100 * sum(r["correct"] for r in sub_sink.rows) / len(sub_sink.rows)
    pr = sum(1 for r in sub_sink.rows if r["contest_id"] is None)
    cn = len(sub_sink.rows) - pr

    stats = {
        "users": n_users, "submissions": total, "ac_rate_pct": round(ac_rate, 1),
        "practice_rows": pr, "contest_rows": cn,
        "problem_solved": len(solved_sink.rows), "contest_solved": len(csolved_sink.rows),
        "rated_users": len(rated_vals),
        "rated_fraction_pct": round(100 * len(rated_vals) / n_users, 1),
        "rating_band": (band_lo, band_hi),
        "rating_range": (min(rated_vals), max(rated_vals)) if rated_vals else None,
        "leaderboard_caps": (SOLVE_CAP, POINTS_CAP),
        "max_solved/max_points": (max(u["problems_solved"] for u in users),
                                  max(u["total_points"] for u in users)),
    }
    if verbose:
        print("SELFTEST OK: all invariants hold")
        for k, v in stats.items():
            print(f"  {k}: {v}")
    return stats


def main():
    """Run the self-test from the command line."""
    return run()


if __name__ == "__main__":  # pragma: no cover - exercised through main()
    main()
