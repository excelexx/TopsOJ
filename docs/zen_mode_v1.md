# Zen Mode v1

## UX Spec
- **Modes**
  - **Focus**: Single tag or skill focus; repeat the same tag until user exits or tag pool is exhausted.
  - **Ladder**: Gradually increases difficulty based on recent correctness streaks (e.g., easy → medium → hard).
  - **Random**: Uniform random selection across eligible items with safeguards for variety.
- **Default settings**
  - Mode: **Focus**
  - Content type: **Text-only** (no images)
  - Difficulty: **Auto** (uses mode-specific rules)
  - Session length: **Unlimited** until user exits
  - Feedback: **Immediate** after submission
- **Eligibility rules**
  - **Text-only default**: Items with required images are excluded unless the user explicitly enables images.
  - Items must be published and not marked deleted/archived.
  - Items must have at least one tag for variety safeguards.
  - Items must have an available statement; missing statements are excluded.
- **Submit/feedback/skip/reveal behavior**
  - **Submit**: Records attempt, locks answer input, shows correctness and optional explanation.
  - **Feedback**: Immediate by default; can be toggled to delayed in settings.
  - **Skip**: Marks as skipped, does not affect streak, still counts toward anti-repeat suppression.
  - **Reveal**: Shows official solution and flags attempt as revealed (affects next selection in Ladder).
- **Anti-repeat and tag variety safeguards**
  - Suppress items shown in the last **N=20** selections (configurable).
  - Enforce at least **2 unique tags** across the last **5** items; if not possible, fall back to best-effort.
  - In Focus mode, allow repeats only if tag pool is exhausted.
- **Image/missing statement handling**
  - If an item requires images and images are disabled, exclude it from selection.
  - If the statement is missing or empty, exclude it and log a data-quality warning.

## Backend Routes
- `GET /api/zen-mode/config`
  - Returns defaults, available modes, and capability flags (image support).
- `POST /api/zen-mode/session`
  - Creates a session and returns the first item.
- `POST /api/zen-mode/next`
  - Returns the next item based on mode and session state.
- `POST /api/zen-mode/submit`
  - Submits an answer; returns correctness and feedback.
- `POST /api/zen-mode/skip`
  - Skips current item; returns next item.
- `POST /api/zen-mode/reveal`
  - Reveals solution; returns solution content and next-item metadata.

## DB Queries
- **Fetch eligible items (text-only default)**
  - Filter: `published = true`, `archived = false`, `deleted_at IS NULL`, `statement IS NOT NULL`, `statement <> ''`, `requires_images = false`.
- **Recent history**
  - Pull last `N=20` item IDs for anti-repeat.
- **Tag variety**
  - Count distinct tags for last `5` items; prefer items introducing new tags.

## Migration SQL
```sql
-- Session tracking
CREATE TABLE zen_mode_sessions (
  id BIGSERIAL PRIMARY KEY,
  user_id BIGINT NOT NULL,
  mode TEXT NOT NULL,
  allow_images BOOLEAN NOT NULL DEFAULT FALSE,
  created_at TIMESTAMP NOT NULL DEFAULT NOW(),
  updated_at TIMESTAMP NOT NULL DEFAULT NOW()
);

-- Attempts tracking
CREATE TABLE zen_mode_attempts (
  id BIGSERIAL PRIMARY KEY,
  session_id BIGINT NOT NULL REFERENCES zen_mode_sessions(id),
  item_id BIGINT NOT NULL,
  action TEXT NOT NULL, -- submit|skip|reveal
  correct BOOLEAN,
  created_at TIMESTAMP NOT NULL DEFAULT NOW()
);

CREATE INDEX zen_mode_attempts_session_idx ON zen_mode_attempts(session_id);
CREATE INDEX zen_mode_attempts_item_idx ON zen_mode_attempts(item_id);
```

## Selection Algorithm
1. Load session settings (mode, allow_images, last attempts).
2. Build eligible pool using eligibility rules and image/statement filters.
3. Exclude recently seen items (last N=20), unless pool is exhausted.
4. Apply mode-specific selection:
   - **Focus**: Restrict to a single tag (session tag). If exhausted, pick a new tag.
   - **Ladder**: Choose difficulty based on streak (e.g., 0–2 correct: easy; 3–4: medium; 5+: hard). If revealed, reduce streak by 1.
   - **Random**: Uniform random with tag variety preference.
5. Apply tag variety safeguard to prefer items adding new tags vs. last 5.
6. Return the selected item and metadata (difficulty, tags, allow_images).

## Frontend Layout
- **Header**: Mode selector, image toggle, streak indicator.
- **Main panel**: Statement, input area, and media slot (hidden for text-only).
- **Action row**: Submit, Skip, Reveal buttons.
- **Feedback panel**: Correctness, explanation, and tags.
- **Footer**: Next item preview and session settings.

## Edge Cases
- Empty eligible pool (no text-only items): show a prompt to enable images or widen filters.
- Tagless items: exclude by default to protect variety safeguards.
- Pool exhausted after anti-repeat: relax anti-repeat and log an event.
- Missing statement detected post-fetch: fail selection and re-run selection.

## Testing Checklist
- Start session with defaults; verify text-only filtering.
- Focus mode stays within a single tag until exhausted.
- Ladder mode increases difficulty on streak; reveal lowers streak impact.
- Random mode respects anti-repeat and tag variety.
- Skip does not change streak but blocks immediate repeats.
- Items with missing statement or required images are excluded unless enabled.
