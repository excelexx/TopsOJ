"""Unit tests for services.math_answers (value-based answer comparison).

The cases here are written against answers that actually appear in the HMMT
archive, which is why the awkward ones (\\frac12 with no braces, a trailing
"= 31.6", n2^{n-2} meaning a product) are represented.
"""

import pytest

from services.math_answers import (
    MAX_ANSWER_LENGTH,
    math_answers_match,
    parse_math,
)


@pytest.mark.parametrize(
    'submitted, correct',
    [
        ('1/24', r'\frac{1}{24}'),
        (r'\frac{1}{2}', '1/2'),
        ('0.5', r'\frac12'),  # single-token \frac argument
        (r'\dfrac{1}{2}', '0.5'),  # sizing variant of \frac
        (r'\tfrac34', '0.75'),
        (r'2\sqrt{3}', r'\sqrt{12}'),  # equal after simplification
        (r'17\sqrt5', '17*sqrt(5)'),  # single-token \sqrt argument
        (r'20+\sqrt2', r'\sqrt{2}+20'),  # order of a sum
        ('e^{-1/4}', 'exp(-1/4)'),
        (r'\frac{2+\sqrt7}{3}', '(2+sqrt(7))/3'),
        ('142.5', r'\frac{285}{2}'),
        (r'\frac{17}{5}', '3.4'),
        (r'2^{2005}+1', '2**2005 + 1'),
        ('2^{10}', '1024'),
        (r'\binom{10}{3}', '120'),
        ('5!', '120'),
        (r'\sqrt[3]{27}', '3'),
        (r'\pi', 'pi'),
        (r'100\%', '1'),
        (r'$\frac{1}{2}$', '1/2'),  # math-mode delimiters stripped
        ('x+1', '1+x'),
        ('(x+1)(x-2)', 'x^2-x-2'),
        (r'n2^{n-2}', 'n*2**(n-2)'),  # letter-digit means a product
        (r'\frac{158}{5}=31.6', '31.6'),  # PDF prints its own expansion
    ],
)
def test_equivalent_forms_match(submitted, correct):
    assert math_answers_match(submitted, correct) is True


@pytest.mark.parametrize(
    'submitted, correct',
    [
        ('64', '65'),
        (r'\frac{1}{24}', r'\frac{1}{25}'),
        ('1/3', '0.333'),  # close is not equal
        ('-26', '26'),
    ],
)
def test_different_values_do_not_match(submitted, correct):
    assert math_answers_match(submitted, correct) is False


@pytest.mark.parametrize(
    'submitted, correct',
    [
        ('70', r'70^\circ'),  # a degree mark is a unit, not arithmetic
        (r'70^{\circ}', '70'),
        (r'70^\circ', r'70^\circ'),
        ('90', '90°'),  # ... including the literal character
    ],
)
def test_degree_marks_are_units(submitted, correct):
    # HMMT prints geometry answers as 70^\circ. A solver types 70, and that
    # is the same answer -- before this they scored zero for it.
    assert math_answers_match(submitted, correct) is True


def test_degrees_still_compare_values():
    assert math_answers_match('60', r'70^\circ') is False


def test_bare_comma_list_is_an_unordered_answer_set():
    # "0, \frac{\sqrt5-1}{2}" is a problem with two solutions, not a point.
    assert (
        math_answers_match(r'0, \frac{\sqrt{5}-1}{2}', r'\frac{\sqrt5-1}{2}, 0') is True
    )
    assert (
        math_answers_match(r'0, \frac{\sqrt{5}-1}{2}', r'0, \frac{\sqrt{5}+1}{2}')
        is False
    )
    assert isinstance(parse_math('1, 2'), frozenset)


def test_a_comma_inside_brackets_is_an_argument():
    # binomial(10, 3) must not read as the set {10, 3}.
    assert math_answers_match(r'\binom{10}{3}', '120') is True
    assert not isinstance(parse_math(r'\binom{10}{3}'), frozenset)


def test_tuples_are_ordered():
    assert math_answers_match('(4,-2)', '(4, -2)') is True
    assert math_answers_match('(4,-2)', '(-2, 4)') is False
    assert math_answers_match(r'\left(\frac{1}{2},3\right)', '(0.5,3)') is True
    assert math_answers_match('(1,2)', '(1,2,3)') is False


def test_sets_are_unordered():
    assert math_answers_match(r'\{0,1000,2000\}', r'\{2000,1000,0\}') is True
    assert math_answers_match(r'\{1,2\}', r'\{1,3\}') is False
    assert math_answers_match(r'\{1,2\}', r'\{1,2,3\}') is False


def test_a_set_never_equals_a_tuple():
    assert math_answers_match(r'\{1,2\}', '(1,2)') is False
    assert math_answers_match('(1,2)', r'\{1,2\}') is False


def test_parenthesised_product_is_not_a_tuple():
    # "(x+1)(x-2)" opens and closes with a paren but has no top-level comma.
    assert not isinstance(parse_math('(x+1)(x-2)'), tuple)


@pytest.mark.parametrize(
    'text',
    [
        'see below',  # appears verbatim in older HMMT solutions
        'N/A',
        'infinitely many',
        r'\text{none}',
        r'5 \pmod 7',  # modular answers are not comparable as values
        '',
        None,
        'a' * (MAX_ANSWER_LENGTH + 1),
    ],
)
def test_undecidable_answers_return_none(text):
    # None means "cannot judge"; the caller falls back to exact string
    # comparison rather than marking a submission wrong.
    assert math_answers_match(text, '17') is None
    assert parse_math(text) is None


@pytest.mark.parametrize(
    'hostile',
    [
        "__import__('os').system('echo pwned')",
        '().__class__',
        '[].__class__.__base__',
        "eval('1+1')",
        "open('x')",
        'lambda: 1',
    ],
)
def test_parser_is_closed_to_python(hostile):
    # No builtin, import, or attribute access is reachable from the parser.
    assert parse_math(hostile) is None


@pytest.mark.parametrize(
    'bomb',
    [
        '9**9**9**9',  # power tower: unbounded until computed
        '9^9^9^9',
        '2^99999999',  # exponent past MAX_EXPONENT
        '99999999!',
        'factorial(10^9)',
        '(10^9)!',
        'binomial(10^9,10^8)',  # arguments are unevaluated Pow nodes
        'sqrt(' * 60 + '2' + ')' * 60,
    ],
)
def test_expression_bombs_are_refused(bomb):
    # These are all short enough to type into the answer box and would each
    # peg a worker if evaluated. They must be refused without evaluating.
    assert parse_math(bomb) is None


def test_large_but_legitimate_answers_still_work():
    # 2^2005 is a real HMMT answer; the guards must not be so tight that
    # genuine answers stop comparing.
    assert math_answers_match('2^{2005}', '2**2005') is True
    assert math_answers_match('1000!', 'factorial(1000)') is True


def test_subscripts_stay_distinct_symbols():
    assert math_answers_match('x_1', 'x_1') is True
    assert math_answers_match('x_{1}', 'x_{2}') is False


def test_unbalanced_braces_are_refused():
    assert parse_math(r'\frac{1}{2') is None
    assert parse_math(r'\frac{1') is None


# ---------------------------------------------------------------------------
# Answers that are expressions in a variable, as an indefinite integral's
# always is. These arrived with the MIT Integration Bee import; before it,
# every category using this module answered with a number.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    'submitted, correct',
    [
        # The same antiderivative, arranged differently.
        (r'\frac{1}{3}(x^2-1)^{3/2}', r'\frac{(x^2-1)^{3/2}}{3}'),
        (r'x(\log x)^2', r'x\log^2 x'),
        (r'(x+1)(x-1)', 'x^2-1'),
        # A name butted straight against a command. Unpadded rewrites used to
        # glue these into one unknown identifier ("pisqrt", "xlog") and the
        # answer fell back to exact string matching.
        (r'\pi\sqrt{3}', r'\sqrt{3}\pi'),
        (r'-x\log(4)', r'-\log(4)x'),
        (r'e\sqrt{\pi}', r'\sqrt{\pi}e'),
        # \, is a thin space, not a separator between two answers.
        (r'2\,e^{\sqrt{x}}', r'2e^{\sqrt{x}}'),
        # Brackets group; they do not make a list.
        (r'e^x\left[\log(1+x^2)\right]', r'e^x\log(1+x^2)'),
        # Functions this module did not previously know.
        (r'\sec x', r'1/\cos x'),
        (r'\coth(x)', r'\cosh(x)/\sinh(x)'),
        (r'\operatorname{arcsinh}(x)', r'\operatorname{asinh}\left(x\right)'),
        (r'\ln|x|', r'\log\left|x\right|'),
    ],
)
def test_expressions_in_a_variable_compare_by_value(submitted, correct):
    assert math_answers_match(submitted, correct) is True


@pytest.mark.parametrize(
    'submitted, correct',
    [
        (r'\tan x', r'\cot x'),
        (r'\log|x|', r'\log(x)'),
        # f^{-1} is the inverse function, not the reciprocal. Read as a
        # reciprocal this compared equal to 1/sinh(x), silently.
        (r'\sinh^{-1}(x)', r'1/\sinh(x)'),
        # A constant of integration is not free: the site tells solvers to
        # leave it off, so an answer carrying one must not match one without.
        (r'x^2/2+C', 'x^2/2'),
    ],
)
def test_different_expressions_stay_different(submitted, correct):
    assert math_answers_match(submitted, correct) is False


def test_inverse_function_notation_is_the_inverse():
    assert math_answers_match(r'\sinh^{-1}(x)', r'\operatorname{arcsinh}(x)') is True
    assert math_answers_match(r'\sin^{-1}(x)', r'\arcsin(x)') is True


def test_symbolic_power_towers_are_allowed():
    # The tower guard exists to refuse 9^9^9^9, whose size is unknown until
    # computed. A tower with a free symbol computes to nothing, so it is not
    # the thing being guarded against -- and it is a real answer.
    assert math_answers_match(r'e^{e^{x^2}}', r'\exp(\exp(x^2))') is True
    assert parse_math('9^9^9^9') is None


def test_prose_is_still_refused_without_digits():
    # Relaxing the digit rule to admit variables must not admit prose.
    for text in ('see below', 'N/A', 'infinitely many', r'\text{none}'):
        assert parse_math(text) is None


def test_root_exponents_are_not_towers():
    # x^{\sqrt3} has a Pow exponent, like 9^{9^9} does, but a root is bounded
    # by its own base rather than exploding from it -- and it is a real
    # answer. The bomb it sits next to must stay refused.
    assert math_answers_match(r'x^{\sqrt{3}}', r'x^{3^{1/2}}') is True
    assert parse_math('9^(9^9)') is None
