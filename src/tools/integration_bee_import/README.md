# MIT Integration Bee import

Brings the MIT Integration Bee archive
(<https://math.mit.edu/~yyao1/integrationbee.html>) onto TopsOJ: every
qualifying exam from 2010 on, and every bracket round from 2022 on, as
individually solvable problems with their official answers.

## Running it

```
python fetch_bee.py            # download the archive into cache/
python transcribe.py           # PDFs -> raw/*.json  (uses the Claude API)
python build.py                # raw/*.json -> manifests/*.json
python verify.py               # audit the manifests; fix anything it flags
python ../aops_import/import_problems.py manifests/25_intbee_finals.json
python ../aops_import/import_problems.py manifests/25_intbee_finals.json --commit
```

Every stage is resumable and skips work already done, so a failed run costs
only what it had not finished. `fetch_bee.py --probe` reports which URLs exist
without downloading, which is how to check whether a new January has been
posted.

Transcription is the only stage that costs money. It reads an API key from
`ANTHROPIC_API_KEY`, else `~/Downloads/antkey.txt`.

## Why the stages are split this way

The archive has two document shapes and they need opposite handling, which is
what most of this code is about:

- **Bracket rounds** are slide decks. Each problem gets two consecutive
  slides — the integral, then the integral with its answer — and both carry
  the same title line. `split.py` pairs them from the text layer alone, so
  which page holds which problem is decided without a model in the loop, and
  a deck whose titles do not pair up is refused rather than guessed at.
- **Qualifying exams** are a dense two-column paper plus a separate answer
  key. There is nothing to pair, so each is transcribed whole and the two are
  joined on the printed number — which is checked to be a bijection, because
  a dropped entry would otherwise slide every later answer onto the wrong
  problem.

A round is not the same thing as a document in either direction, which is why
`build.py` exists as a separate stage: the Lightning Round's integrals are
printed inside the quarterfinal and finals decks, so a year's Lightning Round
is assembled from two files, while those same decks also hold their own
bracket problems. `build.py` regroups by round and renumbers from 1.

## What the numbering means

A problem's number on TopsOJ is its position in its round, not the number
printed on its slide. The decks number each matchup from 1, so a year has four
quarterfinal slides all headed "Problem 1"; those become quarterfinal problems
1, 4, 7 and 10 here. Each manifest entry keeps `printed_label` and
`printed_num` so a problem can still be traced back to the slide it came from.

## Scoring

Point values follow the AoPS competition-ratings scale, as the rest of the
site does, and are set per round in `aops_import/contests.py` — qualifier 3
through finals 7. The reasoning for each is in the comment block there. They
are flat within a round on purpose: the qualifying papers state their problems
are not ordered by difficulty, and a bracket round is a race rather than a
ladder.

## Answers

Answers are stored in the form the Bee prints them and compared by value
through `services.math_answers`, so an equivalent form still scores. Two
consequences worth knowing:

- Statements tell solvers to leave off the constant of integration and the
  absolute-value bars inside a logarithm, which is the convention the Bee's
  own answer keys use. `verify.py` refuses an answer that carries a `+C`,
  since no correct submission would be written that way.
- A handful of answers are still only matchable as exact strings — chains
  like `x\log x\log\log x` are past what SymPy's implicit-application parser
  will read. `verify.py` lists them under "answer not machine-comparable";
  they are correct and importable, just strict about the form typed.

## Licensing

The Bee publishes no licence and no terms of use, so the footer on each
problem is a credit line rather than a permission — the same position the
HMMT and Náboj imports take. Statements and answers are hosted; nothing else
is reproduced.
