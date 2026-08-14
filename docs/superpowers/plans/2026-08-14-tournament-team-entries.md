# Tournament Team Entries Implementation Plan

Deadline: **Holiday Contest 2026** (tournament id 3, currently `status=2`, 18
legacy teams linked) must run on the self-service team system.

This is the "later tournament project" that
`docs/superpowers/specs/2026-08-12-self-service-teams-design.md` deferred. That
spec listed what it required before new teams could enter a team contest:
approved entries, roster locking, per-member authorization, shared team scoring,
and conflict rules. Each has a task below.

## Why this is blocking, not cosmetic

In the legacy model a team **was a login**. `contest_users` is keyed on
`user_id` alone, so a team's contest entry was simply the row belonging to its
shared `[TEAM]-*` account, and `views/contest.py` gated team contests on
`users.team_account`.

The self-service migration disabled all 112 of those logins. The consequence is
not a missing feature but a dead end:

- `views/contest.py:111` rejects any non-team account from a team contest.
- `views/contest.py:108` rejects any team account from a non-team contest.
- Team accounts can no longer authenticate at all.

So **no one can currently enter a team contest** — the legacy accounts cannot
log in, and real users are refused at the gate. Holiday Contest 2026's team and
guts rounds are unrunnable until this lands.

## Current vs target model

| Concern              | Legacy                                         | Target                                  |
| -------------------- | ---------------------------------------------- | --------------------------------------- |
| Team identity        | `users` row, `team_account=1`                  | `teams` row                             |
| Team's contest entry | `contest_users(contest_id, user_id)`           | `contest_users(contest_id, team_id)`    |
| Who may enter        | `users.team_account=1`                         | member of an approved, locked roster    |
| Roster               | `tournament_team_users` (indiv averaging only) | `team_memberships`, snapshotted at lock |
| Tournament link      | `tournament_teams.team_user_id`                | `tournament_teams.team_id`              |
| History bridge       | —                                              | `legacy_team_accounts.linked_team_id`   |

Both shapes must coexist: the two finished tournaments and 12 public contest
scoreboards keep resolving through `team_user_id`, and nothing rewrites their
history.

## File map

- `src/migrate.py` — additive schema; also absorbs the runtime `ALTER TABLE`
  currently executed by `views/tournament.py:ensure_tournament_contest_columns`
  on every public `/tournament/<id>` request.
- `src/services/tournament_entries.py` _(new)_ — approval, roster locking,
  entry resolution. Pure/service-layer, unit-testable without a request.
- `src/services/tournament.py` — scoreboard accepts entries keyed by either
  legacy user id or team id.
- `src/views/contest.py` — access gate and submission routing.
- `src/views/tournament.py` — admin linking against real teams.
- `src/templates/tournament/*.html` — admin UX rebuild.
- `src/tools/` — one-off mapping of Holiday 2026's 18 legacy teams.

## Task 1: Additive schema

1. `contest_users.team_id integer NULL` — a team's single entry per contest.
   Nullable so every existing individual row is untouched.
2. Partial unique index on `(contest_id, team_id) WHERE team_id IS NOT NULL`,
   so a team cannot acquire two entries in one contest.
3. `contest_team_roster(contest_id, team_id, user_id, locked_at)` — the roster
   snapshot. A later roster change must not retroactively alter who was
   authorized during a contest.
4. `tournament_teams.team_id integer NULL` alongside `team_user_id`; exactly one
   of the two is set per row (CHECK constraint).
5. Move `category`/`is_bonus` DDL out of the request path into `migrate.py`.

Idempotent, dry-runnable, rehearsed against a copy of production before it runs
there — same discipline as the team migration.

## Task 2: Approval and roster locking

`services/tournament_entries.py`:

- `approve_team(tournament_id, team_id, actor_id, reason)` — admin approves a
  real team into a tournament; audited.
- `lock_roster(contest_id, team_id)` — snapshot `team_memberships` into
  `contest_team_roster` at contest start; idempotent.
- `entry_for(contest_id, user_id)` — the team entry a member's submission
  belongs to, or `None` for individual contests.

Conflict rules to settle in review, defaults proposed:

- The team's submission limit is **shared**, not per member.
- A correct submission by any member closes the problem for the team.
- Concurrent submissions from two members serialize on the entry row
  (`BEGIN IMMEDIATE`, as `team_repository` already does).

## Task 3: Access gate and submission routing

Replace the `team_account` gate in `views/contest.py`:

- A user may open a team contest iff `entry_for(contest_id, user_id)` resolves.
- Points, `lastAC`, `submitted` and solve rows write to the team entry.
- The submitting member is still recorded on `submissions.user_id`, so
  individual attribution and the submission feed stay intact.

This is the only change to the contest hot path. It is guarded by the fact that
`team_id IS NULL` reproduces today's behaviour exactly for every individual
contest.

## Task 4: Scoreboard

`compute_tournament_scoreboard` currently keys on team user ids. Generalize its
row key to an opaque entry id so a tournament can mix legacy rows (finished
tournaments) and team rows (Holiday 2026) without branching in the view.

## Task 5: Admin UX

Current flow, all of which needs rebuilding:

- Contest IDs typed one at a time into a bare text box, no validation.
- Linked teams rendered as bare numeric IDs with no names.
- Rosters edited on a separate page, duplicating what captains now own.

Target: a searchable picker of real teams showing name, captain and member
count; contests picked from a validated list; rosters shown **read-only**
(captains own them) with a lock indicator once a contest starts.

UI work runs through `ui-ux-pro-max` in review mode first, then
`frontend-design`, per the project conventions.

## Task 6: Migrate Holiday Contest 2026

The 18 linked legacy teams have rosters in `tournament_team_users`
(218 rows, 171 distinct real users across all tournaments). For each:

1. Provision a real `teams` row, captain chosen by the admin.
2. `admin_link_legacy_history(team_id, legacy_user_id, reason)` — the bridge the
   team service already provides — so the new team inherits the legacy
   identity's history.
3. Re-point the tournament row at `team_id`.

Members who never had personal accounts must register; that list should be
extracted and sent before the contest, which matters because **production SMTP
has been failing since 2026-08-08** (see the SMTP note) — invitations will not
reach anyone until that is fixed, so join codes are the fallback.

## Task 7: Verification

- Full suite green (1896 tests today).
- Adversarial: non-member submitting to a team entry, member removed
  mid-contest, two members submitting simultaneously, a user on two approved
  teams, roster changed after lock.
- Rehearse the migration against a copy of production data, confirm the two
  finished tournaments and 12 public contest scoreboards are byte-identical
  before and after.
- Paired code+schema rollback documented, as in the team rollout runbook.

## Sequencing

Tasks 1–2 are inert: they add schema and a service nothing calls yet, so they
can ship early and safely. Task 3 is the only risky deploy and should go out on
its own, immediately after a rehearsal, well before the contest. Tasks 5–6 can
follow. Nothing here needs to ship as one release.
