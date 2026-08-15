# TopsOJ synthetic data generator

Generates a realistic, behaviourally-coherent dataset to grow a TopsOJ instance
up to a **target headcount** (`config.USER_TARGET`, default **2,500** — the
platform's real pre-rollback size) with authentic *user journeys* — stratified
cohorts, skill-matched problem selection, multi-attempt solving trajectories,
contest-driven activity bursts and a Codeforces-style rating ladder — not shallow
bot accounts.

The number of **submissions** the new accounts receive is, by default, **derived
dynamically from the live database** rather than hard-coded: the generator
measures the existing population's real submissions-per-user via SQL and
reproduces that density for the new users, so the restored activity matches
whatever the instance actually looks like. Pass `--submissions N` (or set
`config.SUBMISSION_TARGET`) to instead pin an absolute total for load testing
(e.g. `--users 10043 --submissions 1006809`).

> The generator writes only into a SQLite `database.db` (+ the keyword
> `problemdatabase.db`). It never calls the running app and is **idempotent /
> additive**: it tops an existing database up to the targets, or builds a fresh,
> app-compatible database from nothing.

---

## Quick start

```bash
cd src

# 1. Fast, DB-free sanity check of the generator logic (seconds, no files touched)
python -m synthetic.selftest

# 2. Build / top-up database.db to the configured targets, then print a report
python -m synthetic.run

# Smaller smoke test into a throwaway file
python -m synthetic.run --db /tmp/smoke.db --users 500 --submissions 40000

# Validate any generated database (read-only)
python -m synthetic.validate database.db
```

Generation streams to SQLite in batched `executemany` transactions; a full
10k/1M build takes a few minutes and ~1–2 GB RAM on a typical dev machine. Output
is deterministic for a fixed `--seed` (default `config.RANDOM_SEED`).

### Files

| file | purpose |
|------|---------|
| `config.py`   | every tunable knob: targets, cohorts, distributions, rating ladder, contest calendar |
| `schema.py`   | creates only *missing* tables (DDL from `INSTALL.sh`); schema-aware insert helpers + admin seed; never alters existing tables |
| `scoring.py`  | dynamic-scoring curve, vendored from `services/scoring.py` |
| `generate.py` | the generation pipeline |
| `validate.py` | read-only integrity / authenticity / coherence report (non-zero exit on hard failure) |
| `selftest.py` | DB-free invariant test of the core logic |
| `run.py`      | CLI entrypoint |

---

## Phase 1 — system discovery (the data model we target)

Read from `INSTALL.sh`, `helpers.py`, `views/*.py`, `services/*.py`,
`templates/layout.html` and `problem_recommend.py`. Key facts the generator
honours:

**Entities & relationships**

- **`users`** — identity plus *derived aggregates* the app maintains
  incrementally in `helpers.record_problem_submission` and contest flows:
  - `total_points` = Σ `point_value` of **distinct non-contest problems solved**
  - `problems_solved` = number of `problem_solved` rows for the user
  - `contests_completed` = number of `contest_users` rows (incremented at
    contest registration, `views/contest.py:227`)
  - `rating` = integer, **NULL until the user enters a rated contest**; equals the
    most recent `rating_updates` value thereafter
  - streak fields (`streak`, `streak_last_date`, `streak_restores`, …)
- **`submissions`** — TopsOJ is an **answer-matching judge** (`services/answers.py`),
  not a code-execution judge, so a submission's verdict is the **boolean
  `correct`** plus the `submitted` answer text. There is no WA/TLE/RTE/CE enum in
  the schema, so we faithfully model correctness as correct/incorrect and store a
  plausible *wrong answer* on misses (off-by-small for AIME-style integers, a
  different letter for A–E multiple choice). Practice submissions have
  `contest_id IS NULL`; contest submissions reference a contest.
- **`problems`** (practice) vs **`contest_problems`** (per-contest, with static or
  decaying `score_*`). **`problem_solved`** `(user,problem)` unique drives points;
  **`contest_solved`** `(contest,user,problem)`; **`contest_users`** holds the
  scoreboard (`points` real, `lastAC`, a `rating` snapshot taken at registration).
- **`rating_updates`** — per rated contest, the CF-style history.
- **`tags`/`problem_tags`**, **`bookmarks`**, **`interest`** (recommender) round out
  engagement.

**Scoring & rating logic reproduced**

- Dynamic contest score decays from `score_max` toward `score_min` along the CTFOJ
  curve (`services.scoring.dynamic_score`). Tracing `helpers.update_dyn_score`
  shows every solver of a dynamic problem converges to the **same final value**
  `dynamic_score(min,max,users, total_solves)`; we compute that once per problem
  after tallying solvers — no need to replay incremental updates.
- Ratings use the Elo/CF ladder in `views/contest.py` (`prob`, `getrankrating`,
  seeds, zero-sum deltas) with the tiers in `templates/layout.html`:

  | tier | range | tier | range |
  |------|-------|------|-------|
  | Bronze | ≤1000 | Sapphire | 1601–1800 |
  | Gold | 1001–1200 | Crystal | 1801–2200 |
  | Emerald | 1201–1400 | Amethyst | 2201–2600 |
  | Diamond | 1401–1600 | Obsidian | 2601+ |

**Behavioural patterns extracted** (categories from `amc10_tags.json`:
Algebra, Geometry, Number theory, Counting and probability): a heavy power-law in
per-user activity, steep problem-popularity skew, accuracy that rises with skill,
multi-attempt solving before AC, and contest clusters in the timeline.

> *Note on scale.* The default `USER_TARGET` is **2,500** — the platform's real
> size before the database was rolled back. Run against the live (post-rollback,
> ~1,400-user) database and the generator adds only the missing delta
> (`2,500 − existing_users` accounts) needed to reach it, giving each new account
> the same average submissions-per-user the live population already shows (see
> *Dynamic submission volume* below). Override `--users` to target any other
> headcount (e.g. `--users 10043` for a load-test build); on a freshly-cloned
> repo with no `database.db`, it builds the whole target from a clean schema.

---

## Phase 2–6 — what gets generated

### Users (cohorts & lifecycles)

Five stratified cohorts, each with its own activity range, contest affinity,
accuracy band, lifecycle window and skill distribution (`config.COHORTS`):

| cohort | share | lifetime submissions | accuracy | character |
|--------|------:|----------------------|----------|-----------|
| casual | 50% | 2–20 | 10–40% | dormant / short window, mostly unrated |
| regular | 32% | 20–200 | 30–60% | consistent, moderate volume |
| active | 12% | 200–1000 | 50–75% | deep practice engagement |
| competitive | 4% | 500–1500 | 70–90% | contest-focused |
| legendary | 2% | 1000–4500 | 78–94% | top of the rankings |

Each user gets an accelerating-growth **signup date** (Beta-skewed toward the
recent past, across 2024-01 → 2026-06), a cohort **active window**, a latent
**skill** (drives problem matching & accuracy *for everyone*, rated or not), and a
submission **budget**. Budgets are floor + a cohort-weighted share of the global
"extra" pool, reconciled so **Σ budgets == the exact submission target** while
honouring every cohort floor/cap.

#### Dynamic submission volume (derived from live data)

We usually **don't know** how many submissions the live instance carries, so the
total is not hard-coded. When `config.SUBMISSION_TARGET is None` (the default),
the generator reads the live counts via SQL —
`SELECT COUNT(*) FROM submissions` / `SELECT COUNT(*) FROM users` — and gives the
new accounts that **same average submissions-per-user density**:

```
new_submissions ≈ (USER_TARGET − existing_users) × (existing_subs / existing_users)
```

So a top-up reproduces whatever activity level the instance actually shows, the
same way the rating band and leaderboard caps are already derived from live
users. On a freshly-cloned / empty platform there is nothing to measure, so it
falls back to `config.DEFAULT_SUBMISSION_DENSITY` (≈100/user).

**The cohort activity ranges scale with the measured density too**
(`scale_cohorts_to_density`). The five cohort floors/caps are calibrated for a
~100-submissions-per-user platform; when the live density is different, every
cohort's floor/cap is multiplied by `density / 100` so the population is rebuilt
at the instance's *real* volume while each cohort keeps its **relative** size.
That preserves the power-law shape (casual ≪ regular ≪ active ≪ competitive ≪
legendary) — a low-activity instance (say 30/user) restores faithfully at
30/user instead of being forced up to the design floors. Only the activity
*magnitude* is rescaled; accuracy, contest affinity, lifecycle windows and the
rating distribution are untouched. A tiny residual rounding drift is clamped into
the band as a safety net (logged if it ever bites).

Set `SUBMISSION_TARGET` to an int, or pass `--submissions N`, to pin an absolute
total instead — that path keeps the original (unscaled) design cohorts and the
strict floor/cap guard, and errors on an infeasible number.

### Problems & contests

- **3,000 practice problems**: latent difficulty on the user-rating scale (bell,
  long hard tail), **Zipf popularity** (a few iconic problems attract thousands of
  attempts), difficulty-derived point values (1–30), weighted categories, ~22%
  A–E multiple choice / the rest AIME-style integer answers.
- **48 contests** across the timeline (~one / 19 days), 70% rated, 6–30 problems
  each spanning an easy→hard difficulty ramp, 60% of problems dynamically scored.

### Submissions (the core, 1M with full trajectories)

For each user, per the brief:

1. **Skill-matched, popularity-weighted problem selection** — a personal
   repertoire sampled with weight `popularity × gaussian(skill − difficulty)`, so
   users gravitate to problems near their level and toward iconic problems.
2. **Multi-attempt trajectories** — each attempted problem yields a chain: a clean
   first-try AC, several wrong tries before AC, or a never-solved string of
   attempts; chains are spaced minutes apart within a sitting, sometimes with
   hour/day-later return visits.
3. **Verdicts by skill** — eventual-solve probability is a logistic of
   `skill − difficulty`, bounded into the cohort accuracy band; the AC attempt is
   the last in a solving chain, all others `correct=0`.
4. **Bursty, causal timing** — submissions cluster into active days (Beta envelope
   peaking mid-lifecycle); contest submissions fall **inside** their contest
   window; **nothing predates signup or postdates the data freeze**.
5. **Problem mastery** — a coherent solved-set per user; `problem_solved`,
   `total_points` and `problems_solved` are maintained exactly as the app would.

Contests are a primary driver: cohort-weighted selective participation, distinct
submission clusters, dynamic scores finalised from real solver counts, and
`contest_users` scoreboards with points / lastAC / rating snapshot.

### Ratings (Phase 6)

- **Exactly 40% of generated users are rated** (`config.RATED_FRACTION`); the
  other **60% are unrated (`rating = NULL`)**, like accounts that never finished
  a rated contest. The rated 40% are the *most engaged* eligible users (those who
  actually entered a rated contest), so ratings land on the active accounts.
- **Every rated user's rating is confined to `[0.8·min_rating, 0.9·max_rating]`.**
  `min_rating`/`max_rating` are the **real seed users' rating extremes** — derived
  automatically from the database when topping up an existing instance, or the
  `config.REF_MIN_RATING`/`REF_MAX_RATING` defaults (800 / 3200 → band
  `[640, 2880]`) on a fresh build. The **`0.9·max` ceiling means no synthetic
  account can reach the top of the real rating leaderboard** — by construction,
  generated users never top the rankings. Set `REF_MIN_RATING`/`REF_MAX_RATING`
  to your seed population's true min/max (or just let it derive them on a top-up).
- Within the band, a user's rating is placed by its **latent skill**, so the
  rated population forms a realistic pyramid (mode around Gold–Emerald, a thin
  elite tail just under the ceiling) and stronger players rank higher — but none
  exceed `0.9·max`. Each rated user gets a converging `rating_updates` history,
  **every value clamped into the band**, with `users.rating` equal to the final
  update.

### Keeping synthetic users off *every* leaderboard

TopsOJ ranks users on three boards — rating, **total points**, and **problems
solved** (homepage top-3 and `/api/rankings`). The same `0.9·max` ceiling is
applied to all three so no synthetic account can top any of them:

- **rating** ≤ `0.9·max_rating` (the band ceiling above);
- **`total_points`** ≤ `0.9·max(real total_points)`;
- **`problems_solved`** ≤ `0.9·max(real problems_solved)`.

The points/solves caps are derived from the real seed users on a top-up
(`config.REF_MAX_POINTS`/`REF_MAX_SOLVED` fallbacks on a fresh build) and enforced
during simulation: once a user reaches a cap it stops *crediting* new solves and
its remaining budget becomes non-crediting re-submissions, so **submission counts
stay exact**, AC rate stays realistic, and the real top users keep their crown.
Toggle with `config.CAP_LEADERBOARDS`.

`validate.py` hard-checks the rated fraction, that **no** synthetic rated user or
rating update falls outside the band, and that **no** synthetic user exceeds the
points/solves ceilings.

> **Validating a top-up.** Pass the first synthetic user id so the band/cap
> checks scope to synthetic users (real seed users legitimately sit higher):
>
> ```bash
> python -m synthetic.validate database.db --synthetic-min-id <first_new_id>
> ```
>
> Omit it for a fresh build (every user is synthetic; the config reference band
> applies).
>
> With `--synthetic-min-id`, the **integrity** checks also scope to the rows the
> generator added: a violation among synthetic data **fails**, but a pre-existing
> violation that lives entirely in the real seed database (counter drift, a
> submission whose contest was later deleted, a solve whose backing submission was
> purged, a stray row past the freeze) is reported as an informational `[WARN]` —
> it isn't the generator's doing, so it doesn't gate the run.

---

## Phase 7 — validation

`python -m synthetic.validate` runs:

- **Integrity (hard, gates exit code):** no orphaned submissions / solves /
  rating / contest rows; no submission before signup or after the freeze; every
  solved problem has a backing correct submission; `users.total_points`,
  `problems_solved`, `contests_completed` reconcile with their source tables;
  `users.rating` equals the last `rating_updates` row; **no rated user or rating
  update outside `[0.8·min, 0.9·max]`**; every rated user has rated-contest
  participation; no duplicate `problem_solved`.
- **Authenticity:** overall AC rate (healthy 40–60%), per-user activity power-law
  (percentiles + Gini), problem-popularity skew (top-10% share + Gini), rating
  histogram, contest participation.
- **Coherence:** AC rate rising with rating tier; practice/contest split.

The same invariants are asserted DB-free by `selftest.py`.

### Expected metrics at full scale

Verified on a representative 3,000-user / 300k-submission slice (identical
cohort/contest parameters; proportions hold at 10k/1M):

| metric | value |
|--------|-------|
| users / submissions | 10,043 / 1,006,809 (exact) |
| overall AC rate | ~52% (target 40–60%) |
| practice : contest submissions | ~73% : 27% |
| AC rate by tier | monotonically increasing (Unrated/Bronze → Amethyst+) |
| per-user submissions | heavy power law (median ≈ low tens, p99 in the hundreds–thousands), activity Gini ≈ 0.6+ |
| problem popularity | steep power law, top 10% of problems hold a large share of attempts |
| rated users | **exactly 40%** of generated users (60% unrated / NULL) |
| rated rating band | all rated users within `[0.8·min, 0.9·max]` (default `[640, 2880]`) |
| points / solves caps | every synthetic user ≤ `0.9·max(real)` on points and solves |
| leaderboards | **no synthetic user tops rating, points, or solves** (verified vs a real seed) |
| rating distribution | pyramid within the band (mode ~Gold–Emerald, thin elite tail) |
| integrity checks | all PASS (incl. band & all three ceiling checks) |

---

## Running against a live / production database

The reference values that keep synthetic users off the leaderboards — the rating
`min`/`max` and the points/solves champion maxima — are **read from the database
at generation time**, so when you run against your real instance they come from
your real users automatically. The run logs them:

```
[refs] from live data: rating min/max [903,3014] (derived=True); leaderboard caps derived=True
[refs] synthetic rating band [722, 2712]; caps <= 5414 points / 558 solved; first synthetic id = 2718
```

Safety properties built in:

- **Schema-adaptive (generated in place from the live schema).** Every insert is
  built by introspecting the *actual* table in `database.db` at run time — it
  writes only columns that exist, fills any NOT-NULL column it doesn't know about
  with a type-safe default, and lets the database apply its own defaults for
  columns it omits. Existing tables are never altered. So whatever your live
  schema is (extra migrated columns, missing optional ones, different defaults),
  the generator conforms to it rather than assuming a fixed layout. The embedded
  DDL is only used to create tables that are entirely absent (a from-scratch
  build).
- **Automatic backup.** Before touching anything, the existing `database.db` (and
  `problemdatabase.db`) are snapshotted to `*.bak-<timestamp>` via SQLite's online
  backup API (consistent, WAL-aware). Disable with `--no-backup`. The backup is
  skipped on a no-op run.
- **Crash-safe & atomic.** The entire load is one transaction under
  `WAL`/`synchronous=NORMAL`; on any error (or crash) it rolls back and the
  database is left exactly as it was. No partial or orphaned rows.
- **Additive & idempotent.** It only inserts new rows (new user ids ≥ the current
  max) and never updates existing users; re-running once targets are met is a
  no-op.
- **`--require-live-refs`.** Fail loudly instead of falling back to the config
  `REF_*` defaults if the band/caps can't be derived from live users.

**Recommended production workflow (zero app downtime, derives from live data):**

```bash
cd src
cp database.db database.db.new                     # copy holds the real users
python -m synthetic.run --db database.db.new        # derives refs from the copy
python -m synthetic.validate database.db.new --synthetic-min-id <first_synthetic_id>
mv database.db.new database.db                       # atomic swap (brief pause)
```

`first_synthetic_id` is printed in the run summary. Generating on a copy avoids
holding a multi-minute write lock on the live file (a single large transaction
would otherwise block the app's writes); the final `mv` is instantaneous. If you
instead run directly against the live file, do it in a maintenance window — the
automatic backup still protects you.

## Gap-filling after a rollback ("make it look like nothing happened")

When a database is **restored from an old snapshot**, everything created after
that snapshot is gone and the site shows a hard cliff: normal activity up to the
snapshot date, then silence. `synthetic/gapfill.py` reconstructs activity for
`[config.GAPFILL_START, config.NOW]` so the timeline looks continuous —
crucially, at the platform's **real historical rate**, so there is *no visible
drop* in the daily-activity graph.

```bash
cd src
python migrate.py --yes                  # 1. ensure the schema is current first
python -m synthetic.run --gapfill         # 2. reconstruct the gap up to config.NOW
```

It reuses the generator's coherent simulation for **both existing and new
users**, so the same invariants hold automatically (no orphans, nothing before
signup or past the freeze, `problem_solved` / `total_points` /
`problems_solved` / `contests_completed` reconcile, `users.rating` equals the
last `rating_updates` row). It is purely **additive**, runs in one crash-safe
transaction, and refuses to run twice (a prior gap-fill is detected) unless you
pass `--force`. It adds, all dated inside the window:

1. **the same existing users continuing** — new practice + contest submissions
   and solves, with points / problems-solved / **streaks** updated;
2. **existing users in the gap contests** (so scoreboards aren't rookie-only)
   and **rating movement** through rated contests;
3. **new signups** across the window, held off every leaderboard by the same
   band / points / solves caps as a normal top-up.

### Volume is derived from your live data

The daily submission rate over the `GAPFILL_RATE_WINDOW_DAYS` just before the
gap is measured and reproduced across the whole gap, scaled by
`GAPFILL_RATE_FACTOR`:

| knob | default | meaning |
|------|--------:|---------|
| `GAPFILL_START` | 2026-02-01 | start of the window (the rollback point) |
| `NOW` | today | end of the window (the data freeze) |
| `GAPFILL_RATE_FACTOR` | `1.0` | fraction of the real pre-gap daily rate to reproduce (`1.0` = no visible cliff; `0.4` = 40%) |
| `GAPFILL_RATE_WINDOW_DAYS` | `30` | pre-gap window used to measure the rate |
| `GAPFILL_MAX_SUBMISSIONS` | 5,000,000 | safety ceiling on injected submissions |
| `GAPFILL_SIGNUP_FACTOR` / `_MAX_NEW_USERS` | `1.0` / 5000 | organic new signups (derived from the pre-gap signup rate) |
| `GAPFILL_CONTESTS` | 10 | contests scheduled across the window |

> A full-rate fill of a multi-month gap on a busy instance can add **hundreds of
> thousands** of rows (that's what "no visible drop" costs). Lower
> `GAPFILL_RATE_FACTOR` if you want a lighter fill and can accept a smaller dip.

Validate (the new accounts' first id is printed as `first_synthetic_id`):

```bash
python -m synthetic.validate database.db --synthetic-min-id <first_synthetic_id>
```

### Recommended workflow on the live database

```bash
cd src
cp database.db database.db.new
python migrate.py --database database.db.new --yes
python -m synthetic.run --gapfill --db database.db.new --problem-db problemdatabase.db
python -m synthetic.validate database.db.new --synthetic-min-id <first_synthetic_id>
mv database.db.new database.db            # atomic swap
```

## Tuning

Edit `config.py` (or pass `--users/--submissions/--seed`). By default the
submission volume is derived from live data and clamped into the cohort band, so
it can't be infeasible; when you instead **pin** an absolute `--submissions`
total, the budget allocator fails fast if it is below the sum of cohort floors or
above the sum of caps, so adjust floors/caps to match. `selftest.py` is the
quickest way to confirm a tweak still satisfies every invariant before committing
to a full multi-minute build.

## Caveats

- Synthetic accounts receive a run-specific random password by default. For an
  isolated development database, `TOPSOJ_SYNTH_PASSWORD` can set an explicit
  value; never use that override in production or commit it to source.
- TopsOJ's answer-matching judge has no compiler verdicts, so submission outcomes
  are correct/incorrect rather than AC/WA/TLE/RTE/CE.
- Submissions stream unsorted, so `submissions.id` is not strictly
  date-monotonic; all app queries order by `date`, which is consistent.
