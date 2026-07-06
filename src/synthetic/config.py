"""Tunable parameters for the TopsOJ synthetic-data generator.

Everything that controls the *shape* of the generated population lives here so
the generation logic in ``generate.py`` stays declarative.  The numbers were
chosen by reading the live TopsOJ data model (see ``README.md`` Phase 1) and
encode realistic competitive-math-judge behaviour: a heavy power-law in user
activity, skill-matched problem selection, multi-attempt solving trajectories,
contest-driven activity bursts and a Codeforces-style rating ladder.

All knobs are plain module constants -- override them by importing and mutating
``config`` before calling ``generate.run`` (or just edit the file).
"""

from __future__ import annotations

from datetime import datetime, timezone

# ---------------------------------------------------------------------------
# Top-level targets
# ---------------------------------------------------------------------------
# Final scale we are growing the platform to.  The generator is *additive*: it
# tops an existing database up to these totals, or builds them from scratch on
# a fresh install.
#
# USER_TARGET is the platform's REAL pre-rollback headcount, so a top-up
# restores the instance to the size it was before the database was reverted
# (the common case: the site dropped from ~2,500 users to ~1,400 after a
# snapshot restore, and we want the missing ~1,100 users back with authentic,
# comprehensive histories -- not a shallow row dump).  The generator adds
# exactly ``USER_TARGET - existing_users`` new accounts, so pointing it at a
# live ~1,400-user database brings it back to 2,500.
USER_TARGET = 2_500

# SUBMISSION_TARGET = None  =>  DERIVE THE SUBMISSION VOLUME DYNAMICALLY FROM THE
# LIVE DATABASE (via SQL) rather than hard-coding a number we cannot know ahead
# of time.  On a top-up the generator measures the existing population's real
# average submissions-per-user (SELECT COUNT(*) FROM submissions / COUNT(*) FROM
# users) and gives the new accounts the SAME density, so the restored activity
# matches whatever the instance actually looks like -- exactly like the way the
# rating band and leaderboard caps are already derived from live data.  The
# derived volume is feasibility-clamped into the cohort floor/cap band.
#
# Set this to an int (or pass ``--submissions N``) to instead pin an absolute
# total -- useful for load-testing a far larger instance
# (e.g. ``--users 10043 --submissions 1006809``); the pipeline is unchanged.
SUBMISSION_TARGET = None

# Submissions-per-user density the COHORTS floors/caps below are calibrated for
# (also the design density of the load-test target, 1,006,809 / 10,043 ~=
# 100/user).  Two roles: (1) the fallback density when the platform is empty and
# there is nothing to measure; (2) the baseline for scale_cohorts_to_density --
# in dynamic mode the cohort floors/caps are scaled by
# (measured_density / DEFAULT_SUBMISSION_DENSITY) so the population is rebuilt at
# the instance's real volume with its shape preserved.
DEFAULT_SUBMISSION_DENSITY = 100

# Deterministic output -- same seed => byte-identical database.
RANDOM_SEED = 20260616

# Default database locations (relative to the ``src`` directory, where the live
# app keeps them).  Override on the CLI with --db / --problem-db.
DATABASE_PATH = "database.db"
PROBLEM_DATABASE_PATH = "problemdatabase.db"

# Shared plaintext password for every synthetic account.  Hashed once with
# werkzeug at generation time and reused for all rows (load-test fixtures never
# need distinct credentials, and per-row pbkdf2 would cost minutes for 10k rows).
SYNTH_PASSWORD = "TopsOJ-loadtest!2026"

# ---------------------------------------------------------------------------
# Timeline
# ---------------------------------------------------------------------------
# Platform history window.  Team bios reference 2024-2025 competitions, so the
# public launch is modelled at the start of 2024.  "Now" is the data freeze --
# kept current (today) so generated activity reaches the present day.
LAUNCH = datetime(2024, 1, 1, 0, 0, 0, tzinfo=timezone.utc)
NOW = datetime(2026, 6, 24, 23, 59, 59, tzinfo=timezone.utc)

# Every account must exist for at least this many days before the freeze so it
# has room for a believable (if tiny) activity history.
MIN_ACCOUNT_AGE_DAYS = 2

# ---------------------------------------------------------------------------
# Gap-fill (synthetic.gapfill) -- "make it look like nothing happened"
# ---------------------------------------------------------------------------
# When a database is rolled back to an old snapshot, everything after that date
# is gone and the site looks abandoned.  The gap-filler reconstructs plausible
# activity for the window [GAPFILL_START, NOW] so there is no visible drop:
# the SAME existing users keep practising and competing, ratings keep moving,
# new accounts keep signing up -- all at the platform's REAL historical rate,
# measured from the data just before the gap.
GAPFILL_START = datetime(2026, 2, 1, 0, 0, 0, tzinfo=timezone.utc)

# Volume is derived from the live data: the daily submission rate over the
# GAPFILL_RATE_WINDOW_DAYS just before GAPFILL_START is reproduced across the
# whole gap, scaled by GAPFILL_RATE_FACTOR (1.0 = full real rate -> no visible
# cliff; 0.4 = 40% of it; etc.).  GAPFILL_MAX_SUBMISSIONS is a safety ceiling.
GAPFILL_RATE_FACTOR = 1.0
GAPFILL_RATE_WINDOW_DAYS = 30
GAPFILL_MAX_SUBMISSIONS = 5_000_000

# Organic new signups during the gap, derived from the pre-gap signup rate and
# scaled by GAPFILL_SIGNUP_FACTOR (capped at GAPFILL_MAX_NEW_USERS).  New
# accounts stay off every leaderboard (band/points/solves caps), like a normal
# top-up.  Set the factor to 0 to add no new accounts.
GAPFILL_SIGNUP_FACTOR = 1.0
GAPFILL_MAX_NEW_USERS = 5000
# Per new-user lifetime submissions inside the gap (small; new users are fresh).
GAPFILL_NEW_USER_SUBS = (2, 80)

# New contests inside the gap window.  Their size/participation is matched to
# the platform's historical contests (real existing users take part, not just
# new accounts), and rated contests move existing users' ratings.
GAPFILL_CONTESTS = 10
# Per-existing-user budget is capped at this multiple of their historical
# submission count so heavy users stay heavy but nobody explodes.
GAPFILL_EXISTING_BUDGET_CAP_MULT = 8.0

# ---------------------------------------------------------------------------
# User cohorts
# ---------------------------------------------------------------------------
# Fractions sum to 1.0.  Each cohort gets its own activity floor/cap, contest
# affinity, accuracy band, lifecycle shape and rating distribution.
#
#   floor / cap      -- min / max lifetime submissions for the cohort
#   budget_weight    -- relative pull on the shared "extra submissions" pool;
#                       higher => the cohort reaches deeper into its range
#   contest_frac     -- fraction of a member's submissions made inside contests
#   solve_rate band  -- (lo, hi) eventual per-attempted-problem solve fraction,
#                       which (with attempt counts) yields the AC% bands below
#   active_days      -- (lo, hi) length of the engagement window after signup;
#                       a value >= full history means "still active today"
#   rating_mean/sd   -- Gaussian *latent skill* (clamped to RATING_*); drives
#                       problem matching/accuracy and, for the rated 40%, the
#                       user's rank position inside the allowed rating band
#   (which users are rated is decided globally via RATED_FRACTION, by contest
#    engagement, not per-cohort here)
COHORTS = {
    "casual": {
        "fraction": 0.50,
        "floor": 2,
        "cap": 20,
        "budget_weight": 0.30,
        "contest_frac": 0.05,
        "solve_rate": (0.10, 0.40),
        "active_days": (1, 60),
        "rating_mean": 1000,
        "rating_sd": 160,
    },
    "regular": {
        "fraction": 0.32,
        "floor": 20,
        "cap": 200,
        "budget_weight": 1.0,
        "contest_frac": 0.15,
        "solve_rate": (0.30, 0.60),
        "active_days": (45, 540),
        "rating_mean": 1380,
        "rating_sd": 240,
    },
    "active": {
        "fraction": 0.12,
        "floor": 200,
        "cap": 1000,
        "budget_weight": 4.0,
        "contest_frac": 0.30,
        "solve_rate": (0.50, 0.75),
        "active_days": (120, 900),
        "rating_mean": 1700,
        "rating_sd": 300,
    },
    "competitive": {
        "fraction": 0.04,
        "floor": 500,
        "cap": 1500,
        "budget_weight": 8.0,
        "contest_frac": 0.55,
        "solve_rate": (0.70, 0.90),
        "active_days": (200, 900),
        "rating_mean": 2100,
        "rating_sd": 300,
    },
    "legendary": {
        "fraction": 0.02,
        "floor": 1000,
        "cap": 4500,
        "budget_weight": 20.0,
        "contest_frac": 0.45,
        "solve_rate": (0.78, 0.94),
        "active_days": (400, 900),
        "rating_mean": 2550,
        "rating_sd": 330,
    },
}

# Order matters for deterministic assignment / reporting.
COHORT_ORDER = ["casual", "regular", "active", "competitive", "legendary"]

# ---------------------------------------------------------------------------
# Rating ladder (mirrors templates/layout.html tiers)
# ---------------------------------------------------------------------------
RATING_MIN = 800       # clamp floor for any rated user
RATING_MAX = 3400      # clamp ceiling
RATING_START = 1000    # provisional rating new accounts are seeded with
RATING_SCALE = 400     # Elo logistic scale used in seeding / contest deltas

# Tiers as (upper_bound_inclusive, name).  Last tier is open-ended.
RATING_TIERS = [
    (1000, "Bronze"),
    (1200, "Gold"),
    (1400, "Emerald"),
    (1600, "Diamond"),
    (1800, "Sapphire"),
    (2200, "Crystal"),
    (2600, "Amethyst"),
    (10_000, "Obsidian"),
]

# Rated population (Phase 6).
#
#   * Exactly RATED_FRACTION of generated users get a rating; the rest are
#     unrated (rating = NULL), like users who never finished a rated contest.
#   * Every rated user's rating is confined to
#         [RATED_BAND_MIN_FACTOR * min_rating, RATED_BAND_MAX_FACTOR * max_rating]
#     where (min_rating, max_rating) are the REAL seed users' rating extremes
#     (derived from the database when topping up; the REF_* defaults below are
#     used when building from an empty database).  The 0.9*max ceiling keeps
#     synthetic accounts strictly below the real top of the rating leaderboard
#     -- no generated user can top the rankings.
RATED_FRACTION = 0.40
RATED_BAND_MIN_FACTOR = 0.80
RATED_BAND_MAX_FACTOR = 0.90
# Reference rating extremes used only when no real rated users exist yet
# (fresh build).  Set these to your seed population's actual MIN/MAX rating.
REF_MIN_RATING = 800
REF_MAX_RATING = 3200

# Keep synthetic accounts off the *points* and *problems-solved* leaderboards
# too (homepage top-3, /api/rankings), not just the rating board.  Each
# synthetic user's total_points and problems_solved are capped at
# RATED_BAND_MAX_FACTOR (0.9) * the real seed users' maxima -- derived from the
# database when topping up, or the REF_* fallbacks below on a fresh build.  A
# capped user keeps submitting (their leftover budget becomes non-crediting
# re-submissions/attempts), so submission counts stay exact and no synthetic
# account can reach the top of any leaderboard.
CAP_LEADERBOARDS = True
# Fresh-build fallbacks (set to your real top user's points / solved count).
# Chosen generously so a fresh build keeps full "deep solver" depth; the real
# caps are derived from your seed data on a top-up.
REF_MAX_POINTS = 18000
REF_MAX_SOLVED = 2200

# ---------------------------------------------------------------------------
# Problem catalogue
# ---------------------------------------------------------------------------
N_PRACTICE_PROBLEMS = 3000
# Each problem gets a latent "problem rating" on the user scale so skill
# matching and AC probability are coherent.  Bell curve, long hard tail.
PROBLEM_RATING_MEAN = 1450
PROBLEM_RATING_SD = 480
# Popularity follows a Zipf-like power law: a few iconic problems attract
# thousands of attempts, most are niche.  Higher exponent => steeper skew.
PROBLEM_POPULARITY_ZIPF = 1.15

# Categories taken from the live amc10_tags.json / amc12_tags.json, extended
# with the harder topics the codebase references.
PROBLEM_CATEGORIES = [
    "Algebra",
    "Geometry",
    "Number theory",
    "Counting and probability",
    "Combinatorics",
    "Trigonometry",
    "Calculus",
]
# Relative prevalence of each category (mirrors the AMC distribution, where
# Algebra/Geometry dominate).
CATEGORY_WEIGHTS = [0.34, 0.26, 0.13, 0.13, 0.07, 0.04, 0.03]

# Most TopsOJ answers are AIME-style integers 0-999; a minority are AMC-style
# A-E multiple choice.  Drives the `flag` / `submitted` text we synthesise.
MCQ_PROBLEM_FRACTION = 0.22

# ---------------------------------------------------------------------------
# Contest calendar
# ---------------------------------------------------------------------------
# Roughly one contest every ~19 days across the platform's history.
N_CONTESTS = 48
CONTEST_RATED_FRACTION = 0.70
# Problems per contest (uniform-ish small set, AMC/AIME sized).
CONTEST_PROBLEMS_MIN = 6
CONTEST_PROBLEMS_MAX = 30
CONTEST_DURATION_HOURS = (2, 5)
# Dynamic (decaying) vs static scoring split for contest problems.
CONTEST_DYNAMIC_FRACTION = 0.6
DYNAMIC_SCORE_MIN = 100
DYNAMIC_SCORE_MAX = 500
DYNAMIC_SCORE_USERS = 30
STATIC_SCORE_CHOICES = [50, 100, 150, 200, 250, 300, 400, 500]

# Per-cohort probability of joining any given contest that falls inside the
# member's active window (selective participation -- nobody does everything).
CONTEST_JOIN_PROB = {
    "casual": 0.05,
    "regular": 0.24,
    "active": 0.45,
    "competitive": 0.72,
    "legendary": 0.80,
}

# ---------------------------------------------------------------------------
# Submission micro-behaviour
# ---------------------------------------------------------------------------
# A solved problem is reached in 1 + Geometric(p) attempts; harder-for-you
# problems take more tries.  A problem the user never cracks still costs a few
# doomed attempts.  These tune the attempt-chain lengths.
MAX_ATTEMPTS_BEFORE_AC = 12
MAX_FAILED_ATTEMPTS = 8
# Probability a solving attempt-chain is "clean" (first-try AC) at skill parity.
CLEAN_SOLVE_BASE_P = 0.45
# Spacing between attempts in a single sitting (minutes) and between return
# visits to the same problem (hours).
ATTEMPT_GAP_MINUTES = (1, 45)
RETURN_VISIT_HOURS = (12, 720)
# Fraction of attempts coming from mobile.
MOBILE_FRACTION = 0.18

# Activity is bursty: a member's submissions cluster into sessions rather than
# being uniform.  These shape the per-user session timeline.
SESSIONS_BURSTINESS = 0.65  # 0 = uniform, 1 = highly clustered

# ---------------------------------------------------------------------------
# Engagement extras
# ---------------------------------------------------------------------------
# Bookmarks and recommender "interest" rows are generated for engaged users.
BOOKMARK_USER_FRACTION = 0.35
BOOKMARKS_PER_USER = (1, 12)
INTEREST_USER_FRACTION = 0.45
INTEREST_ROWS_PER_USER = (5, 25)

# Tiny fraction of accounts are banned / unverified, like any real platform.
BANNED_FRACTION = 0.012
UNVERIFIED_FRACTION = 0.06
TWOFA_FRACTION = 0.08
TEAM_ACCOUNT_FRACTION = 0.015

# Insert batch size for executemany.
BATCH_SIZE = 50_000
