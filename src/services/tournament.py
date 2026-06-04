"""Tournament scoreboard scoring.

Pure logic extracted from the tournament view so it can be unit-tested and so
the view can batch-fetch its data instead of issuing per-team/per-contest
queries. A contest contributes to a category by substring of its id
("indiv"/"team"/otherwise "guts"); any contest whose id contains "bonus" routes
its (multiplier-weighted) contribution into the bonus bucket instead of the
category bucket. total_score always applies the multiplier.
"""


def _multiplier(contest):
    try:
        return float(contest.get("score_multiplier") or 1)
    except (TypeError, ValueError):
        return 1


def compute_tournament_scoreboard(team_ids, team_names, team_members,
                                  contests, points):
    """Build the tournament scoreboard from pre-fetched data.

    Args:
        team_ids: iterable of team user ids (the scoreboard rows).
        team_names: {team_id: username}.
        team_members: {team_id: [user_id, ...]} individual members of each team.
        contests: list of {"contest_id", "score_multiplier"} dicts.
        points: {(contest_id, user_id): points} for every relevant row
            (missing entries are treated as "no submission", i.e. excluded from
            individual averages and scored as 0 for team/guts contests).

    Returns the scoreboard as a list of row dicts sorted by total_score desc.
    """
    scoreboard = []
    for team_id in team_ids:
        row = {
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
            is_bonus = "bonus" in contest_id

            if "indiv" in contest_id:
                member_scores = [points[(contest_id, uid)] for uid in members
                                 if (contest_id, uid) in points]
                value = sum(member_scores) / len(member_scores) if member_scores else 0
                if is_bonus:
                    row["bonus_score"] += value * multiplier
                else:
                    row["indiv_score"] += value
                row["total_score"] += value * multiplier
            elif "team" in contest_id:
                value = points.get((contest_id, team_id), 0)
                if is_bonus:
                    row["bonus_score"] += value * multiplier
                else:
                    row["team_score"] += value
                row["total_score"] += value * multiplier
            else:
                value = points.get((contest_id, team_id), 0)
                if is_bonus:
                    row["bonus_score"] += value * multiplier
                else:
                    row["guts_score"] += value
                row["total_score"] += value * multiplier
        scoreboard.append(row)
    scoreboard.sort(key=lambda x: x["total_score"], reverse=True)
    return scoreboard
