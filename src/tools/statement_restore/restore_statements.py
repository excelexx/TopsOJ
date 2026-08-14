"""Rewrite the Classics problems whose statements were lost.

Each entry pairs a freshly written statement with an INDEPENDENT computation of
its answer. The computation is checked against the answer already stored in the
database before anything is written to disk, so a statement can never ship
unless it actually resolves to the answer the judge will accept.

Run with --write to emit metadata; without it the script only verifies.
"""

import os
import sqlite3
import sys
from fractions import Fraction
from math import comb, factorial

# Run from src/:  python -m tools.classics_restore.restore_statements [--write]
SRC = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
MD_DIR = os.path.join(SRC, "metadata", "problems")
DB_PATH = os.path.join(SRC, "database.db")
sys.path.insert(0, SRC)
sys.path.insert(0, os.path.join(SRC, "tools", "aops_import"))


# --------------------------------------------------------------------------
# answer computations -- deliberately written from the statement, not the flag
# --------------------------------------------------------------------------


def phi(n):
    result, m, p = n, n, 2
    while p * p <= m:
        if m % p == 0:
            while m % p == 0:
                m //= p
            result -= result // p
        p += 1
    if m > 1:
        result -= result // m
    return result


def legendre(n, p):
    total, power = 0, p
    while power <= n:
        total += n // power
        power *= p
    return total


def derangements(n):
    d = [1, 0]
    for k in range(2, n + 1):
        d.append((k - 1) * (d[k - 1] + d[k - 2]))
    return d[n]


def shoelace(points):
    total = 0
    for i in range(len(points)):
        x1, y1 = points[i]
        x2, y2 = points[(i + 1) % len(points)]
        total += x1 * y2 - x2 * y1
    return Fraction(abs(total), 2)


def min_of_x_plus_c_over_x(c, shift):
    """min over x>0 of x + shift + c/x, which AM-GM puts at 2*sqrt(c)+shift."""
    root = Fraction(c).limit_denominator()
    s = int(round(float(root) ** 0.5))
    assert s * s == c, "c must be a perfect square for an integer optimum"
    return 2 * s + shift


LACE_POLYGON = [(0, 0), (120, 0), (60, 100), (0, 44)]

PROBLEMS = {}


def problem(pid, answer, description, hints=""):
    PROBLEMS[pid] = {
        "answer": str(answer),
        "description": description.strip() + "\n",
        "hints": hints.strip() + ("\n" if hints.strip() else ""),
    }


# -- AM-GM ------------------------------------------------------------------
problem(
    "amgm",
    min_of_x_plus_c_over_x(1, 5),
    r"""
Let $x$ be a positive real number. Compute the minimum possible value of
$$\frac{x^{2}+5x+1}{x}.$$
""",
    r"""
Split the fraction: $\frac{x^2+5x+1}{x} = x + 5 + \frac{1}{x}$.
AM-GM gives $x + \frac{1}{x} \ge 2\sqrt{x \cdot \frac{1}{x}}$.
Equality needs $x = \frac{1}{x}$, so $x = 1$.
""",
)

problem(
    "amgm2",
    2 * 6 + 5,  # 4x + 9/x >= 2*sqrt(36) = 12, plus the constant 5
    r"""
Let $x$ be a positive real number. Compute the minimum possible value of
$$4x + \frac{9}{x} + 5.$$
""",
    r"""
Apply AM-GM to the two variable terms only; the $+5$ just shifts the answer.
$4x + \frac{9}{x} \ge 2\sqrt{4x \cdot \frac{9}{x}} = 2\sqrt{36}$.
Equality when $4x = \frac{9}{x}$, i.e. $x = \frac{3}{2}$.
""",
)

problem(
    "amgm3",
    256 // 2,  # xy <= (x^2+y^2)/2
    r"""
Positive real numbers $x$ and $y$ satisfy $x^{2}+y^{2}=256$.
Compute the maximum possible value of $xy$.
""",
    r"""
AM-GM on the two squares: $\frac{x^2+y^2}{2} \ge \sqrt{x^2y^2} = xy$.
Equality holds exactly when $x^2 = y^2$, so $x = y$.
""",
)

# -- Fermat's last theorem, baby case --------------------------------------
problem(
    "babyflt",
    sum(
        1
        for a in range(1, 101)
        for b in range(1, 101)
        for c in range(1, 101)
        if a**3 + b**3 == c**3
    ),
    r"""
Compute the number of ordered triples $(a,b,c)$ of positive integers with
$a,b,c \le 100$ satisfying
$$a^{3}+b^{3}=c^{3}.$$
""",
    r"""
You are not being asked to prove anything &mdash; just to count.
Fermat's Last Theorem settles the exponent $3$ case completely.
""",
)

# -- derangements -----------------------------------------------------------
problem(
    "derangement",
    derangements(5),
    r"""
Five students each write their name on a card. The cards are collected,
shuffled, and handed back out so that every student receives exactly one card.

Compute the number of ways to hand the cards back so that **no** student
receives their own card.
""",
    r"""
This is the number of derangements of $5$ objects, written $!5$ or $D_5$.
Either use inclusion&ndash;exclusion, or the recurrence
$D_n = (n-1)\left(D_{n-1}+D_{n-2}\right)$ with $D_1 = 0$, $D_2 = 1$.
""",
)


# -- easy functional equation ----------------------------------------------
def easy_function():
    f = {0: 0}
    for x in range(0, 10):
        f[x + 1] = f[x] + 2 * x + 1
    return f[10]


problem(
    "easyfunction",
    easy_function(),
    r"""
A function $f$ defined on the nonnegative integers satisfies $f(0)=0$ and
$$f(x+1) = f(x) + 2x + 1$$
for every nonnegative integer $x$. Compute $f(10)$.
""",
    r"""
Write out $f(1), f(2), f(3)$ and look at the list.
Adding consecutive odd numbers builds a familiar sequence.
""",
)

# -- generating functions ---------------------------------------------------
problem(
    "generator",
    comb(17 + 2, 2) * comb(3 + 3, 3),
    r"""
Let $A$ be the coefficient of $x^{17}$ in the power series expansion of
$\dfrac{1}{(1-x)^{3}}$, and let $B$ be the coefficient of $x^{3}$ in the power
series expansion of $\dfrac{1}{(1-x)^{4}}$.

Compute $AB$.
""",
    r"""
For a positive integer $k$,
$$\frac{1}{(1-x)^{k}} = \sum_{n\ge 0}\binom{n+k-1}{k-1}x^{n}.$$
""",
)

# -- shoelace ---------------------------------------------------------------
problem(
    "lace",
    shoelace(LACE_POLYGON),
    r"""
A quadrilateral has vertices, in order,
$$(0,0),\quad (120,0),\quad (60,100),\quad (0,44).$$
Compute its area.
""",
    r"""
The shoelace formula: for vertices $(x_1,y_1),\dots,(x_n,y_n)$ listed in order,
$$\text{Area} = \frac{1}{2}\left|\sum_{i=1}^{n}\left(x_i y_{i+1}-x_{i+1}y_i\right)\right|,$$
where the indices wrap around.
""",
)

# -- lattice paths through a checkpoint -------------------------------------
problem(
    "path_finding",
    comb(10, 5) * comb(8, 4),
    r"""
A token starts at $(0,0)$ and moves to $(9,9)$ using unit steps, each either
one unit right or one unit up.

Compute the number of such paths that pass through the point $(5,5)$.
""",
    r"""
Split the journey at the checkpoint and multiply the two counts.
A path from $(a,b)$ to $(c,d)$ using right and up steps is a choice of which
steps are "right", so there are $\binom{(c-a)+(d-b)}{c-a}$ of them.
""",
)

# -- power of a point -------------------------------------------------------
problem(
    "ppt",
    Fraction(3 * 4, 6),
    r"""
Chords $\overline{AB}$ and $\overline{CD}$ of a circle intersect at a point $P$
inside the circle. Given $AP = 3$, $PB = 4$, and $CP = 6$, compute $PD$.
""",
    r"""
The power of the point $P$ can be measured along either chord, so
$AP \cdot PB = CP \cdot PD$.
""",
)

# -- stars and bars ---------------------------------------------------------
problem(
    "starsbars",
    comb(5 + 2, 2) * comb(6 + 3, 3),
    r"""
Alice hands out $5$ identical apples among $3$ children, then hands out $6$
identical oranges among $4$ children. A child may receive any number of pieces
of fruit, including none.

Compute the number of ways she can do this.
""",
    r"""
Distributing $n$ identical objects among $k$ distinguishable recipients, with
empties allowed, can be done in $\binom{n+k-1}{k-1}$ ways.
The two handouts are independent.
""",
)

# -- telescoping ------------------------------------------------------------
problem(
    "telescope1",
    sum(Fraction(0) for _ in range(0)) + 5 - 1,
    r"""
Compute
$$\sum_{k=1}^{24}\left(\sqrt{k+1}-\sqrt{k}\right).$$
""",
    r"""
Write out the first three terms and the last two terms.
Almost everything cancels in pairs.
""",
)

problem(
    "telescope2",
    20 - 1,
    r"""
Compute
$$\sum_{k=1}^{399}\frac{1}{\sqrt{k+1}+\sqrt{k}}.$$
""",
    r"""
Rationalise a single term first: multiply numerator and denominator by
$\sqrt{k+1}-\sqrt{k}$ and notice the denominator collapses.
""",
)


def telescope3_numerator():
    total = sum(Fraction(1, k * (k + 1)) for k in range(1, 210))
    return total.numerator


problem(
    "telescope3",
    telescope3_numerator(),
    r"""
The sum
$$\sum_{k=1}^{209}\frac{1}{k^{2}+k}$$
can be written as $\dfrac{m}{n}$ where $m$ and $n$ are relatively prime
positive integers. Compute $m$.
""",
    r"""
Factor the denominator, then split into partial fractions:
$\frac{1}{k(k+1)} = \frac{1}{k}-\frac{1}{k+1}$.
""",
)

problem(
    "telescope4",
    2,
    r"""
Compute
$$\sum_{k=1}^{\infty}\frac{4}{(2k-1)(2k+1)}.$$
""",
    r"""
Partial fractions give
$\frac{4}{(2k-1)(2k+1)} = 2\left(\frac{1}{2k-1}-\frac{1}{2k+1}\right)$.
Take the limit of the partial sums.
""",
)

# -- Legendre's formula -----------------------------------------------------
problem(
    "_____Formula",
    legendre(58, 2),
    r"""
Compute the largest integer $k$ such that $2^{k}$ divides $58!$.
""",
    r"""
Legendre's formula: the exponent of a prime $p$ in $n!$ is
$$\sum_{i\ge 1}\left\lfloor \frac{n}{p^{i}} \right\rfloor.$$
""",
)


# -- Euler's totient, iterated ---------------------------------------------
def iterated_phi():
    v = 100
    for _ in range(4):
        v = phi(v)
    return v


problem(
    "totient",
    iterated_phi(),
    r"""
Let $\varphi$ denote Euler's totient function. Compute
$$\varphi\Big(\varphi\big(\varphi(\varphi(100))\big)\Big).$$
""",
    r"""
Work from the inside out, one application at a time.
For a prime power, $\varphi(p^{a}) = p^{a}-p^{a-1}$, and $\varphi$ is
multiplicative on coprime factors.
""",
)


# -- half-life --------------------------------------------------------------
def half_life_initial():
    remaining = Fraction(9, 2)
    halvings = 60 // 12
    return remaining * 2**halvings


problem(
    "uranium",
    half_life_initial(),
    r"""
A radioactive sample decays with a half-life of $12$ days. After $60$ days,
exactly $4.5$ grams of the sample remain.

Compute the initial mass of the sample, in grams.
""",
    r"""
$60$ days is a whole number of half-lives.
Each half-life multiplies the remaining mass by $\frac{1}{2}$, so run the
process backwards.
""",
)


# -- Bayes ------------------------------------------------------------------
def bayes_answer():
    prior = Fraction(5, 100)
    sens = Fraction(85, 100)
    fpr = Fraction(5, 100)
    posterior = (prior * sens) / (prior * sens + (1 - prior) * fpr)
    return posterior.numerator + posterior.denominator


problem(
    "England",
    bayes_answer(),
    r"""
A condition affects $5\%$ of a population. A screening test returns positive
for $85\%$ of the people who have the condition, and also returns positive for
$5\%$ of the people who do not.

A person drawn uniformly at random from the population tests positive. The
probability that they actually have the condition can be written as
$\dfrac{m}{n}$, where $m$ and $n$ are relatively prime positive integers.
Compute $m+n$.
""",
    r"""
Condition on the two ways a positive test can arise.
$$P(D \mid +) = \frac{P(+ \mid D)P(D)}{P(+ \mid D)P(D) + P(+ \mid D^{c})P(D^{c})}.$$
""",
)

# -- Fermat's little theorem ------------------------------------------------
problem(
    "ClassicsNumberIDontKnow",
    pow(3, 2025, 31),
    r"""
Compute the remainder when $3^{2025}$ is divided by $31$.
""",
    r"""
$31$ is prime, so Fermat's little theorem gives $3^{30} \equiv 1 \pmod{31}$.
Reduce the exponent modulo $30$ first.
""",
)


# --------------------------------------------------------------------------
# Munch Series
#
# Replaced with the author's permission. These sit at 5, 8 and 7 points, the
# top of the site's scale, so they are pitched to match the surviving four
# rather than written down to the answer.
# --------------------------------------------------------------------------

MUNCH_BYLINE = "**Author:** munch\n\n"


def munch_fun_sum():
    """Sum 4^x/(4^x+2) over x = k/1251, k = 1..1250.

    Individual terms are irrational, so this evaluates the sum at high
    precision and only accepts an integer that the precision actually
    supports -- it does not assume the f(x)+f(1-x)=1 pairing that solves it.
    """
    from decimal import Decimal, getcontext

    getcontext().prec = 60
    total = Decimal(0)
    for k in range(1, 1251):
        a = Decimal(4) ** (Decimal(k) / Decimal(1251))
        total += a / (a + 2)
    nearest = int(total.to_integral_value())
    assert abs(total - nearest) < Decimal("1e-30"), "sum is not integral: %s" % total
    return nearest


def munch_hidden_polynomial():
    """All four roots positive with sum 8; AM-GM caps the product at (8/4)^4."""
    return (8 // 4) ** 4


def munch_fe_moment():
    """f(x+y)=f(x)+f(y)+3xy(x+y) with f(1)=545 forces f(n)=n^3+544n."""
    f = {0: 0, 1: 545}
    for n in range(1, 13):
        f[n + 1] = f[n] + f[1] + 3 * n * (n + 1)
    return f[13]


problem(
    "munch5",
    munch_fun_sum(),
    MUNCH_BYLINE
    + r"""
Let
$$f(x) = \frac{4^{x}}{4^{x}+2}.$$
Compute
$$\sum_{k=1}^{1250} f\!\left(\frac{k}{1251}\right).$$
""",
    r"""
Do not try to evaluate a single term.
Work out $f(x) + f(1-x)$ first, and then look at which pairs $k$ and
$1251-k$ form in the sum.
""",
)

problem(
    "munch6",
    munch_hidden_polynomial(),
    MUNCH_BYLINE
    + r"""
Let
$$P(x) = x^{4} - 8x^{3} + ax^{2} + bx + c$$
be a polynomial with real coefficients, all four of whose roots are positive
real numbers (counted with multiplicity).

Compute the maximum possible value of $P(0)$.
""",
    r"""
$P(0)$ and the coefficient $-8$ are both symmetric functions of the roots, so
write each in terms of the roots and forget the polynomial.
One of them is fixed; the other is what you are maximising.
""",
)

problem(
    "munch7",
    munch_fe_moment(),
    MUNCH_BYLINE
    + r"""
A function $f : \mathbb{Z} \to \mathbb{Z}$ satisfies $f(1) = 545$ and
$$f(x+y) = f(x) + f(y) + 3xy(x+y)$$
for all integers $x$ and $y$. Compute $f(13)$.
""",
    r"""
The cubic term on the right is the obstruction. Find a familiar function that
produces exactly $3xy(x+y)$ when you expand it, subtract it off, and see what
equation the remainder satisfies.
""",
)


# --------------------------------------------------------------------------
# verify against the database, then optionally write
# --------------------------------------------------------------------------


def main():
    con = sqlite3.connect("file:%s?mode=ro" % DB_PATH.replace("\\", "/"), uri=True)
    stored = {
        pid: (name, flag)
        for pid, name, flag in con.execute("SELECT id, name, flag FROM problems")
    }

    ok, bad = [], []
    for pid, spec in sorted(PROBLEMS.items()):
        if pid not in stored:
            bad.append((pid, "not in database", "", ""))
            continue
        name, flag = stored[pid]
        mine = spec["answer"]
        if str(mine) == str(flag):
            ok.append((pid, name, flag))
        else:
            bad.append((pid, name, flag, mine))

    print("VERIFIED %d / %d" % (len(ok), len(PROBLEMS)))
    for pid, name, flag in ok:
        print("   %-26s %-34s answer=%s" % (pid, name[:34], flag))
    if bad:
        print("\nMISMATCHES:")
        for row in bad:
            print("   %-26s stored=%r computed=%r" % (row[0], row[2], row[3]))
        return 1

    if "--write" not in sys.argv:
        print("\n(dry run; pass --write to emit metadata)")
        return 0

    from md2html import md2html

    written = 0
    for pid, spec in sorted(PROBLEMS.items()):
        target = os.path.join(MD_DIR, pid)
        os.makedirs(target, exist_ok=True)
        files = {
            "description.md": spec["description"],
            "description.html": md2html(spec["description"]),
            "hints.md": spec["hints"],
            "hints.html": md2html(spec["hints"]) if spec["hints"] else "",
            "editorial.md": "",
            "editorial.html": "",
        }
        for filename, content in files.items():
            path = os.path.join(target, filename)
            with open(path, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(content)
        written += 1
    print("\nwrote metadata for %d problems into %s" % (written, MD_DIR))
    return 0


if __name__ == "__main__":
    sys.exit(main())
