"""Mathematical equivalence for free-response answers.

Contests like HMMT ask for an exact value rather than a letter or a bounded
integer, and that value is usually an expression: ``\\frac{1}{24}``,
``20+\\sqrt2``, ``(4,-2)``, ``\\{0,1000,2000,3000\\}``. A solver who writes
``1/24`` has answered correctly and must be marked correct, so these problems
cannot use the exact string comparison in ``services.answers``.

This module converts both sides into SymPy objects and asks whether they are
the same number. Three rules keep that from becoming a way to guess answers:

* Parsing is closed. ``parse_expr`` runs with an empty ``global_dict``, so the
  only names that resolve are the ones in ``SAFE_NAMES``; anything else becomes
  an inert ``Symbol``. There is no path to a builtin, an import, or attribute
  access, and the input is length-capped and character-filtered before it ever
  reaches the parser.
* Structure is significant. A tuple never matches a set, and ``(1,2)`` never
  matches ``(2,1)`` -- ordered answers stay ordered. Only sets compare
  order-insensitively, because that is what set notation means.
* Undecidable comparisons say so. Every entry point returns ``None`` rather
  than a guess when either side fails to parse, and the caller falls back to
  exact string matching. A submission is never marked correct by accident.

``sympify`` is deliberately not used anywhere here: it calls ``eval``.
"""

import re

from sympy import (
    Add,
    E,
    Eq,
    I,
    Mul,
    N,
    Pow,
    preorder_traversal,
    Abs,
    Rational,
    acos,
    acosh,
    acot,
    acsc,
    asec,
    asin,
    asinh,
    atan,
    atanh,
    binomial,
    cot,
    coth,
    csc,
    csch,
    ceiling,
    cos,
    cosh,
    exp,
    factorial,
    Float,
    floor,
    gcd,
    Integer,
    lcm,
    log,
    nan,
    oo,
    pi,
    sec,
    sech,
    simplify,
    Symbol,
    sin,
    sinh,
    sqrt,
    tan,
    tanh,
    zoo,
)
from sympy.core.parameters import evaluate
from sympy.core.sympify import SympifyError
from sympy.parsing.sympy_parser import (
    convert_xor,
    factorial_notation,
    function_exponentiation,
    implicit_application,
    implicit_multiplication,
    parse_expr,
    standard_transformations,
)

# The ``problems.flag`` column is varchar(256); anything longer is not an
# answer we stored, and refusing early keeps pathological input away from the
# parser.
MAX_ANSWER_LENGTH = 256

# Characters allowed to reach the parser once LaTeX has been stripped. Notably
# absent: underscore, quote, semicolon and backslash, which is what makes
# dunder attribute access ("__class__") unrepresentable.
SAFE_EXPRESSION = re.compile(r'^[0-9a-zA-Z+\-*/^%().,{}\[\]!<>= ]*$')

# Names the parser is allowed to resolve. Everything else becomes a Symbol.
SAFE_NAMES = {
    'pi': pi,
    'e': E,
    'E': E,
    'I': I,
    'i': I,
    'oo': oo,
    'inf': oo,
    'nan': nan,
    'zoo': zoo,
    'sqrt': sqrt,
    'exp': exp,
    'log': log,
    'ln': log,
    'sin': sin,
    'cos': cos,
    'tan': tan,
    'asin': asin,
    'acos': acos,
    'atan': atan,
    'arcsin': asin,
    'arccos': acos,
    'arctan': atan,
    'sec': sec,
    'csc': csc,
    'cot': cot,
    'asec': asec,
    'acsc': acsc,
    'acot': acot,
    'arcsec': asec,
    'arccsc': acsc,
    'arccot': acot,
    'sinh': sinh,
    'cosh': cosh,
    'tanh': tanh,
    'sech': sech,
    'csch': csch,
    'coth': coth,
    'asinh': asinh,
    'acosh': acosh,
    'atanh': atanh,
    'arcsinh': asinh,
    'arccosh': acosh,
    'arctanh': atanh,
    'abs': Abs,
    'Abs': Abs,
    'floor': floor,
    'ceiling': ceiling,
    'binomial': binomial,
    'choose': binomial,
    'factorial': factorial,
    'gcd': gcd,
    'lcm': lcm,
}

# parse_expr finishes by calling eval(code, global_dict, local_dict), and
# Python injects the real builtins into any globals mapping that lacks a
# __builtins__ key. Setting it to an empty dict is what actually closes the
# parser: without it, "__import__" would resolve. The four constructors are
# the names SymPy's own auto_number/auto_symbol transformations emit, so the
# parser cannot run without them being reachable.
PARSER_GLOBALS = {
    '__builtins__': {},
    'Integer': Integer,
    'Float': Float,
    'Rational': Rational,
    'Symbol': Symbol,
    # Emitted only by the evaluate=False pass in _parse_scalar.
    'Add': Add,
    'Mul': Mul,
    'Pow': Pow,
}

# Guards against answers that are cheap to type and ruinous to evaluate.
# "9^9^9^9" is eight characters and will not finish; "2^2005+1" is a real HMMT
# answer and must still work. So the cap is on the exponent, not the length,
# and power towers are refused outright: a tower's exponent is unbounded until
# you compute it, which is the thing being avoided.
MAX_EXPONENT = 10000
MAX_FACTORIAL = 5000
MAX_NODES = 400

# Deliberately assembled by hand rather than using the packaged
# implicit_multiplication_application, which also bundles split_symbols.
# split_symbols turns every multi-letter name into a product of its letters,
# so an answer of "see below" parses as b*l*o*s*w*exp(3) and compares equal to
# arbitrary things. The letter-digit rule in _to_expression_source covers the
# case that actually matters here (n2 meaning n*2).
TRANSFORMATIONS = standard_transformations + (
    convert_xor,  # a^b is a power here, never a xor
    factorial_notation,  # 5! parses as factorial(5)
    implicit_multiplication,  # 2 sqrt(3) means 2*sqrt(3)
    implicit_application,  # sin 2 means sin(2)
    function_exponentiation,  # sin^2(x) means sin(x)**2
)

# LaTeX that carries no mathematical content: spacing, delimiters, sizing.
_NOISE = (
    r'\left',
    r'\right',
    r'\!',
    r'\,',
    r'\;',
    r'\:',
    r'\quad',
    r'\qquad',
    r'\displaystyle',
    r'\textstyle',
    r'\big',
    r'\Big',
    r'\bigg',
    r'\Bigg',
    r'\mathrm',
    r'\mathbf',
    r'\boxed',
    r'\ ',
)

# Direct one-for-one rewrites, longest first so \arctan wins over \tan.
# \dfrac and \tfrac are sizing variants of \frac and must be rewritten, not
# stripped: dropping the command alone leaves {1}{2}, which reads as a product
# and silently turns one half into two.
_SUBSTITUTIONS = (
    (r'\dfrac', r'\frac'),
    (r'\tfrac', r'\frac'),
    (r'\cdot', '*'),
    (r'\times', '*'),
    (r'\ast', '*'),
    (r'\div', '/'),
    (r'\arcsinh', 'asinh'),
    (r'\arccosh', 'acosh'),
    (r'\arctanh', 'atanh'),
    (r'\arcsin', 'asin'),
    (r'\arccos', 'acos'),
    (r'\arctan', 'atan'),
    (r'\arcsec', 'asec'),
    (r'\arccsc', 'acsc'),
    (r'\arccot', 'acot'),
    (r'\sinh', 'sinh'),
    (r'\cosh', 'cosh'),
    (r'\tanh', 'tanh'),
    (r'\sech', 'sech'),
    (r'\csch', 'csch'),
    (r'\coth', 'coth'),
    (r'\sin', 'sin'),
    (r'\cos', 'cos'),
    (r'\tan', 'tan'),
    (r'\sec', 'sec'),
    (r'\csc', 'csc'),
    (r'\cot', 'cot'),
    (r'\log', 'log'),
    (r'\ln', 'log'),
    (r'\exp', 'exp'),
    (r'\pi', 'pi'),
    (r'\infty', 'oo'),
    (r'\lfloor', 'floor('),
    (r'\rfloor', ')'),
    (r'\lceil', 'ceiling('),
    (r'\rceil', ')'),
    (r'\%', '/100'),
    (r'\$', ''),
    (r'\text', ''),
    (r'\mbox', ''),
)


def _strip_wrappers(text):
    """Remove the math-mode delimiters a pasted answer usually arrives in."""
    text = text.strip()
    for opening, closing in (('$$', '$$'), ('$', '$'), (r'\(', r'\)'), (r'\[', r'\]')):
        if text.startswith(opening) and text.endswith(closing):
            if len(text) >= len(opening) + len(closing):
                text = text[len(opening) : len(text) - len(closing)].strip()
    return text


def _read_group(text, start):
    """Return ``(contents, index_after)`` for the brace group at ``start``.

    ``start`` must index the opening brace. Returns ``(None, start)`` when the
    braces are unbalanced, which is the caller's signal to give up rather than
    silently truncate the answer.
    """
    while start < len(text) and text[start] == ' ':
        start += 1
    if start >= len(text):
        return None, start
    # LaTeX lets a single token stand in for a braced group, and HMMT's PDFs
    # use that constantly: \frac12 and 17\sqrt5 are how the source really
    # reads. One character is the whole argument in that form.
    if text[start] != '{':
        if text[start].isalnum():
            return text[start], start + 1
        return None, start
    depth = 0
    for index in range(start, len(text)):
        if text[index] == '{':
            depth += 1
        elif text[index] == '}':
            depth -= 1
            if depth == 0:
                return text[start + 1 : index], index + 1
    return None, start


def _expand_commands(text):
    """Rewrite \\frac, \\sqrt and \\binom into ordinary function calls.

    Done with a scan rather than a regex because the arguments nest:
    ``\\frac{\\sqrt{2}}{3}`` needs balanced-brace matching to split correctly.
    """
    # Padded for the same reason the substitution table is: the rewrite drops
    # the backslash that separated the command from what came before it, so
    # "e\sqrt{\pi}" would otherwise collapse to "esqrt(pi)" -- one unknown
    # identifier, refused as prose.
    for command, template in (
        (r'\frac', ' (({0})/({1})) '),
        (r'\binom', ' binomial({0},{1}) '),
        (r'\sqrt', ' sqrt({0}) '),
    ):
        while True:
            position = text.find(command)
            if position == -1:
                break
            cursor = position + len(command)
            degree = None
            if command == r'\sqrt' and cursor < len(text) and text[cursor] == '[':
                closing = text.find(']', cursor)
                if closing == -1:
                    return None
                degree = text[cursor + 1 : closing]
                cursor = closing + 1
            first, cursor = _read_group(text, cursor)
            if first is None:
                return None
            if command == r'\sqrt':
                replacement = (
                    f" (({first})**(1/({degree}))) " if degree else template.format(first)
                )
            else:
                second, cursor = _read_group(text, cursor)
                if second is None:
                    return None
                replacement = template.format(first, second)
            text = text[:position] + replacement + text[cursor:]
    return text


def _absolute_values(text):
    """Rewrite balanced ``|...|`` pairs into ``Abs(...)``.

    Integration answers are full of these -- ``\\log|x|``, ``|\\sin x|`` -- and
    the bar is not in SAFE_EXPRESSION, so without this the whole answer is
    refused. Bars carry no nesting information of their own, so they are
    paired off in order: the first opens, the second closes. An odd number of
    bars is left exactly as it was, which means the surviving bar fails the
    character filter and the answer is declined rather than guessed at.
    """
    if text.count('|') % 2:
        return text
    out, opening = [], True
    for character in text:
        if character == '|':
            out.append('Abs(' if opening else ')')
            opening = not opening
        else:
            out.append(character)
    return ''.join(out)


def _to_expression_source(text):
    """Turn one LaTeX scalar into source the SymPy parser accepts, or None."""
    text = _strip_wrappers(text)
    if not text:
        return None
    # A degree mark is a unit, not arithmetic: an answer printed as 70^\circ is
    # the number 70, and a solver who types 70 has answered it. Without this
    # the backslash survives and the whole answer falls back to exact string
    # matching, so only someone who typed "70^\circ" would score.
    text = re.sub(r'\^\s*\{?\s*\\circ\s*\}?', '', text)
    text = text.replace(r'\degree', '').replace('°', '')
    # \operatorname{arcsinh} is how a name SymPy knows but LaTeX does not gets
    # typeset. Rewriting it to the bare name has to happen before the noise
    # pass, which would otherwise drop the command and leave "(arcsinh)(x)" --
    # a product of two things rather than a function applied to an argument.
    text = re.sub(r'\\operatorname\s*\*?\s*\{([^{}]*)\}', r' \1 ', text)
    # An inverse trig or hyperbolic function written f^{-1}. Left alone it
    # reads as a reciprocal, so \sinh^{-1}(x) would silently compare as
    # 1/sinh(x) -- wrong, and wrong in a way nothing downstream would catch.
    text = re.sub(
        r'\\(sinh|cosh|tanh|sin|cos|tan|sec|csc|cot)\s*\^\s*\{?\s*-\s*1\s*\}?',
        lambda match: rf" \arc{match.group(1)} ",
        text,
    )
    for noise in _NOISE:
        text = text.replace(noise, ' ')
    # Padded, because these rewrites drop the backslash that was separating a
    # command from whatever preceded it. Unpadded, "\pi\sqrt{3}" collapses to
    # "pisqrt(3)" and "x\log(4)" to "xlog(4)": one unknown identifier each,
    # refused as prose, and the whole answer silently falls back to exact
    # string matching. Extra spaces are free -- the tokenizer ignores them.
    for latex, plain in _SUBSTITUTIONS:
        text = text.replace(latex, f" {plain} " if plain else ' ')
    text = _absolute_values(text)
    text = _expand_commands(text)
    if text is None:
        return None
    text = re.sub(r'\^\s*\{([^{}]*)\}', r'^(\1)', text)
    # Subscripts and implicit multiplication both put a digit after a letter,
    # and they mean opposite things: x_1 is one symbol, while n2^{n-2} is n
    # times a power. Pull the subscripts out first so the multiplication rule
    # below cannot see them, then splice them back as part of the name.
    subscripts = []

    def _stash(match):
        subscripts.append(match.group(1))
        return f"\x00{len(subscripts) - 1}\x00"

    text = re.sub(r'_\s*\{([^{}]*)\}', _stash, text)
    text = re.sub(r'_\s*([A-Za-z0-9])', _stash, text)
    text = text.replace('{', '(').replace('}', ')')
    # Square brackets are grouping in a printed answer -- "e^x[\log(...) - ...]"
    # -- but a list to the parser, which then compares as a structure rather
    # than a value. Interval and set notation never reaches here: parse_math
    # has already split those off by their own delimiters.
    text = text.replace('[', '(').replace(']', ')')
    # A letter followed by a digit is a product: HMMT writes n2^{n-2} for
    # n * 2^(n-2). SymPy's implicit multiplication will not split an
    # identifier, so the separator has to be inserted before parsing.
    text = re.sub(r'(?<=[A-Za-z])(?=[0-9])', '*', text)
    # "x(\log x)^2" is x times a square, but to the parser a name in front of
    # a bracket is a call, and calling a Symbol raises. So a multiplication
    # sign is inserted unless the name really is one of the functions we
    # resolve -- "log(x)" and "sqrt(2)" must stay applications. A closing
    # bracket meeting an opening one, as in "(x+1)(x-1)", is always a product.
    text = re.sub(
        r'([A-Za-z][A-Za-z0-9]*)\s*\(',
        lambda match: (
            f"{match.group(1)}("
            if match.group(1) in SAFE_NAMES
            else f"{match.group(1)}*("
        ),
        text,
    )
    text = re.sub(r'\)\s*\(', ')*(', text)
    for index, value in enumerate(subscripts):
        text = text.replace(f"\x00{index}\x00", re.sub(r'[^A-Za-z0-9]', '', value))
    # A trailing "= 31.6" is the PDF showing its own decimal expansion; the
    # value is what precedes it.
    if '=' in text:
        text = text.split('=')[0]
    if '\\' in text or not SAFE_EXPRESSION.match(text):
        return None
    text = text.strip()
    if not text:
        return None
    # Prose is not an expression. "see below" and "N/A" appear as answers in
    # the older HMMT solution PDFs, and without these two rules they parse
    # into products of symbols that can compare equal to unrelated answers.
    # Real answers name a value: they contain a digit, and any multi-letter
    # word in them is a function or constant we know.
    for word in re.findall(r'[A-Za-z]{2,}', text):
        if word not in SAFE_NAMES:
            return None
    if not any(character.isdigit() for character in text):
        # No digits is usually prose, but not when the answer *is* symbolic:
        # "-i", "pi", "-e" are constants, and an indefinite integral's answer
        # is a function of its variable -- "x^x", "sin(x)log(x)". Accept when
        # every name present is either one we know or a single letter, which
        # is what a variable looks like and what prose never is: the words in
        # "see below" and "diverges" were already refused by the rule above.
        if re.fullmatch(r'\s*[Nn]\s*/\s*[Aa]\s*', text):
            # "N/A" is prose that happens to be spelled with a slash. Every
            # other rule here would read it as one symbol divided by another.
            return None
        names = set(re.findall(r'[A-Za-z]+', text))
        unknown = {name for name in names if name not in SAFE_NAMES and len(name) > 1}
        if not names or unknown:
            return None
    return text


def _magnitude(node):
    """Absolute value of a symbol-free subtree, or None if it has symbols.

    ``binomial(10^9, 10^8)`` is the case this exists for: the arguments are
    unevaluated ``Pow`` nodes, so testing ``is_Number`` on them reports "not a
    literal" and the binomial sails through the limit check into an
    evaluation that never returns. Floating-point evaluation is used because
    it saturates -- ``10^100000`` overflows to infinity instead of
    materialising a hundred-thousand-digit integer.
    """
    try:
        if node.free_symbols:
            return None
        return abs(float(node.evalf()))
    except OverflowError:
        return float('inf')
    except Exception:
        return None


def _within_limits(draft):
    """True if this unevaluated tree is cheap enough to actually evaluate.

    Runs on the ``evaluate=False`` parse, where nothing has been computed yet
    -- that is the whole point. Checking after evaluation would be too late,
    because evaluation is the expensive step being guarded.
    """
    count = 0
    for node in preorder_traversal(draft):
        count += 1
        if count > MAX_NODES:
            return False
        if getattr(node, 'is_Pow', False):
            exponent = node.exp
            # A tower like 9^(9^9) is caught by the same magnitude test as a
            # plain huge exponent: _magnitude evaluates in saturating floating
            # point, so the tower reports as infinity rather than being
            # materialised. Refusing every Pow-shaped exponent outright would
            # also refuse x^{\sqrt 3} and e^{e^{x^2}}, which are ordinary
            # answers to ordinary integrals.
            value = _magnitude(exponent)
            if value is not None and value > MAX_EXPONENT:
                return False
        if node.func in (factorial, binomial):
            for argument in node.args:
                value = _magnitude(argument)
                if value is not None and value > MAX_FACTORIAL:
                    return False
    return True


def _parse_scalar(text):
    """Parse one expression, or return None if it is not one we can compare."""
    source = _to_expression_source(text)
    if source is None:
        return None
    try:
        # parse_expr's own evaluate=False still lets SymPy *functions* run, so
        # "99999999!" computes a factorial during what was meant to be a free
        # structural pass. The global context is what actually suspends
        # evaluation, and it has to wrap the parse for the limit check below
        # to be reached at all.
        with evaluate(False):
            draft = parse_expr(
                source,
                local_dict=dict(SAFE_NAMES),
                global_dict=dict(PARSER_GLOBALS),
                transformations=TRANSFORMATIONS,
                evaluate=False,
            )
        if not _within_limits(draft):
            return None
        return parse_expr(
            source,
            local_dict=dict(SAFE_NAMES),
            global_dict=dict(PARSER_GLOBALS),
            transformations=TRANSFORMATIONS,
            evaluate=True,
        )
    # parse_expr ends in eval(), so the failure modes are open-ended:
    # NameError, KeyError and MemoryError all reach here from real answers.
    # A malformed answer must score as "cannot decide" -- never as a 500 on
    # the submission path.
    except Exception:
        return None


def _split_top_level(text, separator=','):
    """Split on ``separator`` but only outside brackets and braces.

    An escaped separator is never one. ``\\,`` is LaTeX's thin space and is
    written inside a single value all the time -- ``2\\,e^{\\sqrt x}`` -- so
    without this the answer reads as the two-element list ``2\\`` and
    ``e^{\\sqrt x}``, neither of which parses, and a perfectly ordinary
    answer becomes uncomparable.
    """
    parts, depth, current, escaped = [], 0, '', False
    for character in text:
        if escaped:
            current += character
            escaped = False
            continue
        if character == '\\':
            current += character
            escaped = True
            continue
        if character in '([{':
            depth += 1
        elif character in ')]}':
            depth -= 1
        if character == separator and depth == 0:
            parts.append(current)
            current = ''
        else:
            current += character
    parts.append(current)
    return parts


def parse_math(text):
    """Parse an answer into a comparable object, or None if it is not one.

    Returns a SymPy expression for a scalar, a ``tuple`` for an ordered answer
    like ``(4,-2)``, or a ``frozenset`` for set notation. ``None`` means "not
    decidable here" and is never an assertion that the answer is wrong.
    """
    if text is None:
        return None
    text = str(text).strip()
    if not text or len(text) > MAX_ANSWER_LENGTH:
        return None
    text = _strip_wrappers(text)
    # An answer key sometimes prints the same value two ways -- "\frac{4}{\sqrt5}
    # OR \frac{4\sqrt5}{5}". They are equal by construction, so either side
    # decides the comparison; taking the first keeps one parseable value
    # instead of failing on a string that is really two answers.
    alternatives = re.split(r'\\text\s*\{\s*(?:OR|or)\s*\}', text)
    if len(alternatives) > 1:
        text = alternatives[0].strip()
    # \left and \right are sizing hints around the very delimiters the
    # structural sniff below looks for, so they have to go before it runs --
    # otherwise \left(4,-2\right) is not recognised as a pair at all.
    for sizing in (r'\left', r'\right', r'\Bigl', r'\Bigr', r'\bigl', r'\bigr'):
        text = text.replace(sizing, '')
    text = text.strip()

    body = None
    kind = 'scalar'
    if text.startswith(r'\{') and text.endswith(r'\}'):
        body, kind = text[2:-2], 'set'
    elif text.startswith('{') and text.endswith('}'):
        body, kind = text[1:-1], 'set'
    elif text.startswith('(') and text.endswith(')'):
        body, kind = text[1:-1], 'tuple'
    elif len(_split_top_level(text)) > 1:
        # A bare comma list is a problem with several answers, printed as
        # "0, \frac{\sqrt5-1}{2}". It is unordered -- the paper is listing
        # solutions, not naming a point -- so it compares as a set. A comma
        # inside brackets is an argument and never reaches here.
        body, kind = text, 'set'

    if kind != 'scalar':
        pieces = _split_top_level(body)
        # "(x+1)(x-2)" opens and closes with parentheses but is a product, not
        # a pair; a single piece means there was no top-level comma at all.
        if len(pieces) > 1:
            parsed = [_parse_scalar(piece) for piece in pieces]
            if any(item is None for item in parsed):
                return None
            return frozenset(parsed) if kind == 'set' else tuple(parsed)
        if kind == 'set':
            parsed = _parse_scalar(body)
            return None if parsed is None else frozenset([parsed])

    return _parse_scalar(text)


def _scalars_equal(left, right):
    """True when two parsed scalars denote the same value."""
    if left == right:
        return True
    difference = left - right
    symbols = difference.free_symbols
    if not symbols:
        # Numbers settle numerically: evaluating to 50 digits separates
        # 2*sqrt(3) from sqrt(12) (equal) and from 3.4641016 (not), without
        # paying for symbolic simplification.
        try:
            value = N(difference, 50)
        except (TypeError, ValueError, ZeroDivisionError, RecursionError):
            value = None
        if value is not None and value.is_number and value.is_finite:
            if abs(value) < Rational(1, 10**30):
                return bool(simplify(difference) == 0)
            return False
    try:
        return bool(simplify(difference) == 0) or bool(Eq(left, right) == True)  # noqa: E712
    except (
        TypeError,
        ValueError,
        AttributeError,
        RecursionError,
        ZeroDivisionError,
        NotImplementedError,
    ):
        return False


def _sets_equal(left, right):
    """Compare unordered answers by finding a pairing between them."""
    if len(left) != len(right):
        return False
    remaining = list(right)
    for item in left:
        for index, candidate in enumerate(remaining):
            if _scalars_equal(item, candidate):
                del remaining[index]
                break
        else:
            return False
    return True


def math_answers_match(submitted, correct):
    """True/False when the two answers are comparable, None when they are not.

    ``None`` is the important case: it means this module could not parse one
    of the sides and the caller should fall back to exact string comparison
    rather than treat an unparseable answer as wrong.
    """
    left = parse_math(submitted)
    right = parse_math(correct)
    if left is None or right is None:
        return None
    if isinstance(left, frozenset) != isinstance(right, frozenset):
        return False
    if isinstance(left, tuple) != isinstance(right, tuple):
        return False
    if isinstance(left, frozenset):
        return _sets_equal(left, right)
    if isinstance(left, tuple):
        if len(left) != len(right):
            return False
        return all(_scalars_equal(a, b) for a, b in zip(left, right))
    return _scalars_equal(left, right)
