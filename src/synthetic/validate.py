"""Read-only validation / health report for a (synthetic) TopsOJ database.

Run after generation to confirm integrity, authenticity and coherence:

    python -m synthetic.validate            # uses config.DATABASE_PATH
    python -m synthetic.validate path/to/database.db

It NEVER writes -- only SELECTs.  Exit code is non-zero if any hard integrity
check fails, so it can gate a load-test pipeline.
"""

from __future__ import annotations

import os
import sqlite3
import sys

if __package__ in (None, ""):
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from synthetic import config
else:
    from . import config


def _scalar(conn, sql, params=()):
    row = conn.execute(sql, params).fetchone()
    return row[0] if row else None


def _pct(part, whole):
    return (100.0 * part / whole) if whole else 0.0


def _percentiles(values, ps):
    """Nearest-rank percentiles of a pre-sortable list."""
    if not values:
        return {p: 0 for p in ps}
    s = sorted(values)
    out = {}
    for p in ps:
        idx = min(len(s) - 1, max(0, int(round(p / 100.0 * (len(s) - 1)))))
        out[p] = s[idx]
    return out


def _gini(values):
    """Gini coefficient -- how concentrated problem popularity / activity is."""
    s = sorted(values)
    n = len(s)
    if n == 0 or sum(s) == 0:
        return 0.0
    cum = 0
    for i, v in enumerate(s, start=1):
        cum += i * v
    return (2 * cum) / (n * sum(s)) - (n + 1) / n


def validate(db_path=None):
    db_path = db_path or config.DATABASE_PATH
    conn = sqlite3.connect(db_path)
    failures = []
    P = print

    P("=" * 72)
    P(f"TopsOJ synthetic-data validation report   ({db_path})")
    P("=" * 72)

    # ---- 1. Volume -------------------------------------------------------
    counts = {t: _scalar(conn, f"SELECT COUNT(*) FROM {t}") for t in (
        "users", "submissions", "problems", "contests", "contest_problems",
        "problem_solved", "contest_solved", "contest_users", "rating_updates",
        "tags", "problem_tags", "bookmarks", "interest",
    )}
    P("\n[1] Volume")
    for t, c in counts.items():
        P(f"      {t:<18} {c:>12,}")

    # ---- 2. Activity distribution (power law) ----------------------------
    P("\n[2] Per-user submission distribution (power law expected)")
    rows = conn.execute(
        "SELECT user_id, COUNT(*) c FROM submissions GROUP BY user_id"
    ).fetchall()
    per_user = [r[1] for r in rows]
    pct = _percentiles(per_user, [50, 75, 90, 95, 99])
    active_users = len(per_user)
    P(f"      users with >=1 submission : {active_users:,}")
    P(f"      mean / median            : {(sum(per_user)/active_users if active_users else 0):.1f}"
      f" / {pct[50]}")
    P(f"      p75 / p90 / p95 / p99    : {pct[75]} / {pct[90]} / {pct[95]} / {pct[99]}")
    P(f"      max                      : {max(per_user) if per_user else 0}")
    P(f"      Gini (activity)          : {_gini(per_user):.3f}  (higher => more skewed)")

    # ---- 3. Verdict / accuracy ------------------------------------------
    total_sub = counts["submissions"] or 1
    correct = _scalar(conn, "SELECT COUNT(*) FROM submissions WHERE correct=1")
    P("\n[3] Accuracy")
    ac_rate = _pct(correct, total_sub)
    P(f"      overall AC rate          : {ac_rate:.1f}%   (healthy band 40-60%)")
    pr_sub = _scalar(conn, "SELECT COUNT(*) FROM submissions WHERE contest_id IS NULL") or 1
    cn_sub = _scalar(conn, "SELECT COUNT(*) FROM submissions WHERE contest_id IS NOT NULL")
    P(f"      practice / contest split : {_pct(pr_sub, total_sub):.1f}% / {_pct(cn_sub, total_sub):.1f}%")
    # AC rate by rating tier -> higher tiers should be more accurate.
    P("      AC rate by rating tier (skill coherence):")
    tier_rows = conn.execute("""
        SELECT CASE
            WHEN u.rating IS NULL THEN 'Unrated'
            WHEN u.rating<=1000 THEN '1 Bronze'
            WHEN u.rating<=1400 THEN '2 Emerald'
            WHEN u.rating<=1800 THEN '3 Sapphire'
            WHEN u.rating<=2200 THEN '4 Crystal'
            ELSE '5 Amethyst+' END tier,
            AVG(s.correct) acc, COUNT(*) n
        FROM submissions s JOIN users u ON u.id=s.user_id
        GROUP BY tier ORDER BY tier
    """).fetchall()
    for tier, acc, n in tier_rows:
        P(f"        {tier:<14} {100*acc:5.1f}%   ({n:,} subs)")

    # ---- 4. Problem popularity ------------------------------------------
    P("\n[4] Problem popularity (steep power law expected)")
    prob_rows = conn.execute(
        "SELECT problem_id, COUNT(*) c FROM submissions WHERE contest_id IS NULL "
        "GROUP BY problem_id ORDER BY c DESC"
    ).fetchall()
    pop = [r[1] for r in prob_rows]
    if pop:
        top10 = sum(pop[:max(1, len(pop)//10)])
        P(f"      attempted practice problems : {len(pop):,}")
        P(f"      most-attempted problem      : {pop[0]:,} attempts")
        P(f"      top-10% of problems hold    : {_pct(top10, sum(pop)):.1f}% of attempts")
        P(f"      Gini (popularity)           : {_gini(pop):.3f}")

    # ---- 5. Ratings ------------------------------------------------------
    P("\n[5] Rating distribution")
    rated = [r[0] for r in conn.execute(
        "SELECT rating FROM users WHERE rating IS NOT NULL").fetchall()]
    n_all = counts["users"] or 1
    # Reference band from config (fresh-build assumption; pass real seed
    # extremes via config if topping up).
    band_lo = int(round(config.RATED_BAND_MIN_FACTOR * config.REF_MIN_RATING))
    band_hi = int(round(config.RATED_BAND_MAX_FACTOR * config.REF_MAX_RATING))
    P(f"      rated users              : {len(rated):,} "
      f"({_pct(len(rated), n_all):.1f}% of all, target {config.RATED_FRACTION:.0%})")
    P(f"      unrated (NULL) users     : {n_all - len(rated):,} ({_pct(n_all - len(rated), n_all):.1f}% of all)")
    if rated:
        rmin, rmax = min(rated), max(rated)
        in_band = sum(1 for r in rated if band_lo <= r <= band_hi)
        P(f"      configured band          : [{band_lo}, {band_hi}]  "
          f"(= [0.8*{config.REF_MIN_RATING}, 0.9*{config.REF_MAX_RATING}])")
        P(f"      min / max rating         : {rmin} / {rmax}")
        P(f"      median rating            : {_percentiles(rated,[50])[50]}")
        P(f"      within band              : {_pct(in_band, len(rated)):.1f}% of rated")
        P(f"      ceiling check            : max rating {rmax} {'<=' if rmax <= band_hi else '>'} "
          f"0.9*max {band_hi}  -> {'no synthetic user tops the leaderboard' if rmax <= band_hi else 'WARNING: exceeds ceiling'}")
        P("      tier histogram:")
        prev_upper = 0
        for upper, name in config.RATING_TIERS:
            cnt = sum(1 for r in rated if prev_upper < r <= upper)
            P(f"        {name:<10} (<= {upper:>5}) : {cnt:,}")
            prev_upper = upper

    # ---- 6. Contests -----------------------------------------------------
    P("\n[6] Contests")
    if counts["contests"]:
        part = conn.execute(
            "SELECT contest_id, COUNT(*) FROM contest_users GROUP BY contest_id"
        ).fetchall()
        sizes = [r[1] for r in part]
        if sizes:
            P(f"      avg / max participants   : {sum(sizes)/len(sizes):.0f} / {max(sizes)}")
        rated_c = _scalar(conn, "SELECT COUNT(*) FROM contests WHERE rated=1")
        P(f"      rated contests           : {rated_c}/{counts['contests']}")
        multi = _scalar(conn,
                        "SELECT COUNT(*) FROM (SELECT user_id FROM contest_users "
                        "GROUP BY user_id HAVING COUNT(*)>1)")
        P(f"      users in >1 contest      : {multi:,}")

    # ---- 7. Integrity (hard checks) -------------------------------------
    P("\n[7] Integrity checks")

    def check(label, sql, expect_zero=True):
        n = _scalar(conn, sql)
        ok = (n == 0) if expect_zero else (n is not None)
        P(f"      [{'PASS' if ok else 'FAIL'}] {label}: {n}")
        if not ok:
            failures.append(label)
        return n

    check("submissions with unknown user",
          "SELECT COUNT(*) FROM submissions s LEFT JOIN users u ON u.id=s.user_id WHERE u.id IS NULL")
    check("submissions before account creation",
          "SELECT COUNT(*) FROM submissions s JOIN users u ON u.id=s.user_id "
          "WHERE s.date < u.join_date")
    check("submissions after the data freeze",
          f"SELECT COUNT(*) FROM submissions WHERE date > '{config.NOW.strftime('%Y-%m-%d %H:%M:%S')}'")
    check("problem_solved with unknown user",
          "SELECT COUNT(*) FROM problem_solved ps LEFT JOIN users u ON u.id=ps.user_id WHERE u.id IS NULL")
    check("problem_solved with unknown problem",
          "SELECT COUNT(*) FROM problem_solved ps LEFT JOIN problems p ON p.id=ps.problem_id WHERE p.id IS NULL")
    check("solved problems without a correct submission",
          "SELECT COUNT(*) FROM problem_solved ps WHERE NOT EXISTS "
          "(SELECT 1 FROM submissions s WHERE s.user_id=ps.user_id AND s.problem_id=ps.problem_id "
          "AND s.contest_id IS NULL AND s.correct=1)")
    check("users.problems_solved != count(problem_solved)",
          "SELECT COUNT(*) FROM users u WHERE u.problems_solved <> "
          "(SELECT COUNT(*) FROM problem_solved ps WHERE ps.user_id=u.id)")
    check("users.total_points != sum(point_value of solved)",
          "SELECT COUNT(*) FROM users u WHERE u.total_points <> COALESCE("
          "(SELECT SUM(p.point_value) FROM problem_solved ps JOIN problems p ON p.id=ps.problem_id "
          "WHERE ps.user_id=u.id),0)")
    check("users.contests_completed != count(contest_users)",
          "SELECT COUNT(*) FROM users u WHERE u.contests_completed <> "
          "(SELECT COUNT(*) FROM contest_users cu WHERE cu.user_id=u.id)")
    check("contest_solved with unknown contest problem",
          "SELECT COUNT(*) FROM contest_solved cs LEFT JOIN contest_problems cp "
          "ON cp.contest_id=cs.contest_id AND cp.problem_id=cs.problem_id WHERE cp.problem_id IS NULL")
    check("contest_problems referencing unknown contest",
          "SELECT COUNT(*) FROM contest_problems cp LEFT JOIN contests c "
          "ON c.id=cp.contest_id WHERE c.id IS NULL")
    check("contest_users referencing unknown contest",
          "SELECT COUNT(*) FROM contest_users cu LEFT JOIN contests c "
          "ON c.id=cu.contest_id WHERE c.id IS NULL")
    check("contest_users referencing unknown user",
          "SELECT COUNT(*) FROM contest_users cu LEFT JOIN users u "
          "ON u.id=cu.user_id WHERE u.id IS NULL")
    check("contest submissions referencing unknown contest",
          "SELECT COUNT(*) FROM submissions s WHERE s.contest_id IS NOT NULL AND NOT EXISTS "
          "(SELECT 1 FROM contests c WHERE c.id=s.contest_id)")
    check("rating_updates with unknown user",
          "SELECT COUNT(*) FROM rating_updates r LEFT JOIN users u ON u.id=r.user_id WHERE u.id IS NULL")
    check("live rating != last rating_update",
          "SELECT COUNT(*) FROM users u WHERE u.rating IS NOT NULL AND u.rating <> "
          "(SELECT r.rating FROM rating_updates r WHERE r.user_id=u.id ORDER BY r.date DESC, r.id DESC LIMIT 1)")
    check(f"rated users outside band [{band_lo},{band_hi}]",
          f"SELECT COUNT(*) FROM users WHERE rating IS NOT NULL "
          f"AND (rating < {band_lo} OR rating > {band_hi})")
    check("rating_updates outside the rated band",
          f"SELECT COUNT(*) FROM rating_updates WHERE rating < {band_lo} OR rating > {band_hi}")
    check("rated user without any rated-contest participation",
          "SELECT COUNT(*) FROM users u WHERE u.rating IS NOT NULL AND NOT EXISTS "
          "(SELECT 1 FROM rating_updates r WHERE r.user_id=u.id)")
    check("duplicate (user,problem) in problem_solved",
          "SELECT COUNT(*) FROM (SELECT user_id,problem_id FROM problem_solved "
          "GROUP BY user_id,problem_id HAVING COUNT(*)>1)")

    P("\n" + "=" * 72)
    if failures:
        P(f"RESULT: {len(failures)} integrity check(s) FAILED: {failures}")
    else:
        P("RESULT: all integrity checks PASSED")
    P("=" * 72)
    conn.close()
    return failures


if __name__ == "__main__":
    db = sys.argv[1] if len(sys.argv) > 1 else None
    sys.exit(1 if validate(db) else 0)
