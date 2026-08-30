"""Tournament scoreboard scoring.

Pure logic extracted from the tournament view so it can be unit-tested and so
the view can batch-fetch its data instead of issuing per-team/per-contest
queries.

A contest contributes to one of three category buckets -- "indiv", "team", or
"guts" -- plus an orthogonal "bonus" flag that reroutes a contest's
(multiplier-weighted) contribution into the bonus bucket instead of its
category bucket. ``total_score`` always applies the multiplier.

Classification is taken from an explicit ``category``/``is_bonus`` on each
contest dict when present, and otherwise inferred from the contest id for
backward compatibility (an id containing "indiv"/"team" picks that category,
anything else is "guts"; an id containing "bonus" sets the bonus flag).
"""

CATEGORIES = ("indiv", "team", "guts")


DISQUALIFIED_POINTS = -999999


def _is_disqualified(value):
    """True when an entry carries the organiser's disqualification marker.

    ``contest_users.points`` is set to -999999 to disqualify an entry. That is
    a sentinel, not a score: summed into a tournament total it drags the team
    to roughly minus a million and sorts them a long way below every honest
    competitor. Treat it exactly as a missing entry instead -- excluded from an
    individual average, zero for a team round -- so a disqualification removes
    the result rather than inverting it.
    """
    return value is not None and value <= DISQUALIFIED_POINTS

def _multiplier(contest):
    # `or 1` would turn a deliberate 0.0 into 1.0: a contest pinned to zero
    # weight (a submission-test round, a registration placeholder) would then
    # score at full weight and leak its points into the real standings. Only a
    # missing/unparseable value falls back to 1.
    value = contest.get("score_multiplier")
    if value is None:
        return 1
    try:
        return float(value)
    except (TypeError, ValueError):
        return 1


def classify_contest(contest):
    """Return ``(category, is_bonus)`` for a contest dict.

    Prefers explicit ``category`` ("indiv"/"team"/"guts") and ``is_bonus``
    keys; falls back to substring inference on ``contest_id`` so existing
    tournaments configured purely by naming convention keep working.
    """
    contest_id = contest.get("contest_id") or ""
    category = contest.get("category")
    if category not in CATEGORIES:
        if "indiv" in contest_id:
            category = "indiv"
        elif "team" in contest_id:
            category = "team"
        else:
            category = "guts"
    is_bonus = contest.get("is_bonus")
    if is_bonus is None:
        is_bonus = "bonus" in contest_id
    return category, bool(is_bonus)


def _assign_ranks(scoreboard):
    """Annotate each row with a 1-based competition rank (ties share a rank).

    Assumes ``scoreboard`` is already sorted by descending ``total_score``.
    Standard "1224" ranking: equal totals get the same rank and the next
    distinct total skips the appropriate number of places.
    """
    last_score = None
    last_rank = 0
    for index, row in enumerate(scoreboard, start=1):
        if last_score is None or row["total_score"] != last_score:
            last_rank = index
            last_score = row["total_score"]
        row["rank"] = last_rank


def compute_tournament_scoreboard(team_ids, team_names, team_members,
                                  contests, points, round_digits=6):
    """Build the tournament scoreboard from pre-fetched data.

    Args:
        team_ids: iterable of team user ids (the scoreboard rows).
        team_names: {team_id: username}.
        team_members: {team_id: [user_id, ...]} individual members of each team.
        contests: list of contest dicts. Each needs ``contest_id`` and
            ``score_multiplier``; an optional ``category`` ("indiv"/"team"/
            "guts") and ``is_bonus`` flag override id-based inference.
        points: {(contest_id, user_id): points} for every relevant row
            (missing entries are treated as "no submission", i.e. excluded from
            individual averages and scored as 0 for team/guts contests).
        round_digits: decimal places to round the accumulated scores to, so
            floating-point drift from multipliers/averages doesn't surface in
            the rendered scoreboard or break tie detection.

    Returns the scoreboard as a list of row dicts sorted by total_score
    descending, then team_name ascending (a deterministic tie-break so equal
    scores render in a stable order). Each row carries a competition ``rank``.
    """
    scoreboard = []
    for team_id in team_ids:
        row = {
            "team_id": team_id,
            "team_name": team_names.get(team_id, f"Team {team_id}"),
            "indiv_score": 0,
            "team_score": 0,
            "guts_score": 0,
            "bonus_score": 0,
            "total_score": 0,
        }
        members = team_members.get(team_id, [])
        for contest in contests:
            contest_id = contest["contest_id"]
            multiplier = _multiplier(contest)
            category, is_bonus = classify_contest(contest)

            if category == "indiv":
                member_scores = [points[(contest_id, uid)] for uid in members
                                 if (contest_id, uid) in points
                                 and not _is_disqualified(points[(contest_id, uid)])]
                value = sum(member_scores) / len(member_scores) if member_scores else 0
            else:
                value = points.get((contest_id, team_id), 0)
                if _is_disqualified(value):
                    value = 0

            if is_bonus:
                row["bonus_score"] += value * multiplier
            else:
                row[f"{category}_score"] += value
            row["total_score"] += value * multiplier

        for key in ("indiv_score", "team_score", "guts_score",
                    "bonus_score", "total_score"):
            row[key] = round(row[key], round_digits)
        scoreboard.append(row)
    scoreboard.sort(key=lambda x: (-x["total_score"], str(x["team_name"])))
    _assign_ranks(scoreboard)
    return scoreboard
