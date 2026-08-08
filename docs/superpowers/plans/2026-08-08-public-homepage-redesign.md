# Public Homepage Redesign Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Rebuild the logged-out TopsOJ landing page as a responsive, accessible premium mathematical journal while preserving the existing palette, factual content, sponsors, testimonials, and routes.

**Architecture:** Keep the page as one server-rendered Jinja template with a page-scoped stylesheet and tiny progressive-enhancement script. Semantic HTML and CSS Grid provide the editorial layout; no backend or authenticated-homepage behavior changes. Flask tests define the content/accessibility contract, and browser QA verifies real breakpoints.

**Tech Stack:** Flask/Jinja, HTML5, CSS Grid/Flexbox, Bootstrap 5 collapse utilities, vanilla JavaScript, pytest, Chrome.

---

## File Structure

- Modify `src/templates/homepage.html`: public masthead, hero, proof rail, stories, sponsors, testimonials, closing invitation, footer.
- Replace `src/assets/css/homepage_styles.css`: page tokens, typography, grid, responsive and accessibility rules.
- Replace `src/assets/js/homepage_scripts.js`: one-time reveal enhancement; remove the continuous typing loop.
- Create `src/tests/test_public_homepage_redesign.py`: logged-out structure/content/assets and authenticated-root regression tests.

### Task 1: Lock the public homepage contract

**Files:**
- Create: `src/tests/test_public_homepage_redesign.py`

- [ ] **Step 1: Write the failing structural and content tests**

```python
from bs4 import BeautifulSoup


def test_public_homepage_has_editorial_structure(client, database):
    response = client.get("/")
    assert response.status_code == 200
    page = BeautifulSoup(response.data, "html.parser")
    headings = page.find_all("h1")
    assert len(headings) == 1
    assert headings[0].get_text(" ", strip=True) == "Mathematics, practiced with purpose."
    assert page.select_one("main#main-content")
    for section in ("proof", "practice", "sponsors", "testimonials", "closing"):
        assert page.select_one(f"[data-section='{section}']")
    links = {a.get_text(" ", strip=True): a.get("href") for a in page.find_all("a")}
    assert links["Start practicing"] == "/problems"
    assert links["Create an account"] == "/register"
    assert links["Log in"] == "/login"


def test_public_homepage_preserves_real_content(client, database):
    body = client.get("/").get_data(as_text=True)
    for text in ("registered Not-for-Profit Organization", "3Blue1Brown",
                 "Ontario Competitive Mathematics Committee", "Ming Yang", "Triangulate"):
        assert text in body
    assert "/assets/css/homepage_styles.css" in body
    assert "/assets/js/homepage_scripts.js" in body
    assert "hero-typing" not in body
```

- [ ] **Step 2: Write the authenticated-root isolation test**

```python
def test_authenticated_root_does_not_render_public_masthead(client, database):
    password = ("pbkdf2:sha256:150000$XoLKRd3I$"
                "2dbdacb6a37de2168298e419c6c54e768d242aee475aadf1fa9e6c30aa02997f")
    database.execute("INSERT INTO users(id,username,password,email,verified) "
                     "VALUES (1,'reader',?,'reader@example.com',1)", password)
    client.post("/login", data={"username": "reader", "password": "CTFOJadmin"})
    assert "Mathematics, practiced with purpose." not in client.get("/").get_data(as_text=True)
```

- [ ] **Step 3: Verify the new contract fails**

Run: `.venv\Scripts\python.exe -m pytest src/tests/test_public_homepage_redesign.py -q`

Expected: FAIL because the current template lacks `main#main-content`, the approved heading, and editorial section hooks.

- [ ] **Step 4: Commit the failing contract**

```powershell
git add -- src/tests/test_public_homepage_redesign.py
git commit -m "test: define public homepage redesign contract"
```

### Task 2: Build the semantic editorial page

**Files:**
- Modify: `src/templates/homepage.html`
- Test: `src/tests/test_public_homepage_redesign.py`

- [ ] **Step 1: Replace the hero with the approved masthead**

```html
<a class="home-skip-link" href="#main-content">Skip to content</a>
<main id="main-content" class="journal-home">
  <header class="journal-hero">
    <div class="journal-shell journal-hero__grid">
      <div class="journal-hero__copy" data-reveal>
        <p class="journal-kicker">TopsOJ · Online mathematics judge</p>
        <h1>Mathematics,<br>practiced with purpose.</h1>
        <p class="journal-hero__dek">Thousands of contest problems, original competitions, and focused tools for students who take problem solving seriously.</p>
        <p class="journal-hero__nonprofit">TopsOJ is an official registered Not-for-Profit Organization.</p>
        <div class="journal-actions">
          <a class="journal-button journal-button--primary" href="/problems">Start practicing</a>
          <a class="journal-button journal-button--secondary" href="/register">Create an account</a>
          <a class="journal-text-link" href="/login">Log in</a>
        </div>
      </div>
      <aside class="problem-excerpt" aria-label="Sample contest problem" data-reveal>
        <div class="problem-excerpt__meta"><span>Problem 01</span><span>Geometry</span></div>
        <p class="problem-excerpt__prompt">In triangle <em>ABC</em>, the medians meet at <em>G</em>. What fraction of the triangle’s area belongs to each of the six smaller triangles?</p>
        <svg class="problem-excerpt__figure" viewBox="0 0 360 220" role="img" aria-label="Triangle with its three medians"><path d="M180 22 L34 198 L326 198 Z M180 22 L180 198 M34 198 L253 110 M326 198 L107 110"/><circle cx="180" cy="139" r="5"/></svg>
        <p class="problem-excerpt__note">A diagram is a question in another language.</p>
      </aside>
    </div>
  </header>
```

- [ ] **Step 2: Add the proof rail and story grid**

```html
<section class="journal-proof" data-section="proof" aria-label="Why students use TopsOJ">
  <div class="journal-shell journal-proof__grid">
    <p><strong>8,000+</strong><span>problems across major contests</span></p>
    <p><strong>Nonprofit</strong><span>built around mathematical learning</span></p>
    <p><strong>Original</strong><span>contests, games, and training tools</span></p>
  </div>
</section>
<section class="journal-section journal-stories" data-section="practice">
  <div class="journal-shell">
    <header class="journal-section__head" data-reveal><p class="journal-kicker">01 · The platform</p><h2>More than a problem archive.</h2></header>
    <div class="story-grid">
      <article class="story story--lead" data-reveal><p class="story__number">01</p><h3>Practice with context.</h3><p>Explore thousands of AMC, AIME, and original problems, then track the work that moves you forward.</p><a href="/problems">Explore the collection <span aria-hidden="true">↗</span></a></article>
      <article class="story" data-reveal><p class="story__number">02</p><h3>Compete seriously.</h3><p>Join high-quality contests written and reviewed by the TopsOJ problem committee.</p><a href="/contests">View contests <span aria-hidden="true">↗</span></a></article>
      <article class="story" data-reveal><p class="story__number">03</p><h3>Train differently.</h3><p>Use Math Gym, mock contests, and Triangulate to sharpen speed, intuition, and diagram sense.</p><a href="/mathgym">Enter Math Gym <span aria-hidden="true">↗</span></a></article>
      <article class="story" data-reveal><p class="story__number">04</p><h3>Learn in sequence.</h3><p>Follow structured courses when a topic needs more than isolated practice.</p><a href="/courses">Browse courses <span aria-hidden="true">↗</span></a></article>
    </div>
  </div>
</section>
```

- [ ] **Step 3: Recompose the existing sponsors, authentic testimonials, footer links, and closing invitation**

Use the existing sponsor URLs/logo sources and testimonial text inside these explicit contracts:

```html
<section class="journal-section journal-partners" data-section="sponsors"><div class="journal-shell"><header class="journal-section__head"><p class="journal-kicker">02 · Partners</p><h2>Supported by people who care about mathematics.</h2></header><div class="partner-grid"><a class="partner" href="https://www.3blue1brown.com/" target="_blank" rel="noopener"><img src="https://yt3.googleusercontent.com/ytc/AIdro_nFzZFPLxPZRHcE3SSwzdrbuWqfoWYwLAu0_2iO6blQYAU=s900-c-k-c0x00ffffff-no-rj" width="220" height="220" alt="3Blue1Brown logo" loading="lazy"><span>3Blue1Brown</span></a><a class="partner" href="https://www.ontariocmc.ca/" target="_blank" rel="noopener"><img src="https://media.licdn.com/dms/image/v2/D4E0BAQFLJz4ktxFNBw/company-logo_200_200/company-logo_200_200/0/1705205818570/ontario_competitive_mathematics_committee_logo?e=2147483647&amp;v=beta&amp;t=s0ptYNZAAa2zn_yVNkYfGgnmhc7EvbKff995JSTg13A" width="220" height="220" alt="Ontario Competitive Mathematics Committee logo" loading="lazy"><span>Ontario Competitive Mathematics Committee</span></a></div></div></section>
<section class="journal-section journal-quotes" data-section="testimonials"><div class="journal-shell"><p class="journal-kicker">03 · In their words</p><figure class="pull-quote"><blockquote>“Instead of boringly grinding problems away on your own, TopsOJ lets you rise the ranks and track your progress — so that you never lose motivation! Also, games like Triangulate will ensure that your freehand geometry diagrams are near-perfect. Take that, IMO 2023 P2!”</blockquote><figcaption><strong>Ming Yang</strong><span>2x IMO Silver Medalist</span></figcaption></figure><figure class="pull-quote"><blockquote>“In addition to TopsOJ's innovative way of practicing multiple choice and numerical answer math problems, they also provide daily challenges and seasonal contests/events to help students stay competitive throughout the year.”</blockquote><figcaption><strong>Eddy Liu</strong><span>Coached members of the 2024 Canada IMO and EGMO teams</span></figcaption></figure><figure class="pull-quote"><blockquote>“In my opinion, TopsOJ is one of those few ways to practice math that deliver both enjoyment AND results. Whether you're preparing for AMC, AIME, or even MOs, TopsOJ has got something for you!”</blockquote><figcaption><strong>Joshua Liu</strong><span>USAJMO Honourable Mention and perfect AMC 10 scorer</span></figcaption></figure></div></section>
<section class="journal-closing" data-section="closing"><div class="journal-shell journal-closing__grid"><h2>Your next problem is waiting.</h2><div class="journal-actions"><a class="journal-button journal-button--light" href="/register">Create an account</a><a class="journal-text-link journal-text-link--light" href="/problems">Explore problems</a></div></div></section>
```

- [ ] **Step 4: Run structural and legacy tests**

Run: `.venv\Scripts\python.exe -m pytest src/tests/test_public_homepage_redesign.py src/tests/test_home.py src/tests/test_homepage.py -q`

Expected: all tests PASS.

- [ ] **Step 5: Commit the semantic page**

```powershell
git add -- src/templates/homepage.html src/tests/test_public_homepage_redesign.py
git commit -m "feat: rebuild public homepage structure"
```

### Task 3: Implement the journal visual system

**Files:**
- Modify: `src/assets/css/homepage_styles.css`

- [ ] **Step 1: Replace legacy styles with page-scoped tokens and typography**

```css
.journal-home { --journal-oxblood:#741f22; --journal-burgundy:#531719; --journal-ink:#1d1c1a; --journal-paper:#f4f1ea; --journal-rose:#c98282; --journal-rule:rgba(29,28,26,.24); --journal-serif:Georgia,"Times New Roman",serif; --journal-sans:"Roboto",Arial,sans-serif; color:var(--journal-ink); background:var(--journal-paper); font-family:var(--journal-sans); overflow:clip; }
.journal-shell { width:min(1180px,calc(100% - 3rem)); margin-inline:auto; }
.journal-kicker { margin:0 0 1rem; font-size:.76rem; font-weight:800; letter-spacing:.16em; text-transform:uppercase; }
.journal-section h2,.journal-hero h1,.journal-closing h2 { font-family:var(--journal-serif); font-weight:400; letter-spacing:-.035em; }
```

- [ ] **Step 2: Style the hero and proof rail**

```css
.journal-hero { position:relative; padding:clamp(5rem,9vw,9rem) 0 4rem; background:var(--journal-paper); }
.journal-hero::before { content:""; position:absolute; inset:0; opacity:.035; pointer-events:none; background-image:repeating-linear-gradient(0deg,#000 0 1px,transparent 1px 4px); }
.journal-hero__grid { position:relative; display:grid; grid-template-columns:minmax(0,1.15fr) minmax(320px,.85fr); gap:clamp(3rem,8vw,7rem); align-items:center; }
.journal-hero h1 { max-width:780px; margin:0; color:var(--journal-burgundy); font-size:clamp(3.9rem,8vw,8.5rem); line-height:.86; }
.problem-excerpt { border-top:4px solid var(--journal-oxblood); border-bottom:1px solid var(--journal-ink); padding:1.25rem 0; }
.problem-excerpt__meta { display:flex; justify-content:space-between; padding-bottom:.75rem; border-bottom:1px solid var(--journal-rule); font-size:.72rem; font-weight:800; letter-spacing:.13em; text-transform:uppercase; }
.problem-excerpt__figure { width:100%; height:auto; }
.problem-excerpt__figure path { fill:none; stroke:var(--journal-oxblood); stroke-width:2; }
.problem-excerpt__figure circle { fill:var(--journal-oxblood); }
.journal-proof { color:var(--journal-paper); background:var(--journal-oxblood); }
.journal-proof__grid { display:grid; grid-template-columns:repeat(3,1fr); }
```

- [ ] **Step 3: Style stories, partners, quotes, actions, and footer**

```css
.journal-section { padding:clamp(5rem,9vw,8.5rem) 0; border-bottom:1px solid var(--journal-rule); }
.journal-section__head { display:grid; grid-template-columns:1fr 2fr; gap:2rem; align-items:end; margin-bottom:4rem; }
.journal-section__head h2 { max-width:780px; margin:0; font-size:clamp(2.8rem,6vw,5.8rem); line-height:.95; }
.story-grid { display:grid; grid-template-columns:repeat(2,1fr); border-top:1px solid var(--journal-ink); border-left:1px solid var(--journal-ink); }
.story { min-height:300px; padding:clamp(1.5rem,4vw,3rem); border-right:1px solid var(--journal-ink); border-bottom:1px solid var(--journal-ink); }
.story--lead { grid-row:span 2; background:var(--journal-burgundy); color:var(--journal-paper); }
.story h3 { font-family:var(--journal-serif); font-size:clamp(2rem,4vw,3.5rem); font-weight:400; }
.journal-button { display:inline-flex; min-height:44px; align-items:center; justify-content:center; padding:.8rem 1.2rem; border:1px solid currentColor; font-weight:800; text-decoration:none; }
.journal-button--primary { color:var(--journal-paper); background:var(--journal-oxblood); }
.journal-home a:focus-visible { outline:3px solid var(--journal-rose); outline-offset:4px; }
.journal-closing { padding:clamp(4rem,9vw,8rem) 0; color:var(--journal-paper); background:var(--journal-burgundy); }
```

- [ ] **Step 4: Add responsive, dark-mode, and reduced-motion rules**

```css
@media (max-width:820px) { .journal-shell{width:min(100% - 2rem,680px)} .journal-hero__grid,.journal-section__head,.journal-closing__grid{grid-template-columns:1fr} .journal-hero h1{font-size:clamp(3.4rem,17vw,6rem)} .journal-proof__grid,.story-grid,.partner-grid{grid-template-columns:1fr} .story--lead{grid-row:auto} }
@media (prefers-reduced-motion:reduce) { .journal-home *,.journal-home *::before,.journal-home *::after{animation-duration:.01ms!important;transition-duration:.01ms!important} [data-reveal]{opacity:1!important;transform:none!important} }
.dark .journal-home { --journal-paper:#181515; --journal-ink:#f4f1ea; --journal-rule:rgba(244,241,234,.24); }
```

- [ ] **Step 5: Run asset/style tests and commit**

Run: `.venv\Scripts\python.exe -m pytest src/tests/test_public_homepage_redesign.py src/tests/test_assets.py src/tests/test_styles.py -q`

Expected: all tests PASS.

```powershell
git add -- src/assets/css/homepage_styles.css
git commit -m "style: add mathematical journal homepage system"
```

### Task 4: Add restrained progressive enhancement

**Files:**
- Modify: `src/assets/js/homepage_scripts.js`
- Modify: `src/assets/css/homepage_styles.css`
- Modify: `src/tests/test_public_homepage_redesign.py`

- [ ] **Step 1: Replace the typing loop with one-time reveal logic**

```javascript
(function () {
    "use strict";
    document.documentElement.classList.add("journal-js");
    var items = Array.prototype.slice.call(document.querySelectorAll("[data-reveal]"));
    if (!items.length) return;
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches || !("IntersectionObserver" in window)) {
        items.forEach(function (item) { item.classList.add("is-revealed"); });
        return;
    }
    var observer = new IntersectionObserver(function (entries) {
        entries.forEach(function (entry) {
            if (!entry.isIntersecting) return;
            entry.target.classList.add("is-revealed");
            observer.unobserve(entry.target);
        });
    }, { rootMargin: "0px 0px -8%", threshold: 0.12 });
    items.forEach(function (item, index) {
        item.style.setProperty("--reveal-order", index % 4);
        observer.observe(item);
    });
})();
```

- [ ] **Step 2: Add no-JavaScript-safe CSS and the script regression test**

```css
.journal-js [data-reveal] { opacity:0; transform:translateY(18px); transition:opacity .55s ease,transform .55s ease; transition-delay:calc(var(--reveal-order,0) * 70ms); }
.journal-js [data-reveal].is-revealed { opacity:1; transform:translateY(0); }
```

```python
def test_homepage_script_is_restrained():
    source = open("assets/js/homepage_scripts.js", encoding="utf-8").read()
    assert "IntersectionObserver" in source
    assert "setInterval" not in source
    assert "typingText" not in source
```

- [ ] **Step 3: Run tests and commit**

Run: `.venv\Scripts\python.exe -m pytest src/tests/test_public_homepage_redesign.py src/tests/test_assets.py -q`

Expected: all tests PASS.

```powershell
git add -- src/assets/js/homepage_scripts.js src/assets/css/homepage_styles.css src/tests/test_public_homepage_redesign.py
git commit -m "feat: add restrained homepage reveal motion"
```

### Task 5: Browser QA and final regression

**Files:**
- Modify if a verified defect exists: `src/templates/homepage.html`
- Modify if a verified defect exists: `src/assets/css/homepage_styles.css`
- Modify if a verified defect exists: `src/assets/js/homepage_scripts.js`

- [ ] **Step 1: Start the local server**

Run from `src`: `..\.venv\Scripts\python.exe application.py`

Expected: `http://127.0.0.1:5000/` loads without a traceback.

- [ ] **Step 2: Verify desktop at 1440×1000**

Confirm one visible `h1`, aligned hero columns, working CTAs, contained SVG, loaded sponsor logos, correct testimonial attribution, no horizontal overflow, and no new console errors.

- [ ] **Step 3: Verify tablet at 820×1180 and mobile at 390×844**

Confirm hero and stories stack in reading order, navigation collapse works by keyboard, focus states remain visible, touch targets are at least 44px, sponsor/testimonial content fits, and no heading clips or horizontal scroll appears.

- [ ] **Step 4: Verify reduced motion and dark mode**

Emulate `prefers-reduced-motion: reduce`; every reveal item must appear immediately. Toggle existing dark mode; text, rules, buttons, logos, and the problem figure must remain readable.

- [ ] **Step 5: Run the complete relevant regression**

Run: `.venv\Scripts\python.exe -m pytest src/tests/test_public_homepage_redesign.py src/tests/test_home.py src/tests/test_homepage.py src/tests/test_homepage_editor.py src/tests/test_assets.py src/tests/test_styles.py src/tests/test_security_headers.py -q`

Expected: all tests PASS with no new warnings.

- [ ] **Step 6: Check and commit browser corrections only if needed**

```powershell
git diff --check -- src/templates/homepage.html src/assets/css/homepage_styles.css src/assets/js/homepage_scripts.js src/tests/test_public_homepage_redesign.py
git add -- src/templates/homepage.html src/assets/css/homepage_styles.css src/assets/js/homepage_scripts.js src/tests/test_public_homepage_redesign.py
git commit -m "test: verify responsive public homepage redesign"
```

Do not create an empty commit when browser QA requires no correction.
