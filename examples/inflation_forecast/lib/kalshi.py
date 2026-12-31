"""Kalshi's public market data. No key, and only GET."""

from __future__ import annotations

import random
import time

import httpx

ROOT = "https://external-api-read.kalshi.com/trade-api/v2"
# Kalshi limits requests without a key by IP address, which a cloud's machines share, so be patient.
PATIENCE = 180


def get(path: str, **query) -> dict:
    give_up, longest = time.monotonic() + PATIENCE, 1.0
    while True:
        r = httpx.get(ROOT + path, params=query, timeout=30)
        if (r.status_code != 429 and r.status_code < 500) or time.monotonic() > give_up:
            break
        time.sleep(float(r.headers.get("retry-after") or random.uniform(0.3, longest)))
        longest = min(longest * 1.5, 6)
    if r.is_error:
        raise RuntimeError(f"Kalshi answered {r.status_code} to GET {path}: {r.text[:300]}")
    return r.json()


def markets(series: str) -> list[dict]:
    """Every market of a series. Those settled over a month ago are in a separate archive."""
    rows = []
    for path in ("/historical/markets", "/markets"):
        cursor = None
        while True:
            page = get(path, series_ticker=series, limit=1000, **({"cursor": cursor} if cursor else {}))
            rows += [{**m, "archived": path.startswith("/historical")} for m in page.get("markets") or []]
            if not page.get("cursor") or page["cursor"] == cursor:
                break
            cursor = page["cursor"]
    return rows


def candles(series: str, ticker: str, archived: bool, start: int, end: int) -> list[dict]:
    """A market's bid, ask and last price, hour by hour. Hours in which nothing changed are left out."""
    path = f"/historical/markets/{ticker}/candlesticks" if archived else f"/series/{series}/markets/{ticker}/candlesticks"
    return get(path, start_ts=start, end_ts=end, period_interval=60).get("candlesticks") or []
