"""Cross-check a transcription against the PDF it came from.

A vision model reading a page can drop a problem, merge two, or quietly
change a number. None of those are visible in the output itself -- a
hallucinated statement reads perfectly. So nothing from the transcriber is
trusted until it survives these checks, each of which compares it against
something independently derived from the PDF.

The strongest signal is cheap: pdftotext destroys the *structure* of the
maths but preserves every digit and word. A transcription that mentions a
quantity the text layer has never heard of is wrong, whatever it looks like.
"""

import re

# Digits appearing in these positions are ours, not the paper's: problem
# numbers, the bracketed Guts point values, and the year in the header.
_LEADING_NUMBER = re.compile(r'^\s*\d{1,2}\s*[.)]')
_POINT_VALUE = re.compile(r'^\s*\[\s*\d+\s*\]')


def _unknown_numbers(claimed, source):
    """Which claimed numbers do not appear in the source text.

    A number counts as present either as its own run of digits, or as a
    substring of the source's digits with spacing removed. The second form
    matters for tabular content: PyMuPDF reports the cells of a grid holding
    "12" and "34" as the separate words 1, 2, 3, 4, while the transcription
    reads the visual grouping and writes 12 and 34. Those are the same content
    disagreeing about token boundaries, not an invented quantity.

    It stays a real check because the digits must still occur in that order --
    a hallucinated 27 where the paper says 20 has nowhere to come from.
    """
    available = numbers_in(source)
    joined = re.sub(r'\D', '', source or '')
    return sorted(
        number for number in claimed if number not in available and number not in joined
    )


def numbers_in(text):
    """Every distinct run of digits in the text, as strings.

    Runs, not values: "2022" and "20" and "22" are different claims, and
    comparing them as integers would let a transcription turn 2^{2005} into
    2005 unnoticed.
    """
    return set(re.findall(r'\d+', text or ''))


def statement_numbers(statement):
    """Numbers a statement asserts, ignoring its own numbering and points."""
    body = _LEADING_NUMBER.sub(' ', statement or '', count=1)
    body = _POINT_VALUE.sub(' ', body, count=1)
    # An <img> pointing at a crop carries the year, the problem id and the
    # figure index in its path -- none of which the paper ever says. Left in,
    # every illustrated problem reports its own filename as a hallucination.
    body = re.sub(r'<[^>]*>', ' ', body)
    # LaTeX control sequences carry digits that never appear in the rendered
    # text (\frac12 is one half, and the text layer shows "1" and "2"
    # separately) -- but sizing/spacing macros like \big2 do not exist, so
    # stripping backslash-words only removes command names, not quantities.
    body = re.sub(r'\\[a-zA-Z]+', ' ', body)
    return numbers_in(body)


def check_numbering(problems, expected_start=1):
    """Problem numbers must run 1..N with no gaps, duplicates, or reordering.

    This is what stands in for a known problem count. HMMT's Guts round is 35
    problems in some years and 36 in others, and neither the text layer nor
    the answer key is reliable enough to say which -- one 2018 solution
    contains a Python listing that prints the word "Answer:", inflating a
    regex count to 37. Contiguity needs no such table.
    """
    problems_found = [problem['num'] for problem in problems]
    issues = []
    if not problems_found:
        return ['no problems transcribed']
    if problems_found != sorted(problems_found):
        issues.append(f"problem numbers out of order: {problems_found}")
    duplicates = {number for number in problems_found if problems_found.count(number) > 1}
    if duplicates:
        issues.append(f"duplicate problem numbers: {sorted(duplicates)}")
    expected = list(range(expected_start, expected_start + len(set(problems_found))))
    if sorted(set(problems_found)) != expected:
        missing = sorted(set(expected) - set(problems_found))
        issues.append(
            f"numbering is not contiguous from {expected_start}; missing {missing}"
            if missing
            else f"numbering is not contiguous from {expected_start}: "
            f"{sorted(set(problems_found))}"
        )
    return issues


def check_against_text_layer(problems, text, tolerance=0):
    """Flag statements asserting numbers the PDF's own text layer lacks.

    ``tolerance`` allows N unmatched numbers per problem before reporting.
    Zero is right for problem statements. Some slack is appropriate where a
    transcription legitimately introduces digits, which is why the caller
    passes it rather than this deciding.
    """
    available = numbers_in(text)
    issues = []
    for problem in problems:
        claimed = statement_numbers(problem.get('md', ''))
        unknown = _unknown_numbers(claimed, text)
        if len(unknown) > tolerance:
            issues.append(
                f"problem {problem['num']}: {unknown} not found anywhere in "
                f"the PDF text layer"
            )
    return issues


def check_answers_present(problems):
    """Every problem must carry an answer; a blank one cannot be graded."""
    return [
        f"problem {problem['num']}: no answer"
        for problem in problems
        if not str(problem.get('answer') or '').strip()
    ]


def check_answers_parse(problems):
    """Report answers that the math comparator cannot read.

    Not fatal: an unparseable answer still works by exact string match. But
    it is worth seeing, because on these categories it means the solver has
    to reproduce the stored form character for character.
    """
    import os
    import sys

    # services/ lives at src/, three levels up from src/tools/hmmt_import/.
    source_root = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
    if source_root not in sys.path:
        sys.path.insert(0, source_root)
    try:
        from services.math_answers import parse_math
    except ImportError:
        return ['sympy unavailable; answer parse check skipped']
    return [
        f"problem {problem['num']}: answer {problem['answer']!r} will "
        f"only match as an exact string"
        for problem in problems
        if problem.get('answer') and parse_math(problem['answer']) is None
    ]


def check_statement_sanity(problems, min_length=20):
    """Catch statements that are obviously truncated or duplicated."""
    issues = []
    seen = {}
    for problem in problems:
        statement = (problem.get('md') or '').strip()
        if len(statement) < min_length:
            issues.append(
                f"problem {problem['num']}: statement is only {len(statement)} characters"
            )
        normalized = ' '.join(statement.split())
        if normalized and normalized in seen:
            issues.append(
                f"problem {problem['num']}: statement is identical "
                f"to problem {seen[normalized]}"
            )
        seen[normalized] = problem['num']
    return issues


def check_against_own_text(problems, tolerance=0):
    """Cross-check each statement against that problem's own PDF text.

    Stronger than checking against the whole page: a transcription that moves
    a quantity from one problem into its neighbour passes a page-level check,
    because the number really is somewhere on the page. Here it does not.
    Requires each problem to carry ``source_text`` from the splitter.
    """
    issues = []
    for problem in problems:
        source = problem.get('source_text')
        if source is None:
            continue
        claimed = statement_numbers(problem.get('md', ''))
        unknown = _unknown_numbers(claimed, source)
        if len(unknown) > tolerance:
            issues.append(
                f"problem {problem['num']}: {unknown} not found in that "
                f"problem's own text in the PDF"
            )
    return issues


def check_figures(problems):
    """Every referenced crop must exist, and no marker may survive."""
    import os

    repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..', '..'))
    issues = []
    for problem in problems:
        statement = problem.get('md') or ''
        if '[[FIG' in statement:
            issues.append(f"problem {problem['num']}: unreplaced figure marker")
        for url in re.findall(r'<img src="([^"]+)"', statement):
            local = os.path.join(repo_root, 'data', url.lstrip('/'))
            if not os.path.exists(local):
                issues.append(
                    f"problem {problem['num']}: referenced image missing on disk: {url}"
                )
    return issues


def verify_per_problem(problems, expected_start=1, numbered=None):
    """Full check for the per-problem pipeline. Returns (errors, warnings).

    ``numbered`` is the round *before* ungradeable problems were dropped.
    Contiguity has to be judged there: Guts ends with estimation problems that
    are deliberately removed, and checking afterwards reports the hole they
    leave as a missing problem.
    """
    errors = []
    errors += check_numbering(
        numbered if numbered is not None else problems, expected_start
    )
    errors += check_against_own_text(problems)
    errors += check_answers_present(problems)
    errors += check_statement_sanity(problems)
    errors += check_figures(problems)
    return errors, check_answers_parse(problems)


def verify(problems, problems_text, expected_start=1):
    """Run every check. Returns (errors, warnings).

    Errors mean the round must not be imported. Warnings are worth a human
    glance but do not block.
    """
    errors = []
    errors += check_numbering(problems, expected_start)
    errors += check_against_text_layer(problems, problems_text)
    errors += check_answers_present(problems)
    errors += check_statement_sanity(problems)
    warnings = check_answers_parse(problems)
    return errors, warnings
