"""Turn a saved AoPS wiki "<year> <contest> Problems" page into a manifest.

    python parse_aops.py "2025 AMC 10A Problems - AoPS Wiki.html" -o 25_amc10A.json

Save the page from the browser as **Webpage, HTML Only** so image ``src``
attributes stay absolute AoPS URLs (a complete-page save rewrites them to a
local folder).

What comes out is a JSON manifest of statements in TopsOJ markdown -- LaTeX as
``$...$``, diagrams as self-hosted ``<img>`` tags. ``import_problems.py`` turns
that into database rows and ``metadata/problems/<id>/`` files.

Two things this does that the original script did not:

* The site renders ``description.html``, and its KaTeX pass only looks at
  ``span[class^="katex--"]``. Emitting AoPS's own markup would leave the math
  unrendered, so the html is generated from the markdown by ``md2html`` -- the
  same shape as every description.html already on the site.
* Diagrams are downloaded and rewritten to ``/static/aops/...`` instead of
  hotlinking AoPS, matching what the existing problems do.
"""

import argparse
import hashlib
import json
import os
import re
import sys
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import contests  # noqa: E402
from dom import parse_html  # noqa: E402

# Sections/links that live next to a statement but are not part of it.
_DROP_LINE = re.compile(
    r'^(solutions?(\s*\d+)?|video\s+solutions?.*|see\s+also|contents|'
    r'the\s+problems?\s+on\s+this\s+page.*)$',
    re.I,
)

# The text of the solution link AoPS appends after each problem.
_SOLUTION_LINK = re.compile(r'^solutions?(\s*\d+)?$', re.I)


def _is_page_furniture(node):
    """The navigation and copyright boxes that follow the last problem.

    Nothing separates them from the final statement -- the next heading on the
    page belongs to the site chrome -- so without this the last problem on
    every paper swallowed the whole "See Also" rail and the MAA copyright line.
    """
    if node.tag == 'table' and 'wikitable' in node.classes:
        return True
    if node.tag == 'div' and 'print' in node.classes:
        return True
    return False


_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..', '..'))
_STATIC_AOPS = os.path.join(_REPO_ROOT, 'data', 'static', 'aops')


def _absolute(url):
    if url.startswith('//'):
        return 'https:' + url
    if url.startswith('/'):
        return 'https://artofproblemsolving.com' + url
    return url


def _local_image_name(url):
    """Reuse AoPS's own content hash when it has one, else hash the URL."""
    base = os.path.basename(urllib.parse.urlparse(url).path)
    stem, ext = os.path.splitext(base)
    ext = ext or '.png'
    if re.fullmatch(r'[0-9a-f]{32,64}', stem):
        return stem + ext
    return hashlib.sha1(url.encode()).hexdigest() + ext


class ImageFetcher:
    """Downloads diagrams into ``data/static/aops/`` (skipping ones already there)."""

    def __init__(self, enabled=True, static_dir=_STATIC_AOPS):
        self.enabled = enabled
        self.static_dir = static_dir
        self.saved = []
        self.failed = []

    def fetch(self, url):
        """Return the site-relative path for ``url``, downloading if needed."""
        url = _absolute(url)
        name = _local_image_name(url)
        target = os.path.join(self.static_dir, name)
        web_path = '/static/aops/' + name
        if os.path.exists(target):
            return web_path
        if not self.enabled:
            self.failed.append((url, 'downloads disabled (--no-images)'))
            return web_path
        try:
            import requests

            os.makedirs(self.static_dir, exist_ok=True)
            response = requests.get(
                url,
                timeout=30,
                headers={'User-Agent': 'Mozilla/5.0 (TopsOJ problem import)'},
            )
            response.raise_for_status()
            with open(target, 'wb') as handle:
                handle.write(response.content)
            self.saved.append(web_path)
        except Exception as exc:  # network/HTTP/permission -- try the archive
            content = self._fetch_via_wayback(url)
            if content is None:
                self.failed.append((url, str(exc)))
            else:
                with open(target, 'wb') as handle:
                    handle.write(content)
                self.saved.append(web_path)
        return web_path

    def _fetch_via_wayback(self, url):
        """Nearest archived copy of an image the origin refuses to serve.

        ``wiki-images.artofproblemsolving.com`` sits behind the same Cloudflare
        wall as the wiki, so a capture is often the only copy reachable from
        here. ``id_`` replays the original bytes; any timestamp redirects to
        the nearest capture. Captures may exist under either the literal URL
        from the page (sometimes with a doubled slash) or the cleaned form.
        """
        import requests

        candidates = [url]
        cleaned = re.sub(r'(?<!:)/{2,}', '/', url)
        if cleaned != url:
            candidates.append(cleaned)
        for candidate in candidates:
            try:
                response = requests.get(
                    f"https://web.archive.org/web/2024id_/{candidate}",
                    timeout=45,
                    headers={'User-Agent': 'Mozilla/5.0 (TopsOJ problem import)'},
                )
                if (
                    response.ok
                    and response.content
                    and not response.content.lstrip()[:1] == b'<'
                ):
                    return response.content
            except Exception:
                continue
        return None


def _math_from_alt(alt):
    """Normalize an AoPS LaTeX alt attribute to ``$...$`` / ``$$...$$``.

    AoPS usually keeps the delimiters in the alt ("$BC=16,$"), but not always,
    and display math arrives as ``\\[...\\]``. Both are handled so the markdown
    never ends up double-wrapped ("$$A$$" for an inline ``$A$``).
    """
    text = alt.strip()
    if not text:
        return ''
    # Newer pages use \(...\) and \[...\]; the site's KaTeX pass only knows the
    # dollar forms, so these would otherwise render as literal text.
    if text.startswith('\\(') and text.endswith('\\)'):
        return '$' + text[2:-2].strip() + '$'
    if text.startswith('\\[') and text.endswith('\\]'):
        return '$$' + text[2:-2].strip() + '$$'
    if text.startswith('$$') and text.endswith('$$'):
        return text
    if text.startswith('$') and text.endswith('$') and len(text) > 1:
        return text
    if '\\displaystyle' in text or '\n' in text or '\\begin{' in text:
        return '$$' + text + '$$'
    return '$' + text + '$'


class StatementRenderer:
    """Renders AoPS problem markup into TopsOJ-flavoured markdown."""

    def __init__(self, fetcher):
        self.fetcher = fetcher
        self.images = []

    def render(self, node):
        if node.tag is None:
            return node.data
        if node.tag == 'img':
            return self._image(node)
        if node.tag in ('script', 'style'):
            return ''
        if 'mw-editsection' in node.classes or 'toc' in node.classes:
            return ''

        inner = ''.join(self.render(child) for child in node.children)

        if node.tag == 'br':
            # A literal <br> is what the existing description.md files use: a
            # bare newline would collapse to a space when md2html wraps the
            # block in <p>.
            return '<br>'
        if node.tag in ('p', 'div', 'center', 'blockquote'):
            return inner + '\n\n'
        if node.tag in ('b', 'strong'):
            return f'**{inner}**' if inner.strip() else inner
        if node.tag in ('i', 'em'):
            return f'*{inner}*' if inner.strip() else inner
        if node.tag in ('code', 'tt'):
            return f'`{inner}`' if inner.strip() else inner
        if node.tag == 'li':
            return f'- {inner.strip()}\n'
        if node.tag in ('ul', 'ol'):
            return inner + '\n'
        if node.tag == 'a':
            href = node.get('href')
            if not inner.strip():
                return ''
            # Every problem on a contest page is followed by a link to its own
            # solution page. Its text is just "Solution", and it often shares a
            # paragraph with the answer choices, so dropping wiki links to
            # their text left that word sitting under the choices on the live
            # site. The link is not part of the statement -- drop it whole.
            if _SOLUTION_LINK.match(inner.strip()) and 'Problem' in href:
                return ''
            # Wiki-internal links (solutions, "see also") lose their target;
            # external references keep it.
            if href.startswith('http') and 'artofproblemsolving.com/wiki' not in href:
                return f'[{inner}]({href})'
            return inner
        return inner

    def _image(self, node):
        alt = node.get('alt')
        classes = node.classes
        is_latex = any(c.startswith('latex') for c in classes)
        # Asymptote diagrams come through as rendered PNGs whose alt holds the
        # [asy] source; keep the source in alt, like the existing problems do.
        if is_latex and not alt.strip().startswith('[asy]'):
            return _math_from_alt(alt)

        src = node.get('src')
        if not src:
            return ''
        web_path = self.fetcher.fetch(src)
        self.images.append(web_path)
        attrs = [f'src="{web_path}"']
        if alt:
            attrs.append('alt="{}"'.format(alt.replace('"', '&quot;')))
        for dimension in ('width', 'height'):
            if node.get(dimension):
                attrs.append(f'{dimension}="{node.get(dimension)}"')
        attrs.append('class="problem-image"')
        return '<img ' + ' '.join(attrs) + '>'


# An <img> tag as this module emits it; quoted attribute values are matched as
# units because Asymptote sources in alt="" contain '>'.
_IMG_TAG = re.compile(r'<img\b(?:"[^"]*"|\'[^\']*\'|[^>"\'])*>')
_TEXT_DISPLAY_MATH = re.compile(r'\\\[(.+?)\\\]', re.S)
_TEXT_INLINE_MATH = re.compile(r'\\\((.+?)\\\)', re.S)


def _normalize_math_delimiters(text):
    """Rewrite MathJax-style ``\\(...\\)`` / ``\\[...\\]`` as ``$...$`` / ``$$...$$``.

    Most AoPS math arrives as rendered images whose alt carries the delimiters,
    but newer pages leave some formulas as MathJax markup in the prose. The
    site's KaTeX pass only understands the dollar forms, so anything left in the
    MathJax form would render as literal text. Image tags are stepped over so
    Asymptote sources are not rewritten.
    """

    def convert(chunk):
        chunk = _TEXT_DISPLAY_MATH.sub(lambda m: '$$' + m.group(1).strip() + '$$', chunk)
        return _TEXT_INLINE_MATH.sub(lambda m: '$' + m.group(1).strip() + '$', chunk)

    parts, position = [], 0
    for match in _IMG_TAG.finditer(text):
        parts.append(convert(text[position : match.start()]))
        parts.append(match.group(0))
        position = match.end()
    parts.append(convert(text[position:]))
    return ''.join(parts)


def _clean(markdown):
    """Collapse whitespace and drop navigation lines AoPS puts near statements."""
    markdown = markdown.replace(' ', ' ').replace('\r', '')
    markdown = _normalize_math_delimiters(markdown)
    blocks = []
    for block in re.split(r'\n\s*\n', markdown):
        lines = [re.sub(r'[ \t]+', ' ', line).strip() for line in block.split('\n')]
        # Source line wrapping inside a <p> is whitespace in HTML, so it joins
        # with a space; real line breaks arrived as <br> and are already in the
        # text. Paragraph boundaries are the blank lines between blocks.
        block = ' '.join(line for line in lines if line)
        if not block or _DROP_LINE.match(block.strip()):
            continue
        blocks.append(block)
    return '\n\n'.join(blocks).strip()


def _headline(node):
    for child in node.children:
        if child.tag == 'span' and 'mw-headline' in child.classes:
            return child
    return None


def parse_problems(root, fetcher):
    """Extract ``{num, md, images}`` for every ``Problem N`` heading."""
    problems = []
    for heading in root.find_all('h2'):
        headline = _headline(heading)
        if headline is None:
            continue
        match = re.match(r'Problem[_ ](\d+)$', headline.get('id') or '')
        if not match:
            continue
        number = int(match.group(1))
        renderer = StatementRenderer(fetcher)
        chunks = []
        for sibling in heading.siblings_after():
            if sibling.tag in ('h1', 'h2') or _is_page_furniture(sibling):
                break
            chunks.append(renderer.render(sibling))
        problems.append(
            {
                'num': number,
                'md': _clean(''.join(chunks)),
                'images': renderer.images,
            }
        )
    problems.sort(key=lambda problem: problem['num'])
    return problems


def parse_answer_key(root):
    """Read the page's Answer Key section, if it has one."""
    for heading in root.find_all('h2'):
        headline = _headline(heading)
        if headline is None:
            continue
        if not re.match(r'Answer[_ ]Key', headline.get('id') or '', re.I):
            continue
        answers = {}
        for sibling in heading.siblings_after():
            if sibling.tag in ('h1', 'h2'):
                break
            if sibling.tag in ('ol', 'ul'):
                for index, item in enumerate(sibling.find_all('li'), start=1):
                    value = _answer_text(item)
                    if value:
                        answers[index] = value
            elif sibling.tag in ('p', 'div'):
                for line in sibling.text.split('\n'):
                    numbered = re.match(r'\s*(\d+)\s*[.):]\s*(.+)', line)
                    if numbered:
                        answers[int(numbered.group(1))] = numbered.group(2).strip()
        if answers:
            return answers
    return {}


def _answer_text(node):
    """A list item's answer, taking LaTeX alt text into account."""
    parts = []
    for child in node.walk():
        if child.tag == 'img':
            parts.append(child.get('alt'))
        elif child.tag is None:
            parts.append(child.data)
    return ' '.join(''.join(parts).split())


def load_answers_file(path):
    """Parse an answer key file: ``1 B`` / ``1. 204`` / one answer per line."""
    answers = {}
    with open(path, encoding='utf-8') as handle:
        auto_number = 0
        for line in handle:
            line = line.strip()
            if not line or line.startswith('#'):
                continue
            numbered = re.match(r'(\d+)\s*[.):\s]\s*(.+)$', line)
            if numbered:
                answers[int(numbered.group(1))] = numbered.group(2).strip()
            else:
                auto_number += 1
                answers[auto_number] = line
    return answers


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('html', help='saved AoPS "... Problems" page (HTML only)')
    parser.add_argument('-o', '--out', help='manifest path (default: <contest>.json)')
    parser.add_argument(
        '--contest', help='override contest detection, e.g. "2025 AMC 10A"'
    )
    parser.add_argument('--answers', help='answer key file, if the page has none')
    parser.add_argument(
        '--no-images',
        action='store_true',
        help='do not download diagrams (paths are still rewritten)',
    )
    parser.add_argument(
        '--static-dir',
        default=_STATIC_AOPS,
        help='where diagrams are saved (default: data/static/aops)',
    )
    args = parser.parse_args(argv)

    spec, year = contests.resolve(
        args.contest or os.path.splitext(os.path.basename(args.html))[0]
    )

    with open(args.html, encoding='utf-8', errors='replace') as handle:
        root = parse_html(handle.read())

    fetcher = ImageFetcher(enabled=not args.no_images, static_dir=args.static_dir)
    problems = parse_problems(root, fetcher)
    if not problems:
        parser.error(
            'no "Problem N" headings found -- is this the Problems '
            'page, saved as "Webpage, HTML Only"?'
        )

    answers = parse_answer_key(root)
    answer_source = 'page answer key'
    if args.answers:
        answers = load_answers_file(args.answers)
        answer_source = args.answers

    warnings = []
    numbers = [problem['num'] for problem in problems]
    missing = [n for n in range(1, spec.count_for(year) + 1) if n not in numbers]
    if missing:
        warnings.append(f"missing problems: {missing}")
    for problem in problems:
        raw = answers.get(problem['num'])
        if raw is None:
            problem['answer'] = None
            warnings.append(f"problem {problem['num']}: no answer found")
            continue
        try:
            problem['answer'] = spec.normalize_answer(raw)
        except ValueError as exc:
            problem['answer'] = None
            warnings.append(f"problem {problem['num']}: {exc}")
        if not problem['md']:
            warnings.append(f"problem {problem['num']}: empty statement")

    for url, reason in fetcher.failed:
        warnings.append(f"image not downloaded: {url} ({reason})")

    manifest = {
        'source_file': os.path.abspath(args.html),
        'contest_key': spec.key,
        'year': year,
        'category': spec.category,
        'answer_source': answer_source if answers else 'none',
        'problems': problems,
        'warnings': warnings,
    }
    out_path = args.out or f"{year % 100:02d}_{spec.key}.json"
    with open(out_path, 'w', encoding='utf-8') as handle:
        json.dump(manifest, handle, indent=2, ensure_ascii=False)

    print(f"{spec.category} {year}: {len(problems)}/{spec.count_for(year)} problems -> {out_path}")
    print(
        f"answers: {sum(1 for p in problems if p['answer'])}/{len(problems)} "
        f"(from {manifest['answer_source']})"
    )
    if fetcher.saved:
        print(f"images downloaded: {len(fetcher.saved)}")
    for warning in warnings:
        print(f"  warning: {warning}")
    return 0


if __name__ == '__main__':
    sys.exit(main())
