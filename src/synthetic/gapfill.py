"""Gap-filler for a rolled-back TopsOJ database -- "make it look like nothing
happened".

When a TopsOJ instance is restored from an old snapshot, every row created
after that snapshot is gone: submissions, solves, contests, rating changes,
signups.  The public site then shows a hard cliff -- normal activity up to the
snapshot date, then silence.  This module reconstructs plausible activity for
the window ``[config.GAPFILL_START, config.NOW]`` so the timeline looks
continuous:

  * the SAME existing users keep practising (new submissions + solves, with
    their points / problems-solved / streaks updated) at the platform's REAL
    historical rate -- measured from the data just before the gap, so there is
    no visible drop in the daily-activity graph;
  * existing users take part in the gap-window contests (so scoreboards aren't
    rookie-only) and their ratings keep moving via rated contests;
  * a realistic number of NEW accounts sign up across the gap (held off every
    leaderboard by the same band / points / solves caps as a normal top-up).

It reuses the coherent simulation primitives in ``generate.py`` for BOTH
existing and new users, so the same invariants hold automatically (no orphans,
nothing before signup or past the freeze, ``problem_solved`` /
``total_points`` / ``problems_solved`` / ``contests_completed`` reconcile,
``users.rating`` equals the last ``rating_updates`` row).

It is additive and runs in a single crash-safe transaction (rolls back on any
error).  A prior run is detected (gap-window contests are tagged ``gap-round-*``
and a marker is recorded); re-running without ``--force`` is refused so activity
is not stacked twice.

Run it::

    python migrate.py --yes                # 1. ensure schema is current first
    python -m synthetic.run --gapfill       # 2. fill the gap up to config.NOW
"""

from __future__ import annotations

import os
import random
import sqlite3
import sys
from datetime import datetime, timedelta, timezone

if __package__ in (None, ""):  # pragma: no cover - direct-file import bootstrap
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from synthetic import config, schema, generate
else:
    from . import config, schema, generate

SchemaInserter = generate.SchemaInserter
NameFactory = generate.NameFactory
ProblemSampler = generate.ProblemSampler
fmt = generate.fmt
clamp = generate.clamp
sigmoid = generate.sigmoid

# Per-cohort multiplier on a new user's small gap budget (stronger cohorts stay
# more active) -- keeps new accounts fresh without letting them dominate volume.
_COHORT_BUDGET_MULT = {
    "casual": 0.5, "regular": 1.0, "active": 1.6, "competitive": 2.2, "legendary": 3.0,
}

_MARKER = "synthetic.gapfill"


def _cohort_for_skill(skill):
    """Map a latent skill / rating onto a cohort so the reused simulation
    primitives (solve-rate band, contest affinity, join probability) behave
    sensibly for an existing user we only know a rating for."""
    if skill >= 2300:
        return "legendary"
    if skill >= 2000:
        return "competitive"
    if skill >= 1650:
        return "active"
    if skill >= 1250:
        return "regular"
    return "casual"


def _parse_dt(value):
    """Best-effort parse of a stored join_date into an aware UTC datetime."""
    if not value or str(value).strip() in ("0", ""):
        return None
    s = str(value).strip().replace("T", " ")
    for f in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d"):
        try:
            return datetime.strptime(s[:len(f) + 6 if ".%f" in f else len(s)], f).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    try:
        return datetime.strptime(s[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# Gap-window contest calendar (evenly spaced across the gap)
# ---------------------------------------------------------------------------
def build_gap_contests(rng, gap_start, now, existing_ids):
    """Contests evenly spaced inside ``[gap_start, now]``.

    Mirrors ``generate.build_contests``' per-problem structure so
    ``finalize_contests`` consumes the result unchanged."""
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
            seconds=step * (c + 1) + rng.uniform(-step * 0.15, step * 0.15),
            hours=rng.choice([0, 0, 1, 2]))
        if start >= now:
            continue
        dur_h = rng.uniform(*config.CONTEST_DURATION_HOURS)
        end = min(start + timedelta(hours=dur_h), now)
        rated = rng.random() < config.CONTEST_RATED_FRACTION
        cid = uniq(f"gap-round-{c + 1:03d}")
        name = f"{rng.choice(generate.CONTEST_NAME_WORDS)} {c + 1}"[:256]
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
# Existing-user rating movement from gap rated contests
# ---------------------------------------------------------------------------
def apply_existing_ratings(existing_users, contests_by_id, contest_part_by_user,
                           rng, rating_ins):
    """Move each existing participant's rating through the rated gap contests
    they took part in, in date order.

    A light Elo-style step: performance (fraction of the contest solved)
    vs. a rating-implied expectation; stronger-than-expected gains, weaker
    loses, bounded per contest.  Records a ``rating_updates`` row per rated
    contest and the pre-contest rating snapshot (for the scoreboard), and sets
    the user's final ``rating`` so it equals the last update.  Returns the set
    of user ids whose rating changed."""
    changed = {}
    for u in existing_users:
        rated = sorted((cid for cid in set(u["contests"]) if contests_by_id[cid]["rated"]),
                       key=lambda cid: contests_by_id[cid]["start"])
        if not rated:
            continue
        cur = u["rating"] if u["rating"] is not None else config.RATING_START
        snaps = u.setdefault("rating_snapshots", {})
        for cid in rated:
            contest = contests_by_id[cid]
            nprob = max(len(contest["problems"]), 1)
            part = contest_part_by_user.get((u["id"], cid))
            nsolved = len(part["solves"]) if part else 0
            perf = nsolved / nprob
            expected = sigmoid((cur - contest.get("_field_rating", 1500)) / config.RATING_SCALE)
            delta = int(clamp(round(72 * (perf - expected)), -110, 110))
            snaps[cid] = int(cur)                       # rating at registration
            cur = int(clamp(cur + delta, config.RATING_MIN, config.RATING_MAX))
            rating_ins.add({"user_id": u["id"], "contest_id": cid,
                        "rating": cur, "date": fmt(contest["end"])})
        u["rating"] = cur
        changed[u["id"]] = cur
    return changed


# ---------------------------------------------------------------------------
# Volume / population derivation from live data
# ---------------------------------------------------------------------------
def _derive_rates(conn, gap_start, log):
    """Daily submission rate and daily signup rate measured over the window
    just before the gap (falling back to lifetime averages if that window is
    empty -- e.g. the snapshot ends exactly at the gap start)."""
    win_days = max(int(config.GAPFILL_RATE_WINDOW_DAYS), 1)
    win_lo = (gap_start - timedelta(days=win_days)).strftime("%Y-%m-%d %H:%M:%S")
    win_hi = gap_start.strftime("%Y-%m-%d %H:%M:%S")

    sub_win = conn.execute(
        "SELECT COUNT(*) FROM submissions WHERE date >= ? AND date < ?",
        (win_lo, win_hi)).fetchone()[0]
    sub_rate = sub_win / win_days if sub_win else None
    if not sub_rate:
        total = conn.execute("SELECT COUNT(*) FROM submissions").fetchone()[0]
        span = conn.execute("SELECT MIN(date), MAX(date) FROM submissions").fetchone()
        d = 1
        lo, hi = _parse_dt(span[0]), _parse_dt(span[1])
        if lo and hi and hi > lo:
            d = max((hi - lo).days, 1)
        sub_rate = total / d if total else 0.0
        log("[gapfill] pre-gap window empty; using lifetime avg submission rate")

    join_win = conn.execute(
        "SELECT COUNT(*) FROM users WHERE join_date >= ? AND join_date < ?",
        (win_lo, win_hi)).fetchone()[0]
    join_rate = join_win / win_days if join_win else 0.0

    log(f"[gapfill] measured pre-gap rates: {sub_rate:.0f} subs/day, "
        f"{join_rate:.2f} signups/day (window {win_days}d)")
    return sub_rate, join_rate


def build_existing_users(conn, gap_start, now, hist):
    """Build in-memory simulation dicts for previously-active existing users.

    ``hist`` maps user_id -> historical submission count.  Returns the list of
    accounts that already had >=1 submission (so we never animate a never-active
    account); each carries its real solved-set / points / problems_solved so the
    reused simulation credits only genuinely new work."""
    max_uid = conn.execute("SELECT COALESCE(MAX(id),0) FROM users").fetchone()[0]
    solved_by_user = {}
    for uid, pid in conn.execute("SELECT user_id, problem_id FROM problem_solved"):
        solved_by_user.setdefault(uid, set()).add(pid)

    users = []
    rows = conn.execute(
        "SELECT id, rating, problems_solved, total_points, join_date "
        "FROM users WHERE id<=? AND id<>1 AND COALESCE(banned,0)=0", (max_uid,))
    for uid, rating, psolved, tpoints, join_date in rows:
        if hist.get(uid, 0) <= 0:
            continue   # never active before -> don't fabricate a comeback
        if rating is not None:
            skill = clamp(int(rating), config.RATING_MIN, config.RATING_MAX)
        else:
            skill = clamp(1000 + min(int(psolved or 0), 250) * 3, config.RATING_MIN, 2200)
        join = _parse_dt(join_date) or gap_start
        start = max(gap_start, join)
        if start >= now:
            continue   # joined at/after the freeze -> no room in the window
        users.append({
            "id": uid, "cohort": _cohort_for_skill(skill), "skill": skill,
            "join": start, "last_active": now,
            "rating": int(rating) if rating is not None else None,
            "solved": set(solved_by_user.get(uid, ())),
            "total_points": int(tpoints or 0), "problems_solved": int(psolved or 0),
            "contests": [], "last_sub": None, "last_ac": None,
            "_old_points": int(tpoints or 0), "_old_solved": int(psolved or 0),
            "_existing": True,
            "budget": 0, "practice_budget": 0, "contest_budget": 0,
        })
    return users


def build_gap_new_users(n_users, start_id, rng, names, gap_start, now):
    """New accounts that sign up across the gap window (uniformly, so signups
    cover the whole window, not just the recent end)."""
    users = generate.build_users(n_users, start_id, rng, names)
    span_days = max((now - gap_start).days - config.MIN_ACCOUNT_AGE_DAYS, 1)
    lo, hi = config.GAPFILL_NEW_USER_SUBS
    for u in users:
        frac = rng.random()                      # uniform across the gap
        u["join"] = gap_start + timedelta(days=frac * span_days,
                                          hours=rng.randint(0, 23),
                                          minutes=rng.randint(0, 59))
        u["last_active"] = now
        u.setdefault("last_ac", None)
        u["_existing"] = False
        mult = _COHORT_BUDGET_MULT.get(u["cohort"], 1.0)
        budget = int(clamp(round(rng.randint(lo, hi) * mult), 1, hi * 3))
        cfrac = config.COHORTS[u["cohort"]]["contest_frac"]
        u["budget"] = budget
        u["contest_budget"] = int(round(budget * cfrac))
        u["practice_budget"] = budget - u["contest_budget"]
    return users


def allocate_existing_budgets(existing, hist, total_target, rng):
    """Distribute ``total_target`` practice+contest submissions across existing
    active users, weighted by their historical submission count so the platform
    keeps its shape (heavy users stay heavy).  Bounded per user."""
    if not existing or total_target <= 0:
        return 0
    weights = [max(hist.get(u["id"], 1), 1) for u in existing]
    wsum = float(sum(weights)) or 1.0
    caps = [max(20, int(hist.get(u["id"], 1) * config.GAPFILL_EXISTING_BUDGET_CAP_MULT))
            for u in existing]
    assigned = 0
    for u, w, cap in zip(existing, weights, caps):
        b = int(clamp(round(total_target * w / wsum), 0, cap))
        u["budget"] = b
        assigned += b

    # Rounding each weighted share independently can leave a meaningful hole
    # (especially with many users and a small gap target). Redistribute that
    # remainder deterministically while respecting every per-user cap.
    remaining = max(0, total_target - assigned)
    for index in sorted(range(len(existing)), key=lambda i: weights[i], reverse=True):
        if remaining == 0:
            break
        headroom = caps[index] - existing[index]["budget"]
        add = min(headroom, remaining)
        existing[index]["budget"] += add
        assigned += add
        remaining -= add

    for u in existing:
        b = u["budget"]
        cfrac = config.COHORTS[u["cohort"]]["contest_frac"]
        u["contest_budget"] = int(round(b * cfrac))
        u["practice_budget"] = b - u["contest_budget"]
    return assigned


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------
def _already_ran(conn):
    row = conn.execute(
        "SELECT 1 FROM contests WHERE id LIKE 'gap-round-%' LIMIT 1").fetchone()
    return row is not None


def _update_existing_user(conn, user, rating_changed, changed_ratings):
    """Persist one existing user's simulated deltas; return whether it changed."""
    dp = user["total_points"] - user["_old_points"]
    ds = user["problems_solved"] - user["_old_solved"]
    new_contests = len(set(user["contests"]))
    if not (dp or ds or new_contests or rating_changed):
        return False
    last = user["last_ac"] or user["last_sub"]
    if last is not None:
        streak_last = last.strftime("%Y-%m-%d")
        streak = max(1, min(120, ds // 3 + 1)) if (config.NOW - last).days <= 3 else 0
        conn.execute(
            "UPDATE users SET total_points=total_points+?, problems_solved=problems_solved+?, "
            "contests_completed=contests_completed+?, streak_last_date=?, streak=? WHERE id=?",
            (dp, ds, new_contests, streak_last, streak, user["id"]))
    else:
        conn.execute(
            "UPDATE users SET total_points=total_points+?, problems_solved=problems_solved+?, "
            "contests_completed=contests_completed+? WHERE id=?",
            (dp, ds, new_contests, user["id"]))
    if rating_changed:
        conn.execute("UPDATE users SET rating=? WHERE id=?",
                     (changed_ratings[user["id"]], user["id"]))
    return True


def run_gapfill(db_path=None, problem_db_path=None, seed=None, verbose=True,
                backup=True, force=False, allow_existing_users=False):
    """Reconstruct gap-window activity.  Returns a stats dict.

    Runs in one crash-safe transaction: on any error it rolls back, leaving the
    database exactly as found.  Refuses to run twice unless ``force`` is set."""
    db_path = db_path or config.DATABASE_PATH
    problem_db_path = problem_db_path or config.PROBLEM_DATABASE_PATH
    rng = random.Random(seed if seed is not None else config.RANDOM_SEED + 1)
    gap_start, now = config.GAPFILL_START, config.NOW

    def log(*a):
        if verbose:
            print(*a, flush=True)

    if (now - gap_start).total_seconds() <= 0:
        log("[gapfill] GAPFILL_START is not before NOW; nothing to do.")
        return {"new_users": 0, "submissions_added": 0, "db_path": os.path.abspath(db_path)}

    if backup:
        generate._backup_db(db_path, log)
        generate._backup_db(problem_db_path, log)

    from werkzeug.security import generate_password_hash
    import secrets
    synth_password = os.environ.get("TOPSOJ_SYNTH_PASSWORD") or secrets.token_urlsafe(32)
    pw_hash = generate_password_hash(synth_password)

    conn = sqlite3.connect(db_path)
    pconn = sqlite3.connect(problem_db_path)
    try:
        generate._tune_for_bulk_load(conn)
        schema.ensure_schema(conn)            # also guarantees submissions.zen etc.
        schema.ensure_admin(conn, pw_hash)
        schema.ensure_problem_db(pconn)

        if _already_ran(conn) and not force:
            log("[gapfill] a previous gap-fill is already present "
                "(gap-round-* contests exist); refusing to stack another. "
                "Re-run with --force to override.")
            conn.rollback()
            return {"new_users": 0, "submissions_added": 0, "skipped": True,
                    "db_path": os.path.abspath(db_path)}

        gap_days = max((now - gap_start).days, 1)
        log(f"[gapfill] window {gap_start:%Y-%m-%d} -> {now:%Y-%m-%d} ({gap_days} days)")

        # --- problems -----------------------------------------------------
        have_problems = conn.execute("SELECT COUNT(*) FROM problems").fetchone()[0]
        seeded_fresh = False
        if have_problems:
            problems = generate.load_existing_problems(conn)
            if problems["n"] == 0:
                problems = generate.build_problems(rng)
                generate.write_problems(conn, problems, rng)
                seeded_fresh = True
        else:
            problems = generate.build_problems(rng)
            generate.write_problems(conn, problems, rng)
            seeded_fresh = True
        if seeded_fresh:
            # Mirror the freshly-seeded practice catalogue into the keyword
            # search DB so the new problems are searchable.
            kw_ins = SchemaInserter(pconn, "problems", ["problem_id", "keyword"],
                                    config.BATCH_SIZE, conflict="IGNORE")
            for i in range(problems["n"]):
                for tok in problems["names"][i].lower().split():
                    kw_ins.add({"problem_id": problems["ids"][i], "keyword": tok})
                kw_ins.add({"problem_id": problems["ids"][i],
                            "keyword": problems["cats"][i].lower()})
            kw_ins.flush()
            pconn.commit()
        sampler = ProblemSampler(problems)

        # --- refs from live data (keep NEW users off the leaderboards) ----
        points_cap, solved_cap, _ = generate.resolve_leaderboard_caps(conn)
        band_lo, band_hi, *_ = generate.resolve_rating_band(conn)
        max_uid = conn.execute("SELECT COALESCE(MAX(id),0) FROM users").fetchone()[0]
        first_new_id = max_uid + 1

        # --- target volume from the real pre-gap rate ---------------------
        sub_rate, join_rate = _derive_rates(conn, gap_start, log)
        total_target = int(min(round(sub_rate * gap_days * config.GAPFILL_RATE_FACTOR),
                               config.GAPFILL_MAX_SUBMISSIONS))
        n_new = int(min(round(join_rate * gap_days * config.GAPFILL_SIGNUP_FACTOR),
                        config.GAPFILL_MAX_NEW_USERS))
        log(f"[gapfill] target ~{total_target:,} submissions, {n_new:,} new signups "
            f"(rate factor {config.GAPFILL_RATE_FACTOR})")

        names = NameFactory(rng)
        for r in conn.execute("SELECT username, email FROM users"):
            if r[0]:
                names.used_names.add(r[0].lower())
            if r[1]:
                names.used_emails.add(r[1])

        # --- gap contests -------------------------------------------------
        existing_cids = {r[0] for r in conn.execute("SELECT id FROM contests")}
        contests = build_gap_contests(rng, gap_start, now, existing_cids)
        for c in contests:                          # field strength for rating math
            c["_field_rating"] = int(sum(p["difficulty"] for p in c["problems"])
                                     / max(len(c["problems"]), 1))
        generate.write_contests(conn, contests)
        contests_by_id = {c["id"]: c for c in contests}
        log(f"[gapfill] {len(contests)} gap-window contests")

        # --- populations --------------------------------------------------
        hist = dict(conn.execute("SELECT user_id, COUNT(*) FROM submissions GROUP BY user_id"))
        existing = build_existing_users(conn, gap_start, now, hist) if total_target else []
        if existing and not allow_existing_users:
            raise RuntimeError(
                "Gap-fill would forge activity for existing users. Re-run with "
                "--allow-existing-user-mutation only on an isolated synthetic copy.")
        new_users = build_gap_new_users(n_new, first_new_id, rng, names, gap_start, now)
        new_sub_budget = sum(u["budget"] for u in new_users)
        allocate_existing_budgets(existing, hist, max(0, total_target - new_sub_budget), rng)
        log(f"[gapfill] {len(existing):,} returning existing users, {len(new_users):,} new users")

        sim_users = existing + new_users
        users_by_id = {u["id"]: u for u in sim_users}

        # Contest participation: same join probability as a normal population,
        # so gap contests draw a realistic mix of real users (not rookies only).
        for u in sim_users:
            jp = config.CONTEST_JOIN_PROB[u["cohort"]]
            u["_joined"] = [c["id"] for c in contests
                            if u["join"] <= c["start"] <= u["last_active"]
                            and rng.random() < jp]

        # --- activity simulation (reused, identical to a normal top-up) ---
        sub_ins = SchemaInserter(
            conn, "submissions",
            ["date", "user_id", "problem_id", "contest_id", "correct", "submitted",
             "point_gained", "graded", "mobile", "zen"],
            config.BATCH_SIZE)
        solved_ins = SchemaInserter(conn, "problem_solved", ["user_id", "problem_id"],
                                    config.BATCH_SIZE, conflict="IGNORE")
        csolved_ins = SchemaInserter(conn, "contest_solved",
                                     ["contest_id", "user_id", "problem_id"],
                                     config.BATCH_SIZE, conflict="IGNORE")
        contest_part: dict = {}
        contest_part_by_user: dict = {}

        for u in sim_users:
            emitted = generate.simulate_contests(u, contests_by_id, u["_joined"],
                                                 sub_ins, csolved_ins, rng, contest_part)
            leftover = u["contest_budget"] - emitted
            if leftover > 0:
                u["practice_budget"] += leftover
            # simulate_contests never exceeds contest_budget.
            # Existing users are real -> never capped; new users stay off the boards.
            if u["_existing"]:
                generate.simulate_practice(u, problems, sampler, sub_ins, solved_ins, rng)
            else:
                generate.simulate_practice(u, problems, sampler, sub_ins, solved_ins, rng,
                                           solve_cap=solved_cap, points_cap=points_cap)
        # Index each participation by (user, contest) for the rating step.
        for cid, parts in contest_part.items():
            for p in parts:
                contest_part_by_user[(p["user_id"], cid)] = p
        sub_ins.flush()
        solved_ins.flush()
        csolved_ins.flush()
        log(f"[gapfill] submissions written: {sub_ins.total:,}")

        # --- ratings ------------------------------------------------------
        rating_ins = SchemaInserter(
            conn, "rating_updates", ["user_id", "contest_id", "rating", "date"],
            config.BATCH_SIZE)
        # Existing users move FIRST: their real ratings shift through the rated
        # gap contests, which changes the real min/max the band is derived from.
        changed_ratings = apply_existing_ratings(existing, contests_by_id,
                                                 contest_part_by_user, rng, rating_ins)
        # Re-derive the band from the existing (real) ratings as they will stand
        # AFTER the gap, so new synthetic users are confined to exactly the band
        # the validator computes post-gap (= [0.8*min, 0.9*max] over id < first
        # synthetic id).  Deriving it from the pre-gap ratings let a new user sit
        # above the ceiling once a top existing user lost rating in the gap.
        rows = conn.execute(
            "SELECT id, rating FROM users WHERE rating IS NOT NULL AND id < ?",
            (first_new_id,)).fetchall()
        final_existing = {uid: r for uid, r in rows}     # DB still holds pre-gap values
        final_existing.update(changed_ratings)            # apply this run's movements
        if final_existing:
            rmin, rmax = min(final_existing.values()), max(final_existing.values())
            band_lo = int(round(config.RATED_BAND_MIN_FACTOR * rmin))
            band_hi = int(round(config.RATED_BAND_MAX_FACTOR * rmax))
            if band_hi <= band_lo:                        # pathological -> safe spread
                band_lo = int(0.8 * config.REF_MIN_RATING)
                band_hi = int(0.9 * config.REF_MAX_RATING)
        # New users: band-confined, exactly like a normal top-up.
        target_rated_n = int(round(config.RATED_FRACTION * len(new_users)))
        n_rated_new = generate.assign_ratings(new_users, contests_by_id, band_lo, band_hi,
                                              target_rated_n, rng, rating_ins)
        rating_ins.flush()

        # --- scoreboards --------------------------------------------------
        generate.finalize_contests(conn, users_by_id, contests, contest_part)

        # --- engagement extras for new users ------------------------------
        bookmark_ins = SchemaInserter(conn, "bookmarks", ["uid", "pid"],
                                      config.BATCH_SIZE)
        interest_ins = SchemaInserter(conn, "interest", ["uid", "pid", "interest"],
                                      config.BATCH_SIZE, conflict="IGNORE")
        generate.generate_extras(new_users, problems, rng, bookmark_ins, interest_ins)
        bookmark_ins.flush()
        interest_ins.flush()

        # --- write NEW user rows ------------------------------------------
        generate.write_users(conn, {"list": new_users, "_pw_hash": pw_hash})

        # --- update EXISTING users in place -------------------------------
        existing_touched = 0
        for u in existing:
            rating_changed = u["id"] in changed_ratings
            existing_touched += int(
                _update_existing_user(conn, u, rating_changed, changed_ratings))

        # Marker row so a re-run can be detected even if all contests were pruned.
        conn.execute("INSERT OR IGNORE INTO problem_todo (id, name) VALUES (?, ?)",
                     (_MARKER, f"gapfill {gap_start:%Y-%m-%d}..{now:%Y-%m-%d}"))

        conn.commit()
        generate._restore_pragmas(conn)
        conn.commit()

        stats = {
            "submissions_added": sub_ins.total,
            "returning_existing_users": existing_touched,
            "new_users": len(new_users),
            "gap_contests": len(contests),
            "rated_new_users": n_rated_new,
            "existing_ratings_moved": len(changed_ratings),
            "target_submissions": total_target,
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
        except Exception:  # pragma: no cover - best effort after rollback itself fails
            pass
        raise
    finally:
        conn.close()
        pconn.close()


if __name__ == "__main__":  # pragma: no cover - exercised through run_gapfill()
    run_gapfill()
