"""Historical Alpaca bars for Python nodes. No trading endpoints."""

from __future__ import annotations

import os
from collections.abc import Sequence

import httpx
import pandas as pd

from exuvia.nethttp import client_options

_BASE = "https://data.alpaca.markets"
_FIELDS = {
    "o": "open",
    "h": "high",
    "l": "low",
    "c": "close",
    "v": "volume",
    "n": "trade_count",
    "vw": "vwap",
}


class AlpacaError(RuntimeError):
    """An Alpaca request failed or returned unusable market data."""


def stock_bars(
    symbols: str | Sequence[str],
    *,
    start: str,
    end: str,
    timeframe: str = "1Day",
    feed: str = "sip",
    adjustment: str = "all",
) -> pd.DataFrame:
    """Fetch US equity bars, adjusted for splits, dividends and spin-offs by default.

    Both bounds are inclusive ISO dates or RFC 3339 timestamps. For Basic SIP
    access, end at least 15 minutes in the past. Use completed days for daily bars.
    """
    token = os.environ.get("ALPACA_ACCESS_TOKEN", "").strip()
    if not token:
        raise AlpacaError(
            "Connect Alpaca Market Data in Data → Connections & OAuth or set ALPACA_ACCESS_TOKEN."
        )
    return _bars(
        "/v2/stocks/bars",
        symbols,
        token,
        start=start,
        end=end,
        timeframe=timeframe,
        feed=feed,
        adjustment=adjustment,
    )


def crypto_bars(
    symbols: str | Sequence[str],
    *,
    start: str,
    end: str,
    timeframe: str = "1Day",
) -> pd.DataFrame:
    """Fetch public US crypto bars (e.g. BTC/USD) over an inclusive interval."""
    return _bars("/v1beta3/crypto/us/bars", symbols, None, start=start, end=end, timeframe=timeframe)


def _bars(path: str, symbols: str | Sequence[str], token: str | None, **params: str) -> pd.DataFrame:
    names = [s.strip().upper() for s in ([symbols] if isinstance(symbols, str) else symbols)]
    if not names or any(not s or "," in s for s in names):
        raise ValueError("Provide one symbol or a list of individual symbols.")
    if not params["start"] or not params["end"]:
        raise ValueError("Both start and end are required.")
    params.update(symbols=",".join(dict.fromkeys(names)), limit="10000")
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    url = _BASE + path
    seen: set[str] = set()
    rows = []
    with httpx.Client(timeout=30, headers=headers, **client_options(url)) as client:
        while True:
            try:
                response = client.get(url, params=params)
            except httpx.RequestError as exc:
                raise AlpacaError(f"Could not fetch Alpaca bars ({type(exc).__name__}).") from None
            if not response.is_success:
                hint = {
                    401: "Reconnect Alpaca with the data scope.",
                    403: "Check your data subscription. Basic SIP queries must end at least 15 minutes ago.",
                    429: "Rate limit reached. Retry later or request a smaller interval.",
                }.get(response.status_code, "Check the symbols, timeframe and date range.")
                raise AlpacaError(f"Alpaca HTTP {response.status_code}. {hint}")
            try:
                page = response.json()
                bars = page["bars"]
                if bars is not None and not isinstance(bars, dict):
                    raise ValueError
                for symbol, records in (bars or {}).items():
                    for bar in records:
                        rows.append((symbol, bar["t"], *(bar[k] for k in _FIELDS)))
                cursor = page.get("next_page_token")
                if cursor is not None and not isinstance(cursor, str):
                    raise ValueError
            except (KeyError, TypeError, ValueError):
                raise AlpacaError("Invalid Alpaca bars response.") from None
            if not cursor:
                break
            if cursor in seen:
                raise AlpacaError("Alpaca returned a repeated page token.")
            seen.add(cursor)
            params["page_token"] = cursor

    frame = pd.DataFrame(rows, columns=["symbol", "timestamp", *_FIELDS.values()])
    frame["timestamp"] = pd.to_datetime(frame["timestamp"], utc=True, format="ISO8601", errors="coerce")
    if frame["timestamp"].isna().any() or frame.duplicated(["symbol", "timestamp"]).any():
        raise AlpacaError("Invalid or duplicate Alpaca bar timestamps.")
    return frame.sort_values(["symbol", "timestamp"], ignore_index=True)
