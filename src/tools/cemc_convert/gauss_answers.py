"""Extract Gauss answer keys from CEMC's published solution PDFs.

One solutions document covers both grades: a "Grade 7" heading, its 25 numbered
solutions, then "Grade 8" and 25 more. Each solution ends with a line reading
`Answer: (X)`.

Answers are read positionally rather than by parsing the solution prose: walk
the text in order, remember the most recent `N.` problem heading, and attach the
next `Answer: (X)` to it. A solution may run for paragraphs and contain several
sub-solutions ("Solution 1", "Solution 2"), but only one Answer line, so the
pairing stays unambiguous.
"""

import re

import pymupdf

from . import cemc_pdf

# Two eras of formatting: modern documents write "Answer: (D)" and head each
# half with a bare "Grade 7" line; documents from around 1998-2004 shout
# "ANSWER:  (D)" and title the cover "(Grade 7)". Both are matched here rather
# than branching on the year, since the changeover was not clean.
# The colon is required. Without it, solution prose such as "we can eliminate
# answer (A)" matches and shifts every subsequent answer by one.
ANSWER = re.compile(r'ANSWER\s*:\s*\(\s*([A-E])\s*\)', re.I)
HEADING = re.compile(r'^\s*(\d{1,2})\.\s*$|^\s*(\d{1,2})\.\s')
# The grade marker appears three ways across the eras: a bare "Grade 7" line, a
# parenthesised "(Grade 7)" cover title, and a running header such as
# "2000 Gauss Contest - Grade 8". Matching anywhere on the line is therefore
# necessary, but it must not fire on problem prose that happens to mention a
# grade, so the line also has to look like a heading: short, or naming the
# contest.
GRADE = re.compile(r'Grade\s+([78])\b', re.I)
GRADE_CONTEXT = re.compile(r'Gauss|Contest|Solutions', re.I)


def _grade_heading(line):
    match = GRADE.search(line)
    if not match:
        return None
    stripped = line.strip()
    if len(stripped) <= 24 or GRADE_CONTEXT.search(stripped):
        return int(match.group(1))
    return None


def extract(pdf_path, count=25):
    """Return {7: {n: letter}, 8: {n: letter}} for one year's solutions."""
    document = pymupdf.open(pdf_path)
    text = '\n'.join((page.get_text() or '') for page in document)
    document.close()

    # Answers are assigned by position, not by parsing problem headings. Every
    # solution ends in exactly one answer line, so the nth answer inside a
    # grade's section is problem n. Heading-matching looked simpler but is not:
    # solution prose is full of lines that begin with a bare "6.", and one
    # spurious match silently shifts every answer after it.
    # Preferred split: a solutions document holds exactly `count` answers for
    # grade 7 followed by `count` for grade 8, so when the total is exactly
    # 2*count the halves are unambiguous. This avoids depending on the grade
    # headings entirely — a missed heading does not drop answers, it shifts
    # every later one onto the wrong problem, which validation cannot see.
    every = ANSWER.findall(text)
    if len(every) == 2 * count:
        return {
            7: {i + 1: a for i, a in enumerate(every[:count])},
            8: {i + 1: a for i, a in enumerate(every[count:])},
        }

    # Fallback for documents that do not hold both grades, or hold a stray
    # extra answer line: fall back to sectioning by grade heading.
    ordered = {7: [], 8: []}
    grade = None

    for line in text.split('\n'):
        grade_match = _grade_heading(line)
        if grade_match:
            new_grade = grade_match
            # Grade headings repeat as running page headers; grade 8 never
            # precedes grade 7, so only a forward move is a real section start.
            if grade is None or new_grade >= grade:
                grade = new_grade
            continue

        answer = ANSWER.search(line)
        if answer and grade is not None:
            ordered[grade].append(answer.group(1))

    return {
        g: {i + 1: letter for i, letter in enumerate(ordered[g][:count])} for g in (7, 8)
    }


def fetch(year, pdf_dir, count=25):
    """Download (or reuse) a year's solutions and extract both grades."""
    path = cemc_pdf.download(
        year, 'Gauss', f'{pdf_dir}/{year}GaussSolution.pdf', suffix='Solution'
    )
    return extract(path, count)


def validate(keys, count=25):
    """Return a list of problems describing what is missing or malformed."""
    issues = []
    for grade in (7, 8):
        found = keys.get(grade, {})
        missing = [n for n in range(1, count + 1) if n not in found]
        if missing:
            issues.append(f'grade {grade} missing {missing}')
        extra = [n for n in found if not 1 <= n <= count]
        if extra:
            issues.append(f'grade {grade} has out-of-range {extra}')
    return issues
