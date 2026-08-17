"""The wiki leftovers that used to end up inside imported statements.

Every problem on an AoPS contest page is followed by a link to its own solution
page, and the last problem on a paper is followed by the navigation rail and
the MAA copyright box. The parser collected siblings until the next ``h2``, so
all of it landed in the statement -- readers saw a stray "Solution" under the
answer choices, and on the final problem a whole table of contest links.

These cover both the parser (so a fresh import is clean) and the repair script
(so statements imported before the fix are cleaned up).
"""

import os
import sys

TOOL_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        'tools', 'aops_import')
if TOOL_DIR not in sys.path:
    sys.path.insert(0, TOOL_DIR)

import parse_aops  # noqa: E402
import strip_solution_links as repair  # noqa: E402
from dom import parse_html  # noqa: E402

CREDIT = ('___\n\nFull credit goes to [MAA](https://maa.org/) for authoring '
          'these problems. These problems were taken on the '
          '[AOPS](https://artofproblemsolving.com/) website.\n')

# A contest page shaped like the real thing: the solution link after each
# problem, and the navigation table plus copyright box after the last one.
PAGE = '''
<div class="mw-parser-output">
<h2><span class="mw-headline" id="Problem_1">Problem 1</span></h2>
<p>What is <img class="latex" alt="$1+1$" src="//x/a.png" />?
</p><p><br />
<img class="latex" alt="$\\textbf{(A) }2\\qquad\\textbf{(B) }3$" src="//x/b.png" />
</p><p><br />
<a href="/wiki/index.php?title=1960_AHSME_Problems/Problem_1">Solution</a>
</p>
<h2><span class="mw-headline" id="Problem_2">Problem 2</span></h2>
<p>Find <img class="latex" alt="$x$" src="//x/c.png" />.
</p><p><a href="/wiki/index.php?title=1960_AHSME_Problems/Problem_2">Solution</a>
</p>
<table class="wikitable">
<tbody><tr><td><b><a href="/wiki/index.php?title=1960_AHSME">1960 AHSME</a></b></td></tr>
<tr><td>Preceded by <b>1959 AHSME</b></td></tr>
<tr><td><b> All AHSME Problems and Solutions</b></td></tr>
</tbody></table>
<div class="print"><p>These problems are copyrighted by the
<a href="https://www.maa.org">Mathematical Association of America</a>.</p></div>
</div>
'''


class _NoFetch(parse_aops.ImageFetcher):
    def __init__(self):
        super().__init__(enabled=False)

    def fetch(self, url):
        return '/static/aops/test.png'


def _parse():
    return parse_aops.parse_problems(parse_html(PAGE), _NoFetch())


# ---------------------------------------------------------------------------
# The parser
# ---------------------------------------------------------------------------
def test_the_solution_link_is_not_part_of_the_statement():
    for problem in _parse():
        assert 'Solution' not in problem['md'], problem['md']


def test_the_statement_itself_survives():
    problems = _parse()
    assert len(problems) == 2
    assert '1+1' in problems[0]['md']
    assert r'\textbf{(A) }2' in problems[0]['md']


def test_the_last_problem_does_not_swallow_the_navigation_box():
    """Nothing separates the rail from the final statement but this rule."""
    last = _parse()[-1]['md']
    assert 'Problems and Solutions' not in last
    assert 'copyrighted' not in last
    assert 'Preceded by' not in last
    assert '$x$' in last


# ---------------------------------------------------------------------------
# The repair, for statements imported before the fix
# ---------------------------------------------------------------------------
def test_repair_removes_the_solution_block():
    before = 'Choose one.\n\n<br> $\\textbf{(A) }2$\n\n<br> Solution\n\n' + CREDIT
    after = repair.strip_statement(before)
    assert 'Solution' not in after
    assert r'\textbf{(A) }2' in after
    assert 'Full credit goes to' in after


def test_repair_removes_a_solution_glued_onto_the_last_line():
    before = 'The answer is a perfect square. Solution\n\n' + CREDIT
    after = repair.strip_statement(before)
    assert 'perfect square.' in after
    assert 'Solution' not in after


def test_repair_keeps_the_blank_line_before_the_credit_rule():
    """Without it md2html reads ``___`` as part of the paragraph above."""
    after = repair.strip_statement('Question.\n\n<br> Solution\n\n' + CREDIT)
    assert '\n\n___\n' in after


def test_repair_steps_over_the_importers_aime_note():
    """The note is appended after the link, so the link is not the last block."""
    from contests import AIME_NOTE
    before = f'Find $m+n$.\n\n<br> Solution\n\n{AIME_NOTE}\n\n' + CREDIT
    after = repair.strip_statement(before)
    assert 'Solution' not in after
    assert AIME_NOTE in after
    assert 'Find $m+n$.' in after


def test_repair_removes_the_navigation_and_copyright_blocks():
    before = (
        'Find $a+b+c$.\n\n'
        '<br> Solution\n\n'
        '**$2014$ AIME I** (**Problems** - **Answer Key** - [Resources](http://x))\n\n'
        'Preceded by<br>**$2013$ AIME II Problems**\n\n'
        '$1$ **-** $2$ **-** $3$\n\n'
        '** All AIME Problems and Solutions**\n\n'
        'These problems are copyrighted by the [MAA](https://www.maa.org).\n\n'
        + CREDIT
    )
    after = repair.strip_statement(before)
    assert 'Find $a+b+c$.' in after
    for leftover in ('Solution', 'Answer Key', 'Preceded by', 'copyrighted'):
        assert leftover not in after
    assert 'Full credit goes to' in after


def test_repair_leaves_the_word_solution_alone_inside_a_statement():
    """Plenty of real problems talk about solutions of an equation."""
    before = ('How many solutions does $f(x)=0$ have? The solution set is '
              'finite.\n\n' + CREDIT)
    assert repair.strip_statement(before) == before


def test_repair_is_idempotent():
    before = 'Question.\n\n<br> Solution\n\n' + CREDIT
    once = repair.strip_statement(before)
    assert repair.strip_statement(once) == once
