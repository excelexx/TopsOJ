"""Tests for the AoPS problem import tool (src/tools/aops_import).

These cover the conventions the importer has to reproduce exactly -- problem
ids, point values, answer formats and statement markup -- plus the parser and
the md -> html converter. Nothing here touches the live database.
"""

import os
import sys

import pytest

TOOL_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        'tools', 'aops_import')
if TOOL_DIR not in sys.path:
    sys.path.insert(0, TOOL_DIR)

import contests  # noqa: E402
import fetch_aops  # noqa: E402
import import_problems  # noqa: E402
import parse_aops  # noqa: E402
from md2html import md2html  # noqa: E402


PAGE = '''
<html><head><title>2025 AMC 10A Problems - AoPS Wiki</title></head><body>
<h2><span class="mw-headline" id="Problem_1">Problem 1</span>
    <span class="mw-editsection"><a href="/wiki/index.php?action=edit">edit</a></span></h2>
<p>Cities <img class="latex" alt="$A$" src="//latex.artofproblemsolving.com/a/a/a/aaa.png">
and <img class="latex" alt="$B$" src="//latex.artofproblemsolving.com/b/b/b/bbb.png">
are far apart.</p>
<p><img class="latexcenter" alt="$\\textbf{(A) }20\\qquad\\textbf{(B) }24$"
        src="//latex.artofproblemsolving.com/c/c/c/ccc.png"></p>
<p><a href="/wiki/index.php/2025_AMC_10A_Problems/Problem_1">Solution</a></p>
<h2><span class="mw-headline" id="Problem_2">Problem 2</span></h2>
<p>See the diagram.<br>
<img class="latexcenter" alt="[asy] label(&quot;$A$&quot;,(0,0)); [/asy]"
     src="//latex.artofproblemsolving.com/e/7/e/e7ea6c7e0cc9b520c0972da6942ab1b8d7da9fd5.png"
     width="211" height="104"></p>
<p><img class="latexcenter" alt="\\[\\textbf{(A) }1\\qquad\\textbf{(B) }2\\]"
        src="//latex.artofproblemsolving.com/e/e/e/eee.png"></p>
<h2><span class="mw-headline" id="Answer_Key">Answer Key</span></h2>
<ol><li>B</li><li><img class="latex" alt="$\\textbf{(A)}$" src="//x.png"></li></ol>
<h2><span class="mw-headline" id="See_Also">See Also</span></h2>
<p>2025 AMC 10A</p>
</body></html>
'''


@pytest.fixture()
def parsed():
    root = parse_aops.parse_html(PAGE)
    fetcher = parse_aops.ImageFetcher(enabled=False, static_dir='/nonexistent')
    return parse_aops.parse_problems(root, fetcher), parse_aops.parse_answer_key(root)


@pytest.mark.parametrize("text,key,year", [
    ("2025 AMC 10A Problems - AoPS Wiki", "amc10A", 2025),
    ("2026 AMC 12B", "amc12B", 2026),
    ("2025 AMC 8 Problems", "amc8", 2025),
    ("2026 AIME II Problems", "aimeII", 2026),
    ("2024 Pascal", "pascal", 2024),
    ("25_amc10A", "amc10A", 2025),
    ("24_aime_I", "aimeI", 2024),
])
def test_resolve_contest(text, key, year):
    spec, resolved_year = contests.resolve(text)
    assert (spec.key, resolved_year) == (key, year)


def test_resolve_rejects_unknown():
    with pytest.raises(ValueError):
        contests.resolve("2025 Putnam")


@pytest.mark.parametrize("key,year,num,pid,name,points", [
    # Each expectation matches problems already in the database.
    ("amc10A", 2023, 1, "23_amc10A_p01", "2023 AMC 10A Problem 1", 1),
    ("amc10A", 2023, 25, "23_amc10A_p25", "2023 AMC 10A Problem 25", 4),
    ("amc12B", 2023, 15, "23_amc12B_p15", "2023 AMC 12B Problem 15", 3),
    ("amc8", 2024, 13, "24_amc8_p13", "2024 AMC 8 Problem 13", 2),
    ("aimeI", 2024, 1, "24_aime_I_p01", "2024 AIME I Problem 1", 3),
    ("aimeII", 2024, 15, "24_aime_II_p15", "2024 AIME II Problem 15", 6),
    ("pascal", 1999, 25, "99_pascal_p25", "1999 Pascal Problem 25", 3),
])
def test_row_conventions(key, year, num, pid, name, points):
    spec = contests.SPECS[key]
    assert spec.problem_id(year, num) == pid
    assert spec.name(year, num) == name
    assert spec.points(num) == points


def test_answer_normalization():
    amc = contests.SPECS["amc10A"]
    assert amc.normalize_answer("b") == "B"
    assert amc.normalize_answer(r"$\textbf{(C)}$") == "C"
    aime = contests.SPECS["aimeI"]
    assert aime.normalize_answer("7") == "007"
    assert aime.normalize_answer("204") == "204"
    for bad, spec in [("F", amc), ("", amc), ("1234", aime), ("x", aime)]:
        with pytest.raises(ValueError):
            spec.normalize_answer(bad)


def test_parses_statements_as_latex(parsed):
    problems, _ = parsed
    assert [p["num"] for p in problems] == [1, 2]
    assert problems[0]["md"] == (
        "Cities $A$ and $B$ are far apart.\n\n"
        r"$\textbf{(A) }20\qquad\textbf{(B) }24$")


def test_drops_solution_links(parsed):
    problems, _ = parsed
    assert "Solution" not in problems[0]["md"]


def test_diagram_is_self_hosted_with_asy_preserved(parsed):
    problems, _ = parsed
    markdown = problems[1]["md"]
    # AoPS's own content hash becomes the local filename, as for the diagrams
    # already self-hosted under /static/aops/.
    local = "/static/aops/e7ea6c7e0cc9b520c0972da6942ab1b8d7da9fd5.png"
    assert "artofproblemsolving.com" not in markdown
    assert f'<img src="{local}"' in markdown
    assert 'alt="[asy] label(&quot;$A$&quot;,(0,0)); [/asy]"' in markdown
    assert 'class="problem-image"' in markdown
    assert problems[1]["images"] == [local]


def test_display_math_delimiters_normalized(parsed):
    problems, _ = parsed
    assert r"$$\textbf{(A) }1\qquad\textbf{(B) }2$$" in problems[1]["md"]


@pytest.mark.parametrize("alt,expected", [
    (r"$BC=16,$", r"$BC=16,$"),          # already delimited: left alone
    (r"A", r"$A$"),                       # bare: wrapped
    (r"\(4\times4\)", r"$4\times4$"),    # newer inline form
    (r"\[x^2\]", r"$$x^2$$"),            # newer display form
    (r"$$y$$", r"$$y$$"),
])
def test_math_delimiters(alt, expected):
    # The site's KaTeX pass only understands the dollar forms, and wrapping
    # something already delimited would produce $$A$$ for inline math.
    assert parse_aops._math_from_alt(alt) == expected


def test_mathjax_delimiters_in_prose_are_converted():
    # Newer pages (2025 AMC 8) leave some formulas as MathJax markup in the
    # text rather than as rendered images; KaTeX would not touch those.
    assert (parse_aops._normalize_math_delimiters(r'the \(4\times4\) grid')
            == r'the $4\times4$ grid')
    assert (parse_aops._normalize_math_delimiters(r'show \[x^2\] here')
            == r'show $$x^2$$ here')


def test_asymptote_sources_keep_their_own_parentheses():
    markdown = r'<img src="/a.png" alt="[asy] draw(\(0,0\)); [/asy]"> then \(z\)'
    assert (parse_aops._normalize_math_delimiters(markdown)
            == r'<img src="/a.png" alt="[asy] draw(\(0,0\)); [/asy]"> then $z$')


def test_answer_key_read_from_page(parsed):
    _, answers = parsed
    spec = contests.SPECS["amc10A"]
    assert spec.normalize_answer(answers[1]) == "B"
    assert spec.normalize_answer(answers[2]) == "A"


def test_answers_file(tmp_path):
    path = tmp_path / "key.txt"
    path.write_text("# 2025 AIME I\n1. 204\n2) 25\n3 007\n")
    assert parse_aops.load_answers_file(str(path)) == {1: "204", 2: "25", 3: "007"}

    unnumbered = tmp_path / "plain.txt"
    unnumbered.write_text("B\nD\nA\n")
    assert parse_aops.load_answers_file(str(unnumbered)) == {1: "B", 2: "D", 3: "A"}


def test_build_rows_appends_site_footer():
    manifest = {"problems": [{"num": 1, "md": "Find $x$.", "answer": "007"}]}
    row = import_problems.build_rows(manifest, contests.SPECS["aimeI"], 2025, False)[0]
    assert row["id"] == "25_aime_I_p01"
    assert row["md"] == (
        "Find $x$.\n\n"
        "Leading zeroes must be inputted, so if your answer is `34`, then input `034`"
        "\n\n___\n\n"
        "Full credit goes to [MAA](https://maa.org/) for authoring these problems. "
        "These problems were taken on the [AOPS](https://artofproblemsolving.com/) "
        "website.\n")
    assert '<span class="katex--inline">x</span>' in row["html"]
    assert "<hr>" in row["html"]


def test_cemc_footer_and_note():
    row = import_problems.build_rows(
        {"problems": [{"num": 1, "md": "Compute $2+2$.", "answer": "C"}]},
        contests.SPECS["pascal"], 2024, False)[0]
    assert "enter a numerical answer" in row["md"]
    assert "cemc.uwaterloo.ca" in row["md"]
    assert "maa.org" not in row["md"]


def test_math_inside_raw_html_attributes_is_left_alone():
    markdown = '<img src="/static/aops/x.png" alt=\'[asy] label("$A$",(0,0)); [/asy]\'>'
    assert md2html(markdown) == markdown


def test_imported_html_is_sanitized_before_it_reaches_problem_metadata():
    markdown = (
        '<img src="/static/aops/x.png" onerror="alert(1)">'
        '<script>alert(2)</script>'
        '[bad](javascript:alert(3))'
    )

    html = md2html(markdown)

    assert '<img src="/static/aops/x.png">' in html
    assert 'onerror' not in html
    assert '<script' not in html
    assert 'javascript:' not in html


def test_math_containing_a_tag_is_still_escaped():
    # The `$` opens first here, so `<br>` belongs to the formula.
    html = md2html(r'text $\text{(A) }11<br>\qquad$')
    assert '<span class="katex--inline">\\text{(A) }11&lt;br&gt;\\qquad</span>' in html


def test_inline_comparison_math_is_not_read_as_a_tag():
    html = md2html('suppose $a<b$ holds')
    assert '<span class="katex--inline">a&lt;b</span>' in html


def test_gzipped_archive_replay_is_decoded():
    # The archive's id_ mode replays the origin's bytes, so a page stored
    # gzipped arrives gzipped with nothing for urllib to act on.
    import gzip
    assert fetch_aops._decode(gzip.compress(b'<h2>hi</h2>')) == '<h2>hi</h2>'
    assert fetch_aops._decode(b'<h2>hi</h2>') == '<h2>hi</h2>'


def test_skeleton_page_counts_as_empty():
    # AoPS creates the section skeleton when a contest is announced, long
    # before the problems are written; those captures must not be accepted.
    skeleton = ''.join(
        f'<h2><span class="mw-headline" id="Problem_{n}">Problem {n}</span></h2>'
        for n in range(1, 26))
    assert fetch_aops.count_problems(skeleton) == 0
    assert fetch_aops.count_problems(PAGE) == 2


SOLUTION_PAGE = r'''<html><body>
<h2><span class="mw-headline" id="Solution_1">Solution 1</span></h2>
<p>We compute <img class="latex" alt="$x = 42$" src="//x.png">, so the answer is
<img class="latex" alt="$\boxed{\textbf{(C) }24}$" src="//y.png">.</p>
<h2><span class="mw-headline" id="Solution_2">Solution 2</span></h2>
<p>Also <img class="latex" alt="$\boxed{\textbf{(C) }24}$" src="//z.png">.</p>
</body></html>'''


def test_boxed_answer_agreed_across_solutions():
    import fetch_answers
    answer, why = fetch_answers.answer_from_page(SOLUTION_PAGE,
                                                 contests.SPECS["amc10A"])
    assert (answer, why) == ("C", "unanimous")


def test_boxed_intermediate_results_are_ignored():
    import fetch_answers
    # \boxed{12} carries no choice letter, so it cannot be the answer.
    page = (r'<img class="latex" alt="$\boxed{12}$">'
            r'<img class="latex" alt="$\boxed{\textbf{(D) }7}$">')
    answer, _ = fetch_answers.answer_from_page(page, contests.SPECS["amc10A"])
    assert answer == "D"


def test_contradicting_solutions_yield_no_answer():
    import fetch_answers
    page = (r'<img class="latex" alt="$\boxed{\textbf{(A)}}$">'
            r'<img class="latex" alt="$\boxed{\textbf{(B)}}$">')
    answer, why = fetch_answers.answer_from_page(page, contests.SPECS["amc10A"])
    assert answer is None
    assert "disagree" in why


def test_aime_boxed_answer_is_zero_padded():
    import fetch_answers
    answer, _ = fetch_answers.answer_from_page(
        r'<img class="latex" alt="$\boxed{7}$">', contests.SPECS["aimeI"])
    assert answer == "007"


def test_wiki_titles():
    assert contests.SPECS['amc10A'].wiki_title(2025) == '2025_AMC_10A_Problems'
    assert contests.SPECS['amc8'].wiki_title(2026) == '2026_AMC_8_Problems'
    assert contests.SPECS['aimeII'].wiki_title(2025) == '2025_AIME_II_Problems'
    # CEMC contests are not on the AoPS wiki.
    assert contests.SPECS['pascal'].wiki_title(2024) is None
