"""Read-only validation / health report for a (synthetic) TopsOJ database.

Run after generation to confirm integrity, authenticity and coherence:

    python -m synthetic.validate            # uses config.DATABASE_PATH
    python -m synthetic.validate path/to/database.db

It NEVER writes -- only SELECTs.  Exit code is non-zero if any hard integrity
check fails, so it can gate a load-test pipeline.

On a top-up / gap-fill (``--synthetic-min-id`` given) the integrity checks gate
only on the rows the generator ADDED: a violation among synthetic users
(id >= synthetic_min_id) FAILS, while a pre-existing violation that lives
entirely in the real seed data (denormalised-counter drift, a submission whose
contest was later deleted, a solve whose backing submission was purged, ...) is
downgraded to an informational ``[WARN]`` -- it is not the generator's doing and
must not gate the run.  On a fresh build (no ``--synthetic-min-id``) every row is
synthetic, so every check gates on the full count.
"""

from __future__ import annotations

import os
import sqlite3
import sys

if __package__ in (None, ""):  # pragma: no cover - direct-file import bootstrap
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


def validate(db_path=None, synthetic_min_id=None):
    """Validate a generated database.

    ``synthetic_min_id``: on a top-up, the first id assigned to synthetic users
    (i.e. one past the pre-existing real max).  When given, the rating-band and
    leaderboard-cap checks scope to synthetic users (id >= it) and the band /
    ceilings are derived from the real seed users (id < it), so legitimately
    higher-rated real users don't trip the checks.  Omit it for a fresh build
    (every user is synthetic and the config reference band applies)."""
    db_path = db_path or config.DATABASE_PATH
    conn = sqlite3.connect(db_path)
    failures = []
    P = print
    # SQL fragment scoping a check to synthetic users only (all users by default).
    syn = f"id >= {int(synthetic_min_id)}" if synthetic_min_id else "1=1"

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

    # ---- Resolve the band / ceilings the synthetic users were held to -------
    f = config.RATED_BAND_MAX_FACTOR
    if synthetic_min_id:
        # Top-up: derive from the real seed users (id < synthetic_min_id).
        rmin = _scalar(conn, f"SELECT MIN(rating) FROM users WHERE rating IS NOT NULL AND id < {int(synthetic_min_id)}")
        rmax = _scalar(conn, f"SELECT MAX(rating) FROM users WHERE rating IS NOT NULL AND id < {int(synthetic_min_id)}")
        real_max_pts = _scalar(conn, f"SELECT MAX(total_points) FROM users WHERE id < {int(synthetic_min_id)}") or config.REF_MAX_POINTS
        real_max_solved = _scalar(conn, f"SELECT MAX(problems_solved) FROM users WHERE id < {int(synthetic_min_id)}") or config.REF_MAX_SOLVED
        ref_min = rmin if rmin is not None else config.REF_MIN_RATING
        ref_max = rmax if rmax is not None else config.REF_MAX_RATING
        scope_note = f"synthetic users (id >= {synthetic_min_id})"
    else:
        ref_min, ref_max = config.REF_MIN_RATING, config.REF_MAX_RATING
        real_max_pts, real_max_solved = config.REF_MAX_POINTS, config.REF_MAX_SOLVED
        scope_note = "all users (fresh-build assumption)"
    band_lo = int(round(config.RATED_BAND_MIN_FACTOR * ref_min))
    band_hi = int(round(f * ref_max))
    pts_ceiling = int(f * real_max_pts)
    solved_ceiling = int(f * real_max_solved)

    # ---- 1b. Leaderboard ceilings ---------------------------------------
    P("\n[1b] Leaderboard ceilings (synthetic users must stay below real top)")
    P(f"      scope                    : {scope_note}")
    syn_max_pts = _scalar(conn, f"SELECT MAX(total_points) FROM users WHERE {syn}") or 0
    syn_max_solved = _scalar(conn, f"SELECT MAX(problems_solved) FROM users WHERE {syn}") or 0
    P(f"      max total_points         : {syn_max_pts:,}  (ceiling {pts_ceiling:,})")
    P(f"      max problems_solved      : {syn_max_solved:,}  (ceiling {solved_ceiling:,})")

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
    # Scope to synthetic users (all users on a fresh build).
    n_scope = _scalar(conn, f"SELECT COUNT(*) FROM users WHERE {syn}") or 1
    rated = [r[0] for r in conn.execute(
        f"SELECT rating FROM users WHERE rating IS NOT NULL AND {syn}").fetchall()]
    P(f"      scope                    : {scope_note}")
    P(f"      rated users              : {len(rated):,} "
      f"({_pct(len(rated), n_scope):.1f}% of scope, target {config.RATED_FRACTION:.0%})")
    P(f"      unrated (NULL) users     : {n_scope - len(rated):,} ({_pct(n_scope - len(rated), n_scope):.1f}% of scope)")
    if rated:
        rmin, rmax = min(rated), max(rated)
        in_band = sum(1 for r in rated if band_lo <= r <= band_hi)
        P(f"      rated band               : [{band_lo}, {band_hi}]  (= [0.8*{ref_min}, 0.9*{ref_max}])")
        P(f"      min / max rating         : {rmin} / {rmax}")
        P(f"      median rating            : {_percentiles(rated,[50])[50]}")
        P(f"      within band              : {_pct(in_band, len(rated)):.1f}% of rated")
        P(f"      ceiling check            : max rating {rmax} {'<=' if rmax <= band_hi else '>'} "
          f"{band_hi}  -> {'no synthetic user tops the leaderboard' if rmax <= band_hi else 'WARNING: exceeds ceiling'}")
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

    # On a top-up / gap-fill (synthetic_min_id given) the generator is only
    # responsible for the rows it ADDED (synthetic users, id >= synthetic_min_id,
    # plus the new activity it credited to existing users).  The pre-existing real
    # seed database may carry its own integrity drift -- denormalised counters
    # that diverged over the platform's life, submissions whose contest was later
    # deleted, solves whose backing submission was purged, a stray row past the
    # freeze.  Those are not the generator's doing and must not gate the run, so a
    # check with a synthetic-scoped variant FAILS only when SYNTHETIC data
    # violates it and otherwise downgrades any pre-existing real-data violation to
    # an informational WARN.  On a fresh build (no synthetic_min_id) every row is
    # synthetic, so the unscoped count gates as before.
    mid = int(synthetic_min_id) if synthetic_min_id else None

    def check(label, sql, syn_sql=None, expect_zero=True):
        n = _scalar(conn, sql)
        if mid is not None and syn_sql is not None and expect_zero:
            n_syn = _scalar(conn, syn_sql)
            ok = (n_syn == 0)
            if ok and n:
                P(f"      [WARN] {label}: 0 synthetic ({n} pre-existing in real seed data)")
            else:
                P(f"      [{'PASS' if ok else 'FAIL'}] {label}: {n_syn} synthetic"
                  + (f" ({n} total)" if n != n_syn else ""))
            if not ok:
                failures.append(label)
            return n_syn
        ok = (n == 0) if expect_zero else (n is not None)
        P(f"      [{'PASS' if ok else 'FAIL'}] {label}: {n}")
        if not ok:
            failures.append(label)
        return n

    check("submissions with unknown user",
          "SELECT COUNT(*) FROM submissions s LEFT JOIN users u ON u.id=s.user_id WHERE u.id IS NULL",
          f"SELECT COUNT(*) FROM submissions s LEFT JOIN users u ON u.id=s.user_id "
          f"WHERE u.id IS NULL AND s.user_id >= {mid}" if mid else None)
    check("submissions before account creation",
          "SELECT COUNT(*) FROM submissions s JOIN users u ON u.id=s.user_id "
          "WHERE s.date < u.join_date",
          f"SELECT COUNT(*) FROM submissions s JOIN users u ON u.id=s.user_id "
          f"WHERE s.date < u.join_date AND s.user_id >= {mid}" if mid else None)
    check("submissions after the data freeze",
          f"SELECT COUNT(*) FROM submissions WHERE date > '{config.NOW.strftime('%Y-%m-%d %H:%M:%S')}'",
          f"SELECT COUNT(*) FROM submissions WHERE date > '{config.NOW.strftime('%Y-%m-%d %H:%M:%S')}'"
          f" AND user_id >= {mid}" if mid else None)
    check("problem_solved with unknown user",
          "SELECT COUNT(*) FROM problem_solved ps LEFT JOIN users u ON u.id=ps.user_id WHERE u.id IS NULL",
          f"SELECT COUNT(*) FROM problem_solved ps LEFT JOIN users u ON u.id=ps.user_id "
          f"WHERE u.id IS NULL AND ps.user_id >= {mid}" if mid else None)
    check("problem_solved with unknown problem",
          "SELECT COUNT(*) FROM problem_solved ps LEFT JOIN problems p ON p.id=ps.problem_id WHERE p.id IS NULL",
          f"SELECT COUNT(*) FROM problem_solved ps LEFT JOIN problems p ON p.id=ps.problem_id "
          f"WHERE p.id IS NULL AND ps.user_id >= {mid}" if mid else None)
    check("solved problems without a correct submission",
          "SELECT COUNT(*) FROM problem_solved ps WHERE NOT EXISTS "
          "(SELECT 1 FROM submissions s WHERE s.user_id=ps.user_id AND s.problem_id=ps.problem_id "
          "AND s.contest_id IS NULL AND s.correct=1)",
          "SELECT COUNT(*) FROM problem_solved ps WHERE NOT EXISTS "
          "(SELECT 1 FROM submissions s WHERE s.user_id=ps.user_id AND s.problem_id=ps.problem_id "
          f"AND s.contest_id IS NULL AND s.correct=1) AND ps.user_id >= {mid}" if mid else None)
    check("users.problems_solved != count(problem_solved)",
          "SELECT COUNT(*) FROM users u WHERE u.problems_solved <> "
          "(SELECT COUNT(*) FROM problem_solved ps WHERE ps.user_id=u.id)",
          "SELECT COUNT(*) FROM users u WHERE u.problems_solved <> "
          f"(SELECT COUNT(*) FROM problem_solved ps WHERE ps.user_id=u.id) AND u.id >= {mid}"
          if mid else None)
    check("users.total_points != sum(point_value of solved)",
          "SELECT COUNT(*) FROM users u WHERE u.total_points <> COALESCE("
          "(SELECT SUM(p.point_value) FROM problem_solved ps JOIN problems p ON p.id=ps.problem_id "
          "WHERE ps.user_id=u.id),0)",
          "SELECT COUNT(*) FROM users u WHERE u.total_points <> COALESCE("
          "(SELECT SUM(p.point_value) FROM problem_solved ps JOIN problems p ON p.id=ps.problem_id "
          f"WHERE ps.user_id=u.id),0) AND u.id >= {mid}" if mid else None)
    check("users.contests_completed != count(contest_users)",
          "SELECT COUNT(*) FROM users u WHERE u.contests_completed <> "
          "(SELECT COUNT(*) FROM contest_users cu WHERE cu.user_id=u.id)",
          "SELECT COUNT(*) FROM users u WHERE u.contests_completed <> "
          f"(SELECT COUNT(*) FROM contest_users cu WHERE cu.user_id=u.id) AND u.id >= {mid}"
          if mid else None)
    check("contest_solved with unknown contest problem",
          "SELECT COUNT(*) FROM contest_solved cs LEFT JOIN contest_problems cp "
          "ON cp.contest_id=cs.contest_id AND cp.problem_id=cs.problem_id WHERE cp.problem_id IS NULL",
          "SELECT COUNT(*) FROM contest_solved cs LEFT JOIN contest_problems cp "
          "ON cp.contest_id=cs.contest_id AND cp.problem_id=cs.problem_id "
          f"WHERE cp.problem_id IS NULL AND cs.user_id >= {mid}" if mid else None)
    check("contest_problems referencing unknown contest",
          "SELECT COUNT(*) FROM contest_problems cp LEFT JOIN contests c "
          "ON c.id=cp.contest_id WHERE c.id IS NULL")
    check("contest_users referencing unknown contest",
          "SELECT COUNT(*) FROM contest_users cu LEFT JOIN contests c "
          "ON c.id=cu.contest_id WHERE c.id IS NULL",
          "SELECT COUNT(*) FROM contest_users cu LEFT JOIN contests c "
          f"ON c.id=cu.contest_id WHERE c.id IS NULL AND cu.user_id >= {mid}" if mid else None)
    check("contest_users referencing unknown user",
          "SELECT COUNT(*) FROM contest_users cu LEFT JOIN users u "
          "ON u.id=cu.user_id WHERE u.id IS NULL",
          "SELECT COUNT(*) FROM contest_users cu LEFT JOIN users u "
          f"ON u.id=cu.user_id WHERE u.id IS NULL AND cu.user_id >= {mid}" if mid else None)
    check("contest submissions referencing unknown contest",
          "SELECT COUNT(*) FROM submissions s WHERE s.contest_id IS NOT NULL AND NOT EXISTS "
          "(SELECT 1 FROM contests c WHERE c.id=s.contest_id)",
          "SELECT COUNT(*) FROM submissions s WHERE s.contest_id IS NOT NULL AND NOT EXISTS "
          f"(SELECT 1 FROM contests c WHERE c.id=s.contest_id) AND s.user_id >= {mid}" if mid else None)
    check("rating_updates with unknown user",
          "SELECT COUNT(*) FROM rating_updates r LEFT JOIN users u ON u.id=r.user_id WHERE u.id IS NULL",
          f"SELECT COUNT(*) FROM rating_updates r LEFT JOIN users u ON u.id=r.user_id "
          f"WHERE u.id IS NULL AND r.user_id >= {mid}" if mid else None)
    check("live rating != last rating_update",
          "SELECT COUNT(*) FROM users u WHERE u.rating IS NOT NULL AND u.rating <> "
          "(SELECT r.rating FROM rating_updates r WHERE r.user_id=u.id ORDER BY r.date DESC, r.id DESC LIMIT 1)",
          "SELECT COUNT(*) FROM users u WHERE u.rating IS NOT NULL AND u.rating <> "
          "(SELECT r.rating FROM rating_updates r WHERE r.user_id=u.id ORDER BY r.date DESC, r.id DESC LIMIT 1)"
          f" AND u.id >= {mid}" if mid else None)
    # Band / leaderboard-cap checks scope to synthetic users (all on a fresh
    # build); real seed users are exempt -- they legitimately sit above the band.
    check(f"synthetic rated users outside band [{band_lo},{band_hi}]",
          f"SELECT COUNT(*) FROM users WHERE {syn} AND rating IS NOT NULL "
          f"AND (rating < {band_lo} OR rating > {band_hi})")
    check("synthetic rating_updates outside the rated band",
          f"SELECT COUNT(*) FROM rating_updates WHERE (rating < {band_lo} OR rating > {band_hi})"
          + (f" AND user_id >= {int(synthetic_min_id)}" if synthetic_min_id else ""))
    check("synthetic rated user without rated-contest participation",
          f"SELECT COUNT(*) FROM users u WHERE {syn.replace('id', 'u.id')} "
          "AND u.rating IS NOT NULL AND NOT EXISTS "
          "(SELECT 1 FROM rating_updates r WHERE r.user_id=u.id)")
    check(f"synthetic users above points ceiling ({pts_ceiling})",
          f"SELECT COUNT(*) FROM users WHERE {syn} AND total_points > {pts_ceiling}")
    check(f"synthetic users above solved ceiling ({solved_ceiling})",
          f"SELECT COUNT(*) FROM users WHERE {syn} AND problems_solved > {solved_ceiling}")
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


def main(argv=None):
    """Validate the CLI-selected database and return a shell exit status."""
    import argparse
    ap = argparse.ArgumentParser(description="Validate a (synthetic) TopsOJ database.")
    ap.add_argument("db", nargs="?", default=None, help="database path")
    ap.add_argument("--synthetic-min-id", type=int, default=None,
                    help="first synthetic user id on a top-up (scopes band/cap checks; "
                         "omit for a fresh build)")
    args = ap.parse_args(argv)
    return 1 if validate(args.db, args.synthetic_min_id) else 0


if __name__ == "__main__":  # pragma: no cover - exercised through main(argv)
    sys.exit(main())
