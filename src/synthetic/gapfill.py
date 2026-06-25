"""Bounded "recent activity" gap-filler for TopsOJ.

When a TopsOJ instance's activity stalls at some past date (e.g. real or prior
synthetic data stops in February while *today* is June), the public site looks
abandoned: empty recent-activity feeds, stale leaderboards, no fresh contests.
This module injects a **modest** amount of behaviourally-coherent activity into
the window ``[config.GAPFILL_START, config.NOW]`` so the platform looks live
again -- WITHOUT rebuilding the whole dataset (which would bloat the database
and slow the site, exactly what we want to avoid).

It is deliberately light (the defaults add only a few thousand rows) and it is
purely **additive** -- it never rewrites or deletes existing rows:

  1. A small set of NEW accounts that sign up *inside* the gap window, each with
     a full but tiny coherent history (practice + contest submissions, solves,
     ratings) confined to ``[signup, NOW]``.
  2. A handful of NEW contests scheduled inside the gap window.
  3. A sample of EXISTING accounts that "return" with a few recent practice
     submissions (and the matching ``problem_solved`` / points updates for any
     genuinely new solves).

All of this reuses the coherent simulation primitives in ``generate.py`` so the
same invariants hold (no orphans, nothing past the freeze, aggregates
reconcile, synthetic users stay off the leaderboards).  Tune the volume via the
``GAPFILL_*`` knobs in ``config.py``.

Run it::

    python -m synthetic.run --gapfill          # default database.db
    python -m synthetic.run --gapfill --db /path/to/database.db
"""

from __future__ import annotations

import os
import random
import sqlite3
import sys
from datetime import timedelta

if __package__ in (None, ""):
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from synthetic import config, schema, generate
else:
    from . import config, schema, generate

# Reused primitives -- keep the gap-filler behaviourally identical to the main
# generator so its rows are indistinguishable from a normal top-up's.
from_gen = generate
Inserter = generate.Inserter
NameFactory = generate.NameFactory
ProblemSampler = generate.ProblemSampler
fmt = generate.fmt
clamp = generate.clamp


# Per-cohort multiplier on the small gap budget so stronger cohorts stay more
# active than casuals, while the absolute volume stays low.
_COHORT_BUDGET_MULT = {
    "casual": 0.5,
    "regular": 1.0,
    "active": 1.6,
    "competitive": 2.2,
    "legendary": 3.0,
}


# ---------------------------------------------------------------------------
# Gap-window contest calendar
# ---------------------------------------------------------------------------
def build_gap_contests(rng, gap_start, now, existing_ids):
    """A few contests evenly spaced inside ``[gap_start, now]``.

    Mirrors ``generate.build_contests``' per-problem structure exactly so
    ``finalize_contests`` can consume the result unchanged."""
    n = max(0, int(config.GAPFILL_CONTESTS))
    span = (now - gap_start).total_seconds()
    if n == 0 or span <= 0:
        return []

    used = set(existing_ids)

    def uniq(base):
        cid, k = base, 0
        while cid in used:
            k += 1
            cid = f"{base}-{k}"[:32]
        used.add(cid)
        return cid

    step = span / (n + 1)
    contests = []
    for c in range(n):
        start = gap_start + timedelta(
            seconds=step * (c + 1) + rng.uniform(-step * 0.2, step * 0.2),
            hours=rng.choice([0, 0, 1, 2]),
        )
        if start >= now:
            continue
        dur_h = rng.uniform(*config.CONTEST_DURATION_HOURS)
        end = min(start + timedelta(hours=dur_h), now)
        rated = rng.random() < config.CONTEST_RATED_FRACTION
        cid = uniq(f"gap-round-{c + 1:03d}")
        name = f"{rng.choice(generate.CONTEST_NAME_WORDS)} (Spring {c + 1})"[:256]
        nprob = rng.randint(config.CONTEST_PROBLEMS_MIN, config.CONTEST_PROBLEMS_MAX)
        base = clamp(rng.gauss(1500, 350), 900, 2600)
        spread = rng.uniform(700, 1500)
        probs = []
        for p in range(nprob):
            frac = p / max(nprob - 1, 1)
            difficulty = int(clamp(base + frac * spread - spread * 0.25,
                                   config.RATING_MIN - 100, config.RATING_MAX + 300))
            dynamic = rng.random() < config.CONTEST_DYNAMIC_FRACTION
            is_mcq = rng.random() < config.MCQ_PROBLEM_FRACTION
            flag = generate.make_answer(rng, is_mcq)
            cat = rng.choices(config.PROBLEM_CATEGORIES, weights=config.CATEGORY_WEIGHTS)[0]
            if dynamic:
                smin, smax, susers = (config.DYNAMIC_SCORE_MIN, config.DYNAMIC_SCORE_MAX,
                                      config.DYNAMIC_SCORE_USERS)
                point_value = smax
            else:
                smin = smax = susers = -1
                point_value = rng.choice(config.STATIC_SCORE_CHOICES)
            probs.append({
                "pid": f"{cid}_p{p + 1:02d}", "num": p + 1,
                "name": f"Problem {p + 1}", "difficulty": difficulty,
                "dynamic": dynamic, "score_min": smin if dynamic else 0,
                "score_max": smax if dynamic else 0,
                "score_users": susers if dynamic else -1,
                "point_value": point_value, "category": cat, "flag": flag,
                "is_mcq": is_mcq, "solvers": 0,
            })
        contests.append({
            "id": cid, "name": name, "start": start, "end": end, "rated": rated,
            "weight": round(rng.uniform(0.0, 1.0), 2) if rated else 0.0,
            "problems": probs,
        })
    contests.sort(key=lambda c: c["start"])
    return contests


# ---------------------------------------------------------------------------
# New gap-window users
# ---------------------------------------------------------------------------
def build_gap_users(n_users, start_id, rng, names, gap_start, now):
    """Build new users whose entire lifecycle sits inside the gap window."""
    users = generate.build_users(n_users, start_id, rng, names)
    span_days = max((now - gap_start).days - config.MIN_ACCOUNT_AGE_DAYS, 1)
    lo, hi = config.GAPFILL_NEW_USER_SUBS
    for u in users:
        # Signup skewed toward the recent end of the gap so the freshest cohort
        # dominates the "recent activity" feeds.
        frac = rng.betavariate(2.0, 1.5)
        u["join"] = gap_start + timedelta(days=frac * span_days,
                                          hours=rng.randint(0, 23),
                                          minutes=rng.randint(0, 59))
        u["last_active"] = now
        u.setdefault("last_ac", None)

        # Small, cohort-weighted budget.
        mult = _COHORT_BUDGET_MULT.get(u["cohort"], 1.0)
        budget = int(clamp(round(rng.randint(lo, hi) * mult), 1, hi * 3))
        cfrac = config.COHORTS[u["cohort"]]["contest_frac"]
        u["budget"] = budget
        u["contest_budget"] = int(round(budget * cfrac))
        u["practice_budget"] = budget - u["contest_budget"]
    return users


# ---------------------------------------------------------------------------
# Returning existing users
# ---------------------------------------------------------------------------
def _derive_skill(rating, problems_solved):
    if rating is not None:
        return clamp(int(rating), config.RATING_MIN, config.RATING_MAX)
    ps = int(problems_solved or 0)
    return clamp(1000 + min(ps, 200) * 3, config.RATING_MIN, 2200)


def _gap_uniform(rng, gap_start, now):
    span = (now - gap_start).total_seconds()
    frac = rng.betavariate(2.0, 1.5)   # mild skew toward the present
    return gap_start + timedelta(seconds=frac * max(span, 1))


def simulate_returning(conn, row, problems, sampler, sub_ins, solved_ins,
                       rng, gap_start, now):
    """Emit a few recent practice submissions for one existing user.

    Returns ``(delta_points, delta_solved)`` so the caller can reconcile the
    user's aggregates in one UPDATE.  New solves insert ``problem_solved`` and
    a backing correct submission; re-attempts on already-solved problems are
    non-crediting."""
    uid = row["id"]
    skill = _derive_skill(row["rating"], row["problems_solved"])
    budget = rng.randint(*config.GAPFILL_RETURNING_SUBS)
    if budget <= 0 or problems["n"] == 0:
        return 0, 0

    solved = {r[0] for r in conn.execute(
        "SELECT problem_id FROM problem_solved WHERE user_id=?", (uid,))}

    repertoire = sampler.repertoire(skill, budget * 2 + 4, rng)
    if not repertoire:
        return 0, 0

    remaining = budget
    delta_points = delta_solved = 0
    for ridx in repertoire:
        if remaining <= 0:
            break
        pid = problems["ids"][ridx]
        difficulty = problems["ratings"][ridx]
        is_mcq = problems["mcqs"][ridx]
        correct_ans = problems["flags"][ridx]
        already = pid in solved

        solved_now, attempts = generate.solve_outcome(skill, difficulty, "active", rng)
        attempts = min(attempts, remaining)
        if attempts <= 0:
            break

        start = _gap_uniform(rng, gap_start, now)
        times = [start]
        t = start
        for _ in range(attempts - 1):
            t = min(t + timedelta(minutes=rng.uniform(*config.ATTEMPT_GAP_MINUTES)), now)
            times.append(t)

        for j in range(attempts):
            correct = 1 if (solved_now and j == attempts - 1) else 0
            submitted = (correct_ans if correct
                         else generate.make_wrong_answer(rng, correct_ans, is_mcq))
            mobile = 1 if rng.random() < config.MOBILE_FRACTION else 0
            sub_ins.add((fmt(times[j]), uid, pid, None, correct, submitted, 0, 0, mobile, 0))

        if solved_now and not already:
            solved.add(pid)
            solved_ins.add((uid, pid))
            delta_points += int(problems["points"][ridx])
            delta_solved += 1
        remaining -= attempts

    return delta_points, delta_solved


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------
def run_gapfill(db_path=None, problem_db_path=None, seed=None, verbose=True,
                backup=True):
    """Inject a bounded amount of recent activity.  Returns a stats dict.

    Runs in a single crash-safe transaction: on any error it rolls back, so the
    database is left exactly as it was found."""
    db_path = db_path or config.DATABASE_PATH
    problem_db_path = problem_db_path or config.PROBLEM_DATABASE_PATH
    rng = random.Random(seed if seed is not None else config.RANDOM_SEED + 1)
    gap_start, now = config.GAPFILL_START, config.NOW

    def log(*a):
        if verbose:
            print(*a, flush=True)

    if (now - gap_start).total_seconds() <= 0:
        log("[gapfill] GAPFILL_START is not before NOW; nothing to do.")
        return {"new_users": 0, "submissions_added": 0,
                "db_path": os.path.abspath(db_path)}

    if backup:
        generate._backup_db(db_path, log)
        generate._backup_db(problem_db_path, log)

    try:
        from werkzeug.security import generate_password_hash
        pw_hash = generate_password_hash(config.SYNTH_PASSWORD)
    except Exception:
        pw_hash = ("pbkdf2:sha256:150000$XoLKRd3I$2dbdacb6a37de2168298e419c6c"
                   "54e768d242aee475aadf1fa9e6c30aa02997f")

    conn = sqlite3.connect(db_path)
    pconn = sqlite3.connect(problem_db_path)
    try:
        generate._tune_for_bulk_load(conn)
        # Guarantee the current schema first -- this is also what makes the gap
        # window writable on a database that predates submissions.zen etc.
        schema.ensure_schema(conn)
        schema.ensure_admin(conn)
        schema.ensure_problem_db(pconn)

        log(f"[gapfill] window {gap_start:%Y-%m-%d} -> {now:%Y-%m-%d}")

        # --- problems -----------------------------------------------------
        have_problems = conn.execute("SELECT COUNT(*) FROM problems").fetchone()[0]
        if have_problems:
            problems = generate.load_existing_problems(conn)
            if problems["n"] == 0:
                log("[gapfill] no usable practice problems; seeding a small catalogue")
                problems = generate.build_problems(rng)
                generate.write_problems(conn, problems, rng)
        else:
            log("[gapfill] empty problem catalogue; seeding a fresh one")
            problems = generate.build_problems(rng)
            generate.write_problems(conn, problems, rng)
            kw_ins = Inserter(pconn,
                              "INSERT INTO problems (problem_id, keyword) VALUES (?,?)",
                              config.BATCH_SIZE)
            for i in range(problems["n"]):
                for tok in problems["names"][i].lower().split():
                    kw_ins.add((problems["ids"][i], tok))
                kw_ins.add((problems["ids"][i], problems["cats"][i].lower()))
            kw_ins.flush()
            pconn.commit()
        sampler = ProblemSampler(problems)

        # --- refs from live data (keep synthetic users off leaderboards) --
        points_cap, solved_cap, _ = generate.resolve_leaderboard_caps(conn)
        band_lo, band_hi, ref_min, ref_max, band_derived = generate.resolve_rating_band(conn)
        max_uid = conn.execute("SELECT COALESCE(MAX(id),0) FROM users").fetchone()[0]
        first_new_id = max_uid + 1

        names = NameFactory(rng)
        for r in conn.execute("SELECT username, email FROM users"):
            if r[0]:
                names.used_names.add(r[0].lower())
            if r[1]:
                names.used_emails.add(r[1])

        # --- gap contests -------------------------------------------------
        existing_cids = {r[0] for r in conn.execute("SELECT id FROM contests")}
        contests = build_gap_contests(rng, gap_start, now, existing_cids)
        generate.write_contests(conn, contests)
        contests_by_id = {c["id"]: c for c in contests}
        log(f"[gapfill] {len(contests)} gap-window contests")

        # --- new users ----------------------------------------------------
        n_new = max(0, int(config.GAPFILL_NEW_USERS))
        new_users = build_gap_users(n_new, first_new_id, rng, names, gap_start, now)
        users_by_id = {u["id"]: u for u in new_users}
        for u in new_users:
            jp = config.CONTEST_JOIN_PROB[u["cohort"]]
            u["_joined"] = [c["id"] for c in contests
                            if u["join"] <= c["start"] <= u["last_active"]
                            and rng.random() < jp]

        sub_ins = Inserter(
            conn,
            ("INSERT INTO submissions (date, user_id, problem_id, contest_id, correct, "
             "submitted, point_gained, graded, mobile, zen) VALUES (?,?,?,?,?,?,?,?,?,?)"),
            config.BATCH_SIZE,
        )
        solved_ins = Inserter(
            conn,
            "INSERT OR IGNORE INTO problem_solved (user_id, problem_id) VALUES (?,?)",
            config.BATCH_SIZE)
        csolved_ins = Inserter(
            conn,
            "INSERT OR IGNORE INTO contest_solved (contest_id, user_id, problem_id) VALUES (?,?,?)",
            config.BATCH_SIZE)
        contest_part: dict = {}

        for u in new_users:
            emitted = generate.simulate_contests(u, contests_by_id, u["_joined"],
                                                 sub_ins, csolved_ins, rng, contest_part)
            leftover = u["contest_budget"] - emitted
            if leftover > 0:
                u["practice_budget"] += leftover
            elif leftover < 0:
                u["practice_budget"] = max(0, u["practice_budget"] + leftover)
            generate.simulate_practice(u, problems, sampler, sub_ins, solved_ins, rng,
                                       solve_cap=solved_cap, points_cap=points_cap)
        new_user_subs = sub_ins.total + len(sub_ins.buf)
        log(f"[gapfill] {n_new} new users -> {new_user_subs} submissions so far")

        # --- returning existing users ------------------------------------
        returning_subs = 0
        returning_n = 0
        if config.GAPFILL_RETURNING_FRACTION > 0 and max_uid > 1 and problems["n"]:
            eligible = conn.execute(
                "SELECT id, rating, problems_solved FROM users "
                "WHERE id<=? AND id<>1 AND COALESCE(banned,0)=0",
                (max_uid,),
            ).fetchall()
            want = min(int(config.GAPFILL_RETURNING_MAX),
                       int(len(eligible) * config.GAPFILL_RETURNING_FRACTION))
            if want > 0 and eligible:
                chosen = rng.sample(eligible, min(want, len(eligible)))
                before = sub_ins.total + len(sub_ins.buf)
                agg: dict = {}
                for row in chosen:
                    dp, ds = simulate_returning(
                        conn, {"id": row[0], "rating": row[1], "problems_solved": row[2]},
                        problems, sampler, sub_ins, solved_ins, rng, gap_start, now)
                    if dp or ds:
                        cur = agg.get(row[0], (0, 0))
                        agg[row[0]] = (cur[0] + dp, cur[1] + ds)
                sub_ins.flush()
                solved_ins.flush()
                for uid, (dp, ds) in agg.items():
                    conn.execute(
                        "UPDATE users SET total_points=total_points+?, "
                        "problems_solved=problems_solved+? WHERE id=?",
                        (dp, ds, uid))
                returning_subs = (sub_ins.total + len(sub_ins.buf)) - before
                returning_n = len(chosen)
            log(f"[gapfill] {returning_n} returning users -> {returning_subs} submissions")

        sub_ins.flush()
        solved_ins.flush()
        csolved_ins.flush()

        # --- ratings (new users only) + contest scoreboards + extras -----
        rating_ins = Inserter(
            conn,
            "INSERT INTO rating_updates (user_id, contest_id, rating, date) VALUES (?,?,?,?)",
            config.BATCH_SIZE)
        target_rated_n = int(round(config.RATED_FRACTION * n_new))
        n_rated = generate.assign_ratings(new_users, contests_by_id, band_lo, band_hi,
                                          target_rated_n, rng, rating_ins)
        rating_ins.flush()

        generate.finalize_contests(conn, users_by_id, contests, contest_part)

        bookmark_ins = Inserter(conn, "INSERT INTO bookmarks (uid, pid) VALUES (?,?)",
                                config.BATCH_SIZE)
        interest_ins = Inserter(
            conn,
            "INSERT OR IGNORE INTO interest (uid, pid, interest) VALUES (?,?,?)",
            config.BATCH_SIZE)
        generate.generate_extras(new_users, problems, rng, bookmark_ins, interest_ins)
        bookmark_ins.flush()
        interest_ins.flush()

        generate.write_users(conn, {"list": new_users, "_pw_hash": pw_hash})

        conn.commit()
        generate._restore_pragmas(conn)
        conn.commit()

        total_subs = sub_ins.total
        stats = {
            "new_users": n_new,
            "returning_users": returning_n,
            "submissions_added": total_subs,
            "gap_contests": len(contests),
            "rated_new_users": n_rated,
            "rating_band": [band_lo, band_hi],
            "window": [gap_start.strftime("%Y-%m-%d"), now.strftime("%Y-%m-%d")],
            "first_synthetic_id": first_new_id,
            "db_path": os.path.abspath(db_path),
        }
        log("[gapfill][done]", stats)
        return stats
    except BaseException:
        try:
            conn.rollback()
            log("[gapfill][error] rolled back; database left unchanged")
        except Exception:
            pass
        raise
    finally:
        conn.close()
        pconn.close()


if __name__ == "__main__":
    run_gapfill()
