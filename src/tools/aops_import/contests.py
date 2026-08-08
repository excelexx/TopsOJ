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

MAA_FOOTER = ("Full credit goes to [MAA](https://maa.org/) for authoring these "
              "problems. These problems were taken on the "
              "[AOPS](https://artofproblemsolving.com/) website.")

AIME_NOTE = ("Leading zeroes must be inputted, so if your answer is `34`, then "
             "input `034`")

CEMC_NOTE = "If there are no answer choices shown, enter a numerical answer."


def _cemc_footer(contest_name):
    return (f"**[{contest_name}](https://www.cemc.uwaterloo.ca/contests/"
            f"past_contests.html#pcf), by [CEMC](https://cemc.uwaterloo.ca/), "
            f"is licensed under the [CC BY-NC 3.0 DEED](https://"
            f"creativecommons.org/licenses/by-nc/3.0/). They are not "
            f"affiliated with or endorse TopsOJ in any way.**")


def _stepped_points(breaks):
    """Build a points function from (last_problem_number, value) pairs."""
    def points(num):
        for limit, value in breaks:
            if num <= limit:
                return value
        return breaks[-1][1]
    return points


class ContestSpec:
    """How one contest series turns problem numbers into TopsOJ rows."""

    def __init__(self, key, category, id_template, name_template, count,
                 points, answer_kind, notes=(), footer=MAA_FOOTER,
                 wiki_template=None):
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

    def wiki_title(self, year):
        if self.wiki_template is None:
            return None
        return self.wiki_template.format(year=year)

    def problem_id(self, year, num):
        return self.id_template.format(yy=f"{year % 100:02d}", nn=f"{num:02d}")

    def name(self, year, num):
        return self.name_template.format(year=year, n=num)

    def points(self, num):
        return self._points(num)

    def normalize_answer(self, raw):
        """Return the stored ``problems.flag`` value, or raise ValueError."""
        text = (raw or '').strip()
        if self.answer_kind == 'letter':
            # Answer keys arrive as "B", "(C)", or "$\textbf{(A)}$". Drop LaTeX
            # command names first, or the "e" in "\textbf" reads as choice E.
            cleaned = re.sub(r'\\[a-zA-Z]+', ' ', text)
            match = (re.search(r'\(\s*([A-Ea-e])\s*\)', cleaned)
                     or re.search(r'(?<![A-Za-z])([A-Ea-e])(?![A-Za-z])', cleaned))
            if not match:
                raise ValueError(f"expected a choice A-E, got {raw!r}")
            return match.group(1).upper()
        digits = re.sub(r'\D', '', text)
        if not digits or len(digits) > 3:
            raise ValueError(f"expected a 0-999 AIME answer, got {raw!r}")
        return f"{int(digits):03d}"

    def footer_block(self):
        """The trailing ``___`` section appended to every statement."""
        parts = list(self.notes) + ['___', self.footer]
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
        _register(ContestSpec(
            key=f"amc{_level}{_version}",
            category=f"AMC {_level}{_version}",
            id_template=f"{{yy}}_amc{_level}{_version}_p{{nn}}",
            name_template=f"{{year}} AMC {_level}{_version} Problem {{n}}",
            count=25, points=_AMC_1012_POINTS, answer_kind='letter',
            wiki_template=f"{{year}}_AMC_{_level}{_version}_Problems"))

_register(ContestSpec(
    key='amc8', category='AMC 8', id_template='{yy}_amc8_p{nn}',
    name_template='{year} AMC 8 Problem {n}', count=25,
    points=_AMC8_POINTS, answer_kind='letter',
    wiki_template='{year}_AMC_8_Problems'))

for _round in ('I', 'II'):
    _register(ContestSpec(
        key=f"aime{_round}",
        category=f"AIME {_round}",
        id_template=f"{{yy}}_aime_{_round}_p{{nn}}",
        name_template=f"{{year}} AIME {_round} Problem {{n}}",
        count=15, points=_AIME_POINTS, answer_kind='aime',
        notes=[AIME_NOTE],
        wiki_template=f"{{year}}_AIME_{_round}_Problems"))

for _cemc in ('Pascal', 'Cayley', 'Fermat'):
    _register(ContestSpec(
        key=_cemc.lower(), category=_cemc,
        id_template=f"{{yy}}_{_cemc.lower()}_p{{nn}}",
        name_template=f"{{year}} {_cemc} Problem {{n}}", count=25,
        points=_PCF_POINTS, answer_kind='letter', notes=[CEMC_NOTE],
        footer=_cemc_footer(_cemc)))


_TITLE_PATTERNS = [
    (re.compile(r'(?P<year>\d{4})\s*AMC\s*(?P<level>10|12)\s*(?P<ver>[AB])',
                re.I), lambda m: f"amc{m.group('level')}{m.group('ver').upper()}"),
    (re.compile(r'(?P<year>\d{4})\s*AMC\s*8', re.I), lambda m: 'amc8'),
    (re.compile(r'(?P<year>\d{4})\s*AIME\s*(?P<round>I{1,2})\b', re.I),
     lambda m: f"aime{m.group('round').upper()}"),
    (re.compile(r'(?P<year>\d{4})\s*(?P<name>Pascal|Cayley|Fermat)', re.I),
     lambda m: m.group('name').lower()),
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
        year = 2000 + int(short.group('yy'))
        return resolve(f"{year} {short.group('rest')}")
    raise ValueError(
        f"could not tell which contest {text!r} is; pass --contest, e.g. "
        f"--contest '2025 AMC 10A'. Known series: {', '.join(sorted(SPECS))}")
