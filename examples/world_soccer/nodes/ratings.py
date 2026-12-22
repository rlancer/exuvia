"""An Elo rating for every national team after every match it has played.

The method is the one of the World Football Elo Ratings: a win moves points from
the loser to the winner, more of them for an unexpected result, a wide margin or
a match that matters. Every team starts at 1500 here, whatever its reputation,
so the ratings are this project's own and differ from the published ones.

Swings are rounded to a tenth of a point as they are applied, so that adding
them up again anywhere (the view does) gives exactly these ratings.
"""

from __future__ import annotations

import exuvia
import pandas as pd

START = 1500.0
CONTINENTAL = {
    "UEFA Euro",
    "Copa América",
    "African Cup of Nations",
    "AFC Asian Cup",
    "Gold Cup",
    "CONCACAF Championship",
    "Oceania Nations Cup",
    "Confederations Cup",
}
LEAGUES = {"UEFA Nations League", "CONCACAF Nations League"}


def weight(tournament: str) -> int:
    """How much a match counts."""
    if tournament == "FIFA World Cup":
        return 60
    if tournament in CONTINENTAL:
        return 50
    if tournament.endswith("qualification") or tournament in LEAGUES:
        return 40
    return 20 if tournament == "Friendly" else 30


def margin(goals: int) -> float:
    """How much a winning margin adds."""
    return 1.0 if goals < 2 else 1.5 if goals == 2 else (11 + goals) / 8


@exuvia.node(key=["match_id"], params=["home_advantage"])
def ratings(matches: pd.DataFrame) -> pd.DataFrame:
    home_advantage = float(exuvia.param("home_advantage", 100))
    now: dict[str, float] = {}
    played: dict[str, int] = {}
    rows = []
    for m in matches.sort_values("match_id").itertuples(index=False):
        home, away = now.get(m.home_team, START), now.get(m.away_team, START)
        edge = home - away + (0.0 if m.neutral else home_advantage)
        expected = 1 / (1 + 10 ** (-edge / 400))
        goals = m.home_score - m.away_score
        # A shootout settles who goes through, not who was better: it counts as a draw.
        result = 1.0 if goals > 0 else 0.0 if goals < 0 else 0.5
        swing = round(weight(m.tournament) * margin(abs(goals)) * (result - expected), 1)
        now[m.home_team], now[m.away_team] = round(home + swing, 1), round(away - swing, 1)
        played[m.home_team] = played.get(m.home_team, 0) + 1
        played[m.away_team] = played.get(m.away_team, 0) + 1
        rows.append(
            {
                "match_id": m.match_id,
                "match_date": m.match_date,
                "home_team": m.home_team,
                "away_team": m.away_team,
                "home_before": home,
                "away_before": away,
                "home_expected": round(expected, 4),
                "swing": swing,
                "home_after": now[m.home_team],
                "away_after": now[m.away_team],
                "home_played": played[m.home_team],
                "away_played": played[m.away_team],
            }
        )
    return pd.DataFrame(rows)
