"""TopsOJ synthetic-data generator.

Builds (or tops up) a TopsOJ ``database.db`` to a target of
``config.USER_TARGET`` users with behaviourally-coherent histories.  The
submission volume is, by default, derived dynamically from the live database
(``config.SUBMISSION_TARGET is None`` -> reproduce the existing population's
real submissions-per-user density for the new accounts); set an explicit
``SUBMISSION_TARGET`` / ``--submissions`` to pin an absolute total instead.  See
``README.md`` for the data-model discovery and the modelling rationale; see
``config.py`` for every knob.

The pipeline (each stage streams to SQLite in batches):

  1. schema bootstrap + admin seed
  2. problem catalogue          (latent difficulty + Zipf popularity)
  3. contest calendar           (problem sets, dynamic/static scoring)
  4. user population            (cohorts, lifecycles, latent skill, budgets)
  5. activity simulation        (practice + contest submissions, all derived
                                 rows: problem_solved, contest_solved,
                                 contest_users, rating_updates, bookmarks,
                                 interest)
  6. aggregate finalisation     (total_points, problems_solved,
                                 contests_completed, rating, streaks)
  7. rating-band enforcement    (Phase 6 mid-to-upper target)

Nothing here is run on import; call :func:`run`.
"""

from __future__ import annotations

import bisect
import math
import os
import random
import sqlite3
import sys
from datetime import datetime, timedelta
from itertools import accumulate

# Support both ``python -m synthetic.run`` (package) and direct execution.
if __package__ in (None, ""):  # pragma: no cover - direct-file import bootstrap
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from synthetic import config, schema
    from synthetic.scoring import dynamic_score
else:
    from . import config, schema
    from .scoring import dynamic_score


# ---------------------------------------------------------------------------
# Small numeric helpers
# ---------------------------------------------------------------------------
def sigmoid(x: float) -> float:
    if x < -60:
        return 0.0
    if x > 60:
        return 1.0
    return 1.0 / (1.0 + math.exp(-x))


def clamp(x, lo, hi):
    return lo if x < lo else hi if x > hi else x


def fmt(dt) -> str:
    """Format as the naive-UTC string SQLite's datetime('now') produces."""
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def rating_tier(rating) -> str:
    if rating is None:
        return "Unrated"
    for upper, name in config.RATING_TIERS:
        if rating <= upper:
            return name
    return config.RATING_TIERS[-1][1]


# ---------------------------------------------------------------------------
# Schema-aware batched inserter
# ---------------------------------------------------------------------------
# Single-row schema-aware insert lives in schema.py (shared with the admin seed).
_insert_one = schema.insert_row


class SchemaInserter:
    """Batched inserter that adapts to the *actual* table schema.

    The generator describes each row as a ``{column: value}`` dict.  The INSERT
    is resolved against the live table (``schema.plan_insert``) so it writes only
    columns that exist, fills any unknown NOT-NULL column with a safe default,
    and lets the database supply defaults for columns the caller omits.  One
    generator therefore works against whatever ``database.db`` schema is present
    -- extra migrated columns and differing defaults are handled automatically."""

    def __init__(self, conn, table, candidate_cols, batch, conflict=None):
        self.cols, self.fill = schema.plan_insert(conn, table, candidate_cols)
        verb = "INSERT" if not conflict else f"INSERT OR {conflict}"
        quoted = ", ".join(f'"{c}"' for c in self.cols)
        placeholders = ", ".join("?" for _ in self.cols)
        self.sql = f'{verb} INTO "{table}" ({quoted}) VALUES ({placeholders})'
        self.conn = conn
        self.batch = batch
        self.buf: list = []
        self.total = 0

    def add(self, row: dict) -> None:
        # row.get(c, fill): a supplied None (e.g. contest_id) is kept as NULL;
        # a column absent from the row falls back to the type-safe default.
        self.buf.append(tuple(row.get(c, self.fill[c]) for c in self.cols))
        if len(self.buf) >= self.batch:
            self.flush()

    def flush(self) -> None:
        if self.buf:
            self.conn.executemany(self.sql, self.buf)
            self.total += len(self.buf)
            self.buf.clear()



# ---------------------------------------------------------------------------
# Name / identifier generation
# ---------------------------------------------------------------------------
_ADJ = [
    "swift", "lunar", "crimson", "quantum", "azure", "golden", "silent", "cosmic",
    "rapid", "stellar", "frozen", "amber", "violet", "noble", "mystic", "turbo",
    "hyper", "prime", "vivid", "lucid", "brave", "clever", "fuzzy", "sleek",
    "epic", "neon", "iron", "shadow", "solar", "polar", "rogue", "zen", "blitz",
    "echo", "pixel", "vortex", "delta", "sigma", "omega", "nova", "apex", "flux",
]
_NOUN = [
    "fox", "matrix", "raven", "comet", "tiger", "falcon", "cipher", "vertex",
    "proof", "lemma", "theorem", "prime", "vector", "tensor", "kernel", "graph",
    "node", "byte", "quark", "photon", "atlas", "phoenix", "dragon", "otter",
    "wolf", "hawk", "lynx", "panda", "koala", "badger", "mathlete", "solver",
    "wizard", "ninja", "samurai", "ranger", "pilot", "scholar", "ace", "sage",
]
_PREFIX = ["", "", "", "the", "mr", "dr", "lil", "big", "real", "pro", "xX", "team"]
_LEET = {"a": "4", "e": "3", "i": "1", "o": "0", "s": "5", "t": "7"}


class NameFactory:
    def __init__(self, rng: random.Random):
        self.rng = rng
        self.used_names: set = set()
        self.used_emails: set = set()
        self.domains = ["gmail.com", "outlook.com", "topsoj.org", "proton.me",
                        "yahoo.com", "icloud.com", "hotmail.com", "edu.org"]

    def _candidate(self) -> str:
        r = self.rng
        style = r.random()
        adj, noun = r.choice(_ADJ), r.choice(_NOUN)
        if style < 0.30:
            base = f"{adj}{noun}"
        elif style < 0.55:
            base = f"{adj}_{noun}"
        elif style < 0.75:
            base = f"{r.choice(_PREFIX)}{noun}{r.randint(1, 999)}"
        elif style < 0.90:
            base = "".join(_LEET.get(c, c) for c in f"{adj}{noun}")
        else:
            base = f"{noun}{r.choice(['','_'])}{r.randint(2000, 2012)}"
        base = base.strip("_")[:16] or noun
        if r.random() < 0.45:
            base = f"{base}{r.randint(1, 99)}"
        return base[:20]

    def username(self) -> str:
        for _ in range(40):
            name = self._candidate()
            if name and name.lower() not in self.used_names:
                self.used_names.add(name.lower())
                return name
        # Deterministic fallback guarantees uniqueness.
        i = len(self.used_names)
        while True:
            name = f"user{i}"[:20]
            if name.lower() not in self.used_names:
                self.used_names.add(name.lower())
                return name
            i += 1

    def email(self, username: str, idx: int) -> str:
        local = "".join(c for c in username.lower() if c.isalnum() or c in "._")[:24]
        if not local:
            local = f"u{idx}"
        email = f"{local}{idx}@{self.rng.choice(self.domains)}"
        # idx is unique, so collisions are effectively impossible, but guard anyway.
        while email in self.used_emails:
            email = f"{local}{idx}_{self.rng.randint(0, 9999)}@{self.rng.choice(self.domains)}"
        self.used_emails.add(email)
        return email


# ---------------------------------------------------------------------------
# Answer / flag synthesis
# ---------------------------------------------------------------------------
def make_answer(rng: random.Random, is_mcq: bool) -> str:
    """The correct answer string stored as a problem's flag."""
    if is_mcq:
        return rng.choice("ABCDE")
    return str(rng.randint(0, 999))  # AIME-style integer answer


def make_wrong_answer(rng: random.Random, correct: str, is_mcq: bool) -> str:
    """A plausible *incorrect* submission near the right answer."""
    if is_mcq:
        return rng.choice([c for c in "ABCDE" if c != correct])
    try:
        n = int(correct)
    except ValueError:
        return correct + str(rng.randint(0, 9))
    # Off-by-small, transposition or order-of-magnitude slips dominate real WAs.
    delta = rng.choice([-1, 1, -2, 2, -3, 3, -10, 10, -5, 5, n // 2 or 1])
    cand = n + delta
    return str(clamp(cand, 0, 9999))


# ---------------------------------------------------------------------------
# Phase 3a: problem catalogue
# ---------------------------------------------------------------------------
def build_problems(rng: random.Random):
    """Return parallel arrays describing the practice-problem catalogue.

    Each problem carries a latent difficulty (on the user-rating scale) so skill
    matching is coherent, a Zipf popularity weight (steep power law), a derived
    point value and a category.
    """
    n = config.N_PRACTICE_PROBLEMS
    ids, names, ratings, pops, points, cats, mcqs, flags = ([] for _ in range(8))

    # Popularity: assign each problem a Zipf rank then shuffle so popularity is
    # (mostly) independent of difficulty -- iconic problems span all levels.
    ranks = list(range(1, n + 1))
    rng.shuffle(ranks)

    name_templates = [
        "{cat} Challenge {n}", "The {adj} {topic}", "{topic} of {place}",
        "Counting {things}", "{adj} Sequences {n}", "Mystery of the {topic}",
        "{cat} Sprint {n}", "Olympiad {topic} {n}", "{adj} {topic} Puzzle",
    ]
    adj_w = ["Hidden", "Golden", "Recursive", "Twisted", "Infinite", "Modular",
             "Symmetric", "Convex", "Prime", "Harmonic", "Vanishing", "Cyclic"]
    topic_w = ["Triangle", "Polynomial", "Lattice", "Circle", "Sum", "Tower",
               "Sequence", "Divisor", "Walk", "Coloring", "Tiling", "Function"]
    things_w = ["Paths", "Subsets", "Necklaces", "Handshakes", "Lattice Points",
                "Permutations", "Colorings", "Tournaments"]
    place_w = ["Hanoi", "Pascal", "Fermat", "Euler", "Catalan", "Gauss"]

    for i in range(n):
        pid = f"prob{i:05d}"
        rating = int(clamp(rng.gauss(config.PROBLEM_RATING_MEAN, config.PROBLEM_RATING_SD),
                           config.RATING_MIN - 100, config.RATING_MAX + 200))
        pop = 1.0 / (ranks[i] ** config.PROBLEM_POPULARITY_ZIPF)
        # Point value grows with difficulty (1..30), AMC/AIME flavoured.
        pv = int(clamp(round((rating - 700) / 95.0), 1, 30))
        cat = rng.choices(config.PROBLEM_CATEGORIES, weights=config.CATEGORY_WEIGHTS)[0]
        is_mcq = rng.random() < config.MCQ_PROBLEM_FRACTION
        flag = make_answer(rng, is_mcq)
        tmpl = rng.choice(name_templates)
        name = tmpl.format(cat=cat, adj=rng.choice(adj_w), topic=rng.choice(topic_w),
                           things=rng.choice(things_w), place=rng.choice(place_w),
                           n=rng.randint(1, 99))[:256]
        ids.append(pid)
        names.append(name)
        ratings.append(rating)
        pops.append(pop)
        points.append(pv)
        cats.append(cat)
        mcqs.append(is_mcq)
        flags.append(flag)

    return {
        "ids": ids, "names": names, "ratings": ratings, "pops": pops,
        "points": points, "cats": cats, "mcqs": mcqs, "flags": flags, "n": n,
    }


def write_problems(conn, problems, rng):
    """Insert problems + tags into both databases."""
    prob_ins = SchemaInserter(
        conn, "problems",
        ["id", "name", "point_value", "category", "flag", "draft", "flag_hint",
         "instanced", "contest_problem", "contest_problem_num", "private"],
        config.BATCH_SIZE,
    )
    for i in range(problems["n"]):
        prob_ins.add({
            "id": problems["ids"][i], "name": problems["names"][i],
            "point_value": problems["points"][i], "category": problems["cats"][i],
            "flag": problems["flags"][i], "draft": 0, "flag_hint": "",
            "instanced": 0, "contest_problem": 0, "contest_problem_num": 0,
            "private": 0,
        })
    prob_ins.flush()

    # tags table: one tag per category; problem_tags links them.
    tag_ids = {}
    for cat in config.PROBLEM_CATEGORIES:
        cur = conn.execute("SELECT id FROM tags WHERE name=?", (cat,)).fetchone()
        tag_ids[cat] = cur[0] if cur else _insert_one(conn, "tags", {"name": cat})
    ptag_ins = SchemaInserter(conn, "problem_tags", ["tag_id", "problem_id"],
                              config.BATCH_SIZE)
    for i in range(problems["n"]):
        ptag_ins.add({"tag_id": tag_ids[problems["cats"][i]], "problem_id": problems["ids"][i]})
        # ~30% of problems carry a second, related topic tag.
        if rng.random() < 0.3:
            other = rng.choice(config.PROBLEM_CATEGORIES)
            if other != problems["cats"][i]:
                ptag_ins.add({"tag_id": tag_ids[other], "problem_id": problems["ids"][i]})
    ptag_ins.flush()


def load_existing_problems(conn):
    """Build the problem arrays from an already-populated database so a top-up
    attributes practice submissions to *real* problems (no orphans)."""
    import re
    rows = conn.execute(
        "SELECT id, name, point_value, category, flag FROM problems "
        "WHERE COALESCE(contest_problem,0)=0 AND COALESCE(draft,0)=0 "
        "AND COALESCE(private,0)=0"
    ).fetchall()
    ids, names, ratings, pops, points, cats, mcqs, flags = ([] for _ in range(8))
    ranks = list(range(1, len(rows) + 1))
    random.Random(12345).shuffle(ranks)
    for i, (pid, name, pv, cat, flag) in enumerate(rows):
        pv = int(pv or 1)
        ids.append(pid)
        names.append(name or pid)
        # Invert the point->difficulty mapping used for fresh catalogues.
        ratings.append(int(clamp(700 + pv * 95, config.RATING_MIN - 100, config.RATING_MAX + 200)))
        pops.append(1.0 / (ranks[i] ** config.PROBLEM_POPULARITY_ZIPF))
        points.append(pv)
        cats.append(cat or "Algebra")
        is_mcq = bool(re.fullmatch(r"[A-Ea-e]", str(flag or "").strip()))
        mcqs.append(is_mcq)
        flags.append(flag if flag else make_answer(random.Random(i), is_mcq))
    return {"ids": ids, "names": names, "ratings": ratings, "pops": pops,
            "points": points, "cats": cats, "mcqs": mcqs, "flags": flags,
            "n": len(ids)}


def write_contests(conn, contests):
    """Insert the contest calendar into the ``contests`` table."""
    ins = SchemaInserter(
        conn, "contests",
        ["id", "name", "start", "end", "scoreboard_visible", "duration_seconds",
         "window_time_seconds", "use_window_timer", "default_submission_limit",
         "team_contest", "show_verdict", "private", "style", "rated", "weight"],
        config.BATCH_SIZE,
    )
    for c in contests:
        dur = int((c["end"] - c["start"]).total_seconds())
        ins.add({
            "id": c["id"], "name": c["name"], "start": fmt(c["start"]),
            "end": fmt(c["end"]), "scoreboard_visible": 1, "duration_seconds": dur,
            "window_time_seconds": -1, "use_window_timer": 0,
            "default_submission_limit": -1, "team_contest": 0, "show_verdict": 1,
            "private": 0, "style": "standard", "rated": 1 if c["rated"] else 0,
            "weight": float(c["weight"]),
        })
    ins.flush()


# ---------------------------------------------------------------------------
# Phase 3b: contest calendar
# ---------------------------------------------------------------------------
CONTEST_NAME_WORDS = [
    "TopsOJ Round", "Winter Cup", "Spring Open", "Summer Sprint", "Autumn Clash",
    "Monthly Mock", "Grand Prix", "Invitational", "Rookie Rumble", "Masters Series",
    "Number Theory Night", "Geometry Gala", "Algebra Arena", "Combinatorics Cup",
]


def build_contests(rng: random.Random, existing_ids=frozenset()):
    """Return a chronological list of contest dicts, each with its problem set.

    ``existing_ids`` are contest ids already present in the database; generated
    ids are made unique against them so a top-up never collides with the real
    instance's contests."""
    contests = []
    used_ids = set(existing_ids)

    def uniq(base):
        cid = base
        k = 0
        while cid in used_ids:
            k += 1
            cid = f"{base}-{k}"[:32]
        used_ids.add(cid)
        return cid

    span_days = (config.NOW - config.LAUNCH).days
    # Evenly spaced starts with jitter, beginning a few weeks after launch.
    step = (span_days - 30) / max(config.N_CONTESTS, 1)
    for c in range(config.N_CONTESTS):
        start_day = 21 + step * c + rng.uniform(-4, 4)
        start = config.LAUNCH + timedelta(days=start_day,
                                          hours=rng.choice([14, 16, 18, 19, 20]),
                                          minutes=rng.choice([0, 30]))
        if start >= config.NOW:
            break
        dur_h = rng.uniform(*config.CONTEST_DURATION_HOURS)
        end = min(start + timedelta(hours=dur_h), config.NOW)  # never past the freeze
        rated = rng.random() < config.CONTEST_RATED_FRACTION
        cid = uniq(f"round-{c + 1:03d}")
        name = f"{rng.choice(CONTEST_NAME_WORDS)} {c + 1}"[:256]
        nprob = rng.randint(config.CONTEST_PROBLEMS_MIN, config.CONTEST_PROBLEMS_MAX)
        # Contest difficulty band: a base level plus a ramp across problems.
        base = clamp(rng.gauss(1500, 350), 900, 2600)
        spread = rng.uniform(700, 1500)
        probs = []
        for p in range(nprob):
            frac = p / max(nprob - 1, 1)
            difficulty = int(clamp(base + frac * spread - spread * 0.25,
                                   config.RATING_MIN - 100, config.RATING_MAX + 300))
            dynamic = rng.random() < config.CONTEST_DYNAMIC_FRACTION
            is_mcq = rng.random() < config.MCQ_PROBLEM_FRACTION
            flag = make_answer(rng, is_mcq)
            cat = rng.choices(config.PROBLEM_CATEGORIES, weights=config.CATEGORY_WEIGHTS)[0]
            if dynamic:
                smin, smax, susers = (config.DYNAMIC_SCORE_MIN, config.DYNAMIC_SCORE_MAX,
                                      config.DYNAMIC_SCORE_USERS)
                point_value = smax  # decays as solves accrue; finalised later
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
# Phase 4: user population
# ---------------------------------------------------------------------------
def assign_cohorts(n_users: int, rng: random.Random):
    counts = {}
    assigned = 0
    for i, name in enumerate(config.COHORT_ORDER):
        if i == len(config.COHORT_ORDER) - 1:
            counts[name] = n_users - assigned
        else:
            counts[name] = round(config.COHORTS[name]["fraction"] * n_users)
            assigned += counts[name]
    labels = []
    for name in config.COHORT_ORDER:
        labels.extend([name] * counts[name])
    rng.shuffle(labels)
    return labels


def growth_join_date(rng: random.Random):
    """Signup date skewed toward the recent past (accelerating growth)."""
    span = (config.NOW - config.LAUNCH).days - config.MIN_ACCOUNT_AGE_DAYS
    # Beta(2.2, 1.4) leans late -> more recent signups, with early adopters too.
    frac = rng.betavariate(2.2, 1.4)
    return config.LAUNCH + timedelta(days=frac * span,
                                     hours=rng.randint(0, 23),
                                     minutes=rng.randint(0, 59))


def build_users(n_users: int, start_id: int, rng: random.Random, names: NameFactory):
    """Create user records with cohort, lifecycle, latent skill and budgets."""
    labels = assign_cohorts(n_users, rng)
    users = []
    for k in range(n_users):
        cohort = labels[k]
        spec = config.COHORTS[cohort]
        uid = start_id + k
        join = growth_join_date(rng)
        # Active window after signup; clamp to the data freeze.
        win_lo, win_hi = spec["active_days"]
        window_days = rng.uniform(win_lo, win_hi)
        last_active = min(config.NOW, join + timedelta(days=window_days))
        if last_active <= join:
            last_active = min(config.NOW, join + timedelta(days=1))

        # Latent skill drives problem matching + accuracy for everyone, even the
        # unrated.  The *displayed* rating (only set for the rated 40%) is derived
        # later from a user's skill rank within the allowed band, so a very skilled
        # account still can't exceed the band ceiling -- it just sits near its top.
        skill = clamp(rng.gauss(spec["rating_mean"], spec["rating_sd"]),
                      config.RATING_MIN, config.RATING_MAX)

        username = names.username()
        users.append({
            "id": uid, "cohort": cohort, "username": username,
            "email": names.email(username, uid), "join": join,
            "last_active": last_active, "skill": skill,
            "banned": rng.random() < config.BANNED_FRACTION,
            "verified": rng.random() >= config.UNVERIFIED_FRACTION,
            "twofa": rng.random() < config.TWOFA_FRACTION,
            "team_account": rng.random() < config.TEAM_ACCOUNT_FRACTION,
            "zen_onboarded": rng.random() < 0.4,
            # filled during simulation:
            "budget": 0, "practice_budget": 0, "contest_budget": 0,
            "solved": set(), "total_points": 0, "problems_solved": 0,
            "contests": [], "rating": None, "last_sub": None,
        })
    return users


def scale_cohorts_to_density(density, base_density=None):
    """Return (scaled ``COHORTS`` copy, scale factor) for a measured *density*.

    The unscaled cohorts are calibrated for a ~``DEFAULT_SUBMISSION_DENSITY``
    (=100) submissions-per-user platform -- the load-test design point.  When a
    top-up derives a *different* real density from the live data, every cohort's
    submission floor/cap is scaled by ``density / base_density`` so the new
    population is reproduced at the instance's ACTUAL volume while each cohort
    keeps its RELATIVE size.  That preserves the power-law shape
    (casual << regular << active << competitive << legendary) and the derived
    volume's position inside the feasible band, so a low-activity instance
    restores faithfully instead of being forced up to the design floors.  Only
    the activity magnitude is touched; the behavioural knobs (accuracy, contest
    affinity, lifecycle window, rating distribution) are left exactly as-is.
    """
    base = float(base_density or getattr(config, "DEFAULT_SUBMISSION_DENSITY", 100) or 100)
    s = density / base if base else 1.0
    scaled = {}
    for name, spec in config.COHORTS.items():
        new = dict(spec)
        floor = max(1, int(round(spec["floor"] * s)))
        cap = max(floor + 1, int(round(spec["cap"] * s)))
        new["floor"], new["cap"] = floor, cap
        scaled[name] = new
    return scaled, s


def allocate_budgets(users, rng: random.Random, sub_target: int):
    """Distribute ``sub_target`` submissions across users honouring cohort
    floors/caps.

    Each user gets floor + a share of the global "extra" pool drawn with
    cohort-weighted skew, then rounded/clamped with residual reconciliation so
    the totals match ``sub_target`` exactly.
    """
    floors = [config.COHORTS[u["cohort"]]["floor"] for u in users]
    caps = [config.COHORTS[u["cohort"]]["cap"] for u in users]
    base_sum = sum(floors)
    headroom = [caps[i] - floors[i] for i in range(len(users))]
    target_extra = sub_target - base_sum
    if target_extra < 0:
        raise ValueError("SUBMISSION_TARGET below sum of cohort floors; lower floors.")
    if target_extra > sum(headroom):
        raise ValueError("SUBMISSION_TARGET above sum of cohort caps; raise caps.")

    weights = []
    for u in users:
        w = config.COHORTS[u["cohort"]]["budget_weight"] * rng.expovariate(1.0)
        weights.append(w)
    wsum = sum(weights) or 1.0
    extras = [target_extra * w / wsum for w in weights]
    extras = [int(clamp(round(e), 0, headroom[i])) for i, e in enumerate(extras)]

    # Reconcile rounding/clamping drift to hit target_extra exactly.
    diff = target_extra - sum(extras)
    order = sorted(range(len(users)), key=lambda i: headroom[i], reverse=True)
    while diff != 0:
        candidates = ([i for i in order if extras[i] < headroom[i]]
                      if diff > 0 else [i for i in order if extras[i] > 0])
        for i in candidates:
            if diff == 0:
                break
            extras[i] += 1 if diff > 0 else -1
            diff += -1 if diff > 0 else 1

    for i, u in enumerate(users):
        u["budget"] = floors[i] + extras[i]
        cfrac = config.COHORTS[u["cohort"]]["contest_frac"]
        u["contest_budget"] = int(round(u["budget"] * cfrac))
        u["practice_budget"] = u["budget"] - u["contest_budget"]


# ---------------------------------------------------------------------------
# Phase 5: activity simulation
# ---------------------------------------------------------------------------
SKILL_SCALE = 350.0     # gaussian width of a user's "comfort zone" for matching
AC_SCALE = 230.0        # logistic width mapping skill margin -> solve odds


class ProblemSampler:
    """Skill-matched, popularity-weighted problem sampler with per-ability cache."""

    def __init__(self, problems):
        self.problems = problems
        self.n = problems["n"]
        self.ratings = problems["ratings"]
        self.pops = problems["pops"]
        self._cache = {}

    def _cum(self, bucket):
        hit = self._cache.get(bucket)
        if hit is None:
            w = [self.pops[i] * math.exp(-0.5 * ((bucket - self.ratings[i]) / SKILL_SCALE) ** 2)
                 for i in range(self.n)]
            cum = list(accumulate(w))
            hit = (cum, cum[-1])
            self._cache[bucket] = hit
        return hit

    def repertoire(self, skill, k, rng):
        """Sample up to ``k`` distinct problem indices matched to ``skill``."""
        k = min(k, self.n)
        bucket = int(round(skill / 50.0)) * 50
        cum, total = self._cum(bucket)
        picks = []
        seen = set()
        attempts = 0
        cap = k * 4 + 30
        while len(picks) < k and attempts < cap:
            r = rng.random() * total
            idx = bisect.bisect_left(cum, r)
            if idx >= self.n:
                idx = self.n - 1
            if idx not in seen:
                seen.add(idx)
                picks.append(idx)
            attempts += 1
        return picks


def solve_outcome(skill, difficulty, cohort, rng):
    """Decide (eventually_solved, n_attempts) for one attempted problem."""
    spec = config.COHORTS[cohort]
    lo, hi = spec["solve_rate"]
    margin = skill - difficulty
    p_solve = lo + (hi - lo) * sigmoid(margin / AC_SCALE)
    solved = rng.random() < p_solve
    if solved:
        clean_p = clamp(sigmoid(margin / 300.0) * 0.9 + config.CLEAN_SOLVE_BASE_P * 0.3,
                        0.12, 0.92)
        if rng.random() < clean_p:
            attempts = 1
        else:
            attempts = 2
            while attempts < config.MAX_ATTEMPTS_BEFORE_AC and rng.random() < 0.45:
                attempts += 1
    else:
        attempts = 1
        while attempts < config.MAX_FAILED_ATTEMPTS and rng.random() < 0.5:
            attempts += 1
    return solved, attempts


def session_days(user, n_days, rng):
    """Pick ``n_days`` active calendar days within the user's window.

    Days are drawn from a Beta envelope (engagement peaks mid-lifecycle) so the
    same days recur across chains -> bursty, clustered activity.
    """
    lo = user["join"]
    hi = user["last_active"]
    total = max((hi - lo).total_seconds() / 86400.0, 1.0)
    n_days = max(1, min(n_days, int(total) + 1))
    days = set()
    # Burstiness: fewer distinct days than chains -> clustering.
    for _ in range(n_days):
        frac = rng.betavariate(2.0, 2.2)
        days.add(int(frac * total))
    return sorted(days), lo, total


def chain_timestamps(day_offset, base_lo, n_attempts, rng, span_days):
    """Timestamps for an attempt chain: a sitting, sometimes with return visits."""
    start = base_lo + timedelta(days=day_offset,
                                hours=rng.randint(8, 23),
                                minutes=rng.randint(0, 59),
                                seconds=rng.randint(0, 59))
    if start > config.NOW:           # never emit past the data freeze
        start = config.NOW
    times = [start]
    t = start
    for _ in range(n_attempts - 1):
        if rng.random() < 0.12:  # return to the problem later (hours..days)
            t = t + timedelta(hours=rng.uniform(*config.RETURN_VISIT_HOURS))
        else:
            t = t + timedelta(minutes=rng.uniform(*config.ATTEMPT_GAP_MINUTES))
        if t > config.NOW:
            t = config.NOW
        times.append(t)
    return times


def simulate_practice(user, problems, sampler, sub_ins, solved_ins, rng,
                      solve_cap=float("inf"), points_cap=float("inf")):
    """Generate exactly ``user['practice_budget']`` practice submissions.

    ``solve_cap`` / ``points_cap`` bound the user's distinct solved problems and
    total points so they stay off the points/solves leaderboards; once a cap is
    reached the user stops *crediting* new solves and the remaining budget is
    spent on non-crediting re-submissions/attempts (exact count preserved)."""
    budget = user["practice_budget"]
    if budget <= 0:
        return
    skill = user["skill"]
    cohort = user["cohort"]

    # Repertoire generous enough to absorb the budget without forced revisits.
    approx_chain = 1.6
    rep_k = int(budget / approx_chain) + 6
    repertoire = sampler.repertoire(skill, rep_k, rng)
    if not repertoire:  # degenerate fallback (tiny catalogue)
        repertoire = [rng.randrange(problems["n"]) for _ in range(min(budget, 8))]
    # Distinct active days: fewer than chains => realistic bursts.
    n_days = max(1, int(len(repertoire) * (1.0 - config.SESSIONS_BURSTINESS) + 1))
    days, base_lo, total_days = session_days(user, n_days, rng)

    def emit(ridx, attempts, ac_reached):
        pid = problems["ids"][ridx]
        is_mcq = problems["mcqs"][ridx]
        correct_ans = problems["flags"][ridx]
        day = rng.choice(days)
        times = chain_timestamps(day, base_lo, attempts, rng, total_days)
        for j in range(attempts):
            correct = 1 if (ac_reached and j == attempts - 1) else 0
            submitted = correct_ans if correct else make_wrong_answer(rng, correct_ans, is_mcq)
            ts = times[j]
            mobile = 1 if rng.random() < config.MOBILE_FRACTION else 0
            sub_ins.add({"date": fmt(ts), "user_id": user["id"], "problem_id": pid,
                         "contest_id": None, "correct": correct, "submitted": submitted,
                         "point_gained": 0, "graded": 0, "mobile": mobile, "zen": 0})
            if user["last_sub"] is None or ts > user["last_sub"]:
                user["last_sub"] = ts
        if ac_reached and pid not in user["solved"]:
            user["solved"].add(pid)
            ac_time = times[-1]
            solved_ins.add({"user_id": user["id"], "problem_id": pid})
            user["total_points"] += problems["points"][ridx]
            user["problems_solved"] += 1
            if user.get("last_ac") is None or ac_time > user["last_ac"]:
                user["last_ac"] = ac_time

    remaining = budget
    for ridx in repertoire:
        if remaining <= 0:
            break
        solved, attempts = solve_outcome(skill, problems["ratings"][ridx], cohort, rng)
        # Leaderboard caps: stop crediting solves once the user hits the count
        # cap; downgrade a points-breaching solve to a (non-crediting) attempt.
        if solved:
            if user["problems_solved"] >= solve_cap:
                solved = False
            elif user["total_points"] + problems["points"][ridx] > points_cap:
                solved = False
        attempts = min(attempts, remaining)  # truncate to honour exact budget
        emit(ridx, attempts, solved and attempts >= 1)
        remaining -= attempts

    # Safety valve for extreme budgets that outrun the repertoire: keep grinding
    # repertoire problems (re-solving favourites with correct=1, or another doomed
    # attempt on an unsolved one) until the exact budget is met.  Always able to
    # fill, even for a user who has solved nothing.
    while remaining > 0:
        ridx = rng.choice(repertoire)
        pid = problems["ids"][ridx]
        already = pid in user["solved"]
        emit(ridx, 1, ac_reached=already)
        remaining -= 1


def simulate_contests(user, contests_by_id, joined, sub_ins, csolved_ins, rng,
                      contest_part):
    """Generate up to ``user['contest_budget']`` contest submissions.

    ``contest_part`` accumulates per-contest participation so dynamic scores and
    contest_users rows can be finalised after all users are simulated.  Returns
    the number of contest submissions actually emitted (the rest spills back to
    practice by the caller).
    """
    budget = user["contest_budget"]
    if budget <= 0 or not joined:
        return 0
    skill = user["skill"]
    cohort = user["cohort"]
    # A user can take part in at most `budget` contests (>=1 submission each).
    joined = list(joined)
    if len(joined) > budget:
        joined = rng.sample(joined, budget)
    m = len(joined)
    # 1 submission floor per joined contest, remaining distributed by size.
    per = [1] * m
    extra = budget - m  # >= 0 because m <= budget
    if extra > 0:
        weights = [len(contests_by_id[cid]["problems"]) for cid in joined]
        wsum = sum(weights) or 1
        add = [int(extra * w / wsum) for w in weights]
        for i in range(m):
            per[i] += add[i]
        rem = extra - sum(add)
        i = 0
        while rem > 0:
            per[i % m] += 1
            rem -= 1
            i += 1
    # Invariant: sum(per) == budget exactly.
    emitted = 0
    for cid, sub_budget in zip(joined, per):
        contest = contests_by_id[cid]
        cstart, cend = contest["start"], contest["end"]
        win_s = (cend - cstart).total_seconds()
        # Attempt problems easiest-first (sorted by difficulty).
        order = sorted(range(len(contest["problems"])),
                       key=lambda p: contest["problems"][p]["difficulty"])
        remaining = sub_budget
        last_ac_time = None
        solves = []
        for pidx in order:
            if remaining <= 0:
                break
            prob = contest["problems"][pidx]
            solved, attempts = solve_outcome(skill, prob["difficulty"], cohort, rng)
            attempts = min(attempts, remaining)
            # Timestamps strictly inside the contest window.
            base = cstart + timedelta(seconds=rng.uniform(0, max(win_s - 60, 1)))
            t = base
            ac_reached = solved
            for j in range(attempts):
                is_last = (j == attempts - 1)
                correct = 1 if (ac_reached and is_last) else 0
                submitted = (prob["flag"] if correct
                             else make_wrong_answer(rng, prob["flag"], prob["is_mcq"]))
                ts = min(t, cend)
                sub_ins.add({"date": fmt(ts), "user_id": user["id"],
                             "problem_id": prob["pid"], "contest_id": cid,
                             "correct": correct, "submitted": submitted,
                             "point_gained": 0, "graded": 0,
                             "mobile": 1 if rng.random() < config.MOBILE_FRACTION else 0,
                             "zen": 0})
                if user["last_sub"] is None or ts > user["last_sub"]:
                    user["last_sub"] = ts
                t = t + timedelta(seconds=rng.uniform(30, max(win_s / 6, 60)))
            if ac_reached:
                ac_time = min(base + timedelta(seconds=attempts * 30), cend)
                csolved_ins.add({"contest_id": cid, "user_id": user["id"],
                                 "problem_id": prob["pid"]})
                solves.append((pidx, ac_time))
                prob["solvers"] += 1
                if last_ac_time is None or ac_time > last_ac_time:
                    last_ac_time = ac_time
                if user["last_ac"] is None or ac_time > user["last_ac"]:
                    user["last_ac"] = ac_time
            remaining -= attempts
            emitted += (attempts)
        # Record participation for later finalisation.
        contest_part.setdefault(cid, []).append({
            "user_id": user["id"], "solves": solves, "lastAC": last_ac_time,
            "made_submission": True,
        })
        user["contests"].append(cid)
    return emitted


# ---------------------------------------------------------------------------
# Rating progression
# ---------------------------------------------------------------------------
def resolve_leaderboard_caps(conn):
    """Return ``(points_cap, solved_cap, derived)`` -- the maximum total_points
    and problems_solved any synthetic user may reach.

    Equals ``0.9 * real-seed-maximum`` (derived from existing users when topping
    up an instance) or ``0.9 * REF_MAX_*`` on a fresh build, so synthetic
    accounts stay strictly below the real top of the points / solves
    leaderboards.  Disabled (returns +inf) when ``CAP_LEADERBOARDS`` is off."""
    if not getattr(config, "CAP_LEADERBOARDS", True):
        return float("inf"), float("inf"), False
    row = conn.execute(
        "SELECT MAX(total_points), MAX(problems_solved) FROM users"
    ).fetchone()
    derived = bool(row and row[0] and row[1])
    if derived:
        ref_points, ref_solved = int(row[0]), int(row[1])
    else:
        ref_points, ref_solved = config.REF_MAX_POINTS, config.REF_MAX_SOLVED
    f = config.RATED_BAND_MAX_FACTOR
    return int(f * ref_points), int(f * ref_solved), derived


def resolve_rating_band(conn):
    """Return ``(band_lo, band_hi, ref_min, ref_max, derived)`` for the rated
    population.

    The band is ``[0.8*min_rating, 0.9*max_rating]`` where ``min_rating`` /
    ``max_rating`` are the REAL seed users' rating extremes when topping up an
    existing instance, falling back to the configured reference values on a
    fresh build.  The ``0.9*max`` ceiling guarantees no synthetic account can
    reach the top of the real rating leaderboard."""
    row = conn.execute(
        "SELECT MIN(rating), MAX(rating) FROM users WHERE rating IS NOT NULL"
    ).fetchone()
    derived = bool(row and row[0] is not None and row[1] is not None and row[0] != row[1])
    if derived:
        ref_min, ref_max = int(row[0]), int(row[1])
    else:
        ref_min, ref_max = config.REF_MIN_RATING, config.REF_MAX_RATING
    band_lo = int(round(config.RATED_BAND_MIN_FACTOR * ref_min))
    band_hi = int(round(config.RATED_BAND_MAX_FACTOR * ref_max))
    if band_hi <= band_lo:                      # pathological refs -> safe spread
        band_lo, band_hi = int(0.8 * config.REF_MIN_RATING), int(0.9 * config.REF_MAX_RATING)
    return band_lo, band_hi, ref_min, ref_max, derived


def assign_ratings(users, contests_by_id, band_lo, band_hi, target_rated_n,
                   rng, rating_ins):
    """Make exactly ``target_rated_n`` users rated, the rest unrated (NULL).

    Eligibility = entered >=1 rated contest.  The most engaged eligible users
    are chosen (so rated accounts are the active ones), and each gets a final
    rating placed by its *skill rank* within ``[band_lo, band_hi]`` -- stronger
    users sit higher in the band but none can exceed ``band_hi`` (= 0.9*max), so
    none can top the real leaderboard.  A converging rating_updates history is
    emitted per rated user, every value clamped into the band.

    Returns the number of users actually rated (== target unless too few
    eligible)."""
    for u in users:
        rated = sorted((cid for cid in set(u["contests"]) if contests_by_id[cid]["rated"]),
                       key=lambda cid: contests_by_id[cid]["start"])
        u["_rated_contests"] = rated
        u["rating"] = None

    cohort_rank = {name: i for i, name in enumerate(config.COHORT_ORDER)}
    eligible = [u for u in users if u["_rated_contests"]]
    # Most engaged first: cohort tier, then #rated contests, then skill.
    eligible.sort(key=lambda u: (cohort_rank[u["cohort"]], len(u["_rated_contests"]), u["skill"]),
                  reverse=True)
    chosen = eligible[:target_rated_n]

    if chosen:
        skills = [u["skill"] for u in chosen]
        smin, smax = min(skills), max(skills)
        srange = (smax - smin) or 1.0
        span = band_hi - band_lo
        start_clamped = clamp(config.RATING_START, band_lo, band_hi)
        for u in chosen:
            # Map latent skill linearly onto the band (+ small noise) so the
            # rated population mirrors the cohort skill pyramid -- more
            # lower-rated users, fewer near the ceiling -- while staying within
            # [band_lo, band_hi].
            pos = clamp((u["skill"] - smin) / srange + rng.gauss(0, 0.04), 0.0, 1.0)
            target = int(clamp(round(band_lo + span * pos), band_lo, band_hi))
            u["rating"] = target

            # Converging history, every update kept inside the band.
            rc = u["_rated_contests"]
            k = len(rc)
            prev = start_clamped
            snapshots = u.setdefault("rating_snapshots", {})
            for j, cid in enumerate(rc, start=1):
                frac = j / k
                ideal = start_clamped + (target - start_clamped) * (frac ** 0.85)
                noise = rng.gauss(0, max(55 * (1 - frac), 10))
                new_rating = int(clamp(ideal + noise, band_lo, band_hi))
                if j == k:
                    new_rating = target          # land exactly on the live rating
                snapshots[cid] = int(prev) if j > 1 else None
                rating_ins.add({"user_id": u["id"], "contest_id": cid,
                                "rating": new_rating,
                                "date": fmt(contests_by_id[cid]["end"])})
                prev = new_rating
    return len(chosen)


# ---------------------------------------------------------------------------
# Engagement extras
# ---------------------------------------------------------------------------
def generate_extras(users, problems, rng, bookmark_ins, interest_ins):
    """Bookmarks + recommender 'interest' rows for engaged users."""
    for u in users:
        if u["cohort"] == "casual" and rng.random() > 0.15:
            continue
        if rng.random() < config.BOOKMARK_USER_FRACTION and u["solved"]:
            pool = list(u["solved"])
            k = min(len(pool), rng.randint(*config.BOOKMARKS_PER_USER))
            for pid in rng.sample(pool, k):
                bookmark_ins.add({"uid": u["id"], "pid": pid})
        if rng.random() < config.INTEREST_USER_FRACTION:
            k = rng.randint(*config.INTEREST_ROWS_PER_USER)
            reps = sampler_sample(problems, u["skill"], k, rng)
            for ridx in reps:
                pid = problems["ids"][ridx]
                interest = round(rng.uniform(0.1, 1.0), 4)
                interest_ins.add({"uid": u["id"], "pid": pid, "interest": interest})


def sampler_sample(problems, skill, k, rng):
    """Lightweight skill-matched sample (used only for the small interest set)."""
    n = problems["n"]
    idxs = rng.sample(range(n), min(k * 3, n))
    scored = sorted(idxs, key=lambda i: abs(problems["ratings"][i] - skill))
    return scored[:k]


# ---------------------------------------------------------------------------
# Finalisation: contest_users, contest_problems, user aggregates
# ---------------------------------------------------------------------------
def finalize_contests(conn, users_by_id, contests, contest_part):
    """Compute final dynamic scores, write contest_problems + contest_users."""
    # contest_problems rows (with finalised point values).
    cp_ins = SchemaInserter(
        conn, "contest_problems",
        ["contest_id", "problem_id", "name", "point_value", "category", "flag",
         "draft", "score_min", "score_max", "score_users", "flag_hint",
         "instanced", "submission_limit", "file_submit"],
        config.BATCH_SIZE,
    )
    cu_ins = SchemaInserter(
        conn, "contest_users",
        ["contest_id", "user_id", "lastAC", "hidden", "end_time", "submitted",
         "points", "rating", "admin"],
        config.BATCH_SIZE, conflict="IGNORE",
    )

    for contest in contests:
        cid = contest["id"]
        # Finalise each problem's point value from its solver count.
        final_points = {}
        for prob in contest["problems"]:
            if prob["dynamic"]:
                fp = dynamic_score(prob["score_min"], prob["score_max"],
                                   prob["score_users"], prob["solvers"])
            else:
                fp = prob["point_value"]
            final_points[prob["pid"]] = fp
            cp_ins.add({
                "contest_id": cid, "problem_id": prob["pid"], "name": prob["name"],
                "point_value": fp, "category": prob["category"], "flag": prob["flag"],
                "draft": 0, "score_min": prob["score_min"], "score_max": prob["score_max"],
                "score_users": prob["score_users"], "flag_hint": "", "instanced": 0,
                "submission_limit": -1, "file_submit": 0,
            })
        # contest_users rows from recorded participation.
        for part in contest_part.get(cid, []):
            uid = part["user_id"]
            pts = sum(final_points[contest["problems"][pidx]["pid"]]
                      for pidx, _ in part["solves"])
            lastac = fmt(part["lastAC"]) if part["lastAC"] else None
            user = users_by_id[uid]
            snap = user.get("rating_snapshots", {}).get(cid)
            cu_ins.add({
                "contest_id": cid, "user_id": uid, "lastAC": lastac, "hidden": 0,
                "end_time": fmt(contest["end"]),
                "submitted": 1 if part["made_submission"] else 0,
                "points": float(pts), "rating": snap, "admin": 0,
            })
    cp_ins.flush()
    cu_ins.flush()


def write_users(conn, users):
    """Insert finalised user rows."""
    ins = SchemaInserter(
        conn, "users",
        ["id", "username", "password", "email", "join_date", "banned", "verified",
         "twofa", "api", "total_points", "contests_completed", "problems_solved",
         "team_account", "show_global_tags", "timed_mode", "streak", "rating",
         "admin", "profile_customize", "zen_onboarding_complete",
         "api_key_create_date", "streak_last_date", "streak_restores",
         "streak_restore_month"],
        config.BATCH_SIZE,
    )
    pw = users["_pw_hash"]
    for u in users["list"]:
        contests_completed = len(set(u["contests"]))
        # Streak: a small recent streak for users active near the freeze.
        last_ac = u.get("last_ac")
        if last_ac and (config.NOW - last_ac).days <= 3:
            streak = max(1, min(400, u["problems_solved"] // 5 + 1))
            streak_last = last_ac.strftime("%Y-%m-%d")
        elif last_ac:
            streak = 0
            streak_last = last_ac.strftime("%Y-%m-%d")
        else:
            streak = 0
            streak_last = None
        restore_month = (last_ac.strftime("%Y-%m") if last_ac else None)
        ins.add({
            "id": u["id"], "username": u["username"], "password": pw,
            "email": u["email"], "join_date": fmt(u["join"]),
            "banned": 1 if u["banned"] else 0, "verified": 1 if u["verified"] else 0,
            "twofa": 1 if u["twofa"] else 0, "api": None,
            "total_points": u["total_points"], "contests_completed": contests_completed,
            "problems_solved": u["problems_solved"],
            "team_account": 1 if u["team_account"] else 0, "show_global_tags": 1,
            "timed_mode": 0, "streak": streak, "rating": u["rating"], "admin": 0,
            "profile_customize": 1048575,
            "zen_onboarding_complete": 1 if u["zen_onboarded"] else 0,
            "api_key_create_date": fmt(u["join"]), "streak_last_date": streak_last,
            "streak_restores": 2, "streak_restore_month": restore_month,
        })
    ins.flush()


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------
def _tune_for_bulk_load(conn):
    """Crash-safe bulk-load tuning.

    WAL + synchronous=NORMAL never corrupts the database on a process crash or
    power loss (unlike journal_mode=MEMORY / synchronous=OFF, which leave no
    on-disk journal to roll back an interrupted load), while a large page cache
    and in-memory temp store keep the 1M-row load fast.  busy_timeout lets the
    load wait for the app's locks instead of failing instantly with "database is
    locked"."""
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA busy_timeout=60000")
    conn.execute("PRAGMA temp_store=MEMORY")
    conn.execute("PRAGMA cache_size=-200000")


def _restore_pragmas(conn):
    """Leave the file in the app's expected state and fold the WAL back in."""
    conn.execute("PRAGMA synchronous=NORMAL")
    try:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    except Exception:
        pass


def _targets_met(db_path):
    """Read-only check: is the database already at/above the configured targets?

    Used to skip the backup + the whole load on a no-op re-run.  Never writes
    (a missing table or file just means 'not met')."""
    if not (os.path.exists(db_path) and os.path.getsize(db_path) > 0):
        return False
    conn = sqlite3.connect(db_path)
    try:
        u = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        s = conn.execute("SELECT COUNT(*) FROM submissions").fetchone()[0]
    except sqlite3.DatabaseError:
        return False
    finally:
        conn.close()
    # SUBMISSION_TARGET is None in dynamic mode (volume derived from live data),
    # so the user headcount alone decides whether there is anything left to do.
    if config.SUBMISSION_TARGET is None:
        return u >= config.USER_TARGET
    return u >= config.USER_TARGET or s >= config.SUBMISSION_TARGET


def _backup_db(path, log):
    """Take a consistent online snapshot of ``path`` to ``path.bak-<ts>``.

    Uses SQLite's backup API so the copy is transactionally consistent and folds
    in any WAL content -- safe even if the app is reading.  No-op when the file
    is missing or empty."""
    if not (os.path.exists(path) and os.path.getsize(path) > 0):
        return None
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup_dir = os.path.join(os.path.dirname(os.path.abspath(path)),
                              "backups", "synthetic")
    os.makedirs(backup_dir, mode=0o700, exist_ok=True)
    bak = os.path.join(backup_dir, f"{os.path.basename(path)}.bak-{ts}")
    src = sqlite3.connect(path)
    dst = sqlite3.connect(bak)
    try:
        with dst:
            src.backup(dst)
    finally:
        dst.close()
        src.close()
    os.chmod(bak, 0o600)
    log(f"[backup] {path} -> {bak} ({os.path.getsize(bak):,} bytes)")
    return bak


def run(db_path=None, problem_db_path=None, seed=None, verbose=True,
        require_live_refs=False, backup=True):
    """Generate the synthetic dataset.  Returns a stats dict.

    The whole data load runs in a single, crash-safe transaction: on any error
    it is rolled back, leaving the database exactly as it was found.

    ``require_live_refs``: when topping up a non-empty database, raise instead of
    silently falling back to the config reference values if the rating band /
    leaderboard caps cannot be derived from the existing (live) users.
    ``backup``: snapshot the existing database(s) to ``*.bak-<timestamp>`` before
    touching them (default on)."""
    db_path = db_path or config.DATABASE_PATH
    problem_db_path = problem_db_path or config.PROBLEM_DATABASE_PATH
    rng = random.Random(seed if seed is not None else config.RANDOM_SEED)

    def log(*a):
        if verbose:
            print(*a, flush=True)

    # Skip everything (including the backup) when there's nothing to add.
    if _targets_met(db_path):
        log("[plan] targets already met; nothing to do.")
        return {"users_added": 0, "submissions_added": 0,
                "db_path": os.path.abspath(db_path)}

    # Back up the live database(s) up-front -- BEFORE any schema change -- so the
    # run is always recoverable.
    if backup:
        _backup_db(db_path, log)
        _backup_db(problem_db_path, log)

    # Password hash (one pbkdf2, reused for all rows).
    from werkzeug.security import generate_password_hash
    import secrets
    synth_password = os.environ.get("TOPSOJ_SYNTH_PASSWORD") or secrets.token_urlsafe(32)
    pw_hash = generate_password_hash(synth_password)

    conn = sqlite3.connect(db_path)
    pconn = sqlite3.connect(problem_db_path)
    saved_cohorts = config.COHORTS  # restored in finally (dynamic mode rescales)
    try:
        _tune_for_bulk_load(conn)
        schema.ensure_schema(conn)
        schema.ensure_admin(conn, pw_hash)
        schema.ensure_problem_db(pconn)

        # --- how much to generate (additive top-up) -----------------------
        existing_users = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        existing_subs = conn.execute("SELECT COUNT(*) FROM submissions").fetchone()[0]
        max_uid = conn.execute("SELECT COALESCE(MAX(id), 0) FROM users").fetchone()[0]
        n_users = max(0, config.USER_TARGET - existing_users)
        log(f"[plan] existing users={existing_users} submissions={existing_subs}")

        # How many submissions to give the new accounts.  In dynamic mode
        # (SUBMISSION_TARGET is None) we do NOT hard-code a number we cannot know
        # ahead of time -- we measure the live population's real average
        # submissions-per-user (the SQL COUNTs above) and reproduce that density
        # for the new users, so the restored activity matches whatever the
        # instance actually looks like.  We then rescale the cohort activity
        # ranges to that same density (scale_cohorts_to_density) so the derived
        # volume sits naturally inside the feasible band and every cohort keeps
        # its relative size -- a low-activity instance restores faithfully rather
        # than being forced up to the design floors.  An explicit
        # SUBMISSION_TARGET (or --submissions) instead pins an absolute total and
        # keeps the original design cohorts + strict floor/cap guard.
        dynamic_subs = config.SUBMISSION_TARGET is None
        if dynamic_subs:
            if existing_users > 0 and existing_subs > 0:
                density = existing_subs / existing_users
                dsrc = "live data"
            else:
                density = float(config.DEFAULT_SUBMISSION_DENSITY)
                dsrc = "config.DEFAULT_SUBMISSION_DENSITY (empty platform)"
            sub_target = int(round(n_users * density))
            log(f"[plan] dynamic submission volume from {dsrc}: "
                f"density={density:.1f}/user -> ~{sub_target} new submissions")
            config.COHORTS, dens_scale = scale_cohorts_to_density(density)
            if abs(dens_scale - 1.0) > 0.01:
                log(f"[plan] scaled cohort activity ranges x{dens_scale:.2f} to "
                    f"match live density (population shape preserved)")
        else:
            sub_target = max(0, config.SUBMISSION_TARGET - existing_subs)
        log(f"[plan] generating users={n_users} submissions~={sub_target}")
        if n_users == 0 or sub_target == 0:
            log("[plan] targets already met; nothing to do.")
            conn.commit()
            return {"users_added": 0, "submissions_added": 0,
                    "db_path": os.path.abspath(db_path)}

        # --- reference band + leaderboard caps, derived from the LIVE users --
        # Computed before any synthetic row is inserted, so MIN/MAX see only the
        # real seed population.  These bound synthetic ratings/points/solves
        # below the real top so no synthetic account tops any leaderboard.
        points_cap, solved_cap, caps_derived = resolve_leaderboard_caps(conn)
        band_lo, band_hi, ref_min, ref_max, band_derived = resolve_rating_band(conn)
        first_synth_id = max_uid + 1
        real_seed = existing_users > 1  # more than just the seeded admin
        caps_on = bool(getattr(config, "CAP_LEADERBOARDS", True))
        caps_ok = (not caps_on) or caps_derived
        if real_seed:
            if not (band_derived and caps_ok):
                msg = ("could not derive rating band / leaderboard caps from the "
                       "live users (no rated users and/or zero points present)")
                if require_live_refs:
                    raise RuntimeError(
                        msg + "; refusing to fall back to config REF_* values "
                        "(require_live_refs=True)")
                log("WARNING:", msg, "-- falling back to config REF_* defaults")
            log(f"[refs] from live data: rating min/max [{ref_min},{ref_max}] "
                f"(derived={band_derived}); leaderboard caps derived={caps_derived}")
        cap_str = ("disabled" if not caps_on
                   else f"<= {points_cap} points / {solved_cap} solved")
        log(f"[refs] synthetic rating band [{band_lo}, {band_hi}]; caps {cap_str}; "
            f"first synthetic id = {first_synth_id}")

        names = NameFactory(rng)
        # Reserve existing usernames/emails to avoid collisions on top-up.
        for row in conn.execute("SELECT username, email FROM users"):
            if row[0]:
                names.used_names.add(row[0].lower())
            if row[1]:
                names.used_emails.add(row[1])

        stats = _generate(conn, pconn, rng, log, pw_hash, n_users, sub_target,
                          max_uid, names, points_cap, solved_cap, band_lo, band_hi,
                          ref_min, ref_max, band_derived, caps_derived, first_synth_id,
                          verbose, clamp_target=dynamic_subs)
        conn.commit()
        _restore_pragmas(conn)
        conn.commit()
        stats["db_path"] = os.path.abspath(db_path)
        log("[done]", stats)
        return stats
    except BaseException:
        try:
            conn.rollback()
            log("[error] rolled back; database left unchanged")
        except Exception:  # pragma: no cover - best effort after rollback itself fails
            pass
        raise
    finally:
        config.COHORTS = saved_cohorts  # undo any dynamic-density rescale
        conn.close()
        pconn.close()


def _generate(conn, pconn, rng, log, pw_hash, n_users, sub_target, max_uid, names,
              points_cap, solved_cap, band_lo, band_hi, ref_min, ref_max,
              band_derived, caps_derived, first_synth_id, verbose,
              clamp_target=False):
    """Heavy generation stages (run inside run()'s transaction).

    ``clamp_target`` is set in dynamic mode.  The cohorts have already been
    rescaled to the measured density, so the derived volume normally lands well
    inside the feasible band; this just clamps away any residual rounding drift
    (rather than raising) so the run is always allocatable."""

    # --- catalogue + calendar -------------------------------------------------
    # Seed a fresh catalogue + calendar only when the platform is empty; against
    # a populated database, attribute new activity to the EXISTING problems and
    # skip fabricating contests (so nothing dangles).
    have_problems = conn.execute("SELECT COUNT(*) FROM problems").fetchone()[0]
    seed_fresh = have_problems == 0
    log(f"[1/6] building problem catalogue (fresh={seed_fresh}) ...")
    if seed_fresh:
        problems = build_problems(rng)
        write_problems(conn, problems, rng)
        # Mirror published problems into the keyword search database.
        kw_ins = SchemaInserter(pconn, "problems", ["problem_id", "keyword"],
                                config.BATCH_SIZE, conflict="IGNORE")
        for i in range(problems["n"]):
            for tok in problems["names"][i].lower().split():
                kw_ins.add({"problem_id": problems["ids"][i], "keyword": tok})
            kw_ins.add({"problem_id": problems["ids"][i],
                        "keyword": problems["cats"][i].lower()})
        kw_ins.flush()
        pconn.commit()
    else:
        problems = load_existing_problems(conn)
        if problems["n"] == 0:  # populated DB but no usable practice problems
            log("        no usable practice problems found; seeding a fresh catalogue")
            problems = build_problems(rng)
            write_problems(conn, problems, rng)
            seed_fresh = True
    log(f"        {problems['n']} practice problems")

    # Always generate a synthetic contest calendar (ids made unique against any
    # existing contests) so users can participate and the 40%-rated target holds
    # on a top-up too -- the calendar's problems live in contest_problems, so it
    # references nothing real.
    log("[2/6] building contest calendar ...")
    existing_cids = {r[0] for r in conn.execute("SELECT id FROM contests")}
    contests = build_contests(rng, existing_ids=existing_cids)
    write_contests(conn, contests)
    contests_by_id = {c["id"]: c for c in contests}
    log(f"        {len(contests)} contests")

    # --- users ---------------------------------------------------------------
    log("[3/6] creating users ...")
    user_list = build_users(n_users, max_uid + 1, rng, names)
    if clamp_target:
        # Cohorts were already rescaled to the measured density, so the derived
        # volume lands inside the band; this clamps away residual rounding drift
        # (and reports it) rather than letting allocate_budgets raise.
        floor_sum = sum(config.COHORTS[u["cohort"]]["floor"] for u in user_list)
        cap_sum = sum(config.COHORTS[u["cohort"]]["cap"] for u in user_list)
        eff_target = int(clamp(sub_target, floor_sum, cap_sum))
        if eff_target != sub_target:
            log(f"        derived volume {sub_target} clamped to cohort-feasible "
                f"[{floor_sum}, {cap_sum}] -> {eff_target} submissions")
        sub_target = eff_target
    allocate_budgets(user_list, rng, sub_target)
    users_by_id = {u["id"]: u for u in user_list}
    for u in user_list:
        u.setdefault("last_ac", None)

    # Pre-assign each user's joined contests (within their active window).
    for u in user_list:
        jp = config.CONTEST_JOIN_PROB[u["cohort"]]
        joined = []
        for c in contests:
            if c["start"] < u["join"] or c["start"] > u["last_active"]:
                continue
            if rng.random() < jp:
                joined.append(c["id"])
        u["_joined"] = joined

    # --- activity simulation --------------------------------------------------
    log("[4/6] simulating submissions (this is the heavy stage) ...")
    sub_ins = SchemaInserter(
        conn, "submissions",
        ["date", "user_id", "problem_id", "contest_id", "correct", "submitted",
         "point_gained", "graded", "mobile", "zen"],
        config.BATCH_SIZE,
    )
    solved_ins = SchemaInserter(conn, "problem_solved", ["user_id", "problem_id"],
                                config.BATCH_SIZE, conflict="IGNORE")
    csolved_ins = SchemaInserter(conn, "contest_solved",
                                 ["contest_id", "user_id", "problem_id"],
                                 config.BATCH_SIZE, conflict="IGNORE")
    sampler = ProblemSampler(problems)
    contest_part: dict = {}

    done = 0
    for u in user_list:
        # Contests first; spill any unused contest budget back to practice so
        # the per-user total stays exact.
        emitted = simulate_contests(u, contests_by_id, u["_joined"],
                                    sub_ins, csolved_ins, rng, contest_part)
        leftover = u["contest_budget"] - emitted
        if leftover > 0:
            u["practice_budget"] += leftover
        # simulate_contests never exceeds contest_budget.
        simulate_practice(u, problems, sampler, sub_ins, solved_ins, rng,
                          solve_cap=solved_cap, points_cap=points_cap)
        done += 1
        _log_generation_progress(verbose, done, n_users, sub_ins, log)
    sub_ins.flush()
    solved_ins.flush()
    csolved_ins.flush()
    log(f"        submissions written: {sub_ins.total}")

    # --- ratings + extras -----------------------------------------------------
    log("[5/6] ratings, contest scoreboards, extras ...")
    rating_ins = SchemaInserter(
        conn, "rating_updates", ["user_id", "contest_id", "rating", "date"],
        config.BATCH_SIZE,
    )
    # Rated population: 40% of generated users get a rating, all inside the
    # [0.8*min, 0.9*max] band (resolved from the live users in run()).
    target_rated_n = int(round(config.RATED_FRACTION * n_users))
    n_rated = assign_ratings(user_list, contests_by_id, band_lo, band_hi,
                             target_rated_n, rng, rating_ins)
    rating_ins.flush()
    log(f"        rating refs ({'derived from real users' if band_derived else 'config default'}): "
        f"min={ref_min} max={ref_max} -> band [{band_lo}, {band_hi}]")
    log(f"        rated users: {n_rated}/{n_users} "
        f"({n_rated / n_users:.1%}, target {config.RATED_FRACTION:.0%}); "
        f"the other {n_users - n_rated} are unrated (NULL)")
    if n_rated < target_rated_n:
        log(f"        note: only {n_rated} users played a rated contest; "
            f"raise CONTEST_JOIN_PROB / rated-contest share to reach the target")

    finalize_contests(conn, users_by_id, contests, contest_part)

    bookmark_ins = SchemaInserter(conn, "bookmarks", ["uid", "pid"], config.BATCH_SIZE)
    interest_ins = SchemaInserter(conn, "interest", ["uid", "pid", "interest"],
                                  config.BATCH_SIZE, conflict="IGNORE")
    generate_extras(user_list, problems, rng, bookmark_ins, interest_ins)
    bookmark_ins.flush()
    interest_ins.flush()

    # --- write users + finalise ----------------------------------------------
    log("[6/6] writing user rows ...")
    write_users(conn, {"list": user_list, "_pw_hash": pw_hash})

    return {
        "users_added": n_users,
        "submissions_added": sub_ins.total,
        "problems": problems["n"],
        "contests": len(contests),
        "rating_updates": rating_ins.total,
        "rated_users": n_rated,
        "rated_fraction": round(n_rated / n_users, 4) if n_users else 0,
        "rating_band": [band_lo, band_hi],
        "leaderboard_caps": {"points": points_cap, "solved": solved_cap},
        "caps_derived_from_live": bool(caps_derived),
        "band_derived_from_live": bool(band_derived),
        "first_synthetic_id": first_synth_id,
    }


def _log_generation_progress(verbose, done, n_users, sub_ins, log):
    if verbose and done % 1000 == 0:
        log(f"        {done}/{n_users} users  "
            f"(submissions buffered/flushed: {sub_ins.total + len(sub_ins.buf)})")


if __name__ == "__main__":  # pragma: no cover - exercised through run()
    run()
