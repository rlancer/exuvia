"""Daily closes and opens through yesterday. Refresh the adjusted series together."""

import exuvia


@exuvia.node(params=["symbol"], key="timestamp", schedule="0 6 * * *")
def prices():
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo

    from exuvia.connectors import alpaca

    symbol = exuvia.param("symbol").strip().upper()
    crypto = "/" in symbol
    zone = ZoneInfo("UTC" if crypto else "America/New_York")
    yesterday = datetime.now(zone).date() - timedelta(days=1)
    fetch = alpaca.crypto_bars if crypto else alpaca.stock_bars
    bars = fetch(symbol, start="2023-01-01" if crypto else "2016-01-01", end=yesterday.isoformat())
    if bars.empty:
        raise ValueError(f"No daily bars for {symbol}. Check the symbol and data access.")
    return bars
