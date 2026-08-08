# AoPS problem import

Turns a saved AoPS wiki "Problems" page into TopsOJ problems, matching the
conventions of the contests already on the site (ids, point values, categories,
statement markup, attribution footers).

Four steps, so the result can be checked before anything is written:

```bash
cd src/tools/aops_import

# 1. get the pages           (wiki if reachable, archived copies otherwise)
python fetch_aops.py "2024 AMC 10A" -o ../../../data/aops_pages

# 2. get the answer key      (from the per-problem solution pages)
python fetch_answers.py "2024 AMC 10A" -o 24_amc10A_answers.txt

# 3. pages -> manifest.json  (statements as markdown, diagrams downloaded)
python parse_aops.py ../../../data/aops_pages/2024_AMC_10A_Problems.html \
    --answers 24_amc10A_answers.txt -o 24_amc10A.json

# 4. manifest -> live problems  (prints the plan; writes nothing without --commit)
python import_problems.py 24_amc10A.json
python import_problems.py 24_amc10A.json --commit
```

Only the stdlib plus `requests` is needed — no BeautifulSoup — so this runs in
the app venv (`/TopsOJ/bin/python`) as-is.

## Getting the pages

`fetch_aops.py` asks the wiki's own API for the rendered page, which is the same
HTML a browser save produces. From a normal machine that just works.

**From our server it does not**: `artofproblemsolving.com` is behind Cloudflare
and returns 403 to both the API and the page URL. (The image CDN
`latex.artofproblemsolving.com` *is* reachable, which is why diagrams still
download once a page is in hand.) So on the server, pass `--wayback-only` and
the script reads the Wayback Machine's archived captures instead — a separate
public archive, not a way around the block.

Archived copies come with a catch worth knowing: AoPS creates a page's section
skeleton as soon as a contest is announced, months before anyone writes the
problems up. A capture from that window has all 25 `Problem N` headings and no
statements. `fetch_aops.py` therefore scores each capture by how many problems
actually parse and walks back through captures until one is complete, reporting
any page it cannot fill.

In practice the archive has the older contests and not the newest ones. When a
page can't be had this way, save it from a browser instead:

**Save Page As → Webpage, HTML Only**. "Complete" saves rewrite every image
`src` to a local `_files/` folder, which loses the AoPS URLs the parser needs
for diagrams; HTML-only keeps them absolute.

## Answer keys

The problems pages carry no answer key, so `fetch_answers.py` reads the boxed
answer off each `.../Problem_N` solution page. Solutions box intermediate
results too, so it counts every boxed value on the page and only accepts one
when nothing contradicts it — anything unresolved is written as a `# N. ???`
line to fill in by hand.

`parse_aops.py` also reads a page's own Answer Key section when it has one.
Either way, answers can be supplied directly with `--answers`:

```
# 2025 AIME I
1. 204
2. 25
3. 7
```

Bare answers, one per line, work too (they are numbered in order). AIME answers
are zero-padded to three digits, AMC/PCF answers are normalized to a single
uppercase letter, and anything unparseable is reported instead of guessed.

The import refuses to run if any problem is missing an answer — a wrong or
missing `flag` is the one mistake here that silently marks correct submissions
wrong.

## What gets written

Per problem, exactly what `/problems/create` writes:

- a `problems` row — `id`, `name`, `point_value`, `category`, `flag`,
  `contest_problem=1`, `contest_problem_num` (drives prev/next navigation)
- `metadata/problems/<id>/` — `description.md`, `description.html`, plus empty
  `hints.md`, `hints.html`, `editorial.md` (existing hints/editorials are never
  overwritten)
- keyword-search rows in `problemdatabase.db`

`description.md` is the source and `description.html` is generated from it by
`md2html.py`, so the two never drift. The site renders the html and its KaTeX
pass only looks at `span[class^="katex--"]`, so math must be in those spans —
AoPS's own markup would render as plain text.

Diagrams are downloaded to `data/static/aops/` and referenced as
`/static/aops/<hash>.png`, keeping the Asymptote source in the `alt` attribute.
Nothing hotlinks AoPS.

Both databases are backed up to `data/backups/` before any commit.

Useful flags:

| flag | effect |
| --- | --- |
| `--draft` | import as drafts instead of publishing |
| `--force` | overwrite problems that already exist (re-import after a fix) |
| `--no-images` | skip diagram downloads (paths are still rewritten) |
| `--contest "2025 AMC 10A"` | set the contest when the filename doesn't say |

## Supported contests

| series | ids | points by problem number |
| --- | --- | --- |
| AMC 10A/10B/12A/12B | `25_amc10A_p01` | 1–10 → 1, 11–20 → 3, 21–25 → 4 |
| AMC 8 | `25_amc8_p01` | 1–12 → 1, 13–25 → 2 |
| AIME I/II | `25_aime_I_p01` | 1–5 → 3, 6–9 → 4, 10–12 → 5, 13–15 → 6 |
| Pascal / Cayley / Fermat | `24_pascal_p01` | 1–16 → 1, 17–22 → 2, 23–25 → 3 |

Adding a series means adding one `ContestSpec` in `contests.py`.

## Currently missing from the site

As of July 2026:

- **AMC 10A/10B/12A/12B** — 2024, 2025 (8 contests, 200 problems)
- **AMC 8** — 2025, 2026 (50 problems)
- **AIME I/II** — 2025, 2026 (60 problems)
- **Pascal/Cayley/Fermat** — 2024, 2025, 2026 (225 problems)

The AMC and AIME sets are on the AoPS wiki and go through this tool directly.

Pascal/Cayley/Fermat are **not** on the AoPS wiki — CEMC publishes them as PDFs
at cemc.uwaterloo.ca (reachable from the server). The manifest format is plain
JSON, so a PDF-side script only has to emit `{"contest_key", "year",
"problems": [{"num", "md", "answer"}]}` and `import_problems.py` handles the
rest; the CEMC licence footer is already wired up in `contests.py`.

## Files

| file | role |
| --- | --- |
| `fetch_aops.py` | download problem pages, wiki or archive (CLI) |
| `fetch_answers.py` | recover an answer key from solution pages (CLI) |
| `parse_aops.py` | saved page → manifest (CLI) |
| `import_problems.py` | manifest → database + metadata (CLI) |
| `contests.py` | per-series ids, names, points, answer formats, footers |
| `md2html.py` | markdown → the html the site renders |
| `dom.py` | small stdlib HTML parser (avoids a bs4 dependency) |

Tests: `src/tests/test_aops_import.py`.
