"""Kalshi's inflation markets for the months the banks forecast: "above 0.2%", "above 0.3%" and so on."""

import exuvia

SERIES = {"KXCPICORE": "core", "KXCPI": "headline"}
MONTHS = "JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split()
# The shutdown moved this report, and Kalshi settled the first set of markets early and opened these.
REOPENED = {("core", "2025-12"): "KXCPICORE-25DECT"}


@exuvia.node(key="ticker")
def kalshi_markets(forecasts):
    import pandas as pd

    from lib import kalshi

    released = dict(zip(forecasts["month"], pd.to_datetime(forecasts["released"]), strict=False))
    rows = []
    for series, measure in SERIES.items():
        # Older events have no KX in front of their name.
        events = {}
        for month in released:
            name = f"-{month[2:4]}{MONTHS[int(month[5:]) - 1]}"
            for event in [REOPENED.get((measure, month))] if (measure, month) in REOPENED else [series + name, series[2:] + name]:
                events[event] = month
        for m in kalshi.markets(series):
            if m["event_ticker"] in events and m["strike_type"] == "greater":
                month = events[m["event_ticker"]]
                rows.append((m["ticker"], series, measure, month, released[month], float(m["floor_strike"]), m["archived"], m["result"]))
    columns = ["ticker", "series", "measure", "month", "released", "above", "archived", "result"]
    return pd.DataFrame(rows, columns=columns).drop_duplicates("ticker", keep="last")
