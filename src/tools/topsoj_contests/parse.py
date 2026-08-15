"""Split a contest .tex file into individual problem bodies.

Two shapes occur across the in-house contests:

``problem_env``
    ``\\begin{problem} ... \\end{problem}``, optionally followed by a
    ``\\begin{soln}`` block. This is what the Christmas/Holiday, Summer and
    mock-AMC sources use.

``euclid``
    ``\\textbf{Problem N}`` followed by an ``enumerate`` of lettered parts, then
    a ``\\textit{Solution.}`` block with a matching enumerate. Each *part* is a
    separate problem on the site, so this parser returns one record per part and
    pairs it with the corresponding solution part.
"""

import re

# Authors box the final answer with either \boxed or \fbox depending on the
# document's preamble; both mark the same thing.
RE_BOXED = re.compile(r"\\(?:boxed|fbox)\s*\{")


def balanced(text, i):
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


def boxed_values(text):
    """Every ``\\boxed{...}`` payload, plus the brace-less ``\\boxed6`` form."""
    out = []
    for m in RE_BOXED.finditer(text):
        value, _ = balanced(text, m.end())
        out.append(value.strip())
    out.extend(re.findall(r"\\boxed(?!\s*\{)\s*(\w)", text))
    return out


def env_spans(text, env):
    """Return ``(body_start, body_end, whole_start, whole_end)`` per occurrence."""
    spans = []
    begin, end = "\\begin{%s}" % env, "\\end{%s}" % env
    i = 0
    while True:
        b = text.find(begin, i)
        if b < 0:
            return spans
        depth, j = 1, b + len(begin)
        while depth > 0:
            nb, ne = text.find(begin, j), text.find(end, j)
            if ne < 0:
                j = len(text)
                break
            if 0 <= nb < ne:
                depth += 1
                j = nb + len(begin)
            else:
                depth -= 1
                j = ne + len(end)
        spans.append((b + len(begin), j - len(end), b, j))
        i = j


def parse_problem_env(text):
    """One record per ``\\begin{problem}``.

    The solution is the ``soln`` environment when the document uses one, and
    otherwise everything up to the next problem -- several sources set the
    answer inline after the problem instead of in an environment.
    """
    problems = env_spans(text, "problem")
    solutions = env_spans(text, "soln")
    records = []
    for index, (bs, be, _ws, we) in enumerate(problems):
        following = problems[index + 1][2] if index + 1 < len(problems) else len(text)
        solution = None
        for sbs, sbe, sws, _swe in solutions:
            if we <= sws < following:
                solution = text[sbs:sbe].strip()
                break
        if solution is None:
            solution = text[we:following].strip()
        answers = boxed_values(solution)
        records.append(
            {
                "number": index + 1,
                "body": text[bs:be].strip(),
                "solution": solution,
                "answer": answers[-1] if answers else None,
            }
        )
    return records


RE_EUCLID_HEAD = re.compile(r"\\textbf\s*\{\s*Problem\s+(\d+)\s*\}")
RE_SOLUTION_HEAD = re.compile(r"\\textit\s*\{\s*Solution\.?\s*\}")


RE_LIST_DELIM = re.compile(r"\\(?P<kind>begin|end)\{(?:enumerate|itemize)\}|\\item\b")


def _split_items(block):
    """Split the outermost ``enumerate`` into its top-level ``\\item`` payloads.

    Splitting on every ``\\item`` would also break at the items of a nested
    list -- Euclid problem 7(b) states its constraints as an inner enumerate,
    which would otherwise be read as three extra parts of problem 7. So nesting
    depth is tracked and only depth-0 items start a new part.
    """
    outer = env_spans(block, "enumerate")
    if not outer:
        return []
    bs, be, _, _ = outer[0]
    body = block[bs:be]
    # Drop the optional [a)] label spec that follows \begin{enumerate}.
    body = re.sub(r"^\s*\[[^\]]*\]", "", body)

    cuts, depth = [], 0
    for m in RE_LIST_DELIM.finditer(body):
        kind = m.group("kind")
        if kind == "begin":
            depth += 1
        elif kind == "end":
            depth -= 1
        elif depth == 0:
            cuts.append(m.start())
    if not cuts:
        return []
    bounds = cuts + [len(body)]
    return [
        body[bounds[i] : bounds[i + 1]].replace("\\item", "", 1).strip()
        for i in range(len(cuts))
    ]


def parse_euclid(text):
    """One record per lettered part of each Euclid problem."""
    heads = list(RE_EUCLID_HEAD.finditer(text))
    records = []
    for index, head in enumerate(heads):
        stop = heads[index + 1].start() if index + 1 < len(heads) else len(text)
        chunk = text[head.end() : stop]
        split = RE_SOLUTION_HEAD.search(chunk)
        statement_block = chunk[: split.start()] if split else chunk
        solution_block = chunk[split.end() :] if split else ""
        statements = _split_items(statement_block)
        solutions = _split_items(solution_block)
        for part, body in enumerate(statements):
            solution = solutions[part] if part < len(solutions) else ""
            answers = boxed_values(solution)
            records.append(
                {
                    "number": int(head.group(1)),
                    "part": "abc"[part],
                    "body": body,
                    "solution": solution,
                    "answer": answers[-1] if answers else None,
                }
            )
    return records


PARSERS = {"problem_env": parse_problem_env, "euclid": parse_euclid}


def parse_file(path, parser):
    with open(path, encoding="utf-8", errors="replace") as handle:
        return PARSERS[parser](handle.read())
