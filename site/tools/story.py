"""The data behind the home page's story (src/components/Story.astro).

    uv run python site/tools/story.py [the date of the last run it tells of, 2026-07-20]

Runs the soccer example's own nodes (examples/world_soccer/nodes), as they are
in this checkout, on today's results, once for every home advantage the page's
slider has, and writes src/assets/story.json:

    teams     every team that has been number one, most days first
    reigns    each spell at number one: [team, since, until], in days since 1970
    slider    home advantage -> days at number one, one number per team
    runs      what the weekly run left on each Monday of the 2026 World Cup.
              A node's output on a day depends on nothing later, so each is the
              same table cut off at the Sunday before.

The story is about one question the built-in agent was really asked on that
project. Its file, src/assets/number_one_days.sql, is as the agent wrote it.
"""

from __future__ import annotations

import datetime as dt
import importlib.util
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import duckdb
import exuvia
import pandas as pd

SITE = Path(__file__).resolve().parent.parent
NODES = SITE.parent / "examples" / "world_soccer" / "nodes"
SOURCE = "https://raw.githubusercontent.com/martj42/international_results/master/results.csv"
HOME_ADVANTAGE = range(0, 201, 25)
DEFAULT = 100
LAST_RUN = dt.date.fromisoformat(sys.argv[1]) if len(sys.argv) > 1 else dt.date(2026, 7, 20)
RUNS = 7
EPOCH = pd.Timestamp("1970-01-01")


def node(name: str):
    spec = importlib.util.spec_from_file_location(name, NODES / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return getattr(module, name)


def matches() -> pd.DataFrame:
    """What matches.sql gives, but for the shootouts, which the ratings do not read."""
    return duckdb.sql(f"""
        select cast(row_number() over (order by date, home_team, away_team, city, home_score) as integer) as match_id, *
        from (
            select cast(date as date) as date, home_team, away_team, try_cast(home_score as integer) as home_score,
                   try_cast(away_score as integer) as away_score, tournament, city, cast(neutral as boolean) as neutral
            from read_csv('{SOURCE}', header = true)
        ) where home_score is not null and away_score is not null
        order by match_id
    """).df().rename(columns={"date": "match_date"})


def reigns(played: pd.DataFrame, home_advantage: int) -> pd.DataFrame:
    exuvia.param = lambda name, default=None: home_advantage if name == "home_advantage" else default
    return node("number_one")(node("ratings")(played))


def day(value) -> int:
    return (pd.Timestamp(value) - EPOCH).days


def main() -> None:
    played = matches()
    with ProcessPoolExecutor() as pool:
        tables = dict(zip(HOME_ADVANTAGE, pool.map(reigns, [played] * len(HOME_ADVANTAGE), HOME_ADVANTAGE), strict=True))
    default = tables[DEFAULT]
    totals = {advantage: table.groupby("team")["days"].sum() for advantage, table in tables.items()}
    teams = list(totals[DEFAULT].sort_values(ascending=False).index)
    teams += sorted({team for total in totals.values() for team in total.index} - set(teams))
    spells = [[teams.index(r.team), day(r.since), day(r.until)] for r in default.itertuples()]
    days = pd.to_datetime(played["match_date"])
    runs = []
    for back in reversed(range(RUNS)):
        monday = LAST_RUN - dt.timedelta(weeks=back)
        known = days[days < pd.Timestamp(monday)]
        last = day(known.max())
        cut = [[team, since, min(until, last)] for team, since, until in spells if since <= last]
        total = [sum(until - since for t, since, until in cut if t == i) for i in range(len(teams))]
        runs.append({"day": day(monday), "matches": len(known), "leader": cut[-1][0], "days": total})
    story = {
        "teams": teams,
        "matches": len(played),
        "reigns": spells,
        "slider": {str(advantage): [int(total.get(team, 0)) for team in teams] for advantage, total in totals.items()},
        "runs": runs,
    }
    out = SITE / "src" / "assets" / "story.json"
    out.write_text(json.dumps(story, separators=(",", ":"), ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {out.relative_to(SITE)}, {out.stat().st_size} bytes")
    for advantage, total in totals.items():
        print(advantage, ", ".join(f"{team} {n:,}" for team, n in total.sort_values(ascending=False).head(6).items()))
    for run in runs:
        print(EPOCH.date() + dt.timedelta(days=run["day"]), run["matches"], teams[run["leader"]], run["days"][:8])


if __name__ == "__main__":
    main()
