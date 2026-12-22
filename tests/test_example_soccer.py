"""examples/world_soccer: the project loads, and its ratings do what the page says they do."""

from __future__ import annotations

import asyncio
import base64
import json
import shutil
from pathlib import Path

import numpy as np
from fastapi.testclient import TestClient

from exuvia.server import create_app
from exuvia.workspace import Workspace

EXAMPLE = Path(__file__).resolve().parent.parent / "examples" / "world_soccer"
# Six matches in place of the public record, so that the test needs no network.
MATCHES = """-- key: match_id
select * from (values
    (1, date '1900-01-01', 1900, 'A', 'B', 0, 0, 'Friendly', 'X', 'X', true, null),
    (2, date '1900-02-01', 1900, 'A', 'B', 3, 0, 'Friendly', 'X', 'X', true, null),
    (3, date '1900-03-01', 1900, 'B', 'C', 1, 0, 'FIFA World Cup', 'X', 'X', true, null),
    (4, date '1900-04-01', 1900, 'C', 'A', 2, 1, 'FIFA World Cup', 'X', 'X', false, null),
    (5, date '1900-05-01', 1900, 'B', 'A', 1, 1, 'Friendly', 'X', 'X', true, 'A'),
    (6, date '1910-05-01', 1910, 'B', 'C', 2, 0, 'Friendly', 'X', 'X', true, null)
) t(match_id, match_date, year, home_team, away_team, home_score, away_score, tournament, city, country, neutral, shootout_winner)
"""


def test_project_structure():
    with TestClient(create_app(EXAMPLE)) as client:
        project = client.get("/api/project").json()
        assert {n["name"] for n in project["nodes"]} == {"matches", "ratings", "teams", "number_one", "world_cup", "scorelines", "match_pack"}
        view = next(v for v in project["views"] if v["name"] == "every_match")
        assert view["parse_error"] is None
        assert set(view["reads"]) == {"match_pack", "teams", "number_one", "world_cup"}
        # An invalid manifest is skipped without a word (#669), so ask for it by name.
        catalog = client.get("/api/catalogs/soccer").json()
        assert {t["name"] for t in catalog["tables"]} == {"results", "shootouts", "goalscorers"}


def test_ratings_and_what_is_built_on_them(tmp_path):
    root = tmp_path / "world_soccer"
    shutil.copytree(EXAMPLE, root, ignore=shutil.ignore_patterns(".exuvia", "dist"))
    (root / "nodes" / "matches.sql").write_text(MATCHES, encoding="utf-8")
    (root / "nodes" / "world_cup.sql").unlink()  # reads the scorers from the network

    config = json.loads((root / "exuvia.json").read_text(encoding="utf-8"))
    config["params"]["settled_after"]["default"] = 1
    (root / "exuvia.json").write_text(json.dumps(config), encoding="utf-8")

    async def run():
        ws = Workspace(root)
        try:
            ws.bus.bind(asyncio.get_running_loop())
            await ws.run(["number_one", "match_pack", "scorelines"])
        finally:
            ws.store.close()

    asyncio.run(run())
    with TestClient(create_app(root)) as client:

        def table(sql: str) -> list[dict]:
            found = client.post("/api/query", json={"sql": sql}).json()
            return [dict(zip([c["name"] for c in found["columns"]], r, strict=True)) for r in found["rows"]]

        out = {
            "ratings": table("select * from ratings order by match_id"),
            "teams": table("select * from teams order by team"),
            "number_one": table("select team, since::varchar as since, until::varchar as until from number_one order by since"),
            "match_pack": table("select * from match_pack"),
        }
    ratings = {r["match_id"]: r for r in out["ratings"]}
    # An even match on neutral ground that ends level moves nobody.
    assert ratings[1]["home_expected"] == 0.5 and ratings[1]["swing"] == 0
    # A friendly won by three: 20 points, times 1.75 for the margin, times half of them unexpected.
    assert ratings[2]["swing"] == 17.5 and ratings[2]["home_after"] == 1517.5 and ratings[2]["away_after"] == 1482.5
    # At home, C was the favorite although A was rated higher.
    assert ratings[4]["home_expected"] > 0.5
    # Going through on penalties is a draw: the lower side gains, whoever won the shootout.
    assert (ratings[5]["swing"] > 0) == (ratings[5]["home_before"] < ratings[5]["away_before"])

    teams = {t["team"]: t for t in out["teams"]}
    assert (teams["A"]["played"], teams["A"]["won"], teams["A"]["drawn"], teams["A"]["lost"]) == (4, 1, 2, 1)
    # What one side wins the other loses, so three teams still average 1500.
    assert round(sum(t["rating"] for t in teams.values()), 1) == 4500.0

    reigns = out["number_one"]
    assert all(a["until"] == b["since"] and a["team"] != b["team"] for a, b in zip(reigns, reigns[1:], strict=False))
    # Ten years without a match, and A is no longer in the running.
    assert reigns[-1]["team"] != "A"

    # The view adds the packed swings up: they have to come to the same ratings.
    (pack,) = out["match_pack"]
    column = lambda name, dtype: np.frombuffer(base64.b64decode(pack[name]), dtype)  # noqa: E731
    names = sorted(teams)
    now = dict.fromkeys(names, 15000)
    for home, away, swing in zip(column("home", "<u2"), column("away", "<u2"), column("swing", "<i2"), strict=True):
        now[names[home]] += int(swing)
        now[names[away]] -= int(swing)
    assert {t: v / 10 for t, v in now.items()} == {t: round(r["rating"], 1) for t, r in teams.items()}
    assert column("flags", "u1")[4] == 1 + 2 * 2  # neutral ground, and the away team won the shootout
