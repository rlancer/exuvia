"""Tickers whose latest 20-day vol is above 40%, posted to the timeline.

Each run that finds one posts a line per ticker with the Volatility board
under it, pinned to that day's data; a calm day posts nothing. It reads
every node the board reads, so it runs after them and the board it posts
is the day's whole board."""
import exuvia


@exuvia.node(schedule="30 18 * * 1-5")
def vol_alerts(rolling_vol, universe, sector_summary):
    latest = rolling_vol[rolling_vol.date == rolling_vol.date.max()].merge(universe, on="ticker")
    high = latest[latest.vol_20d > 0.40].sort_values("vol_20d", ascending=False)
    if len(high):
        day = latest.date.max().date().isoformat()
        lines = "\n".join(f"- `{r.ticker}` ({r.sector}): {r.vol_20d:.1%}" for r in high.itertuples())
        noun = "ticker is" if len(high) == 1 else "tickers are"
        top = sector_summary.sort_values("avg_vol", ascending=False).iloc[0]
        exuvia.post(
            f"**{len(high)} {noun}** above 40% annualized vol on {day}:\n\n{lines}\n\n"
            f"{top.sector} is the most volatile sector, at {top.avg_vol:.1%} on average.",
            view="vol_board",
        )
    return high[["date", "ticker", "sector", "vol_20d"]].reset_index(drop=True)
