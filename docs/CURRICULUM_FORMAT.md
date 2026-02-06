# Curriculum Package Format

TopsOJ course content uses a JSON package that combines structured metadata with
Markdown for lesson content, resources, and problem sets. Admins can import a
single course package or a bundle containing multiple courses.

## Packaging

### JSON (single course)
Upload a `.json` file with a single course package, for example `course.json`.

### ZIP (multiple courses)
Upload a `.zip` containing a top-level `curriculum.json` file. The JSON can hold
one course package or a bundle under `courses`.

## Schema (v1)

```json
{
  "schema_version": 1,
  "course": {
    "id": "intro-number-theory",
    "name": "Intro to Number Theory",
    "summary_md": "Short Markdown summary.",
    "summary_html": "<p>Short HTML summary.</p>",
    "description_md": "Longer Markdown description.",
    "description_html": "<p>Longer HTML description.</p>",
    "public": true
  },
  "modules": [
    {
      "id": "foundations",
      "title": "Foundations",
      "order": 1,
      "lessons": [
        {
          "id": "prime-factors",
          "title": "Prime Factorization",
          "order": 1,
          "summary_md": "Lesson summary in Markdown.",
          "content_md": "# Lesson Content\nMarkdown content here.",
          "resources": [
            {
              "title": "Prime factorization notes",
              "type": "article",
              "url": "https://example.com/prime-factors"
            }
          ],
          "problem_sets": [
            {
              "id": "prime-factors-practice",
              "title": "Prime Factorization Practice",
              "problems": [
                {
                  "id": "pf-01",
                  "title": "Factor 360",
                  "prompt_md": "Find the prime factorization of 360.",
                  "solution_md": "360 = 2^3 * 3^2 * 5.",
                  "difficulty": "easy"
                }
              ]
            }
          ]
        }
      ]
    }
  ],
  "assessments": {
    "weekly_mixed_review_sets": [
      {
        "id": "week-1-review",
        "title": "Week 1 Mixed Review",
        "covers_module_ids": ["foundations"],
        "problem_set_ids": ["prime-factors-practice"]
      }
    ],
    "monthly_cumulative_quizzes": [
      {
        "id": "month-1-quiz",
        "title": "Month 1 Cumulative Quiz",
        "covers_module_ids": ["foundations"],
        "problem_set_ids": ["prime-factors-practice"]
      }
    ],
    "post_module_skill_checks": [
      {
        "id": "foundations-skill-check",
        "title": "Foundations Skill Check",
        "module_id": "foundations",
        "problem_set_ids": ["prime-factors-practice"]
      }
    ]
  }
}
```

## Bundles (multiple courses)

```json
{
  "schema_version": 1,
  "courses": [
    { "schema_version": 1, "course": { "id": "..." }, "modules": [] }
  ]
}
```

## Notes
- `id` fields must be alphanumeric with underscores or dashes.
- Markdown fields (`*_md`) are stored verbatim.
- HTML fields (`*_html`) are stored alongside Markdown so the UI can render
  course summaries immediately.
- Each lesson must include at least one resource and one problem set.
- The optional `assessments` block can define global review or checkpoint sets
  that reference existing `problem_sets` by ID.
