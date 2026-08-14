"""Presentation MathML -> LaTeX.

Náboj serves its archive as HTML with MathML rather than LaTeX, so statements
have to be translated before they can go through ``md2html`` and KaTeX like
every other import. The translation is a plain tree walk: MathML is structured
and lossless, so unlike a PDF there is nothing to guess at.

The symbol tables below were read off the archive itself (see
``scratchpad/naboj_chars.py``), not copied from a general MathML reference --
across the 13 English editions there are only 67 distinct ``<mo>`` operators,
21 distinct element types, and every single ``<mn>`` is a plain number. Anything
outside those tables raises rather than guessing, so a new symbol shows up as a
failure at parse time instead of as mojibake on the site.
"""

import html
import re
import unicodedata
from html.parser import HTMLParser

# Elements that only ever wrap their children.
TRANSPARENT = {"math", "mrow", "mstyle", "semantics", "mpadded"}

# Operators and identifiers, keyed by the literal character in the source.
SYMBOLS = {
    "−": "-",
    "⋅": "\\cdot ",
    "∘": "\\circ ",
    "∕": "/",
    "≤": "\\le ",
    "≥": "\\ge ",
    "⁡": "",  # FUNCTION APPLICATION: invisible
    "⁢": "",  # INVISIBLE TIMES
    "⁣": "",  # INVISIBLE SEPARATOR
    "⋯": "\\cdots ",
    "…": "\\ldots ",
    "×": "\\times ",
    "⌊": "\\lfloor ",
    "⌋": "\\rfloor ",
    "⌈": "\\lceil ",
    "⌉": "\\rceil ",
    "∣": "\\mid ",
    "∤": "\\nmid ",
    "∈": "\\in ",
    "∉": "\\notin ",
    "△": "\\triangle ",
    "□": "\\square ",
    "≡": "\\equiv ",
    "±": "\\pm ",
    "∓": "\\mp ",
    "∑": "\\sum ",
    "∏": "\\prod ",
    "→": "\\to ",
    "←": "\\leftarrow ",
    "↔": "\\leftrightarrow ",
    "⇒": "\\Rightarrow ",
    "⇐": "\\Leftarrow ",
    "⇔": "\\Leftrightarrow ",
    "⟺": "\\Longleftrightarrow ",
    "≠": "\\ne ",
    "⋆": "\\star ",
    "∗": "*",
    "∥": "\\parallel ",
    "∼": "\\sim ",
    "≅": "\\cong ",
    "≈": "\\approx ",
    "⊙": "\\odot ",
    "⊥": "\\perp ",
    "∩": "\\cap ",
    "∪": "\\cup ",
    "∅": "\\emptyset ",
    "⊂": "\\subset ",
    "⊆": "\\subseteq ",
    "∠": "\\angle ",
    "∢": "\\sphericalangle ",
    # \prime rather than ': primes reach us as the exponent of an <msup>, and
    # KaTeX rejects a bare quote there ("A^'" -> expected group after '^').
    "′": "\\prime ",
    "″": "\\prime\\prime ",
    "∞": "\\infty ",
    "√": "\\sqrt ",
    "♡": "\\heartsuit ",
    "♠": "\\spadesuit ",
    "♢": "\\diamondsuit ",
    "♣": "\\clubsuit ",
    "°": "^\\circ ",
    "¯": "\\bar ",
    "̲": "\\underline ",
    "⏟": "\\underbrace ",
    "⏞": "\\overbrace ",
    "⥂": "\\rightarrow ",
    " ": "\\ ",
    "ℕ": "\\mathbb{N}",
    "ℤ": "\\mathbb{Z}",
    "ℚ": "\\mathbb{Q}",
    "ℝ": "\\mathbb{R}",
    "ℂ": "\\mathbb{C}",
    "ℓ": "\\ell ",
    "≐": "\\doteq ",
    "≢": "\\not\\equiv ",
    "⋃": "\\bigcup ",
    "⋂": "\\bigcap ",
    "∖": "\\setminus ",
    "⋮": "\\vdots ",
    "⋱": "\\ddots ",
    "ϱ": "\\varrho ",
    "ϑ": "\\vartheta ",
    "ς": "\\varsigma ",
}

GREEK = {
    "α": "\\alpha ",
    "β": "\\beta ",
    "γ": "\\gamma ",
    "δ": "\\delta ",
    "ε": "\\varepsilon ",
    "ζ": "\\zeta ",
    "η": "\\eta ",
    "θ": "\\theta ",
    "ι": "\\iota ",
    "κ": "\\kappa ",
    "λ": "\\lambda ",
    "μ": "\\mu ",
    "ν": "\\nu ",
    "ξ": "\\xi ",
    "π": "\\pi ",
    "ρ": "\\rho ",
    "σ": "\\sigma ",
    "τ": "\\tau ",
    "υ": "\\upsilon ",
    "φ": "\\varphi ",
    "χ": "\\chi ",
    "ψ": "\\psi ",
    "ω": "\\omega ",
    "ϕ": "\\phi ",
    "Γ": "\\Gamma ",
    "Δ": "\\Delta ",
    "Θ": "\\Theta ",
    "Λ": "\\Lambda ",
    "Π": "\\Pi ",
    "Σ": "\\Sigma ",
    "Φ": "\\Phi ",
    "Ψ": "\\Psi ",
    "Ω": "\\Omega ",
}
SYMBOLS.update(GREEK)

# Multi-letter <mi> bodies that are functions rather than a product of letters.
FUNCTIONS = {
    "sin",
    "cos",
    "tan",
    "cot",
    "sec",
    "csc",
    "log",
    "ln",
    "exp",
    "lim",
    "min",
    "max",
    "gcd",
    "det",
    "dim",
    "arg",
    "deg",
}
# Upright multi-letter names KaTeX has no macro for.
OPERATORS = {"mod", "lcm", "lg", "sgn", "ord", "rem", "cis"}

# Escapes for characters that are markup inside math mode.
ESCAPES = {"%": "\\%", "&": "\\&", "#": "\\#", "_": "\\_", "$": "\\$"}

# <mspace width="..."> buckets, in em.
SPACES = (
    (0.0, ""),
    (0.18, "\\,"),
    (0.3, "\\;"),
    (0.8, "\\quad "),
    (float("inf"), "\\qquad "),
)


class MathMLError(ValueError):
    """Raised when the archive contains markup the tables do not cover."""


class _Node:
    __slots__ = ("tag", "attrs", "children", "text")

    def __init__(self, tag, attrs=None):
        self.tag = tag
        self.attrs = attrs or {}
        self.children = []
        self.text = ""


class _Builder(HTMLParser):
    """Builds a tree from a <math> fragment.

    ``HTMLParser`` rather than ``xml.etree`` because the page is minified with
    unquoted attribute values, which is valid HTML but not well-formed XML.
    """

    VOID = {"mspace", "mprescripts", "none", "br"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = _Node("mrow")
        self.stack = [self.root]

    def handle_starttag(self, tag, attrs):
        node = _Node(tag, dict(attrs))
        self.stack[-1].children.append(node)
        if tag not in self.VOID:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self.stack[-1].children.append(_Node(tag, dict(attrs)))

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                del self.stack[index:]
                return

    def handle_data(self, data):
        self.stack[-1].text += data


def _leaf_text(node):
    """Concatenate a leaf's own text and that of any children."""
    parts = [node.text]
    for child in node.children:
        parts.append(_leaf_text(child))
    return "".join(parts)


def _fallback(char):
    """Last-resort handling for a character missing from the tables.

    Two families are resolvable without guessing. Mathematical Alphanumeric
    Symbols (U+1D400-U+1D7FF) are styled duplicates of ordinary letters -- the
    archive mixes plain ``θ`` with italic ``𝜃`` -- and NFKC folds them back onto
    the base letter, which the tables already cover. Accented Latin letters come
    from Slovak names used as labels and belong in ``\\text{}``, not math mode.
    """
    folded = unicodedata.normalize("NFKC", char)
    if folded != char and len(folded) == 1:
        if folded in SYMBOLS:
            return SYMBOLS[folded]
        if folded.isascii() and folded.isalnum():
            return folded
    if unicodedata.category(char) in ("Lu", "Ll"):
        base = unicodedata.normalize("NFD", char)[0]
        if base.isascii() and base.isalpha():
            return f"\\text{{{char}}}"
    return None


def _translate(text):
    """Map one leaf's characters through the symbol tables."""
    out = []
    for char in text:
        if char in SYMBOLS:
            out.append(SYMBOLS[char])
        elif char in ESCAPES:
            out.append(ESCAPES[char])
        elif char.isascii() and (char.isalnum() or char in " .,;:!?()[]/|+-*=<>'"):
            out.append(char)
        elif char in "{}":
            out.append("\\" + char)
        elif char.isspace():
            out.append(" ")
        else:
            resolved = _fallback(char)
            if resolved is None:
                raise MathMLError(f"unmapped character U+{ord(char):04X} ({char!r})")
            out.append(resolved)
    return "".join(out)


def _identifier(node):
    """<mi>: a variable, a multi-letter name, or a function."""
    text = _leaf_text(node).strip()
    if not text:
        return ""
    if text in FUNCTIONS:
        return f"\\{text} "
    if text in OPERATORS:
        return f"\\operatorname{{{text}}}"
    body = _translate(text)
    # ``mathvariant=normal`` is how MathML marks an upright single letter.
    if node.attrs.get("mathvariant") == "normal" and len(text) == 1 and text.isalpha():
        return f"\\mathrm{{{body}}}"
    return body


def _spacing(node):
    """<mspace width=...> -> the nearest LaTeX spacing command."""
    width = node.attrs.get("width", "")
    match = re.match(r"(-?[\d.]+)\s*(em|ex|px|pt|mu)?", width)
    if not match:
        return " "
    value = float(match.group(1))
    unit = match.group(2) or "em"
    if unit == "ex":
        value *= 0.5
    elif unit == "px":
        value /= 16.0
    elif unit == "pt":
        value /= 10.0
    elif unit == "mu":
        value /= 18.0
    if value <= 0:
        return ""
    for limit, command in SPACES:
        if value <= limit:
            return command
    return "\\qquad "


def _group(latex):
    """Wrap in braces unless it is already a single token."""
    stripped = latex.strip()
    # Only a single character is safe unbraced. A bare control sequence is not:
    # "A^\prime" followed by "B" reparses as the undefined "\primeB".
    if len(stripped) == 1:
        return stripped
    return "{" + stripped + "}"


def _accent(node, base):
    """<mover>/<munder> where the second child is a decoration, not an operand."""
    mark = _leaf_text(node.children[1]).strip()
    accents = {
        "¯": "\\overline",
        "̄": "\\overline",
        "―": "\\overline",
        "→": "\\overrightarrow",
        "⃗": "\\overrightarrow",
        "^": "\\hat",
        "̂": "\\hat",
        "ˆ": "\\hat",
        "~": "\\tilde",
        "̃": "\\tilde",
        "⌣": "\\overset{\\frown}",
        "⏜": "\\overset{\\frown}",
        "̲": "\\underline",
        "_": "\\underline",
        "⏟": "\\underbrace",
        "⏞": "\\overbrace",
        "˙": "\\dot",
        "→̲": "\\overrightarrow",
    }
    if mark in accents:
        # Always braced: "\tilde" + bare "P" reparses as the undefined "\tildeP".
        return f"{accents[mark]}{{{base.strip()}}}"
    return None


def _convert(node):
    tag = node.tag

    if tag in TRANSPARENT:
        return "".join(_convert(child) for child in node.children)

    if tag == "mn":
        return _translate(_leaf_text(node).strip())

    if tag == "mi":
        return _identifier(node)

    if tag == "mo":
        return _translate(_leaf_text(node).strip())

    if tag == "mtext":
        text = _leaf_text(node).replace(" ", " ")
        # "\;" not "\ " for a blank <mtext>: the trailing space of "\ " is lost
        # to whitespace normalisation, leaving a bare "\" that KaTeX rejects.
        return f"\\text{{{text}}}" if text.strip() else "\\;"

    if tag == "mspace":
        return _spacing(node)

    if tag == "msup":
        base, exponent = (_convert(c) for c in node.children[:2])
        return f"{_group(base)}^{_group(exponent)}"

    if tag == "msub":
        base, index = (_convert(c) for c in node.children[:2])
        return f"{_group(base)}_{_group(index)}"

    if tag == "msubsup":
        base, index, exponent = (_convert(c) for c in node.children[:3])
        return f"{_group(base)}_{_group(index)}^{_group(exponent)}"

    if tag == "mfrac":
        # linethickness=0 is how a binomial coefficient is encoded.
        numerator, denominator = (_convert(c) for c in node.children[:2])
        thickness = node.attrs.get("linethickness", "")
        if thickness and re.match(r"^0(\D|$)", thickness.strip()):
            return f"\\binom{{{numerator}}}{{{denominator}}}"
        return f"\\frac{{{numerator}}}{{{denominator}}}"

    if tag == "msqrt":
        return "\\sqrt{" + "".join(_convert(c) for c in node.children) + "}"

    if tag == "mroot":
        radicand, index = (_convert(c) for c in node.children[:2])
        return f"\\sqrt[{index}]{{{radicand}}}"

    if tag in ("mover", "munder"):
        if len(node.children) >= 2:
            base = _convert(node.children[0])
            accented = _accent(node, base)
            if accented is not None:
                return accented
            script = _convert(node.children[1])
            command = "\\overset" if tag == "mover" else "\\underset"
            return f"{command}{{{script}}}{_group(base)}"
        return "".join(_convert(c) for c in node.children)

    if tag == "munderover":
        base, under, over = (_convert(c) for c in node.children[:3])
        return f"{base}_{_group(under)}^{_group(over)}"

    if tag == "menclose":
        inner = "".join(_convert(c) for c in node.children)
        notation = node.attrs.get("notation", "")
        if "box" in notation:
            return f"\\boxed{{{inner}}}"
        if "top" in notation or "overline" in notation:
            return f"\\overline{{{inner}}}"
        return inner

    if tag == "mtable":
        rows = []
        for row in node.children:
            if row.tag != "mtr":
                continue
            cells = [_convert(cell) for cell in row.children if cell.tag == "mtd"]
            rows.append(" & ".join(cell.strip() for cell in cells))
        width = max((r.count("&") + 1 for r in rows), default=1)
        alignment = "c" * width
        body = " \\\\ ".join(rows)
        return f"\\begin{{array}}{{{alignment}}} {body} \\end{{array}}"

    if tag in ("mtr", "mtd"):
        return "".join(_convert(child) for child in node.children)

    if tag == "mphantom":
        return ""

    raise MathMLError(f"unsupported element <{tag}>")


def to_latex(fragment):
    """Convert one ``<math>...</math>`` fragment to a LaTeX string."""
    builder = _Builder()
    builder.feed(fragment)
    builder.close()
    latex = _convert(builder.root)
    latex = re.sub(r"[ \t]+", " ", latex).strip()
    latex = re.sub(r"\s+([_^])\s+", r"\1", latex)
    # A <math> holding nothing but spacing collapses to a bare "\", which is a
    # KaTeX parse error. Such an element carries no content, so drop it.
    if re.fullmatch(r"(\\[,;! ]|\\q?quad|\s)*", latex):
        return ""
    return latex


MATH = re.compile(r"<math\b.*?</math>", re.S)


def replace_math(markup, wrap="$"):
    """Replace every <math> element in a chunk of HTML with inline LaTeX."""

    def swap(match):
        latex = to_latex(match.group(0))
        return f"{wrap}{latex}{wrap}" if latex else ""

    return MATH.sub(swap, markup)


def strip_tags(markup):
    """Drop residual HTML tags and unescape entities."""
    text = re.sub(r"<[^>]+>", "", markup)
    return html.unescape(text)
