"""Recover a contest's answer key from the AoPS per-problem solution pages.

    python fetch_answers.py "2024 AMC 10A" -o 24_amc10A_answers.txt

The "Problems" pages carry no answer key, but each ``.../Problem_N`` page does:
every solution ends in a boxed answer. This reads the boxed values from all the
solutions on a page and only accepts one when they agree.

Output is the answer-file format ``parse_aops.py --answers`` reads, so the flow
is fetch pages -> fetch answers -> parse -> import.

An answer that cannot be established is left blank rather than guessed. A wrong
``flag`` is the one error here that silently marks correct submissions wrong,
and ``import_problems.py`` refuses to run until every blank is filled in.
"""

import argparse
import collections
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import contests  # noqa: E402
from dom import parse_html  # noqa: E402
from fetch_aops import (BROWSER_UA, Blocked, NotFound, fetch_page,  # noqa: E402
                        fetch_via_wayback)

# \boxed{...} with the braces balanced one level deep, which covers the forms
# AoPS uses: \boxed{\textbf{(B) }24}, \boxed{204}, \boxed{\textbf{(C)}}.
_BOXED = re.compile(r'\\boxed\s*\{((?:[^{}]|\{[^{}]*\})*)\}')
_CHOICE = re.compile(r'\(\s*([A-E])\s*\)')


def boxed_values(markup):
    """Every ``\\boxed{...}`` body on a solution page, in document order."""
    root = parse_html(markup)
    values = []
    for image in root.find_all('img'):
        if not any(c.startswith('latex') for c in image.classes):
            continue
        values.extend(_BOXED.findall(image.get('alt')))
    # Some pages write the answer as text rather than a rendered image.
    values.extend(_BOXED.findall(root.text))
    return values


def answer_from_page(markup, spec):
    """The answer a solution page agrees on, or None.

    Solutions often box intermediate results too, so the candidates are counted
    and a value is only returned when nothing contradicts it.
    """
    candidates = []
    for body in boxed_values(markup):
        if spec.answer_kind == 'letter':
            match = _CHOICE.search(re.sub(r'\\[a-zA-Z]+', ' ', body))
            if match:
                candidates.append(match.group(1).upper())
        else:
            digits = re.findall(r'\d{1,3}', re.sub(r'\\[a-zA-Z]+', ' ', body))
            if len(digits) == 1:
                candidates.append(f"{int(digits[0]):03d}")
    if not candidates:
        return None, 'no boxed answer found'
    counts = collections.Counter(candidates)
    ranked = counts.most_common()
    if len(ranked) > 1 and ranked[0][1] == ranked[1][1]:
        return None, f"solutions disagree: {dict(counts)}"
    return ranked[0][0], (f"{ranked[0][1]}/{len(candidates)} boxed values agree"
                          if len(ranked) > 1 else 'unanimous')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('contest', help='e.g. "2024 AMC 10A"')
    parser.add_argument('-o', '--out', help='answer file to write')
    parser.add_argument('--delay', type=float, default=1.5)
    parser.add_argument('--wayback-only', action='store_true',
                        help='read archived captures (the server is 403 on the wiki)')
    parser.add_argument('--user-agent', default=BROWSER_UA)
    args = parser.parse_args(argv)

    spec, year = contests.resolve(args.contest)
    base = spec.wiki_title(year)
    if base is None:
        parser.error(f"{spec.category} is not on the AoPS wiki")

    answers, notes = {}, {}
    for number in range(1, spec.count_for(year) + 1):
        title = f"{base}/Problem_{number}"
        markup = None
        if not args.wayback_only:
            try:
                markup = fetch_page(title, args.user_agent)
            except Exception:  # blocked/missing/transient: the archive may have it
                markup = None
        if markup is None:
            try:
                markup, _, _ = fetch_via_wayback(title, args.user_agent, 0, args.delay)
            except Exception as error:
                notes[number] = f"page unavailable ({error})"
                print(f"  {number:2}: -- ({notes[number]})")
                continue
        answer, why = answer_from_page(markup, spec)
        if answer is None:
            notes[number] = why
            print(f"  {number:2}: -- ({why})")
        else:
            answers[number] = answer
            print(f"  {number:2}: {answer} ({why})")
        time.sleep(args.delay)

    out_path = args.out or f"{year % 100:02d}_{spec.key}_answers.txt"
    with open(out_path, 'w', encoding='utf-8') as handle:
        handle.write(f"# {spec.category} {year} -- from AoPS solution pages\n")
        for number in range(1, spec.count_for(year) + 1):
            if number in answers:
                handle.write(f"{number}. {answers[number]}\n")
            else:
                handle.write(f"# {number}. ???  {notes.get(number, 'unresolved')}\n")

    print(f"\n{len(answers)}/{spec.count} answers -> {out_path}")
    if len(answers) < spec.count_for(year):
        print("fill the ??? lines in by hand before importing")
    return 0


if __name__ == '__main__':
    sys.exit(main())
