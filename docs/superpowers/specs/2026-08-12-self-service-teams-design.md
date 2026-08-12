# Self-Service Teams and Submission Visibility Design

Date: 2026-08-12

## Purpose

Replace TopsOJ's shared-login team accounts with secure, user-owned teams that need no routine administrator work. Each person continues to authenticate through an individual TopsOJ account. A team is an authorization and history entity, never a login identity.

This project also replaces the global-submissions contest workaround with a centralized visibility policy. Tournament architecture beyond approving a team for a tournament is a later project.

## Goals

- Let a verified user create a team immediately without administrator approval.
- Limit each user to one active team and each team to four active members, including its captain.
- Support targeted username invitations and revocable join codes.
- Give one captain and optional co-captains safe self-service roster controls.
- Give site administrators complete, audited override powers.
- Eliminate shared passwords, team emails, team sessions, and new `team_account` users.
- Disable legacy team logins while preserving their submissions, scores, and history.
- Allow an administrator to associate legacy history with a new team later.
- Hide only restricted contest submissions, and only until that contest ends.
- Provide an idempotent, backed-up migration and adversarial test coverage.

## Non-goals

- Redesigning tournament scoring, team-contest entry, or tournament roster locking.
- Allowing a user to belong to multiple active teams.
- Public team discovery or public rosters outside approved tournament participation.
- Team-owned email addresses, passwords, API keys, or sessions.
- Building two-factor authentication. Sensitive team management uses recent password confirmation.
- Permanently deleting legacy submissions or rewriting their original author IDs.

## Roles and permissions

### Member

- View their private team dashboard and active roster.
- Accept or decline an invitation.
- Join with an active join code when eligible.
- Leave the team unless they are its captain.
- View membership events that concern them.

### Co-captain

A co-captain has all member powers and may:

- Invite users by TopsOJ username.
- Revoke pending invitations.
- Create, rotate, or disable join codes.
- Remove ordinary members.
- View the team's complete activity log.

A co-captain cannot remove or demote the captain, transfer captaincy, rename the team, archive the team, or grant captaincy.

### Captain

The creator is the initial captain. A captain has all co-captain powers and may:

- Promote members to co-captain and demote co-captains.
- Transfer captaincy to another active team member.
- Rename or archive the team.
- Remove a co-captain.

The captain cannot leave until captaincy is transferred or the team is archived. There is exactly one active captain.

### Site administrator

Administrators and superadministrators may inspect every team and its full audit history. They may suspend, restore, rename, archive, dissolve, or change any roster; transfer captaincy; revoke credentials; and link legacy history. Every override requires recent password confirmation and a non-empty reason. The action and reason are written to the append-only audit log.

## Privacy

Team names and rosters are visible only to current members and site administrators. When the later tournament system approves and publishes a tournament entry, that tournament may expose the locked tournament roster under its own policy. A general public team directory is not part of this project.

Invitation lookups must not expose private account details. The UI may show the exact target username only after a captain supplies it and the server validates the action. Error responses should avoid confirming whether unrelated email addresses or private records exist.

## Data model

### `teams`

- `id`: integer primary key.
- `name`: normalized, unique active team name plus display form.
- `status`: `active`, `suspended`, or `archived`.
- `captain_user_id`: current captain; also represented by a captain membership.
- `created_by_user_id`, `created_at`, `updated_at`, `archived_at`.
- `version`: monotonic value used for optimistic concurrency and session authorization refresh.

The application keeps `captain_user_id` and the captain membership consistent in one transaction. A database trigger rejects a second active captain.

### `team_memberships`

- `id`, `team_id`, `user_id`.
- `role`: `captain`, `co_captain`, or `member`.
- `status`: `active`, `left`, or `removed`.
- `joined_at`, `ended_at`, `added_by_user_id`.

Partial unique indexes enforce one active membership per user and prevent duplicate active membership within a team. A database trigger rejects creation or reactivation when the team already has four active members. The service also checks capacity inside an immediate transaction so users receive a useful conflict response rather than a raw database error.

### `team_invitations`

- `id`, `team_id`, `target_user_id`, `invited_by_user_id`.
- `token_digest`: a digest of a cryptographically random, single-purpose token.
- `status`: `pending`, `accepted`, `declined`, `revoked`, or `expired`.
- `expires_at`, `created_at`, `resolved_at`.

Only a digest is stored. An invitation is invalidated when accepted, declined, revoked, expired, the target joins another team, the inviting team fills, or the team stops being active. Duplicate pending invitations for the same user and team are rejected.

### `team_join_codes`

- `id`, `team_id`, `code_digest`, `created_by_user_id`.
- `expires_at`, `remaining_uses`, `revoked_at`, `created_at`.

The plaintext code is displayed once. Codes use high-entropy random material, never a short human-chosen password. They are stored with a keyed digest, compared in constant time, rate-limited by account and IP, and rotated by revoking the existing code before creating another. Acceptance decrements remaining uses and creates membership atomically.

### `team_audit_events`

- `id`, `team_id`, `actor_user_id`, `subject_user_id` when applicable.
- `action`, `before_json`, `after_json`, `reason`.
- `request_id`, truncated or privacy-safe network metadata, `created_at`.

Events are append-only through the application. Ordinary users cannot edit or delete them. Sensitive secrets, password material, complete session identifiers, and join-code plaintext never enter the log.

### `legacy_team_accounts`

- `legacy_user_id`: the original `users.id` and primary link to historical rows.
- Snapshots of the original username and email for administrators.
- `disabled_at`, `disabled_reason`.
- Nullable `linked_team_id`, plus link actor, reason, and timestamp.

Legacy association changes how historical team results are labelled or aggregated; it does not update submission author IDs or destroy the original identity chain.

### Existing user support

Add an explicit account status/disabled field if the current schema lacks one. Authentication rejects disabled legacy identities before password verification can establish a session. The old `team_account` field remains during the compatibility period but cannot be used to create or authenticate a new team account.

## Core services

Routes and templates must not implement permission logic directly. A dedicated team service owns all state transitions, and a team authorization module answers role and capability questions.

Core operations are:

- `create_team(actor, name)`
- `invite_user(actor, team, username)`
- `accept_invitation(actor, token)` and `decline_invitation(...)`
- `create_join_code(actor, team, expiry, uses)` and `revoke_join_code(...)`
- `join_with_code(actor, code)`
- `change_member_role(actor, membership, role)`
- `remove_member(actor, membership)` and `leave_team(actor)`
- `transfer_captaincy(actor, target)`
- `rename_team`, `archive_team`, `suspend_team`
- administrator override equivalents requiring a reason
- `link_legacy_history(admin, legacy_user, team, reason)`

Each mutation validates the actor, account verification, recent password confirmation when required, team status, target status, capacity, and current version. It executes the mutation and audit insertion in one transaction. Failed operations do not leave a partial membership, consumed credential, or missing audit event.

## Web experience

### No-team state

A logged-in verified user sees two primary actions: create a team or join a team. Joining supports an invitation inbox and a join-code form. A user with an active team cannot create or join another.

### Team dashboard

All members see the team name, status, roster, role, and their allowed actions. Captains and co-captains additionally see pending invitations, join-code state, management controls, and the activity log. Captain-only actions are visually separated and require recent password confirmation.

### Administrator dashboard

Administrators can search teams by name, ID, member username, status, or legacy link. Detail pages expose the roster, credentials metadata without secrets, audit timeline, suspension controls, captain transfer, and legacy-history link controls.

The legacy "Create Team Account" admin page is removed. Existing navigation to it redirects to the new team administration dashboard.

## Authentication and abuse prevention

- Only verified, enabled individual users may create or join teams.
- Creation, invitation, code validation, role changes, removals, and admin actions are separately rate-limited.
- Every state-changing browser request uses POST or another non-safe method and valid CSRF protection.
- Object authorization is checked from the current database state on every request; IDs in URLs never imply permission.
- Sensitive captain, co-captain, and administrator operations require a password confirmation performed recently within a short configurable window.
- Role, captaincy, suspension, membership, and password changes increment an authorization version. Cached/session team capabilities are rejected when stale.
- Join and invitation tokens are random, scoped, expiring, revocable, stored only as digests, and invalid after first resolution.
- Responses and logs never expose credential plaintext.
- Emails announce invitations and security-sensitive roster or ownership changes, but email delivery failure never rolls back an otherwise valid database transaction. A retryable notification record or logged delivery failure handles email outages.
- Team names, usernames, role values, expiry values, and reasons receive strict length, character, and enum validation.

## Legacy migration

The migration is idempotent and creates a transactionally consistent SQLite backup before changing schema or data.

For every existing `users.team_account = 1` identity:

1. Insert a `legacy_team_accounts` record containing the original identity snapshot.
2. Mark the user disabled and revoke active sessions/API credentials.
3. Replace its username and email with deterministic reserved tombstone values that cannot collide, releasing the originals for normal registration or profile updates.
4. Preserve its `users.id`, submissions, contest rows, scores, and related history unchanged.

The migration supports dry-run reporting, records row counts, and can be safely rerun. A validation stage proves that all legacy rows remain reachable and that every released email/username is unique. It does not automatically guess ownership or link history.

## Submission visibility policy

The current behavior blocks an active participant from the entire global submissions page when any joined contest has a hidden scoreboard. It must be removed.

A centralized policy service controls every page and API that returns submissions:

- Practice submissions without a contest association remain governed by normal visibility.
- A contest submission is excluded from global feeds and public APIs while its contest is active and restricted.
- It becomes eligible for ordinary visibility automatically when the contest ends.
- The submitting user may see their own submission receipt inside the contest, but correctness/verdict information follows `show_verdict` until the contest ends.
- Site administrators and explicitly authorized contest staff may inspect restricted submissions.
- A hidden scoreboard does not hide unrelated submissions and is no longer used as a proxy for a global site lockout.

The query policy must be expressed in reusable service/query helpers and applied to HTML routes, JSON APIs, exports, counts, pagination queries, and analytics surfaces. Counts and timing metadata must not leak filtered records.

## Tournament boundary

This project retains current administrator control over linking teams to tournaments. New teams are not represented by a fake user and cannot enter a team contest until the later tournament project defines approved entries, roster locking, per-member authorization, shared team scoring, and conflict rules.

The data and service boundaries must make that later design straightforward, but this project will not quietly bolt new teams onto legacy `tournament_teams` semantics.

## Error handling

Expected conflicts return clear, non-sensitive messages: already on a team, team full, invitation resolved, code invalid/expired, stale page, insufficient role, or team suspended. Authorization failures use a consistent forbidden/not-found policy that does not leak private teams.

Database constraint errors are translated into domain errors. Unexpected failures preserve transaction atomicity, receive a request ID, and log enough context for administrators without logging tokens or credentials.

## Testing

### Unit and service tests

- Role/capability matrix for members, co-captains, captains, staff, and outsiders.
- Every valid and invalid state transition.
- Token generation, hashing, expiry, revocation, replay prevention, and constant-time verification path.
- Recent-password confirmation expiry and authorization-version invalidation.
- Audit event content and secret redaction.
- Submission visibility before, during, and after a contest.

### Database and concurrency tests

- Simultaneous joins cannot create a fifth active member.
- Simultaneous team creation/join cannot place one user in two teams.
- Captain transfer remains singular under competing requests.
- Code remaining-use counters cannot underflow or be double-spent.
- Failed mutations roll back both state and audit data.
- Migration reruns make no duplicate or destructive changes.

### Route and security tests

- CSRF rejection for every mutation.
- IDOR attempts against teams, members, invitations, codes, audit records, and legacy links.
- Role escalation, captain removal, forged target IDs, stale sessions, token replay, brute-force throttling, and unauthorized admin paths.
- Privacy checks for logged-out users, outsiders, members, and tournament publication boundaries.
- Global feed/API pagination and counts do not leak restricted submissions.

### Browser tests

- Create, invite, accept, code join, promote, remove, transfer, leave, archive, and admin override workflows.
- Responsive dashboard behavior, keyboard navigation, form errors, and accessible status messages.

## Rollout and rollback

1. Implement and test against isolated local database copies.
2. Run the migration in dry-run mode and inspect counts and invariants.
3. Take an explicit verified backup, run the local migration, and complete route/API/browser regression tests.
4. Deploy code to OVH without enabling new mutations until the production migration succeeds.
5. Take a fresh production SQLite backup, run the idempotent migration once, restart application services, and perform authenticated and anonymous smoke tests.
6. Monitor authentication failures, team mutations, constraint conflicts, email failures, and submission visibility errors.

Rollback restores the pre-migration database backup and previous application release together. No rollout step deletes legacy history. The new system should be deployed behind a configuration flag if the current release mechanism supports a safe flag; otherwise the migration and application release form one coordinated maintenance action.

## Acceptance criteria

- A verified user can create and manage a team without administrator action.
- Invitations and join codes work without allowing a fifth member or a second team membership.
- No new team has a shared login, email, password, API key, or session.
- Captains, co-captains, members, outsiders, and administrators receive exactly their designed permissions.
- Every sensitive mutation is authorized, rate-limited, CSRF-protected, and audited.
- Legacy team credentials cannot authenticate, their usernames/emails are reusable, and all historical rows remain intact.
- An administrator can link legacy history to a new team without rewriting original submissions.
- Restricted contest submissions remain absent from all global feeds/APIs until contest end, while unrelated submissions remain available.
- Migration, concurrency, adversarial security, regression, and browser tests pass locally and after OVH deployment.
