"""Each market's chance at 8pm New York time the evening before the report."""

import exuvia

DAYS_BACK = 10


def number(value):
    return None if value in (None, "") else float(value)


def chance(candles):
    """Halfway between bid and ask when they are within 20 cents. Else the last trade, held between them."""
    last = candles[-1]
    price = None
    for c in reversed(candles):
        p = c.get("price") or {}
        price = next((number(p[k]) for k in ("close_dollars", "close", "previous_dollars", "previous") if number(p.get(k)) is not None), None)
        if price is not None:
            break
    bid, ask = (number((last.get(side) or {}).get("close_dollars", (last.get(side) or {}).get("close"))) for side in ("yes_bid", "yes_ask"))
    if bid is None or ask is None or bid >= ask:
        return price
    if ask - bid <= 0.20 or price is None:
        return (bid + ask) / 2
    return min(max(price, bid), ask)


@exuvia.node(key="ticker", timeout=1800)
def kalshi_prices(kalshi_markets):
    import pandas as pd

    from lib import kalshi

    rows = []
    for i, m in enumerate(kalshi_markets.itertuples()):
        evening = pd.Timestamp(m.released).tz_localize(None).tz_localize("America/New_York") - pd.Timedelta(days=1) + pd.Timedelta(hours=20)
        end = int(evening.timestamp())
        found = kalshi.candles(m.series, m.ticker, m.archived, end - DAYS_BACK * 86400, end)
        found = [c for c in found if c["end_period_ts"] <= end]
        p = chance(found) if found else None
        if p is not None:
            rows.append((m.ticker, m.measure, m.month, m.above, p))
        exuvia.progress(i + 1, len(kalshi_markets), unit="markets")
    return pd.DataFrame(rows, columns=["ticker", "measure", "month", "above", "chance"])
