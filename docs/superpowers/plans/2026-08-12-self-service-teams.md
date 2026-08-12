# Secure Self-Service Teams Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace shared-login team accounts with secure four-person teams managed by individually authenticated TopsOJ users.

**Architecture:** Add an idempotent SQLite schema migration, a transaction-aware repository, a domain service that owns every state transition, and thin Flask blueprints under `/teams` and `/admin/teams`. Preserve the existing `/team` staff page, disable legacy team users without rewriting history, and enforce authorization through database state plus recent-password confirmation.

**Tech Stack:** Python 3.11, Flask, SQLite/WAL, SQLAlchemy engine behind CS50 SQL, Flask-WTF CSRF, Flask-Limiter, Jinja, pytest.

---

## File map

- Create `src/services/team_repository.py`: immediate SQLite transactions and team persistence only.
- Create `src/services/teams.py`: validation, authorization, token handling, domain errors, and state transitions.
- Create `src/services/team_security.py`: recent-password confirmation, token digests, and audit-safe request metadata.
- Create `src/views/teams.py`: member/captain routes under `/teams`.
- Create `src/templates/teams/no_team.html`: create/join/invitation inbox.
- Create `src/templates/teams/dashboard.html`: private roster and management dashboard.
- Create `src/templates/teams/confirm_password.html`: recent-password confirmation.
- Create `src/templates/email/team_event.html`: roster/security notification email.
- Create `src/templates/admin/teams.html`: administrator search and status list.
- Create `src/templates/admin/team_detail.html`: audited administrator overrides and legacy links.
- Create `src/assets/css/pages/teams.css`: scoped responsive team UI.
- Modify `src/migrate.py`: schema, triggers, indexes, legacy dry-run/migration, and invariants.
- Modify `src/synthetic/schema.py`: canonical fresh-install schema.
- Modify `src/tests/conftest.py`: canonical test schema and team fixtures.
- Modify `src/application.py`: register blueprint, block disabled accounts, remove incomplete email-2FA flow, add navigation context.
- Modify `src/helpers.py`: disabled-account login checks and recent-password helper integration.
- Modify `src/views/admin.py`: replace legacy creator route with redirects and register team admin operations.
- Modify `src/templates/layout.html`: team dashboard navigation; remove obsolete 2FA link.
- Modify `src/templates/settings.html`: remove obsolete 2FA control.
- Delete `src/templates/toggle2fa.html`: remove unsupported 2FA UI.
- Test with focused files under `src/tests/test_team_*.py`, then the complete suite.

### Task 1: Canonical team schema and idempotent migration

**Files:**
- Modify: `src/migrate.py`
- Modify: `src/synthetic/schema.py`
- Modify: `src/tests/conftest.py`
- Create: `src/tests/test_team_migration.py`

- [ ] **Step 1: Write failing migration tests**

Add tests that create a temporary legacy database, call `migrate.run_migrations`, and assert tables, partial unique indexes, triggers, and new user columns exist:

```python
def test_team_schema_is_idempotent_and_enforces_membership_invariants(tmp_path):
    path = tmp_path / "database.db"
    create_legacy_database(path)
    migrate_database(path)
    migrate_database(path)
    conn = sqlite3.connect(path)
    names = {row[0] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type IN ('table','index','trigger')")}
    assert {"teams", "team_memberships", "team_invitations",
            "team_join_codes", "team_audit_events",
            "legacy_team_accounts", "uq_active_team_per_user",
            "trg_team_capacity_insert"} <= names
    columns = {row[1] for row in conn.execute("PRAGMA table_info(users)")}
    assert {"account_status", "auth_version"} <= columns
```

- [ ] **Step 2: Run the migration tests and confirm failure**

Run: `..\.venv\Scripts\python.exe -m pytest tests/test_team_migration.py -q`

Expected: failure because the six team tables and user status columns do not exist.

- [ ] **Step 3: Add the canonical DDL**

Add `TEAM_DDL` to `migrate.py` and the equivalent DDL to `synthetic/schema.py`. Use these exact invariants:

```sql
CREATE TABLE IF NOT EXISTS teams (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  normalized_name TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','suspended','archived')),
  captain_user_id INTEGER NOT NULL,
  created_by_user_id INTEGER NOT NULL,
  created_at TEXT NOT NULL DEFAULT(datetime('now')),
  updated_at TEXT NOT NULL DEFAULT(datetime('now')),
  archived_at TEXT,
  version INTEGER NOT NULL DEFAULT 1
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_active_team_name
ON teams(normalized_name) WHERE status != 'archived';
CREATE TABLE IF NOT EXISTS team_memberships (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  team_id INTEGER NOT NULL,
  user_id INTEGER NOT NULL,
  role TEXT NOT NULL CHECK(role IN ('captain','co_captain','member')),
  status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','left','removed')),
  joined_at TEXT NOT NULL DEFAULT(datetime('now')),
  ended_at TEXT,
  added_by_user_id INTEGER NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_active_team_per_user
ON team_memberships(user_id) WHERE status='active';
CREATE UNIQUE INDEX IF NOT EXISTS uq_active_user_in_team
ON team_memberships(team_id,user_id) WHERE status='active';
CREATE UNIQUE INDEX IF NOT EXISTS uq_one_captain_per_team
ON team_memberships(team_id) WHERE status='active' AND role='captain';
CREATE TRIGGER IF NOT EXISTS trg_team_capacity_insert
BEFORE INSERT ON team_memberships WHEN NEW.status='active'
BEGIN
  SELECT CASE WHEN (SELECT COUNT(*) FROM team_memberships
    WHERE team_id=NEW.team_id AND status='active') >= 4
    THEN RAISE(ABORT, 'team_capacity') END;
END;
CREATE TRIGGER IF NOT EXISTS trg_team_capacity_update
BEFORE UPDATE OF status,team_id ON team_memberships
WHEN NEW.status='active' AND OLD.status!='active'
BEGIN
  SELECT CASE WHEN (SELECT COUNT(*) FROM team_memberships
    WHERE team_id=NEW.team_id AND status='active') >= 4
    THEN RAISE(ABORT, 'team_capacity') END;
END;
CREATE TABLE IF NOT EXISTS team_invitations (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  team_id INTEGER NOT NULL,
  target_user_id INTEGER NOT NULL,
  invited_by_user_id INTEGER NOT NULL,
  token_digest TEXT NOT NULL UNIQUE,
  status TEXT NOT NULL DEFAULT 'pending'
    CHECK(status IN ('pending','accepted','declined','revoked','expired')),
  expires_at TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT(datetime('now')),
  resolved_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_pending_team_invitation
ON team_invitations(team_id,target_user_id) WHERE status='pending';
CREATE TABLE IF NOT EXISTS team_join_codes (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  team_id INTEGER NOT NULL,
  code_digest TEXT NOT NULL UNIQUE,
  created_by_user_id INTEGER NOT NULL,
  expires_at TEXT NOT NULL,
  remaining_uses INTEGER NOT NULL CHECK(remaining_uses >= 0 AND remaining_uses <= 4),
  revoked_at TEXT,
  created_at TEXT NOT NULL DEFAULT(datetime('now'))
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_active_join_code
ON team_join_codes(team_id) WHERE revoked_at IS NULL AND remaining_uses > 0;
CREATE TABLE IF NOT EXISTS team_audit_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  team_id INTEGER NOT NULL,
  actor_user_id INTEGER NOT NULL,
  subject_user_id INTEGER,
  action TEXT NOT NULL,
  before_json TEXT,
  after_json TEXT,
  reason TEXT,
  request_id TEXT NOT NULL,
  network_digest TEXT,
  created_at TEXT NOT NULL DEFAULT(datetime('now'))
);
CREATE TABLE IF NOT EXISTS legacy_team_accounts (
  legacy_user_id INTEGER PRIMARY KEY,
  original_username TEXT NOT NULL,
  original_email TEXT,
  disabled_at TEXT NOT NULL,
  disabled_reason TEXT NOT NULL,
  linked_team_id INTEGER,
  linked_by_user_id INTEGER,
  linked_reason TEXT,
  linked_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_team_audit_team_time
ON team_audit_events(team_id,created_at DESC);
CREATE INDEX IF NOT EXISTS idx_team_invite_target_status
ON team_invitations(target_user_id,status,expires_at);
```

Add `account_status TEXT NOT NULL DEFAULT 'active'` and `auth_version INTEGER NOT NULL DEFAULT 1` through `COLUMN_MIGRATIONS`.

- [ ] **Step 4: Implement dry-run, backup, and invariant reporting**

Extend the migration summary with counts for legacy team identities, released usernames/emails, and preserved submission rows. In dry-run mode, roll back after all validation queries. Abort if tombstone values collide or any legacy user ID would be lost.

- [ ] **Step 5: Run migration tests**

Run: `..\.venv\Scripts\python.exe -m pytest tests/test_team_migration.py tests/test_migrate_complete.py -q`

Expected: all pass.

- [ ] **Step 6: Commit**

```powershell
git add src/migrate.py src/synthetic/schema.py src/tests/conftest.py src/tests/test_team_migration.py
git commit -m "feat: add secure team schema migration"
```

### Task 2: Atomic repository and concurrency constraints

**Files:**
- Create: `src/services/team_repository.py`
- Create: `src/tests/test_team_repository.py`

- [ ] **Step 1: Write failing repository tests**

Test `immediate_transaction`, team lookup, membership lookup, insert/update, token consumption, and audit insertion. Use two threads and two SQLite connections to prove only four joins and one active team per user survive.

```python
def test_parallel_fifth_join_is_rejected(team_repo, seeded_team):
    barrier = threading.Barrier(2)
    outcomes = []
    def join(uid):
        barrier.wait()
        try:
            team_repo.add_member(seeded_team, uid, "member", uid)
            outcomes.append("joined")
        except TeamCapacityError:
            outcomes.append("full")
    run_threads(join, [4, 5])
    assert sorted(outcomes) == ["full", "joined"]
    assert team_repo.active_member_count(seeded_team) == 4
```

- [ ] **Step 2: Run tests and confirm failure**

Run: `..\.venv\Scripts\python.exe -m pytest tests/test_team_repository.py -q`

Expected: import failure for `services.team_repository`.

- [ ] **Step 3: Implement transaction handling**

Use the SQLAlchemy engine already owned by `db` so production and tests use the correct file:

```python
@contextmanager
def immediate_transaction(sql_handle):
    connection = sql_handle._engine.connect()
    try:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()
```

Implement parameterized repository methods only. Translate SQLite messages `team_capacity`, unique active membership, and unique captain into `TeamCapacityError`, `AlreadyOnTeamError`, and `CaptainConflictError`. Never build SQL from request values.

- [ ] **Step 4: Run repository and database tests**

Run: `..\.venv\Scripts\python.exe -m pytest tests/test_team_repository.py tests/test_team_migration.py -q`

Expected: all pass repeatedly, including `--count=10` if pytest-repeat is installed.

- [ ] **Step 5: Commit**

```powershell
git add src/services/team_repository.py src/tests/test_team_repository.py
git commit -m "feat: add atomic team repository"
```

### Task 3: Security helpers and domain service

**Files:**
- Create: `src/services/team_security.py`
- Create: `src/services/teams.py`
- Create: `src/tests/test_team_service.py`
- Create: `src/tests/test_team_security.py`
- Modify: `src/default_settings.py`

- [ ] **Step 1: Write failing validation, token, role, and transition tests**

Cover name normalization, verified/enabled users, role matrix, code expiry/replay, invite targeting, promotion, removal, transfer, leaving, suspension, and audit redaction.

```python
def test_join_code_is_single_purpose_and_never_stored_plaintext(service, repo):
    code = service.create_join_code(captain_id=1, team_id=7, expires_in=3600, uses=1)
    row = repo.active_join_code(7)
    assert code not in row["code_digest"]
    service.join_with_code(actor_id=2, plaintext=code)
    with pytest.raises(InvalidCredentialError):
        service.join_with_code(actor_id=3, plaintext=code)

def test_co_captain_cannot_transfer_captaincy(service):
    with pytest.raises(ForbiddenTeamAction):
        service.transfer_captaincy(actor_id=2, team_id=7, target_user_id=3)
```

- [ ] **Step 2: Run tests and confirm failure**

Run: `..\.venv\Scripts\python.exe -m pytest tests/test_team_service.py tests/test_team_security.py -q`

Expected: module import failures.

- [ ] **Step 3: Implement security primitives**

Add `TEAM_TOKEN_PEPPER`, `TEAM_REAUTH_SECONDS=900`, invite lifetime, code lifetime, and maximum code uses to `default_settings.py`. In production, reject the default/empty pepper.

```python
def digest_team_token(token: str, pepper: str) -> str:
    return hmac.new(pepper.encode(), token.encode(), hashlib.sha256).hexdigest()

def new_team_token() -> str:
    return secrets.token_urlsafe(32)

def normalize_team_name(value: str) -> tuple[str, str]:
    display = " ".join((value or "").split())
    if not 3 <= len(display) <= 48 or not TEAM_NAME_RE.fullmatch(display):
        raise InvalidTeamNameError()
    return display, unicodedata.normalize("NFKC", display).casefold()
```

- [ ] **Step 4: Implement the domain service**

Each service method opens one immediate transaction, loads the actor and current membership, calls a shared `require_capability`, mutates state, increments team/user authorization versions where relevant, and appends an audit event before commit. Return immutable dictionaries; do not return database connections or secret digests.

- [ ] **Step 5: Run service tests**

Run: `..\.venv\Scripts\python.exe -m pytest tests/test_team_service.py tests/test_team_security.py -q`

Expected: all pass.

- [ ] **Step 6: Commit**

```powershell
git add src/services/team_security.py src/services/teams.py src/default_settings.py src/tests/test_team_service.py src/tests/test_team_security.py
git commit -m "feat: add audited team domain service"
```

### Task 4: Disabled accounts, recent-password confirmation, and 2FA removal

**Files:**
- Modify: `src/helpers.py`
- Modify: `src/application.py`
- Modify: `src/templates/settings.html`
- Modify: `src/templates/layout.html`
- Delete: `src/templates/toggle2fa.html`
- Create: `src/tests/test_team_auth_security.py`

- [ ] **Step 1: Write failing authentication tests**

```python
def test_disabled_legacy_user_cannot_login(client, database):
    seed_user(database, username="legacy", account_status="disabled", team_account=1)
    response = client.post("/login", data={"username": "legacy", "password": "password123"})
    assert response.status_code == 403
    with client.session_transaction() as state:
        assert "user_id" not in state

def test_sensitive_team_action_requires_recent_password(client, logged_in_captain):
    response = client.post("/teams/7/join-code", data={"expires_in": "3600"})
    assert response.status_code == 428
```

- [ ] **Step 2: Run tests and confirm failure**

Run: `..\.venv\Scripts\python.exe -m pytest tests/test_team_auth_security.py -q`

Expected: disabled user can still authenticate and reauthentication route does not exist.

- [ ] **Step 3: Block disabled accounts consistently**

Update `login_chk`, `api_login_chk`, API-key authentication, and session request validation to reject `account_status != 'active'`. Compare the password hash before returning a generic authentication failure where account enumeration would otherwise occur. Clear/regenerate sessions when `auth_version` differs from the database.

- [ ] **Step 4: Add recent-password confirmation**

On successful password confirmation, store `session['password_confirmed_at'] = int(time.time())` and regenerate the server-side session ID. Provide a decorator/helper that returns HTTP 428 for HTML actions and structured 403 for APIs when the timestamp is absent or older than `TEAM_REAUTH_SECONDS`.

- [ ] **Step 5: Remove incomplete email-2FA behavior**

Delete the `rows[0]['twofa']` login branch, toggle route, settings control, navigation control, and template. Leave the database column untouched for compatibility. Add a regression assertion that a legacy `twofa=1` row logs in normally after correct password and verification.

- [ ] **Step 6: Run auth suites**

Run: `..\.venv\Scripts\python.exe -m pytest tests/test_team_auth_security.py tests/test_login.py tests/test_api.py tests/test_rate_limits.py -q`

Expected: all pass.

- [ ] **Step 7: Commit**

```powershell
git add src/helpers.py src/application.py src/templates/settings.html src/templates/layout.html src/tests/test_team_auth_security.py
git rm src/templates/toggle2fa.html
git commit -m "security: disable legacy identities and require reauthentication"
```

### Task 5: Self-service team blueprint and route security

**Files:**
- Create: `src/views/teams.py`
- Modify: `src/application.py`
- Create: `src/tests/test_team_routes.py`
- Create: `src/tests/test_team_csrf_and_idor.py`

- [ ] **Step 1: Write failing route contract tests**

Cover GET `/teams`, POST create/invite/accept/decline/join-code/join/role/remove/leave/transfer/archive, method safety, CSRF, stale version, and outsiders guessing IDs.

```python
def test_outsider_cannot_remove_member(client, login, seeded_team):
    login(user_id=99)
    response = client.post("/teams/7/members/2/remove", data={"version": "1"})
    assert response.status_code in {403, 404}
    assert active_member_ids(7) == {1, 2, 3}

def test_get_never_mutates_join_code(client, captain_login):
    assert client.get("/teams/7/join-code/revoke").status_code == 405
```

- [ ] **Step 2: Run tests and confirm failure**

Run: `..\.venv\Scripts\python.exe -m pytest tests/test_team_routes.py tests/test_team_csrf_and_idor.py -q`

Expected: 404 for the new routes.

- [ ] **Step 3: Implement and register the blueprint**

Create `teams = Blueprint('teams', __name__)`, register it with `url_prefix='/teams'`, apply `@login_required`, specific limiter rules, CSRF defaults, and the service methods. Route handlers parse primitive form values, call one service method, translate domain errors, flash a message, and redirect. They never issue membership SQL.

- [ ] **Step 4: Add rate limits**

Use account-aware keys for authenticated actions and remote-address fallback. Apply strict limits to code attempts (`10/minute;50/hour`), creation (`3/day`), invitations (`20/hour`), and sensitive roster changes (`30/hour`). Ensure production uses shared Flask-Limiter storage before deployment.

- [ ] **Step 5: Run route and security tests**

Run: `..\.venv\Scripts\python.exe -m pytest tests/test_team_routes.py tests/test_team_csrf_and_idor.py tests/test_rate_limits.py -q`

Expected: all pass.

- [ ] **Step 6: Commit**

```powershell
git add src/views/teams.py src/application.py src/tests/test_team_routes.py src/tests/test_team_csrf_and_idor.py
git commit -m "feat: add self-service team routes"
```

### Task 6: Private team dashboard and notifications

**Files:**
- Create: `src/templates/teams/no_team.html`
- Create: `src/templates/teams/dashboard.html`
- Create: `src/templates/teams/confirm_password.html`
- Create: `src/templates/email/team_event.html`
- Create: `src/assets/css/pages/teams.css`
- Modify: `src/templates/layout.html`
- Create: `src/tests/test_team_templates.py`
- Create: `src/tests/test_team_notifications.py`

- [ ] **Step 1: Write failing privacy and rendering tests**

Assert outsiders and logged-out visitors never receive roster usernames; members see all active roster names; member/captain controls differ; token digests never render; notification recipients are individual verified emails.

- [ ] **Step 2: Run tests and confirm failure**

Run: `..\.venv\Scripts\python.exe -m pytest tests/test_team_templates.py tests/test_team_notifications.py -q`

Expected: templates are missing.

- [ ] **Step 3: Build accessible templates**

Use server-rendered forms with CSRF tokens, explicit labels, confirmation copy, and POST actions. Render join-code plaintext only in the one response immediately after creation; subsequent dashboard renders show metadata only. Add `/teams` to authenticated navigation without changing the existing `/team` staff page.

- [ ] **Step 4: Add post-commit notification delivery**

After a committed service result, send invitation, member removal, role, ownership, suspension, and archival messages through `send_email`. Log a delivery failure with request/team/event ID, but never reverse a committed membership change.

- [ ] **Step 5: Run UI tests**

Run: `..\.venv\Scripts\python.exe -m pytest tests/test_team_templates.py tests/test_team_notifications.py tests/test_styles.py -q`

Expected: all pass.

- [ ] **Step 6: Commit**

```powershell
git add src/templates/teams src/templates/email/team_event.html src/assets/css/pages/teams.css src/templates/layout.html src/tests/test_team_templates.py src/tests/test_team_notifications.py
git commit -m "feat: add private team dashboard"
```

### Task 7: Administrator controls and legacy history linking

**Files:**
- Modify: `src/views/admin.py`
- Create: `src/templates/admin/teams.html`
- Create: `src/templates/admin/team_detail.html`
- Modify: `src/templates/admin/console.html`
- Modify: `src/templates/admin/createteamaccount.html`
- Create: `src/tests/test_team_admin.py`
- Create: `src/tests/test_legacy_team_migration.py`

- [ ] **Step 1: Write failing admin and legacy preservation tests**

Seed a legacy team user with submissions and contest points, migrate it, and assert authentication is blocked, originals are released, IDs/history remain, admin linking changes only `legacy_team_accounts.linked_team_id`, and every override requires a reason and recent password.

- [ ] **Step 2: Run tests and confirm failure**

Run: `..\.venv\Scripts\python.exe -m pytest tests/test_team_admin.py tests/test_legacy_team_migration.py -q`

Expected: admin team routes and migration behavior are absent.

- [ ] **Step 3: Implement legacy tombstoning**

Use deterministic reserved values such as `__legacy_team_<id>` and `legacy-team-<id>@disabled.invalid`, after recording snapshots in the admin-only `legacy_team_accounts` table. Never render the original email outside the audited administrator detail view. Set `account_status='disabled'`, clear API keys, increment `auth_version`, and preserve the original user ID.

- [ ] **Step 4: Build administrator routes and UI**

Add search/list/detail plus suspend/restore/rename/archive/dissolve/roster/captain/link-history POST routes. Apply `@admin_required`, recent-password confirmation, CSRF, rate limits, required reason, and service-layer override methods. Replace `/admin/createteamaccount` with a 301/302 redirect to `/admin/teams` and remove the form.

- [ ] **Step 5: Run admin and migration tests**

Run: `..\.venv\Scripts\python.exe -m pytest tests/test_team_admin.py tests/test_legacy_team_migration.py tests/test_admin.py -q`

Expected: all pass.

- [ ] **Step 6: Commit**

```powershell
git add src/views/admin.py src/templates/admin/teams.html src/templates/admin/team_detail.html src/templates/admin/console.html src/templates/admin/createteamaccount.html src/tests/test_team_admin.py src/tests/test_legacy_team_migration.py src/migrate.py
git commit -m "feat: add audited team administration and legacy linking"
```

### Task 8: Adversarial integration and browser coverage

**Files:**
- Create: `src/tests/test_team_adversarial.py`
- Create: `src/tests/test_team_browser_contract.py`
- Modify: `src/tests/test_team_routes.py`

- [ ] **Step 1: Add adversarial cases**

Test forged IDs, Unicode-confusable names, stale versions, role races, invitation replay, join-code brute force, code use under concurrency, captain self-removal, last-captain demotion, suspended teams, disabled users, expired reauth, CSRF, open redirects, secret logging, and administrator actions without reasons.

- [ ] **Step 2: Run the focused security suite**

Run: `..\.venv\Scripts\python.exe -m pytest tests/test_team_*.py tests/test_rate_limits.py tests/test_security_headers.py -q`

Expected: all pass with no resource warnings originating from team code.

- [ ] **Step 3: Run the complete suite**

Run: `..\.venv\Scripts\python.exe -m pytest tests -q`

Expected: all existing and new tests pass.

- [ ] **Step 4: Run browser QA locally**

Start the app on port 3000 against a migrated database copy. Verify create, invite, accept, join code, promotion, transfer, leave, archive, admin suspension, keyboard flow, mobile layout, console errors, and network responses. Capture desktop/mobile screenshots for review.

- [ ] **Step 5: Commit fixes and tests**

```powershell
git add src/tests/test_team_adversarial.py src/tests/test_team_browser_contract.py src/tests/test_team_routes.py
git commit -m "test: harden team system against abuse"
```

### Task 9: Local migration rehearsal and deployment readiness

**Files:**
- Modify: `README.md`
- Create: `docs/operations/team-system-rollout.md`

- [ ] **Step 1: Rehearse migration on a copy**

Use SQLite's backup API or copy only while the app is stopped. Run:

```powershell
Set-Location src
..\.venv\Scripts\python.exe migrate.py --database database.rehearsal.db --dry-run
..\.venv\Scripts\python.exe migrate.py --database database.rehearsal.db --yes
..\.venv\Scripts\python.exe migrate.py --database database.rehearsal.db --yes
```

Expected: first run reports intended schema/data changes, second applies them with a backup, third reports no changes. Validate legacy submission and score counts before/after.

- [ ] **Step 2: Document required production configuration**

Document `TOPSOJ_TEAM_TOKEN_PEPPER`, shared `TOPSOJ_RATELIMIT_STORAGE_URI`, backup location, migration command, smoke tests, rollback pairing, and audit-log monitoring. Generate the pepper with a cryptographic generator; never commit it.

- [ ] **Step 3: Run final verification**

Run: `..\.venv\Scripts\python.exe -m pytest tests -q`

Run: `git diff --check`

Expected: full suite passes and no whitespace errors exist in scoped changes.

- [ ] **Step 4: Commit**

```powershell
git add README.md docs/operations/team-system-rollout.md
git commit -m "docs: add secure team rollout runbook"
```

### Task 10: GitHub and OVH deployment

**Files:**
- No source changes expected; operational commands only.

- [ ] **Step 1: Push the reviewed branch**

Run `git log --oneline origin/tools/aops-problem-import..HEAD` and inspect every outgoing commit. Push only after the complete local suite and migration rehearsal pass:

```powershell
git push origin tools/aops-problem-import
```

- [ ] **Step 2: Discover and record live service paths without mutation**

SSH to OVH, then run `pwd`, `systemctl list-units --type=service | grep -Ei 'topsoj|gunicorn'`, and inspect the service unit's `WorkingDirectory` and `ExecStart`. Confirm current git revision and database path before deployment.

- [ ] **Step 3: Back up and deploy in a maintenance window**

Stop only the discovered TopsOJ application service, take a SQLite online/closed backup, fast-forward the deployed branch, install locked dependencies, run `python migrate.py --dry-run`, then `python migrate.py --yes`. Verify the backup file exists and is non-empty before restarting.

- [ ] **Step 4: Restart and smoke-test**

Restart the discovered application service and reload Nginx only if its configuration changed. Check service status and recent logs, then test anonymous login rejection for legacy identities, ordinary login, `/teams`, create/join/role flows with disposable accounts, admin search, health endpoint, and restricted submission visibility.

- [ ] **Step 5: Roll back on failed invariants**

If migration or smoke tests fail, stop the app, restore the paired pre-deploy code revision and SQLite backup, restart, and re-run health/login/submission smoke tests. Do not attempt ad-hoc data edits on production.
