# Every match since 1872

Every men's international soccer match on record, 154 years of them, rated and drawn on one field. Seven SQL and Python nodes and one React view, with no credentials to set up.

> **Live demo:** **[exuvia.run/demos/world-soccer/](https://exuvia.run/demos/world-soccer/)**, built and refreshed every Monday on GitHub Actions with `exuvia publish-view` and served as static files with no backend ([how it works](https://exuvia.run/docs/deploy-free/)).

## Run it

From a checkout of the `exuvia` repository:

```bash
uvx exuvia run examples/world_soccer
uvx exuvia serve examples/world_soccer
```

Then open [http://127.0.0.1:7420](http://127.0.0.1:7420) and **Views → Every match since 1872**.

| Stage | Node | Kind | What it does |
|---|---|---|---|
| **Public data** | `matches` | SQL | Reads every result and shootout through the project's own catalog (`-- attach: soccer = soccer`), in the order they were played. |
| **Ratings and records** | `ratings` | Python | Both teams' Elo ratings after every match. |
| | `teams` | SQL | Each team's whole record, its rating now and at its best. |
| | `number_one` | Python | Every spell at the top of the ratings. |
| | `world_cup` | SQL | Every World Cup match, who scored, and how likely the result looked beforehand. |
| | `scorelines` | SQL | How often each final score happened, by decade. |
| | `match_pack` | Python | All the matches packed into one small row for the view. |

## The view

`views/every_match` is React and WebGL2 written for the view, with no npm packages, so it also runs in the workbench's sandbox with no network.

- **The field is the chart.** Each stripe of grass is a decade, and the better a team is, the farther up the field it stands. Each match is two dots, one for each team.
- **The story** scrolls from the first match, a 0–0 in Glasgow, by way of the first one without a British team (Newark, New Jersey, 1885) to the 2026 World Cup final a few miles away.
- **Compare teams** puts up to four teams on the field. Point at a line for the match behind it, zoom with the wheel, a pinch or `+` and `−`, and drag or use the arrow keys to move through time. The address keeps the teams (`#teams=Brazil,Argentina`), so a comparison can be linked to.

The numbers in the text come from the data on load, except in the two chapters about one match: the United States and England in 1950, and the 2026 final.

`font.css` is made by `tools/fonts.py` and committed.

## A catalog of its own

The results are not in a bundled catalog. [`catalogs/soccer.json`](catalogs/soccer.json) describes three public CSV files, which is all it takes for them to appear in **Data → Public data** and for any SQL node to attach them:

```sql
-- attach: soccer = soccer
select * from soccer.intl.results
```

## The ratings

They follow the method of the [World Football Elo Ratings](https://en.wikipedia.org/wiki/World_Football_Elo_Ratings): the winner takes points from the loser, more for an unexpected result, a wide margin or a match that matters (60 for a World Cup match, 20 for a friendly). They differ from the published ones, because every team starts at 1500 here.

- Compare teams of the same time with them. Across eras they say less, because the best teams have more matches to gain points in now.
- `winner_expected` is an expected share of the points, in which a draw is half. It is not the chance of a win.
- A match decided on penalties counts as a draw.

Three parameters change how they work: `home_advantage` (100 points), `settled_after` (matches before a team can be number one) and `idle_years` (how long a team can go without a match and stay there).

## The data

[International football results](https://github.com/martj42/international_results), kept by Mart Jürisoo and contributors, in the public domain (CC0). It covers men's full internationals and includes teams outside FIFA. Teams go by their present names, so Germany includes West Germany and Russia the Soviet Union. Volunteers keep it, so the last few weeks can be missing. Scorers are complete for World Cups and partial elsewhere, which is why only `world_cup` uses them.
