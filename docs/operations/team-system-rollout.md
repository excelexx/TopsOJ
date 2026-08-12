# Team system rollout and rollback

This runbook covers the secure, individual-account team system. It intentionally
does not cover tournament enrollment architecture, pushing Git branches, or
deploying to OVH.

## Canonical local workspace

- Repository: `C:\Jerry\Important\TopsOJ`
- Feature worktree: `C:\Jerry\Important\TopsOJ\.worktrees\secure-self-service-teams`
- Feature branch: `feature/secure-self-service-teams`
- Local Python: `C:\Jerry\Important\TopsOJ\.venv\Scripts\python.exe`

Do not run development commands from the retired source directory. Keep that
directory until the canonical workspace has survived a normal backup cycle.

## Required production configuration

Set these in the service manager, never in Git:

- `TOPSOJ_TEAM_TOKEN_PEPPER`: a persistent cryptographically random secret of
  at least 32 bytes. Generate it with `python -c "import secrets; print(secrets.token_hex(48))"`.
  Rotating it invalidates every outstanding invitation and join code.
- `TOPSOJ_RATELIMIT_STORAGE_URI`: a shared limiter backend such as Redis. The
  default `memory://` is acceptable for local development only and does not
  coordinate limits between Gunicorn workers.

Restrict the pepper and SQLite backup files to the application account. Never
print either secret to deployment logs.

## Preflight

1. Record the exact code revision, service unit, working directory, database
   path, database size, and SHA-256 hash.
2. Confirm the complete test suite passes from the feature worktree:

   ```powershell
   Set-Location C:\Jerry\Important\TopsOJ\.worktrees\secure-self-service-teams\src
   C:\Jerry\Important\TopsOJ\.venv\Scripts\python.exe -m pytest -q
   ```

3. Stop mutation traffic or enter a maintenance window. Confirm no unexpected
   SQLite WAL remains before making a filesystem copy.
4. Take a transactionally consistent database backup. `migrate.py` also creates
   `backups/migrations/database.db.bak-<timestamp>` automatically before it
   writes, but this does not replace the release-level backup.
5. Verify the backup is non-empty, opens successfully, and returns `ok` from
   `PRAGMA integrity_check`.

## Migration

Run from the deployed `src` directory against the explicitly verified database:

```powershell
python migrate.py --database C:\absolute\path\to\database.db --dry-run
python migrate.py --database C:\absolute\path\to\database.db --yes
python migrate.py --database C:\absolute\path\to\database.db --dry-run
```

The final dry run must say the schema is already up to date. The migration:

- preserves legacy user IDs, submissions, points, and history;
- snapshots legacy shared-login identities in `legacy_team_accounts`;
- tombstones and disables those login identities;
- revokes their API keys and existing sessions; and
- creates the team tables, constraints, indexes, triggers, and audit log.

For the current canonical-data rehearsal, 112 legacy identities were disabled,
all 6,999 submissions belonging to them remained attached, all 136,635 total
submissions remained present, the second run was a no-op, and SQLite integrity
was `ok`. The canonical database itself was not modified.

## Smoke checks

After starting the application, verify:

- `/healthz`, `/`, login, logout, and an ordinary problem page;
- a user can create one team and cannot create a second active team;
- username invitations and join codes work, cannot be replayed, and enforce the
  four-person cap;
- only the captain can promote co-captains, transfer captaincy, or archive;
- sensitive roster changes require a recent password confirmation;
- disabled legacy identities and their API keys cannot authenticate;
- restricted live-contest submissions do not appear in public feeds, counts,
  rankings, reports, or analytics, but appear automatically after the contest;
- admins can inspect and veto teams only with reauthentication and a reason;
- `team_audit_events` records mutations without plaintext invitation or join
  secrets; and
- application logs have no migration, authorization, limiter, or database-lock
  errors.

## Rollback

Code and database are a pair. If migration or smoke checks fail:

1. Stop the application service.
2. Preserve the failed database and logs for diagnosis.
3. Restore the exact pre-migration SQLite backup, including a clean handling of
   any `-wal` and `-shm` files.
4. Restore the exact previous code revision and configuration.
5. Start the service and repeat health, login, submission, and visibility smoke
   checks.

Do not attempt ad-hoc table deletion or identity reconstruction. No current
rollout step deletes legacy submission history, so paired restoration is the
fast and reliable recovery path.

## Current release status

Local implementation and rehearsal only. Nothing in this runbook authorizes a
Git push, merge, DNS change, migration of the canonical database, or OVH deploy.
