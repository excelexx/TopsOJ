"""Deterministic md -> html converter reproducing TopsOJ's StackEdit + renderKatex format.

Key rules (matching existing description.html samples):
  $$...$$  -> <span class="katex--display">...</span>   (KaTeX rendered client-side)
  $...$    -> <span class="katex--inline">...</span>
  ___ / --- on own line -> <hr>
  [t](u)   -> <a href="u">t</a>
  **b**    -> <strong>b</strong>
  raw html (<img>, <br>, <center>) passes through untouched.
Paragraphs (blank-line separated) wrapped in <p>...</p>.
This does NOT need to be byte-identical to StackEdit; it must render correctly under
renderKatex.js, which scans for span[class^="katex--"]. Verified visually in pilot.
"""
import re, sys

import bleach


_SAFE_TAGS = set(bleach.sanitizer.ALLOWED_TAGS) | {
    'p', 'br', 'hr', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'pre', 'span', 'div',
    'img', 'del', 'ins', 'sup', 'sub', 'u', 's', 'dl', 'dt', 'dd',
    'table', 'thead', 'tbody', 'tr', 'th', 'td'}
_SAFE_ATTRIBUTES = {
    '*': ['class'],
    'a': ['href', 'title', 'target', 'rel'],
    'img': ['src', 'alt', 'title', 'width', 'height'],
    'td': ['colspan', 'rowspan', 'align'],
    'th': ['colspan', 'rowspan', 'align'],
}

def _esc_math(s):
    # Escape HTML-significant chars inside KaTeX span content so the browser does
    # not misparse `<`/`>` as tags. renderKatex.js reads textContent, which decodes
    # these back to literal chars for KaTeX. Order matters: & first.
    return s.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')

def _spans(text, raw_store):
    """Convert math to KaTeX spans, stashing raw HTML tags as placeholders.

    Math and raw tags are matched in one left-to-right pass so whichever starts
    first wins. That matters both ways round:

      <img alt="[asy] label("$A$",...) [/asy]">  the tag opens first, so the
          `$A$` inside its attribute is left alone (converting it would corrupt
          the Asymptote source and break the attribute quoting)
      $\\text{(A) }11<br>\\qquad ...$            the math opens first, so the
          `<br>` stays inside the formula and is escaped, as before

    A `$` preceded by a backslash (\\$) is a literal dollar sign (e.g. prices),
    not a delimiter.
    """
    out, position = [], 0
    for match in _TOKEN.finditer(text):
        if match.start() < position:
            continue
        out.append(text[position:match.start()])
        if match.group('raw') is not None:
            raw_store.append(match.group('raw'))
            out.append(f'\x00RAW{len(raw_store)-1}\x00')
        elif match.group('display') is not None:
            out.append(f'<span class="katex--display">'
                       f'{_esc_math(match.group("display"))}</span>')
        else:
            out.append(f'<span class="katex--inline">'
                       f'{_esc_math(match.group("inline"))}</span>')
        position = match.end()
    out.append(text[position:])
    return ''.join(out)


def _restore_raw_html(text, store):
    for index, html in enumerate(store):
        text = text.replace(f'\x00RAW{index}\x00', html)
    return text


def _inline(text):
    text = re.sub(r'\*\*(.+?)\*\*', r'<strong>\1</strong>', text)
    text = re.sub(r'\[([^\]]+)\]\(([^)]+)\)', r'<a href="\2">\1</a>', text)
    return text

# A raw HTML tag: the name must be followed by whitespace, `/` or `>` so inline
# math like `$a<b$` is never mistaken for one. Quoted attribute values are
# matched as units, so a `>` inside one (Asymptote sources have them:
# label("$x>y$")) does not end the tag early.
_RAW_TAG = (r'</?(?:img|br|hr|center|div|figure|span|a|p|table|thead|tbody|tr|'
            r'td|th|ul|ol|li|blockquote|pre|code|strong|em|b|i|u|s|del|ins|sup|'
            r'sub)(?=[\s/>])(?:"[^"]*"|\'[^\']*\'|[^>"\'])*>')

_TOKEN = re.compile(
    rf'(?P<raw>{_RAW_TAG})'
    r'|(?<!\\)\$\$(?P<display>.+?)(?<!\\)\$\$'
    r'|(?<!\\)\$(?P<inline>.+?)(?<!\\)\$',
    re.I | re.S)


def _protect_code(text, store):
    # `code` -> placeholder; contents HTML-escaped, wrapped in <code>. Protected
    # before math/link/bold so backtick contents stay literal (matches StackEdit).
    def repl(m):
        inner = (m.group(1).replace('&', '&amp;')
                            .replace('<', '&lt;').replace('>', '&gt;'))
        store.append(f'<code>{inner}</code>')
        return f'\x00CODE{len(store)-1}\x00'
    return re.sub(r'`([^`]+)`', repl, text)

def _restore_code(text, store):
    for i, html in enumerate(store):
        text = text.replace(f'\x00CODE{i}\x00', html)
    return text

def _cell(s):
    s = _protect_code(s.strip(), (cs := []))
    s = _spans(s, (rs := [])); s = _inline(s); s = _restore_code(s, cs)
    return _restore_raw_html(s, rs)

def _table(block):
    """Convert a GFM pipe table block to <table>. Returns None if not a table."""
    lines = [ln for ln in block.split('\n') if ln.strip()]
    if len(lines) < 2 or '|' not in lines[0]:
        return None
    if not re.match(r'^\s*\|?[\s:|-]*-{3,}[\s:|-]*\|?\s*$', lines[1]):
        return None
    def cells(ln):
        ln = ln.strip().strip('|')
        return [c.strip() for c in ln.split('|')]
    head = cells(lines[0])
    rows = [cells(ln) for ln in lines[2:]]
    h = '<tr>' + ''.join(f'<th>{_cell(c)}</th>' for c in head) + '</tr>'
    body = ''.join('<tr>' + ''.join(f'<td>{_cell(c)}</td>' for c in r)
                   + '</tr>' for r in rows)
    return f'<table>{h}{body}</table>'

def md2html(md):
    md = md.replace('\r\n', '\n').replace('\r', '\n')
    blocks = re.split(r'\n\s*\n', md.strip())
    out = []
    for b in blocks:
        b = b.strip()
        if not b:
            continue
        if b in ('___', '---', '***'):
            out.append('<hr>')
            continue
        tbl = _table(b)
        if tbl is not None:
            out.append(tbl)
            continue
        blines = b.split('\n')
        if blines and all(ln.strip() == '' or ln.lstrip().startswith('>')
                          for ln in blines):
            inner = '\n'.join(re.sub(r'^\s*>\s?', '', ln) for ln in blines if ln.strip())
            out.append('<blockquote>' + md2html(inner) + '</blockquote>')
            continue
        # decided before conversion, which replaces the leading tag with a placeholder
        is_raw_block = re.match(r'^<(img|center|table|div|figure|hr)\b', b, re.I)
        raw_store, code_store = [], []
        b = _protect_code(b, code_store)
        b = _spans(b, raw_store)
        b = _inline(b)
        b = _restore_code(b, code_store)
        b = _restore_raw_html(b, raw_store)
        # a block that is purely a raw html element (img/center/table) is emitted as-is
        if is_raw_block:
            out.append(b)
        else:
            out.append(f'<p>{b}</p>')
    # AoPS pages and archived captures are external input. Raw HTML is useful
    # for statement images/tables, but it must never become stored active
    # content in the same-origin problem renderer.
    return bleach.clean(
        '\n'.join(out), tags=_SAFE_TAGS, attributes=_SAFE_ATTRIBUTES,
        protocols=['http', 'https', 'mailto'], strip=True)

if __name__ == '__main__':
    print(md2html(open(sys.argv[1], encoding='utf-8').read()))
