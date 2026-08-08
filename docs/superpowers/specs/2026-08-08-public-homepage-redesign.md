# Public Homepage Redesign

## Scope

Redesign only the logged-out TopsOJ homepage. The authenticated homepage and the rest of the application retain their current structure and behavior. The implementation remains server-rendered Jinja, Bootstrap-compatible, and progressively enhanced with lightweight vanilla JavaScript.

## Objective

Present TopsOJ as a serious, contemporary mathematics organization and practice platform. The page should feel like a premium mathematical journal: precise, editorial, credible to students, educators, sponsors, and partners, while remaining energetic enough for competitive-math users.

## Visual Direction

Preserve the existing brand colors: oxblood and burgundy as the primary field colors, warm cream as the paper surface, rose as a restrained accent, and charcoal for text and rules. Do not introduce a generic blue SaaS palette.

The signature visual language is a mathematical journal:

- Oversized serif display typography paired with a quiet, highly legible sans-serif body face.
- A disciplined editorial grid, thin rules, section numbers, marginal notes, and theorem-like labels.
- Restrained geometric linework and mathematical notation used as composition, not decoration overload.
- Mostly square or lightly rounded surfaces; no excessive pill-shaped cards, glassmorphism, neon gradients, or floating-dashboard clichés.
- Subtle paper texture or grain created efficiently in CSS.

## Information Architecture

### 1. Masthead and navigation

Keep all important public navigation destinations and authentication actions. Simplify their visual hierarchy so the TopsOJ mark, principal sections, Log In, and Register are immediately clear. The mobile navigation remains keyboard-accessible and uses the existing Bootstrap collapse behavior.

### 2. Editorial hero

Lead with the approved positioning:

> Mathematics, practiced with purpose.

Supporting copy should preserve the current meaning: TopsOJ offers thousands of contest problems, original competitions, progress tracking, and focused tools, and is a registered nonprofit. Primary actions are **Start practicing** and **Log in**. A secondary text action may lead into the page.

The opposing half of the hero contains a representative mathematical problem/excerpt card. It is illustrative, not interactive, and must not imply live user data. A restrained diagram or notation treatment gives the hero a recognizable mathematical identity.

### 3. Proof and credibility rail

Immediately establish trust using only defensible claims: the size of the problem collection where an authoritative value is available, nonprofit status, contest/community activity, and other existing verified facts. Avoid fabricated live counters.

### 4. Platform feature stories

Replace the current uniform feature-card grid with an editorial story grid for:

- Practice and the problem collection
- Original and archived contests
- Math Gym and Triangulate
- Courses and structured learning
- Rankings and progress
- Community

Preserve the substance of the existing copy while tightening repetition and awkward wording. Each story has a specific action and a visual hierarchy, rather than six identical marketing cards.

### 5. Sponsors and partners

Keep the existing sponsor and partner content prominent and factual. Present it as an institutional credibility section with clean logo treatment, strong names, and external-link indicators. Remote images retain meaningful alternative text and lazy loading.

### 6. Testimonials

Preserve authentic testimonial wording and real credentials. Use an editorial pull-quote layout rather than generic cards or a carousel. Do not invent or paraphrase endorsements.

### 7. Closing invitation and footer

End with a concise invitation to begin practicing, paired with Register and Explore problems actions. Preserve existing legal, social, and organizational links in the footer.

## Content Voice

- Specific, composed, and confident.
- Mathematics first; platform second.
- Short headlines and factual supporting prose.
- Preserve authentic names, credentials, sponsor information, and testimonials.
- Avoid inflated claims and generic phrases such as “unlock your potential,” “transform your journey,” “next-level,” or “seamless experience.”
- Use dynamic or numeric claims only when supported by an existing backend value or a stable, verified statement.

## Interaction and Motion

Motion is restrained and purposeful: a short page-load hierarchy, subtle line or diagram drawing, and small hover/focus transitions. No autoplay carousel, typing gimmick, parallax, or continuous decorative motion. All animation is disabled or reduced under `prefers-reduced-motion`.

## Responsive Behavior

The desktop editorial grid collapses into a deliberate single-column reading order. Hero content precedes the illustrative problem. Navigation actions remain prominent. Typography uses fluid sizing without clipping, touch targets are at least 44px, and sponsor/testimonial content does not require horizontal scrolling.

## Accessibility and Performance

- Exactly one `h1` and a logical heading hierarchy.
- Semantic landmarks and descriptive link text.
- Visible keyboard focus states and WCAG AA color contrast.
- Decorative geometry hidden from assistive technology.
- No meaning conveyed by color alone.
- Existing images receive explicit dimensions where practical; below-fold assets lazy-load.
- Prefer CSS effects and local assets; avoid heavy animation libraries and unnecessary JavaScript.

## Implementation Boundaries

Primary files are `src/templates/homepage.html`, `src/assets/css/homepage_styles.css`, and `src/assets/js/homepage_scripts.js`. Shared navigation or global styles should change only when necessary for the logged-out homepage and must not alter authenticated pages. Existing backend routes and authentication behavior remain unchanged.

## Verification

- Existing homepage and asset tests remain green.
- Add or update structural tests for principal headings, CTAs, links, and accessibility hooks.
- Verify logged-out rendering at desktop, tablet, and mobile widths in a real browser.
- Verify keyboard navigation, reduced-motion behavior, no horizontal overflow, console errors, broken assets, and major contrast issues.
- Confirm authenticated homepage behavior is unchanged.

## Success Criteria

The public homepage feels unmistakably TopsOJ, not a template: it retains the current palette and factual content while presenting it through a premium mathematical-journal aesthetic. A new visitor can understand what TopsOJ is, trust it, and reach practice, registration, contests, courses, or community within one clear interaction.
