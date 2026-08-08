"""Minimal HTML DOM built on the stdlib ``html.parser``.

The app venv has no BeautifulSoup and this is an offline admin tool, so pulling
bs4 into ``requirements.txt`` for it would add a production dependency that the
web app never uses. MediaWiki output (what AoPS serves) is well formed enough
that a small builder with a couple of implied-end-tag rules handles it.

Only what the AoPS parser needs is implemented: build a tree, walk it, read
attributes, and step through siblings.
"""

from html.parser import HTMLParser

VOID_TAGS = {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input',
             'link', 'meta', 'param', 'source', 'track', 'wbr'}

# Starting one of these implicitly closes an open <p> (MediaWiki emits a few of
# these unclosed, and browser-saved source keeps the original markup).
_CLOSES_P = {'p', 'div', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'ul', 'ol',
             'table', 'hr', 'pre', 'blockquote', 'dl', 'center'}


class Node:
    """An element (``tag`` set) or a text node (``tag is None``, ``data`` set)."""

    __slots__ = ('tag', 'attrs', 'children', 'parent', 'data')

    def __init__(self, tag, attrs=None):
        self.tag = tag
        self.attrs = attrs or {}
        self.children = []
        self.parent = None
        self.data = ''

    # -- attribute helpers -------------------------------------------------
    def get(self, name, default=''):
        value = self.attrs.get(name)
        return default if value is None else value

    @property
    def classes(self):
        return self.get('class', '').split()

    # -- tree helpers ------------------------------------------------------
    def append(self, node):
        node.parent = self
        self.children.append(node)

    def walk(self):
        """Yield this node and every descendant, depth first."""
        yield self
        for child in self.children:
            yield from child.walk()

    def find_all(self, tag=None, predicate=None):
        found = []
        for node in self.walk():
            if node is self:
                continue
            if tag is not None and node.tag != tag:
                continue
            if predicate is not None and not predicate(node):
                continue
            found.append(node)
        return found

    def find(self, tag=None, predicate=None):
        matches = self.find_all(tag, predicate)
        return matches[0] if matches else None

    def siblings_after(self):
        """Yield the following siblings of this node, in document order."""
        if self.parent is None:
            return
        siblings = self.parent.children
        index = siblings.index(self)
        for node in siblings[index + 1:]:
            yield node

    @property
    def text(self):
        parts = []
        for node in self.walk():
            if node.tag is None:
                parts.append(node.data)
        return ''.join(parts)


class _Builder(HTMLParser):
    def __init__(self):
        # convert_charrefs decodes &amp; / &nbsp; for us, which is what we want
        # for markdown output.
        super().__init__(convert_charrefs=True)
        self.root = Node('#document')
        self.stack = [self.root]

    def _implied_end(self, tag):
        top = self.stack[-1]
        if top.tag == 'p' and tag in _CLOSES_P:
            self.stack.pop()
        elif top.tag == 'li' and tag == 'li':
            self.stack.pop()
        elif top.tag in ('td', 'th') and tag in ('td', 'th', 'tr'):
            self.stack.pop()
            if self.stack[-1].tag == 'tr' and tag == 'tr':
                self.stack.pop()
        elif top.tag == 'tr' and tag == 'tr':
            self.stack.pop()

    def handle_starttag(self, tag, attrs):
        self._implied_end(tag)
        node = Node(tag, dict(attrs))
        self.stack[-1].append(node)
        if tag not in VOID_TAGS:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self._implied_end(tag)
        self.stack[-1].append(Node(tag, dict(attrs)))

    def handle_endtag(self, tag):
        if tag in VOID_TAGS:
            return
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                del self.stack[index:]
                return
        # Stray close tag with no matching open: ignore, as browsers do.

    def handle_data(self, data):
        node = Node(None)
        node.data = data
        self.stack[-1].append(node)


def parse_html(markup):
    """Parse an HTML document and return its root :class:`Node`."""
    builder = _Builder()
    builder.feed(markup)
    builder.close()
    return builder.root
