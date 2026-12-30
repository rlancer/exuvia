"""Each market's bid and ask on the hour, for the last 36 hours before it closed. Public, no key."""

import exuvia

HOURS = 36


def batches(markets):
    """Markets that closed close together, in requests Kalshi takes: 100 tickers and 10,000 hours of prices at most."""
    batch, start = [], None
    for m in markets.sort_values("close_time").itertuples():
        close = int(m.close_time.timestamp())
        start = close if start is None else start
        hours = (close - start) // 3600 + HOURS + 2
        if batch and (len(batch) == 100 or hours * (len(batch) + 1) > 10_000):
            yield batch
            batch, start = [], close
        batch.append((m.ticker, close))
    if batch:
        yield batch


@exuvia.node(key=["ticker", "hours_left"], timeout=900)
def prices(settled_markets):
    import pandas as pd

    from lib import kalshi

    rows = []
    todo = list(batches(settled_markets))
    for i, batch in enumerate(todo):
        closes = dict(batch)
        found = kalshi.get(
            "/markets/candlesticks",
            market_tickers=",".join(closes),
            start_ts=min(closes.values()) - (HOURS + 1) * 3600,
            end_ts=max(closes.values()),
            period_interval=60,
        )
        for market in found["markets"]:
            ticker = market["market_ticker"]
            for c in market["candlesticks"]:
                hours_left = round((closes[ticker] - c["end_period_ts"]) / 3600)
                bid, ask = c["yes_bid"].get("close_dollars"), c["yes_ask"].get("close_dollars")
                if 1 <= hours_left <= HOURS and bid is not None and ask is not None:
                    rows.append((ticker, hours_left, float(bid), float(ask), float(c["volume_fp"])))
        exuvia.progress(i + 1, len(todo), unit="requests")
    return pd.DataFrame(rows, columns=["ticker", "hours_left", "bid", "ask", "volume"])
