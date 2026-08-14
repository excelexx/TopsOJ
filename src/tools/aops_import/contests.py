"""Per-contest conventions, read off the problems already in the database.

Every field here was derived from existing rows/metadata rather than invented,
so an imported year is indistinguishable from the ones already on the site:

  ids          23_amc10A_p01, 24_amc8_p01, 24_aime_I_p01, 99_pascal_p01
  names        "2023 AMC 10A Problem 1"
  point_value  AMC 10/12 1/3/4, AMC 8 1/2, AIME 3/4/5/6, PCF 1/2/3
  category     matches problems.category exactly ("AMC 10A", "AIME I", ...)
  footer       the attribution block after the ``___`` rule
"""

import re

MAA_FOOTER = (
    "Full credit goes to [MAA](https://maa.org/) for authoring these "
    "problems. These problems were taken on the "
    "[AOPS](https://artofproblemsolving.com/) website."
)

AIME_NOTE = "Leading zeroes must be inputted, so if your answer is `34`, then input `034`"

CEMC_NOTE = "If there are no answer choices shown, enter a numerical answer."

# Náboj edition 8 ran in 2005 and the numbering has been unbroken since, so a
# year maps to an edition by simple offset.
_NABOJ_FIRST_EDITION, _NABOJ_FIRST_YEAR = 8, 2005

NABOJ_NOTE = (
    "Answers are checked by value, so any equivalent form is accepted: "
    "`1/2`, `\\frac{1}{2}` and `0.5` all count as the same answer."
)

HMMT_NOTE = (
    "Answers are checked by value, so any equivalent form is accepted: "
    "`1/2`, `\\frac{1}{2}` and `0.5` all count as the same answer."
)


def _hmmt_footer(season, round_slug):
    """Attribution for one HMMT round, linking to the official PDFs.

    HMMT publishes no licence and no terms of use, so unlike CEMC there is no
    grant to cite -- this is a credit line, not a permission. The solutions
    are deliberately linked rather than reproduced: they are the most clearly
    authored part of the archive, credited to named proposers in the source
    PDFs, and this site does not host them.
    """

    def build(year):
        base = (
            f"https://hmmt-archive.s3.amazonaws.com/tournaments/"
            f"{year}/{season}/{round_slug}"
        )
        month = 'November' if season == 'nov' else 'February'
        return (
            f"**Full credit goes to [HMMT](https://www.hmmt.org/) for "
            f"authoring these problems.** This problem is from the "
            f"[{month} {year} contest]({base}/problems.pdf); the official "
            f"solution is available [on the HMMT archive]"
            f"({base}/solutions.pdf). HMMT is not affiliated with or "
            f"endorsing TopsOJ in any way."
        )

    return build


def _cemc_footer(contest_name):
    return (
        f"**[{contest_name}](https://www.cemc.uwaterloo.ca/contests/"
        f"past_contests.html#pcf), by [CEMC](https://cemc.uwaterloo.ca/), "
        f"is licensed under the [CC BY-NC 3.0 DEED](https://"
        f"creativecommons.org/licenses/by-nc/3.0/). They are not "
        f"affiliated with or endorse TopsOJ in any way.**"
    )


def _naboj_footer(year):
    """Attribution for one Náboj edition, linking to the official archive.

    Náboj publishes no licence and no terms of use, so as with HMMT this is a
    credit line rather than a permission. The official solutions are linked,
    not reproduced: the archive page carries a worked solution for every
    problem and this site hosts only the statement and the answer.
    """
    edition = _NABOJ_FIRST_EDITION + (year - _NABOJ_FIRST_YEAR)
    page = f"https://math.naboj.org/gb/en/archive/{edition}/problems/"
    return (
        f"**Full credit goes to [Náboj](https://math.naboj.org/) for "
        f"authoring these problems.** This problem is from the "
        f"[{year} Náboj]({page}); the official solution is available on the "
        f"same page. Náboj is not affiliated with or endorsing TopsOJ in "
        f"any way."
    )


def _naboj_points(num, count=None):
    """Náboj is one long ladder, so score by position rather than by number.

    A Náboj paper is a single race of 46-63 problems ordered by increasing
    difficulty -- the opening questions sit around AMC 8 level and the closing
    ones around AIME/HMMT level. Because the paper length varies by year,
    banding on the fraction of the way through keeps problem 40 of 46 worth
    the same as problem 55 of 63, which banding on the raw number would not.
    """
    if not count:
        # Fall back to the longest paper seen so an unknown length still
        # scores monotonically rather than collapsing to one band.
        count = 63
    fraction = num / float(count)
    for limit, value in ((0.25, 2), (0.5, 3), (0.75, 4), (0.9, 5)):
        if fraction <= limit:
            return value
    return 6


def _stepped_points(breaks):
    """Build a points function from (last_problem_number, value) pairs."""

    def points(num, count=None):
        for limit, value in breaks:
            if num <= limit:
                return value
        return breaks[-1][1]

    return points


def _tail_points(head=10, tail=9):
    """Points for a paper whose length changed between years.

    AHSME ran 50, 40, 35 and finally 30 questions, and the site's existing
    rows score all four the same way: the first ``head`` questions are worth
    1, the last ``tail`` are worth 3, everything between is worth 2. Reading
    the tail from the end keeps that true whatever the paper's length.
    """

    def points(num, count=None):
        if num <= head:
            return 1
        if count is not None and num > count - tail:
            return 3
        return 2

    return points


class ContestSpec:
    """How one contest series turns problem numbers into TopsOJ rows."""

    def __init__(
        self,
        key,
        category,
        id_template,
        name_template,
        count,
        points,
        answer_kind,
        notes=(),
        footer=MAA_FOOTER,
        wiki_template=None,
        count_by_era=None,
        years=(1950, 2100),
    ):
        self.key = key
        self.category = category
        self.id_template = id_template
        self.name_template = name_template
        self.count = count
        self._points = points
        self.answer_kind = answer_kind  # 'letter' or 'aime'
        self.notes = list(notes)
        self.footer = footer
        # AoPS wiki page title, or None for series the wiki does not carry.
        self.wiki_template = wiki_template
        # Series whose format changed over the years (AHSME: 50, then 40, 35,
        # 30 questions) carry ((first_year, count), ...) sorted ascending;
        # ``count`` doubles as the fallback for years before/after the table.
        self.count_by_era = tuple(count_by_era or ())
        # (first, last) year this series ran; disambiguates two-digit years.
        self.years = tuple(years)

    def count_for(self, year):
        """Number of problems in this contest for the given year.

        ``None`` means the length is not fixed and the importer should not
        assert one. HMMT's Guts round is 35 problems in some years and 36 in
        others, and no reliable table of which exists -- the parse checks that
        the numbering runs 1..N without gaps instead.
        """
        if self.count is None:
            return None
        result = self.count
        for first_year, count in self.count_by_era:
            if year >= first_year:
                result = count
        return result

    def wiki_title(self, year):
        if self.wiki_template is None:
            return None
        return self.wiki_template.format(year=year)

    def problem_id(self, year, num):
        return self.id_template.format(yy=f"{year % 100:02d}", nn=f"{num:02d}")

    def name(self, year, num):
        return self.name_template.format(year=year, n=num)

    def points(self, num, year=None):
        return self._points(num, self.count_for(year))

    def normalize_answer(self, raw):
        """Return the stored ``problems.flag`` value, or raise ValueError."""
        text = (raw or '').strip()
        if self.answer_kind == 'exact':
            # Free-response contests whose answer is a value, not a label.
            # The text is stored as authored: it is what gets rendered back to
            # the solver, and services.math_answers does the comparing, so
            # rewriting it here would only lose the paper's own notation.
            if not text:
                raise ValueError('answer is empty')
            if len(text) > 256:
                raise ValueError(
                    f"answer is {len(text)} characters; problems.flag holds 256"
                )
            return ' '.join(text.split())
        if self.answer_kind == 'letter':
            # Answer keys arrive as "B", "(C)", or "$\textbf{(A)}$". Drop LaTeX
            # command names first, or the "e" in "\textbf" reads as choice E.
            cleaned = re.sub(r'\\[a-zA-Z]+', ' ', text)
            match = re.search(r'\(\s*([A-Ea-e])\s*\)', cleaned) or re.search(
                r'(?<![A-Za-z])([A-Ea-e])(?![A-Za-z])', cleaned
            )
            if not match:
                raise ValueError(f"expected a choice A-E, got {raw!r}")
            return match.group(1).upper()
        digits = re.sub(r'\D', '', text)
        if not digits or len(digits) > 3:
            raise ValueError(f"expected a 0-999 AIME answer, got {raw!r}")
        return f"{int(digits):03d}"

    def footer_block(self, year=None):
        """The trailing ``___`` section appended to every statement.

        ``footer`` may be a callable taking the year, for series whose credit
        line links to that year's source document.
        """
        footer = self.footer(year) if callable(self.footer) else self.footer
        parts = list(self.notes) + ['___', footer]
        return '\n\n'.join(parts)


_AMC_1012_POINTS = _stepped_points([(10, 1), (20, 3), (25, 4)])
_AMC8_POINTS = _stepped_points([(12, 1), (25, 2)])
_AIME_POINTS = _stepped_points([(5, 3), (9, 4), (12, 5), (15, 6)])
_PCF_POINTS = _stepped_points([(16, 1), (22, 2), (25, 3)])

SPECS = {}


def _register(spec):
    SPECS[spec.key] = spec
    return spec


for _level in ('10', '12'):
    for _version in ('A', 'B'):
        _register(
            ContestSpec(
                key=f"amc{_level}{_version}",
                category=f"AMC {_level}{_version}",
                id_template=f"{{yy}}_amc{_level}{_version}_p{{nn}}",
                name_template=f"{{year}} AMC {_level}{_version} Problem {{n}}",
                count=25,
                points=_AMC_1012_POINTS,
                answer_kind='letter',
                wiki_template=f"{{year}}_AMC_{_level}{_version}_Problems",
                years=(2000, 2100),
            )
        )

# In 2021 the AMC 10/12 ran twice; the November administration is titled
# "2021 Fall" on the wiki. Same format/scoring, listed in the same category.
for _level in ('10', '12'):
    for _version in ('A', 'B'):
        _register(
            ContestSpec(
                key=f"amc{_level}{_version}_fall",
                category=f"AMC {_level}{_version}",
                id_template=f"{{yy}}_amc{_level}{_version}_fall_p{{nn}}",
                name_template=f"{{year}} Fall AMC {_level}{_version} Problem {{n}}",
                count=25,
                points=_AMC_1012_POINTS,
                answer_kind='letter',
                wiki_template=f"{{year}}_Fall_AMC_{_level}{_version}_Problems",
                years=(2021, 2021),
            )
        )

# The first AMC 10s/12s (AMC 12: 2000-01, AMC 10: 2000-01) had a single
# version with no A/B letter, and 2002 additionally had the one-off P
# ("Pacific") administrations. Same format and scoring.
for _level in ('10', '12'):
    _register(
        ContestSpec(
            key=f"amc{_level}",
            category=f"AMC {_level}",
            id_template=f"{{yy}}_amc{_level}_p{{nn}}",
            name_template=f"{{year}} AMC {_level} Problem {{n}}",
            count=25,
            points=_AMC_1012_POINTS,
            answer_kind='letter',
            wiki_template=f"{{year}}_AMC_{_level}_Problems",
        )
    )
    _register(
        ContestSpec(
            key=f"amc{_level}P",
            category=f"AMC {_level}P",
            id_template=f"{{yy}}_amc{_level}P_p{{nn}}",
            name_template=f"{{year}} AMC {_level}P Problem {{n}}",
            count=25,
            points=_AMC_1012_POINTS,
            answer_kind='letter',
            wiki_template=f"{{year}}_AMC_{_level}P_Problems",
        )
    )

_register(
    ContestSpec(
        key='amc8',
        category='AMC 8',
        id_template='{yy}_amc8_p{nn}',
        name_template='{year} AMC 8 Problem {n}',
        count=25,
        points=_AMC8_POINTS,
        answer_kind='letter',
        wiki_template='{year}_AMC_8_Problems',
    )
)

for _round in ('I', 'II'):
    _register(
        ContestSpec(
            key=f"aime{_round}",
            category=f"AIME {_round}",
            id_template=f"{{yy}}_aime_{_round}_p{{nn}}",
            name_template=f"{{year}} AIME {_round} Problem {{n}}",
            count=15,
            points=_AIME_POINTS,
            answer_kind='aime',
            notes=[AIME_NOTE],
            wiki_template=f"{{year}}_AIME_{_round}_Problems",
        )
    )

# 1983-1999 had a single AIME per year, before the I/II split.
_register(
    ContestSpec(
        key='aime',
        category='AIME',
        id_template='{yy}_aime_p{nn}',
        name_template='{year} AIME Problem {n}',
        count=15,
        points=_AIME_POINTS,
        answer_kind='aime',
        notes=[AIME_NOTE],
        wiki_template='{year}_AIME_Problems',
    )
)

# AHSME (1950-1999), the AMC 12's predecessor. The paper shrank over the
# years: 50 questions through 1959, then 40, 35, and finally 30 from 1974.
# Points follow the tiers already used by the site's existing AHSME rows.
_AHSME_POINTS = _tail_points(head=10, tail=9)

_register(
    ContestSpec(
        key='ahsme',
        category='AHSME',
        id_template='{yy}_ahsme_p{nn}',
        name_template='{year} AHSME Problem {n}',
        count=30,
        points=_AHSME_POINTS,
        answer_kind='letter',
        wiki_template='{year}_AHSME_Problems',
        count_by_era=((1950, 50), (1960, 40), (1968, 35), (1974, 30)),
    )
)

# AJHSME (1985-1998), the AMC 8's predecessor: 25 questions, same shape.
_register(
    ContestSpec(
        key='ajhsme',
        category='AJHSME',
        id_template='{yy}_ajhsme_p{nn}',
        name_template='{year} AJHSME Problem {n}',
        count=25,
        points=_AMC8_POINTS,
        answer_kind='letter',
        wiki_template='{year}_AJHSME_Problems',
    )
)

# Gauss is CEMC's grade 7/8 series, published as two separate contests inside
# one booklet. Its point curve steps at CEMC's own Part A/B/C divisions (1-10,
# 11-20, 21-25) rather than reusing the Pascal breaks: those are exactly where
# the difficulty steps, and where AoPS's published bands change too -- Part A
# 0.5-1.5, Part B 1-2, Part C 2-2.5. AoPS rates Gauss Part C the same as
# Pascal's, which is why the top step is 3 and not lower despite the younger
# audience, and why both grades share one curve.
_GAUSS_POINTS = _stepped_points([(10, 1), (20, 2), (25, 3)])

for _grade in (7, 8):
    _register(
        ContestSpec(
            key=f"gauss{_grade}",
            category=f"Gauss {_grade}",
            id_template=f"{{yy}}_gauss{_grade}_p{{nn}}",
            name_template=f"{{year}} Gauss {_grade} Problem {{n}}",
            count=25,
            points=_GAUSS_POINTS,
            answer_kind='letter',
            notes=[CEMC_NOTE],
            footer=_cemc_footer('Gauss'),
            years=(1998, 2025),
        )
    )

for _cemc in ('Pascal', 'Cayley', 'Fermat'):
    _register(
        ContestSpec(
            key=_cemc.lower(),
            category=_cemc,
            id_template=f"{{yy}}_{_cemc.lower()}_p{{nn}}",
            name_template=f"{{year}} {_cemc} Problem {{n}}",
            count=25,
            points=_PCF_POINTS,
            answer_kind='letter',
            notes=[CEMC_NOTE],
            footer=_cemc_footer(_cemc),
            years=(1950, 1999),
        )
    )


# ---------------------------------------------------------------------------
# HMMT (Harvard-MIT Mathematics Tournament), November 2008- and February 1998-.
#
# Unlike the series above, HMMT has no rows already in the database to read
# conventions off, so point values come from AoPS's published difficulty
# ratings (https://artofproblemsolving.com/wiki/index.php/AoPS_Wiki:Competition_ratings),
# which is the scale this site already follows, rounded to the integer that
# problems.point_value stores:
#
#   November  Individual 6-8: 4, Individual 10: 4.5, Team: 4-5, Guts: 3.5-5.25
#   February  Individual 1-5: 3-5, Individual 6-10: 5.5-6
#
# February Guts is unrated there; it is harder than its November counterpart
# and is scaled accordingly. The February Team round and HMIC are rated 7.5
# and 8 but are proof-based, so they are not imported at all.
# ---------------------------------------------------------------------------

_HMMT_NOV_INDIVIDUAL_POINTS = _stepped_points([(5, 3), (8, 4), (10, 5)])
_HMMT_NOV_TEAM_POINTS = _stepped_points([(5, 4), (10, 5)])
_HMMT_NOV_GUTS_POINTS = _stepped_points([(8, 3), (24, 4), (36, 5)])
_HMMT_FEB_INDIVIDUAL_POINTS = _stepped_points([(5, 4), (10, 6)])
_HMMT_FEB_GUTS_POINTS = _stepped_points([(8, 4), (16, 5), (28, 6), (36, 7)])

# (round slug, display name, points) per tournament. The slugs are HMMT's own,
# taken from the archive URLs; the gaps and renames are real (February ran
# six two-subject rounds in 2011 alone, and Algebra split into Algebra and
# Number Theory in 2017).
_HMMT_ROUNDS = {
    'nov': [
        ('gen', 'General', _HMMT_NOV_INDIVIDUAL_POINTS),
        ('gen1', 'General 1', _HMMT_NOV_INDIVIDUAL_POINTS),
        ('gen2', 'General 2', _HMMT_NOV_INDIVIDUAL_POINTS),
        ('thm', 'Theme', _HMMT_NOV_INDIVIDUAL_POINTS),
        ('team', 'Team', _HMMT_NOV_TEAM_POINTS),
        ('guts', 'Guts', _HMMT_NOV_GUTS_POINTS),
    ],
    'feb': [
        ('algnt', 'Algebra and Number Theory', _HMMT_FEB_INDIVIDUAL_POINTS),
        ('alg', 'Algebra', _HMMT_FEB_INDIVIDUAL_POINTS),
        ('comb', 'Combinatorics', _HMMT_FEB_INDIVIDUAL_POINTS),
        ('geo', 'Geometry', _HMMT_FEB_INDIVIDUAL_POINTS),
        ('calc', 'Calculus', _HMMT_FEB_INDIVIDUAL_POINTS),
        ('adv', 'Advanced Topics', _HMMT_FEB_INDIVIDUAL_POINTS),
        ('gen', 'General', _HMMT_FEB_INDIVIDUAL_POINTS),
        ('gen1', 'General 1', _HMMT_FEB_INDIVIDUAL_POINTS),
        ('gen2', 'General 2', _HMMT_FEB_INDIVIDUAL_POINTS),
        ('algcalc', 'Algebra and Calculus', _HMMT_FEB_INDIVIDUAL_POINTS),
        ('algcomb', 'Algebra and Combinatorics', _HMMT_FEB_INDIVIDUAL_POINTS),
        ('alggeo', 'Algebra and Geometry', _HMMT_FEB_INDIVIDUAL_POINTS),
        ('calccomb', 'Calculus and Combinatorics', _HMMT_FEB_INDIVIDUAL_POINTS),
        ('calcgeo', 'Calculus and Geometry', _HMMT_FEB_INDIVIDUAL_POINTS),
        ('combgeo', 'Combinatorics and Geometry', _HMMT_FEB_INDIVIDUAL_POINTS),
        ('guts', 'Guts', _HMMT_FEB_GUTS_POINTS),
    ],
}


def _hmmt_key(season, round_text):
    """Map "Nov"/"February" plus a round's display name back to a spec key."""
    season_slug = 'nov' if season.lower().startswith('nov') else 'feb'
    wanted = ' '.join(round_text.split()).casefold()
    for slug, round_name, _ in _HMMT_ROUNDS[season_slug]:
        if wanted in (round_name.casefold(), slug):
            return f"hmmt_{season_slug}_{slug}"
    return f"hmmt_{season_slug}_{wanted.replace(' ', '')}"


# February has run since 1998 and November since 2008, so a two-digit year
# only ever means 19xx for the first two February tournaments. Giving the
# spans explicitly lets resolve() disambiguate "98_hmmt_feb_alg" (1998) from
# "22_hmmt_feb_geo" (2022) by asking the series rather than pivoting on digits.
_HMMT_YEARS = {'nov': (2008, 2100), 'feb': (1998, 2100)}

for _season, _season_name in (('nov', 'November'), ('feb', 'February')):
    for _slug, _round_name, _round_points in _HMMT_ROUNDS[_season]:
        _register(
            ContestSpec(
                key=f"hmmt_{_season}_{_slug}",
                category=f"HMMT {_season_name} {_round_name}",
                id_template=f"{{yy}}_hmmt_{_season}_{_slug}_p{{nn}}",
                name_template=(
                    f"{{year}} HMMT {_season_name} {_round_name} Round Problem {{n}}"
                ),
                # Round lengths are not fixed; see ContestSpec.count_for.
                count=None,
                points=_round_points,
                answer_kind='exact',
                notes=[HMMT_NOTE],
                footer=_hmmt_footer(_season, _slug),
                years=_HMMT_YEARS[_season],
            )
        )


# Náboj: one paper per year, no rounds. Length varies between 46 and 63
# problems, so like HMMT it carries no fixed count. The category is spelled
# without the accent to match every other category already in the database;
# the proper spelling is used in the footer prose.
_register(
    ContestSpec(
        key='naboj',
        category='Naboj',
        id_template='{yy}_naboj_p{nn}',
        name_template='{year} Naboj Problem {n}',
        count=None,
        points=_naboj_points,
        answer_kind='exact',
        notes=[NABOJ_NOTE],
        footer=_naboj_footer,
        years=(2005, 2100),
    )
)


# ---------------------------------------------------------------------------
# MIT Integration Bee, held every January since 2010 (except 2021).
#
# The Bee is a calculus contest, not an olympiad: every problem is a single
# integral and every answer is a value or a function of x. That makes the
# AoPS scale (https://artofproblemsolving.com/wiki/index.php/AoPS_Wiki:Competition_ratings)
# awkward to apply directly -- it "focuses on problem-solving aspects and less
# so on technical skill requirements", which is the opposite weighting to a
# speed-integration contest. The scale is still what this site scores on, so
# the rounds are placed on it by the one thing the two have in common: how
# much non-obvious insight a problem needs beyond executing a known method.
#
#   Qualifier      3   Standard techniques under a 20-minute clock; the
#                      insight per integral is about an AoPS 3 (harder AIME
#                      1-3), and the paper is a sprint rather than a ladder.
#   Regular Season 4   Same format, but the field is the sixteen who survived
#                      the qualifier and the clock is two minutes.
#   Quarterfinals  5   Three minutes, and a round that eliminates half of them.
#   Semifinals     6   Four minutes; the last four competitors.
#   Finals         7   The hardest integrals the Bee poses all year. AoPS
#                      rates Putnam A/B 1-2 at 7, which is the closest thing
#                      it does rate to "hardest problem set at the strongest
#                      undergraduate solvers".
#   Lightning      5   Exhibition integrals run between the bracket rounds;
#                      pitched at roughly quarterfinal level.
#
# Points are flat within a round on purpose. The qualifying papers state that
# their problems "are not arranged in order of difficulty", and a bracket
# round is a race rather than a ladder, so a positional ramp would be
# inventing an ordering neither document has.
# ---------------------------------------------------------------------------

INTEGRATION_BEE_NOTE = (
    "Give an exact answer, not a decimal. Answers are checked by value, so any "
    "equivalent form is accepted: `1/2`, `\\frac{1}{2}` and `0.5` all count as "
    "the same answer."
)

# The Bee's own instructions to competitors, and the convention its answer
# keys are written in -- so the same convention has to be stated here, or an
# otherwise correct antiderivative would be marked wrong for carrying a `+C`.
INTEGRATION_BEE_INDEFINITE_NOTE = (
    "For an indefinite integral, answer in terms of `x`, and leave off the "
    "constant of integration and the absolute value bars inside a logarithm -- "
    "as the contest's own answer keys do."
)


def _flat_points(value):
    """Score every problem in a round the same."""

    def points(num, count=None):
        return value

    return points


def _integration_bee_footer(round_slug, display):
    """Attribution for one Bee round, linking to the official PDFs.

    The Bee publishes no licence and no terms of use, so as with HMMT and
    Náboj this is a credit line rather than a permission. The qualifying exams
    link to both the paper and its answer key; the bracket rounds link to the
    slide deck, which prints each integral's answer on the following slide.
    """

    def build(year):
        base = 'https://math.mit.edu/~yyao1/pdf'
        if round_slug == 'qualifier':
            source = (
                f"the [{year} qualifying exam]"
                f"({base}/qualifying_round_{year}_test.pdf); the official "
                f"answers are [published alongside it]"
                f"({base}/qualifying_round_{year}_answers.pdf)"
            )
        elif round_slug == 'lightning':
            # The Lightning Round has no deck of its own -- its integrals are
            # printed inside whichever bracket deck they were run between, and
            # which deck that was varies by year. So this links the archive
            # rather than naming a file that does not exist.
            source = (
                f"the {year} contest, printed in the bracket slides on the "
                f"[Bee's archive]"
                f"(https://math.mit.edu/~yyao1/integrationbee.html)"
            )
        else:
            source = (
                f"the [{year} {display}]({base}/{year}_{round_slug}.pdf), "
                f"which also prints the official answer"
            )
        return (
            f"**Full credit goes to the [MIT Integration Bee]"
            f"(https://math.mit.edu/~yyao1/integrationbee.html) for authoring "
            f"these problems.** This problem is from {source}. The MIT "
            f"Integration Bee is not affiliated with or endorsing TopsOJ in "
            f"any way."
        )

    return build


# (spec key suffix, deck slug, category/display name, points, first year).
# The deck slug is what the round's PDF is called; the qualifier has no deck.
# Only 2022 onward published bracket decks, which is what the year spans
# record -- the rounds were held earlier, but nothing was posted.
_INTEGRATION_BEE_ROUNDS = (
    ('qual', 'qualifier', 'Qualifier', 'Qualifying Exam', 3, 2010),
    ('regular', 'regular_season', 'Regular Season', 'Regular Season', 4, 2022),
    ('quarterfinal', 'quarterfinal', 'Quarterfinals', 'Quarterfinals', 5, 2022),
    ('semifinal', 'semifinal', 'Semifinals', 'Semifinals', 6, 2022),
    ('finals', 'finals', 'Finals', 'Finals', 7, 2022),
    ('lightning', 'lightning', 'Lightning Round', 'Lightning Round', 5, 2022),
)

for (
    _suffix,
    _slug,
    _round_name,
    _display,
    _round_points,
    _first_year,
) in _INTEGRATION_BEE_ROUNDS:
    _notes = [INTEGRATION_BEE_NOTE, INTEGRATION_BEE_INDEFINITE_NOTE]
    # The Lightning Round is printed inside the quarterfinal and finals decks
    # rather than in one of its own, so its footer points at the deck the
    # problem was actually posted in; build.py supplies that per problem.
    _register(
        ContestSpec(
            key=f"intbee_{_suffix}",
            category=f"MIT Integration Bee {_round_name}",
            id_template=f"{{yy}}_intbee_{_suffix}_p{{nn}}",
            name_template=(f"{{year}} MIT Integration Bee {_display} Problem {{n}}"),
            # Round lengths vary year to year; see ContestSpec.count_for.
            count=None,
            points=_flat_points(_round_points),
            answer_kind='exact',
            notes=_notes,
            footer=_integration_bee_footer(_slug, _display),
            years=(_first_year, 2100),
        )
    )


_INTEGRATION_BEE_ROUND_ALIASES = {
    'qualifier': 'qual',
    'qualifyingexam': 'qual',
    'qualifyinground': 'qual',
    'qual': 'qual',
    'regularseason': 'regular',
    'regular': 'regular',
    'quarterfinals': 'quarterfinal',
    'quarterfinal': 'quarterfinal',
    'semifinals': 'semifinal',
    'semifinal': 'semifinal',
    'finals': 'finals',
    'final': 'finals',
    'lightninground': 'lightning',
    'lightning': 'lightning',
}


def _integration_bee_key(round_text):
    """Map a round's display name back to a spec key."""
    wanted = re.sub(r'[^a-z]', '', round_text.casefold())
    return f"intbee_{_INTEGRATION_BEE_ROUND_ALIASES.get(wanted, wanted)}"


_TITLE_PATTERNS = [
    # The Bee and HMMT both name a round after the year, so they have to be
    # tested before any pattern that only looks for a year.
    (
        re.compile(
            r'(?P<year>\d{4})\s*(?:MIT\s*)?Integration\s*Bee\s*'
            r'(?P<round>[A-Za-z ]+?)\s*$',
            re.I,
        ),
        lambda m: _integration_bee_key(m.group('round')),
    ),
    # The short "25 intbee finals" form the id template produces.
    (
        re.compile(r'(?P<year>\d{4})\s*intbee\s*(?P<round>[a-z]+)', re.I),
        lambda m: f"intbee_{m.group('round').casefold()}",
    ),
    # HMMT next: "2022 HMMT November General" must not fall through to a
    # pattern that only looks for a year.
    (
        re.compile(
            r'(?P<year>\d{4})\s*HMMT\s*(?P<season>Nov|Feb)[a-z]*\s*'
            r'(?P<round>[A-Za-z0-9 ]+?)(?:\s*Round)?\s*$',
            re.I,
        ),
        lambda m: _hmmt_key(m.group('season'), m.group('round')),
    ),
    (
        re.compile(
            r'(?P<year>\d{4})\s*Fall\s*AMC\s*(?P<level>10|12)\s*(?P<ver>[AB])\b', re.I
        ),
        lambda m: f"amc{m.group('level')}{m.group('ver').upper()}_fall",
    ),
    (
        re.compile(r'(?P<year>\d{4})\s*AMC\s*(?P<level>10|12)\s*(?P<ver>[AB])\b', re.I),
        lambda m: f"amc{m.group('level')}{m.group('ver').upper()}",
    ),
    # One-off 2002 P administrations, then the version-less 2000/2001 AMC
    # 10/12. The lookahead keeps "10 Problems"/"12 Problems" from reading as
    # version P, and `\b` keeps "12P"/"12A" from falling through to the plain
    # series.
    (
        re.compile(r'(?P<year>\d{4})\s*AMC\s*(?P<level>10|12)\s*P\b', re.I),
        lambda m: f"amc{m.group('level')}P",
    ),
    (
        re.compile(r'(?P<year>\d{4})\s*AMC\s*(?P<level>10|12)(?!\s*[ABP]\b)', re.I),
        lambda m: f"amc{m.group('level')}",
    ),
    (re.compile(r'(?P<year>\d{4})\s*AMC\s*8', re.I), lambda m: 'amc8'),
    (
        re.compile(r'(?P<year>\d{4})\s*AIME\s*(?P<round>I{1,2})\b', re.I),
        lambda m: f"aime{m.group('round').upper()}",
    ),
    # Single-administration AIME (1983-1999), before the I/II split.
    (re.compile(r'(?P<year>\d{4})\s*AIME\b(?!\s*I)', re.I), lambda m: 'aime'),
    (re.compile(r'(?P<year>\d{4})\s*AJHSME\b', re.I), lambda m: 'ajhsme'),
    (re.compile(r'(?P<year>\d{4})\s*AHSME\b', re.I), lambda m: 'ahsme'),
    (
        re.compile(r'(?P<year>\d{4})\s*(?P<name>Pascal|Cayley|Fermat)', re.I),
        lambda m: m.group('name').lower(),
    ),
    # Accept both spellings so a title copied off the Náboj site resolves.
    (re.compile(r'(?P<year>\d{4})\s*N[aá]boj\b', re.I), lambda m: 'naboj'),
]


def resolve(text):
    """Infer ``(spec, year)`` from a page title, filename, or ``--contest`` value.

    Accepts "2025 AMC 10A Problems", "2025_AMC_10A", "25_amc10A", and the
    filenames a browser produces ("2025 AMC 10A Problems - AoPS Wiki.html").
    """
    normalized = re.sub(r'[_\-]+', ' ', text)
    for pattern, key_of in _TITLE_PATTERNS:
        match = pattern.search(normalized)
        if match:
            key = key_of(match)
            if key in SPECS:
                return SPECS[key], int(match.group('year'))
    # Short "25_amc10A" / "24_aime_I" forms, where the year is two digits.
    short = re.match(r'\s*(?P<yy>\d{2})\s+(?P<rest>.+)', normalized)
    if short:
        yy = int(short.group('yy'))
        rest = short.group('rest')
        # A two-digit year is ambiguous, so ask the series which century it
        # ran in rather than pivoting on the digits: AHSME "52" is 1952,
        # while AMC 10 "02" is 2002. Both candidates are resolved and the one
        # inside the series' own span wins; ties fall back to 19xx-if-late.
        for candidate in (1900 + yy, 2000 + yy):
            try:
                spec, _ = resolve(f"{candidate} {rest}")
            except ValueError:
                continue
            first, last = spec.years
            if first <= candidate <= last:
                return spec, candidate
        return resolve(f"{1900 + yy if yy >= 83 else 2000 + yy} {rest}")
    raise ValueError(
        f"could not tell which contest {text!r} is; pass --contest, e.g. "
        f"--contest '2025 AMC 10A'. Known series: {', '.join(sorted(SPECS))}"
    )
