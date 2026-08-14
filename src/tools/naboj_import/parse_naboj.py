"""Turn a Náboj archive page into a manifest the existing importer can consume.

Náboj publishes each edition as one HTML page holding every problem, its answer
and its full solution. That makes this the cheapest source the project has
imported: statements and answers arrive together, so unlike the AoPS and HMMT
pipelines there is no separate answer-key pass to cross-check.

Only the statement and the answer are taken. The solutions are left on Náboj's
site and linked to, matching the decision already made for HMMT -- they are the
most clearly authored part of the archive and this site does not host them.

    python parse_naboj.py --editions 16-29 --out manifests/

Output matches ``hmmt_import``'s manifest shape, so ``aops_import``'s
``import_problems.py`` reads it unchanged.
"""

import argparse
import hashlib
import json
import os
import re
import urllib.parse

import mathml

BASE = "https://math.naboj.org"
PAGE = BASE + "/gb/en/archive/{edition}/problems/"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0 Safari/537.36"
)

_HERE = os.path.dirname(os.path.abspath(__file__))
_REPO_ROOT = os.path.abspath(os.path.join(_HERE, "..", "..", ".."))
STATIC_DIR = os.path.join(_REPO_ROOT, "data", "static", "naboj")
WEB_PREFIX = "/static/naboj/"

# Edition 8 ran in 2005, and the numbering has been unbroken since.
FIRST_EDITION, FIRST_YEAR = 8, 2005

ARTICLE = re.compile(r"<article\b.*?</article>", re.S)
HEADING = re.compile(r"<h2[^>]*>\s*Problem\s+(\d+)\s*</h2>", re.I)
DETAILS = re.compile(r"<details\b", re.I)
ANSWER_START = re.compile(r"<i>\s*Answer:?\s*</i>", re.I)
IMG = re.compile(r"<img\b[^>]*?src=[\"']?([^\"'>\s]+)[^>]*>", re.I)
BLOCK_END = re.compile(r"</(p|div|li|ul|ol|table|tr)>", re.I)
LIST_ITEM = re.compile(r"<li\b[^>]*>", re.I)


def year_of(edition):
    return FIRST_YEAR + (int(edition) - FIRST_EDITION)


def local_image_name(url):
    """Náboj paths already contain a content hash; keep it and add the stem."""
    path = urllib.parse.urlparse(url).path
    stem, ext = os.path.splitext(os.path.basename(path))
    ext = ext or ".png"
    digest = hashlib.sha1(url.encode()).hexdigest()[:16]
    slug = re.sub(r"[^A-Za-z0-9_-]+", "-", stem)[:40].strip("-") or "figure"
    return f"{slug}-{digest}{ext}"


class Images:
    """Downloads figures into ``data/static/naboj/``, skipping ones present."""

    def __init__(self, enabled=True):
        self.enabled = enabled
        self.saved = []
        self.failed = []

    def fetch(self, src):
        url = src if src.startswith("http") else BASE + src
        name = local_image_name(url)
        target = os.path.join(STATIC_DIR, name)
        web_path = WEB_PREFIX + name
        if os.path.exists(target):
            return web_path
        if not self.enabled:
            self.failed.append((url, "downloads disabled"))
            return web_path
        try:
            import requests

            os.makedirs(STATIC_DIR, exist_ok=True)
            response = requests.get(url, timeout=45, headers={"User-Agent": UA})
            response.raise_for_status()
            with open(target, "wb") as handle:
                handle.write(response.content)
            self.saved.append(name)
        except Exception as error:  # noqa: BLE001 - recorded, not raised
            self.failed.append((url, str(error)))
        return web_path


def to_markdown(fragment, images):
    """HTML fragment -> markdown with ``$...$`` math."""
    text = mathml.replace_math(fragment)

    # Figures are parked behind a placeholder while the rest of the HTML is
    # flattened. The final markup is a raw <img> tag -- md2html passes raw html
    # through but has no "![alt](src)" rule, so markdown image syntax renders
    # as a literal "!" followed by a link -- and strip_tags below would delete
    # that <img> if it were inserted now.
    sources = []

    def park_image(match):
        sources.append(images.fetch(match.group(1)))
        return f"\n\n\0FIGURE{len(sources) - 1}\0\n\n"

    text = IMG.sub(park_image, text)
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.I)
    text = LIST_ITEM.sub("\n- ", text)
    text = BLOCK_END.sub("\n\n", text)
    text = re.sub(r"<(b|strong)>(.*?)</\1>", r"**\2**", text, flags=re.S | re.I)
    text = re.sub(r"<(i|em)>(.*?)</\1>", r"*\2*", text, flags=re.S | re.I)
    text = mathml.strip_tags(text)
    text = re.sub(
        r"\0FIGURE(\d+)\0",
        lambda m: (
            f'<img src="{sources[int(m.group(1))]}" alt="Diagram for this problem">'
        ),
        text,
    )
    text = text.replace(" ", " ").replace("­", "")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


# A side of an "A=B" answer that cannot be graded as a value.
_PROSE = re.compile(r"\\text\b|[A-Za-z]{3,}\s+[A-Za-z]{2,}|\b(?:PM|AM)\b")
_MIXED_NUMBER = re.compile(r"\d\s*\\frac")
_GROUPED_DIGITS = re.compile(r"\d\\,\d")
_WORD_TAIL = re.compile(r"[a-zA-Z]{4,}\s*$")


_DIGIT_GROUP = re.compile(r"(?<=\d)\\[,;]\s*(?=\d)")
_LIST_SPACE = re.compile(r",\s*\\[,;]\s*")
# Words left after LaTeX commands and braces are removed mean the answer is
# prose ("Bill, ... subsets more"), not a value.
_COMMAND = re.compile(r"\\[a-zA-Z]+")
_WORD = re.compile(r"[A-Za-z]{2,}")
_APPROX = re.compile(r"\\(?:doteq|approx|sim)\b")
_UNIT = re.compile(r"(?:\\[,;:!]|\\q?quad|\s)*\\text\{\s*([A-Za-z/²³]+)\s*\}\s*$")
_HAS_VALUE = re.compile(r"\d|\\pi\b|\\sqrt|\\frac|\\infty")


def tidy_answer(answer):
    """Normalise the presentational LaTeX Náboj wraps its answers in.

    Three habits stop an otherwise plain answer from being read as a value:
    digits grouped with thin spaces (``111\\,111\\,111``), an exact value given
    together with a decimal approximation (``\\sqrt{300}\\approx 17.32051``),
    and a trailing unit (``20\\quad\\text{mm}``). None of them carry information
    the grader needs -- the unit is fixed by the question -- so all three are
    stripped, leaving the value a solver would actually type.
    """
    answer = _DIGIT_GROUP.sub("", answer)
    answer = _LIST_SPACE.sub(", ", answer).strip()
    if _APPROX.search(answer):
        # The exact form comes first; the decimal after it is a rounding.
        answer = _APPROX.split(answer)[0].strip()
    unit = _UNIT.search(answer)
    if unit:
        answer = answer[: unit.start()].strip()
    return answer


def _gradeable(side):
    """Whether one side of an ``A=B`` answer can stand as the stored answer.

    Náboj usually gives a value together with an equivalent form
    (``\\frac{5}{8}=0.625``), so either side would grade the same. Three things
    make a side unusable, all found by running every such answer through
    ``services.math_answers`` and comparing the sides:

    * prose or units -- ``14\\sqrt{3}=\\frac{42}{\\sqrt{3}}\\,\\text{cm}``
    * digits grouped with thin spaces -- ``2017^2+1=4\\,068\\,290``
    * mixed numbers -- ``\\frac{56}{3}=18\\frac{2}{3}``, which the value parser
      reads as :math:`18 \\times \\frac{2}{3} = 12`, not :math:`18 + \\frac{2}{3}`

    Discarding those leaves a side that evaluates to the intended value.
    """
    if not side:
        return False
    if _PROSE.search(side) or _WORD_TAIL.search(side):
        return False
    if _WORD.search(_COMMAND.sub("", side)):
        return False
    if _MIXED_NUMBER.search(side) or _GROUPED_DIGITS.search(side):
        return False
    # A side with no number or constant in it is a label, not a value:
    # "(M,F,B,V)=(3,5,6,8)" names the variables on the left and answers on
    # the right.
    if not _HAS_VALUE.search(side):
        return False
    return True


def _split_equals(text):
    """Split on ``=`` signs that are not nested inside brackets."""
    parts, depth, current = [], 0, []
    for char in text:
        if char in "{([":
            depth += 1
        elif char in "})]":
            depth -= 1
        if char == "=" and depth == 0:
            parts.append("".join(current))
            current = []
        else:
            current.append(char)
    parts.append("".join(current))
    return [part.strip() for part in parts if part.strip()]


def canonical_answer(answer):
    """Reduce ``value = equivalent form`` to the one form that grades correctly.

    Returns ``(answer, note)``; ``note`` is set when the answer could not be
    reduced and needs a human look.
    """
    answer = tidy_answer(answer.strip())
    # A free-text answer cannot be graded by any comparison, exact or by value.
    # Surface it so it can be held back as a draft rather than published as an
    # unanswerable question.
    stripped = _COMMAND.sub("", answer)
    if len(_WORD.findall(stripped)) >= 3:
        return answer, "answer is prose and cannot be graded"
    if "=" not in answer:
        return answer, None
    sides = [tidy_answer(side) for side in _split_equals(answer)]
    if len(sides) < 2:
        return sides[0] if sides else answer, None
    usable = [side for side in sides if _gradeable(side)]
    if usable:
        # Prefer a bare number when one of the forms is already reduced; it is
        # the form a solver types and the one the value parser handles best.
        for side in usable:
            if re.fullmatch(r"-?\d+(\.\d+)?", side):
                return side, None
        return usable[0], None
    return answer, "answer written as an equation and no side is gradeable"


def answer_text(fragment):
    """The answer is what sits between ``<i>Answer:</i>`` and the first ``<hr>``."""
    start = ANSWER_START.search(fragment)
    if not start:
        return None
    tail = fragment[start.end() :]
    rule = re.search(r"<hr\b[^>]*>", tail, re.I)
    if rule:
        tail = tail[: rule.start()]
    latex = mathml.replace_math(tail, wrap="")
    plain = mathml.strip_tags(latex)
    plain = plain.replace(" ", " ")
    plain = re.sub(r"\s+", " ", plain).strip()
    return plain.rstrip(".").strip() or None


def parse_edition(page, edition, images):
    """Extract every problem on one edition page."""
    problems, warnings = [], []
    for article in ARTICLE.findall(page):
        heading = HEADING.search(article)
        if not heading:
            continue
        number = int(heading.group(1))
        body = article[heading.end() :]

        split = DETAILS.search(body)
        statement_html = body[: split.start()] if split else body
        solution_html = body[split.start() :] if split else ""

        statement = to_markdown(statement_html, images)
        answer = answer_text(solution_html)

        if not statement:
            warnings.append(f"problem {number}: empty statement")
        if not answer:
            warnings.append(f"problem {number}: no answer found")
        else:
            raw = answer
            answer, note = canonical_answer(answer)
            if note:
                warnings.append(f"problem {number}: {note} ({raw!r})")

        problems.append(
            {
                "num": number,
                "md": statement,
                "answer": answer or "",
                "figures": len(IMG.findall(statement_html)),
            }
        )
    problems.sort(key=lambda item: item["num"])
    _check_figures(problems, warnings)
    return problems, warnings


FIGURE_REF = re.compile(r'<img\s+src="(/static/naboj/[^"]+)"')


def _check_figures(problems, warnings):
    """Flag statements referencing a figure that is not on disk.

    A few figures 404 on Náboj's own server. Rendering a broken image is worse
    than leaving the problem out, so these are marked rather than shipped: the
    importer can then skip them instead of publishing an unanswerable question.
    """
    for problem in problems:
        missing = [
            ref
            for ref in FIGURE_REF.findall(problem["md"])
            if not os.path.exists(os.path.join(STATIC_DIR, os.path.basename(ref)))
        ]
        if missing:
            problem["missing_figures"] = missing
            warnings.append(
                f"problem {problem['num']}: figure not available "
                f"({', '.join(os.path.basename(m) for m in missing)})"
            )


def load_page(edition, cache_dir):
    path = os.path.join(cache_dir, f"edition_{edition}.html")
    if not os.path.exists(path):
        import subprocess

        os.makedirs(cache_dir, exist_ok=True)
        subprocess.run(
            ["curl", "-sL", "-A", UA, PAGE.format(edition=edition), "-o", path],
            check=True,
        )
    with open(path, encoding="utf-8", errors="ignore") as handle:
        return handle.read()


def parse_range(text):
    editions = []
    for part in text.split(","):
        if "-" in part:
            first, last = part.split("-")
            editions.extend(range(int(first), int(last) + 1))
        else:
            editions.append(int(part))
    return editions


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--editions", default="16-29")
    parser.add_argument("--out", default=os.path.join(_HERE, "manifests"))
    parser.add_argument("--cache", default=os.path.join(_HERE, "cache"))
    parser.add_argument("--no-images", action="store_true")
    args = parser.parse_args()

    images = Images(enabled=not args.no_images)
    os.makedirs(args.out, exist_ok=True)
    grand_total = 0

    for edition in parse_range(args.editions):
        page = load_page(edition, args.cache)
        problems, warnings = parse_edition(page, edition, images)
        if not problems:
            print(
                f"edition {edition} ({year_of(edition)}): no HTML problems "
                f"-- PDF-only edition, skipped"
            )
            continue
        year = year_of(edition)
        manifest = {
            "contest_key": "naboj",
            "year": year,
            "edition": edition,
            "source_page": PAGE.format(edition=edition),
            "problems": problems,
            "warnings": warnings,
        }
        path = os.path.join(args.out, f"{year}_naboj.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(manifest, handle, ensure_ascii=False, indent=1)
        grand_total += len(problems)
        missing = sum(1 for p in problems if not p["answer"])
        note = f"  ({missing} without answers)" if missing else ""
        print(
            f"edition {edition} ({year}): {len(problems)} problems{note} "
            f"-> {os.path.basename(path)}"
        )

    print(f"\ntotal: {grand_total} problems")
    if images.saved:
        print(f"images downloaded: {len(images.saved)}")
    if images.failed:
        print(f"images FAILED: {len(images.failed)}")
        for url, why in images.failed[:10]:
            print(f"  {url} -- {why}")


if __name__ == "__main__":
    main()
