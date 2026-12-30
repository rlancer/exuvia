"""Every market of the chosen series that settled in recent weeks, and how it came out. Public, no key."""

import exuvia


@exuvia.node(params=["series"], key="ticker", schedule="17 10 * * *")
def settled_markets():
    import pandas as pd

    from lib import kalshi

    names = [s.strip().upper() for s in exuvia.param("series").split(",") if s.strip()]
    rows = []
    for name in dict.fromkeys(names):
        rows += [{**m, "series": name} for m in kalshi.pages("/markets", "markets", series_ticker=name, status="settled", limit=1000)]
    # A market can also settle at a value in between, which is neither yes nor no.
    rows = [m for m in rows if m["result"] in ("yes", "no")]
    if not rows:
        raise ValueError(f"No market of {', '.join(names)} settled in recent weeks. Check the series tickers on kalshi.com.")
    return pd.DataFrame(
        {
            "ticker": [m["ticker"] for m in rows],
            "event": [m["event_ticker"] for m in rows],
            "series": [m["series"] for m in rows],
            "title": [m["title"] for m in rows],
            "close_time": pd.to_datetime([m["close_time"] for m in rows], utc=True, format="ISO8601"),
            "happened": [m["result"] == "yes" for m in rows],
            "volume": [float(m["volume_fp"]) for m in rows],
        }
    )
