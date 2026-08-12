# Contest Submission Visibility Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Hide only restricted active-contest submissions from global surfaces and publish them automatically when the contest ends.

**Architecture:** Centralize visibility as a parameterized SQL predicate plus policy functions in one service. Apply the same predicate to global HTML rows/counts and public aggregate/API queries, while retaining explicit staff access and existing in-contest verdict rules.

**Tech Stack:** Python 3.11, Flask, SQLite, pytest.

---

## File map

- Create `src/services/submission_visibility.py`: policy predicates and query parameters.
- Modify `src/application.py`: remove the global lockout and filter global rows/counts.
- Modify `src/views/api.py`: filter public/global aggregates that read submissions.
- Modify `src/views/admin.py`: keep explicit privileged access and document the bypass.
- Create `src/tests/test_submission_visibility.py`: policy and route regression tests.
- Create `src/tests/test_submission_visibility_api.py`: public API/count leak tests.

### Task 1: Central visibility policy

**Files:**
- Create: `src/services/submission_visibility.py`
- Create: `src/tests/test_submission_visibility.py`

- [ ] **Step 1: Write failing policy tests**

```python
def test_public_predicate_allows_practice_and_ended_contest_rows(database):
    seed_visibility_matrix(database)
    rows = database.execute(
        "SELECT s.id FROM submissions s LEFT JOIN contests c ON c.id=s.contest_id "
        f"WHERE {public_submission_predicate('s', 'c')} ORDER BY s.id")
    assert [row["id"] for row in rows] == [1, 3, 4]

def test_policy_does_not_treat_hidden_scoreboard_as_global_user_lockout(client):
    login_participant_in_active_restricted_contest(client)
    response = client.get("/submissions")
    assert response.status_code == 200
    assert b"unrelated-practice" in response.data
    assert b"restricted-contest" not in response.data
```

- [ ] **Step 2: Run tests and confirm failure**

Run: `..\.venv\Scripts\python.exe -m pytest tests/test_submission_visibility.py -q`

Expected: import failure and current `/submissions` redirect.

- [ ] **Step 3: Implement reusable predicates**

```python
def public_submission_predicate(submission_alias="s", contest_alias="c"):
    return (
        f"({submission_alias}.contest_id IS NULL OR "
        f"{contest_alias}.id IS NULL OR "
        f"{contest_alias}.end <= datetime('now') OR "
        f"{contest_alias}.scoreboard_visible = 1)"
    )

def can_staff_view_restricted_submissions():
    return check_perm(["ADMIN", "SUPERADMIN", "CONTENT_MANAGER"])
```

Keep contest staff authorization separate and require a contest ID; never turn it into a global bypass for ordinary users.

- [ ] **Step 4: Run policy tests**

Run: `..\.venv\Scripts\python.exe -m pytest tests/test_submission_visibility.py -q`

Expected: unit tests pass; route test remains failing until Task 2.

- [ ] **Step 5: Commit**

```powershell
git add src/services/submission_visibility.py src/tests/test_submission_visibility.py
git commit -m "security: centralize submission visibility policy"
```

### Task 2: Global submissions page and pagination

**Files:**
- Modify: `src/application.py`
- Modify: `src/tests/test_submission_visibility.py`

- [ ] **Step 1: Add row/count/filter regression tests**

Test anonymous users, active contest participants, unrelated users, ended contests, visible-scoreboard contests, username/problem/correct filters, and page counts. Assert the HTML count equals the filtered row universe and no restricted username/problem/timestamp leaks.

- [ ] **Step 2: Remove the participant-wide redirect**

Delete the `contest_users` query and redirect at the start of `user_submissions`. Join `contests c ON c.id=submissions.contest_id` in both the count and row query, and append `public_submission_predicate('submissions','c')` before caller-provided filters.

- [ ] **Step 3: Run route tests**

Run: `..\.venv\Scripts\python.exe -m pytest tests/test_submission_visibility.py tests/test_redirect.py -q`

Expected: all pass.

- [ ] **Step 4: Commit**

```powershell
git add src/application.py src/tests/test_submission_visibility.py
git commit -m "fix: scope global submission embargo to contest rows"
```

### Task 3: Public APIs and aggregate leak prevention

**Files:**
- Modify: `src/views/api.py`
- Create: `src/tests/test_submission_visibility_api.py`

- [ ] **Step 1: Write failing API leak tests**

Seed one practice solve, one active restricted-contest solve, and one ended-contest solve. Verify `/api/weeklylb` and annual-report cross-user ranking totals exclude the restricted row while owner-only personal fields follow their documented policy. Verify pagination/count responses expose no restricted record metadata.

- [ ] **Step 2: Inventory global submission reads**

For every `FROM submissions` query in `views/api.py`, classify it as owner-only, staff-only, or global aggregate in a code comment adjacent to the query. Apply the centralized predicate to global aggregates and preserve owner-only contest receipt behavior without exposing hidden verdicts.

- [ ] **Step 3: Update weekly and annual aggregates**

Join contests for global subqueries and add the predicate. Use the same filtered universe for denominator and ranking CTEs so restricted submissions cannot affect ranks indirectly.

- [ ] **Step 4: Run API and annual-report tests**

Run: `..\.venv\Scripts\python.exe -m pytest tests/test_submission_visibility_api.py tests/test_api.py tests/test_api_robustness.py -q`

Expected: all pass, including the annual-report cases added to `test_submission_visibility_api.py`.

- [ ] **Step 5: Commit**

```powershell
git add src/views/api.py src/tests/test_submission_visibility_api.py
git commit -m "security: prevent restricted submission leaks in APIs"
```

### Task 4: Staff access, full regression, and deployment integration

**Files:**
- Modify: `src/views/admin.py`
- Modify: `src/tests/test_submission_visibility.py`
- Modify: `docs/operations/team-system-rollout.md`

- [ ] **Step 1: Prove privileged access is explicit**

Add tests that ordinary users cannot call admin submission routes, administrators can view restricted rows through `/admin/submissions`, and contest-specific staff access does not grant global admin access.

- [ ] **Step 2: Document and annotate the admin bypass**

Keep `/admin/submissions` behind its existing permission decorator and add a short code comment explaining that it intentionally does not use the public predicate. Do not duplicate staff rows into a public endpoint.

- [ ] **Step 3: Run all visibility and contest tests**

Run: `..\.venv\Scripts\python.exe -m pytest tests/test_submission_visibility*.py tests/test_contest*.py tests/test_api*.py -q`

Expected: all pass.

- [ ] **Step 4: Run the complete suite and browser smoke test**

Run: `..\.venv\Scripts\python.exe -m pytest tests -q`

In the local browser, verify an active participant can open `/submissions`, sees unrelated practice rows, cannot see restricted contest rows, and sees those rows after moving the contest end into the past on the disposable database.

- [ ] **Step 5: Add visibility checks to rollout runbook and commit**

```powershell
git add src/views/admin.py src/tests/test_submission_visibility.py docs/operations/team-system-rollout.md
git commit -m "test: verify contest submission embargo boundaries"
```

Deploy this plan in the same reviewed release as the team foundation, but verify it independently before and after the OVH restart.
