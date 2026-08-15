"""Convert TopsOJ contest LaTeX problem bodies into the site's markdown dialect.

The in-house contests (TxO, Christmas/Holiday, Summer, the AMC/Euclid mocks)
were written as ordinary LaTeX articles rather than scraped from a site, so the
statements arrive as real LaTeX rather than as HTML. This turns one
``\\begin{problem}`` body into the markdown that ``aops_import.md2html``
accepts.

Two rules drive the whole module:

* **Math is passed through untouched, text is rewritten.** ``$...$`` and
  ``$$...$$`` reach the page verbatim because KaTeX renders them client-side;
  everything outside the delimiters is LaTeX markup that has no meaning to the
  renderer and has to become markdown or raw HTML. So the body is split into
  alternating math/text runs and each kind is handled separately -- a
  ``\\textbf`` outside math becomes ``**...**``, the identical token inside math
  is left alone for KaTeX.

* **KaTeX 0.18.4 is not LaTeX.** A handful of control sequences the authors
  used render as raw text instead of math. Those are rewritten to a supported
  spelling here rather than being hand-fixed in the statements, so re-running
  the importer over an updated source cannot silently regress.
"""

import re

# Control sequences KaTeX 0.18.4 does not implement, mapped to a spelling it
# does. Anything not fixable by substitution belongs in UNSUPPORTED below so it
# fails loudly instead of rendering as literal backslash-text on the page.
MATH_REWRITES = {
    r"\hdots": r"\cdots",
    r"\textdollar": r"\$",
    r"\mbox": r"\text",
    r"\lcm": r"\operatorname{lcm}",
    r"\dg": r"^\circ",
    # evan.sty shorthands used by the Summer/Holiday sources
    r"\ol": r"\overline",
    r"\eps": r"\varepsilon",
    r"\half": r"\frac{1}{2}",
    r"\dang": r"\measuredangle",
    r"\CC": r"\mathbb{C}",
    r"\FF": r"\mathbb{F}",
    r"\NN": r"\mathbb{N}",
    r"\QQ": r"\mathbb{Q}",
    r"\RR": r"\mathbb{R}",
    r"\ZZ": r"\mathbb{Z}",
    r"\opname": r"\operatorname",
    r"\cycsum": r"\sum_{\text{cyc}}",
    r"\lf": r"\left\lfloor",
    r"\rf": r"\right\rfloor",
}

# Environments that are legal inside KaTeX display math. `align*` is not one of
# them, so it is rewritten to `aligned`, which is.
MATH_ENV_REWRITES = {"align*": "aligned", "align": "aligned", "eqnarray": "aligned"}

# Constructs with no KaTeX equivalent at all. Hitting one means the statement
# needs a human decision, so conversion raises rather than emitting markup that
# renders as literal text.
UNSUPPORTED = {
    r"\multicolumn": "an extra array column",
    r"\begin{tabular}": r"\begin{array}",
    "@{": "a plain column spec such as {rrr}",
}

# Text-mode commands that are pure layout: they carry no content, so they are
# dropped along with any bracket/brace argument.
_DROP_WITH_ARG = (
    "vspace",
    "hspace",
    "setcounter",
    "graphicspath",
    "setstretch",
    "addtolength",
    "label",
    "ref",
    "phantom",
)
_DROP_BARE = (
    "noindent",
    "centering",
    "newpage",
    "clearpage",
    "par",
    "medskip",
    "smallskip",
    "bigskip",
    "hfill",
    "vfill",
    "small",
    "large",
    "Large",
    "huge",
    "Huge",
    "normalsize",
    "footnotesize",
    "scriptsize",
    "raggedright",
    "displaystyle",
    "protect",
    "leavevmode",
)

_MATH = re.compile(
    r"(?P<d>\$\$.+?\$\$)"
    r"|(?P<db>\\\[.+?\\\])"
    r"|(?P<ib>\\\(.+?\\\))"
    r"|(?P<i>(?<!\\)\$.+?(?<!\\)\$)",
    re.S,
)


def _strip_comments(text):
    """Remove LaTeX ``%`` comments, honouring ``\\%``."""
    out = []
    for line in text.split("\n"):
        result = []
        i = 0
        while i < len(line):
            ch = line[i]
            if ch == "\\" and i + 1 < len(line):
                result.append(line[i : i + 2])
                i += 2
                continue
            if ch == "%":
                break
            result.append(ch)
            i += 1
        out.append("".join(result))
    return "\n".join(out)


def _balanced(text, i):
    """``text[i]`` is the char after ``{``; return ``(content, index_after_})``."""
    depth = 1
    start = i
    while i < len(text):
        ch = text[i]
        if ch == "\\":
            i += 2
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[start:i], i + 1
        i += 1
    return text[start:], i


def _replace_cmd(text, name, wrap):
    """Rewrite every ``\\name{arg}`` using ``wrap(arg)``, innermost-safe."""
    pattern = re.compile(r"\\" + name + r"\s*\{")
    while True:
        m = pattern.search(text)
        if not m:
            return text
        arg, end = _balanced(text, m.end())
        text = text[: m.start()] + wrap(arg) + text[end:]


# Environments that only affect print layout. Their delimiters are dropped and
# the contents kept, so a figure whose \includegraphics has already been pulled
# out does not leave a stray \begin{figure}[htp] in the statement text.
_TRANSPARENT_ENVS = (
    "figure",
    "figure*",
    "center",
    "centering",
    "minipage",
    "table",
    "wrapfigure",
    "quote",
    "small",
)


def _convert_text(text):
    """Rewrite a non-math run of LaTeX into markdown / raw HTML."""
    for env in _TRANSPARENT_ENVS:
        text = re.sub(
            r"\\begin\{" + re.escape(env) + r"\}(\s*\[[^\]]*\])?"
            r"(\s*\{[^{}]*\})?",
            "",
            text,
        )
        text = re.sub(r"\\end\{" + re.escape(env) + r"\}", "", text)

    # Layout-only commands.
    for name in _DROP_WITH_ARG:
        text = re.sub(r"\\" + name + r"\s*(\[[^\]]*\])?\s*\{[^{}]*\}", "", text)
    for name in _DROP_BARE:
        text = re.sub(r"\\" + name + r"\b\s*", "", text)

    # Emphasis. \textbf -> markdown (md2html understands **), the italic forms
    # -> raw <em> because md2html has no single-asterisk rule.
    text = _replace_cmd(text, "textbf", lambda a: "**" + a.strip() + "**")
    text = _replace_cmd(text, "textit", lambda a: "<em>" + a.strip() + "</em>")
    text = _replace_cmd(text, "emph", lambda a: "<em>" + a.strip() + "</em>")
    text = _replace_cmd(text, "underline", lambda a: "<u>" + a.strip() + "</u>")
    text = _replace_cmd(text, "texttt", lambda a: "`" + a.strip() + "`")
    text = _replace_cmd(text, "text", lambda a: a)

    # Quotes and dashes. Done before escape handling so `` '' cannot be
    # confused with an escaped character.
    text = text.replace("``", "\u201c").replace("''", "\u201d")
    text = re.sub(r"(?<!-)---(?!-)", "\u2014", text)
    text = re.sub(r"(?<!-)--(?!-)", "\u2013", text)

    # Escaped literals. `\$` is deliberately preserved: md2html reads it as a
    # literal dollar rather than a math delimiter.
    text = text.replace(r"\%", "%").replace(r"\&", "&").replace(r"\#", "#")
    text = text.replace(r"\_", "_").replace(r"\{", "{").replace(r"\}", "}")
    text = re.sub(r"\\ ", " ", text)
    text = text.replace("~", " ")

    # Explicit line breaks become paragraph breaks; md2html re-wraps them.
    text = re.sub(r"\\\\\s*(\[[^\]]*\])?", "\n\n", text)
    text = text.replace(r"\newline", "\n\n")
    return text


def _convert_math(math):
    """Normalise a math run so KaTeX 0.18.4 renders it."""
    for env, replacement in MATH_ENV_REWRITES.items():
        math = math.replace(r"\begin{" + env + "}", r"\begin{" + replacement + "}")
        math = math.replace(r"\end{" + env + "}", r"\end{" + replacement + "}")
    # Longest first so \ZZ is not clipped by a shorter prefix.
    for src in sorted(MATH_REWRITES, key=len, reverse=True):
        math = re.sub(
            re.escape(src) + r"(?![a-zA-Z])",
            MATH_REWRITES[src].replace("\\", "\\\\"),
            math,
        )
    return math


def _normalise_delimiters(text):
    r"""Rewrite ``\[..\]``/``\(..\)`` and display environments to ``$$``/``$``."""
    text = re.sub(r"\\\[(.+?)\\\]", lambda m: "$$" + m.group(1) + "$$", text, flags=re.S)
    text = re.sub(r"\\\((.+?)\\\)", lambda m: "$" + m.group(1) + "$", text, flags=re.S)

    def wrap_env(m):
        env, body = m.group(1), m.group(2)
        inner = MATH_ENV_REWRITES.get(env, env)
        return "\n\n$$\\begin{%s}%s\\end{%s}$$\n\n" % (inner, body, inner)

    text = re.sub(
        r"\\begin\{(align\*|align|gather\*|gather|eqnarray)\}(.+?)\\end\{\1\}",
        wrap_env,
        text,
        flags=re.S,
    )
    return text


def _innermost_list(text, pattern):
    """Return a match for a list containing no further list of its own kind."""
    for m in pattern.finditer(text):
        if not re.search(r"\\begin\{(itemize|enumerate)\}", m.group(3)):
            return m
    return None


def _convert_lists(text):
    """Turn ``itemize``/``enumerate`` bodies into raw ``<ul>``/``<ol>``.

    Raw HTML is used rather than markdown list syntax because md2html has no
    list rule -- a ``- item`` line would render as a literal hyphen. ``<ol>``
    carries no ``type`` attribute since the sanitiser strips it, so an
    alphabetic enumerate keeps its labels in the item text instead.

    Lists nest (a part of a Euclid problem can itself be an enumerate), so the
    innermost list is always converted first. Matching outermost-first with a
    non-greedy body would pair an outer ``\\begin`` with the *inner* ``\\end``
    and silently truncate the list.
    """
    pattern = re.compile(
        r"\\begin\{(itemize|enumerate)\}\s*(\[[^\]]*\])?(.*?)\\end\{\1\}", re.S
    )

    while True:
        m = _innermost_list(text, pattern)
        if not m:
            return text
        kind, spec, body = m.group(1), m.group(2) or "", m.group(3)
        raw_items = re.split(r"\\item\b", body)[1:]
        alpha = bool(re.search(r"[a-z]\s*\)", spec))
        pieces = []
        for index, item in enumerate(raw_items):
            item = item.strip()
            # \item[(a)] style explicit labels
            label = ""
            lm = re.match(r"\[([^\]]*)\]", item)
            if lm:
                label = lm.group(1).strip()
                item = item[lm.end() :].strip()
            elif alpha:
                label = "(%s)" % chr(ord("a") + index)
            prefix = (label + " ") if label else ""
            pieces.append("<li>%s%s</li>" % (prefix, item))
        tag = "ul" if (kind == "itemize" or alpha) else "ol"
        html = "\n\n<%s>%s</%s>\n\n" % (tag, "".join(pieces), tag)
        text = text[: m.start()] + html + text[m.end() :]


def check_unsupported(text, where=""):
    """Raise if the source uses a construct KaTeX 0.18.4 cannot render."""
    for bad, hint in UNSUPPORTED.items():
        if bad in text:
            raise ValueError(
                "%s uses %r, which KaTeX 0.18.4 does not support; use %s"
                % (where or "statement", bad, hint)
            )


def latex_to_md(body, where=""):
    """Convert one ``\\begin{problem}`` body to site markdown."""
    text = _strip_comments(body)
    text = _normalise_delimiters(text)
    text = _convert_lists(text)

    out, position = [], 0
    for m in _MATH.finditer(text):
        out.append(_convert_text(text[position : m.start()]))
        out.append(_convert_math(m.group(0)))
        position = m.end()
    out.append(_convert_text(text[position:]))
    text = "".join(out)

    check_unsupported(text, where)

    # Collapse whitespace: single newlines inside a paragraph become spaces so
    # md2html sees one block, blank lines survive as block separators.
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    paragraphs = [p.strip().replace("\n", " ") for p in text.split("\n\n")]
    return "\n\n".join(p for p in paragraphs if p)
