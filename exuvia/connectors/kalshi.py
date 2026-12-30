"""A Kalshi account's balance, positions, fills and settlements for Python nodes. No trading.

Signs each request with an API key: ``KALSHI_API_KEY_ID`` and
``KALSHI_PRIVATE_KEY`` (the PEM Kalshi shows once, Ed25519 or RSA). Only GET,
and only to Kalshi's read host, which takes no orders.
"""

from __future__ import annotations

import base64
import os
import time
from typing import Any

import httpx
import pandas as pd

from exuvia.nethttp import client_options

_HOST = "https://external-api-read.kalshi.com"
_PREFIX = "/trade-api/v2"
_TIMES = ("created_time", "settled_time", "last_updated_ts")


class KalshiError(RuntimeError):
    """A Kalshi request failed or returned something unusable."""


def get(path: str, **params: Any) -> dict[str, Any]:
    """One GET of Kalshi's API, as it answers: ``get("/markets", status="open", limit=100)``.

    ``path`` is what https://docs.kalshi.com/api-reference names, without the
    ``/trade-api/v2``. Market data needs no key; with one set, it is signed too.
    """
    with _client() as client:
        return _get(client, _key(required=False), path, params)


def balance() -> pd.DataFrame:
    """The account's cash and the value of its positions, in dollars: one row."""
    with _client() as client:
        answer = _get(client, _key(), "/portfolio/balance", {})
    try:
        row = {name: float(answer[name]) for name in ("balance_dollars", "portfolio_value_dollars")}
        return pd.DataFrame([{**row, "updated_at": pd.Timestamp(answer["updated_ts"], unit="s", tz="UTC")}])
    except (KeyError, TypeError, ValueError):
        raise KalshiError("Invalid Kalshi balance response.") from None


def positions() -> pd.DataFrame:
    """The markets the account holds, not yet settled: ``position_fp`` contracts, negative for NO."""
    return _table(["/portfolio/positions"], "market_positions", {"count_filter": "position"}, sort="ticker")


def fills(*, start: str | None = None, end: str | None = None, ticker: str | None = None) -> pd.DataFrame:
    """The account's trades, oldest first, with the old ones Kalshi keeps apart.

    ``start`` and ``end`` are ISO dates or timestamps, UTC unless they say otherwise.
    """
    return _table(
        ["/portfolio/fills", "/historical/fills"], "fills", _between(start, end, ticker), sort="created_time",
        unique="fill_id",
    )


def settlements(*, start: str | None = None, end: str | None = None, ticker: str | None = None) -> pd.DataFrame:
    """How the account's markets settled, oldest first: result, cost, revenue and fee.

    Only recent ones: Kalshi moves old settlements out of this list. Their
    positions are at ``get("/historical/positions")``.
    """
    return _table(["/portfolio/settlements"], "settlements", _between(start, end, ticker), sort="settled_time")


def _between(start: str | None, end: str | None, ticker: str | None) -> dict[str, Any]:
    out: dict[str, Any] = {"ticker": ticker} if ticker else {}
    for name, value in (("min_ts", start), ("max_ts", end)):
        if value:
            at = pd.Timestamp(value)
            out[name] = int((at.tz_localize("UTC") if at.tzinfo is None else at).timestamp())
    return out


def _client() -> httpx.Client:
    return httpx.Client(timeout=30, **client_options(_HOST))


def _key(required: bool = True) -> tuple[str, Any] | None:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey

    key_id, pem = (os.environ.get(name, "").strip() for name in ("KALSHI_API_KEY_ID", "KALSHI_PRIVATE_KEY"))
    if not key_id and not pem and not required:
        return None
    if not key_id or not pem:
        raise KalshiError("Set KALSHI_API_KEY_ID and KALSHI_PRIVATE_KEY in the project's Environment (Settings).")
    try:
        # A .env file or a one-line field keeps the line breaks as \\n.
        private = serialization.load_pem_private_key(pem.replace("\\n", "\n").encode(), password=None)
    except (TypeError, ValueError):
        private = None
    if not isinstance(private, (Ed25519PrivateKey, RSAPrivateKey)):
        raise KalshiError(
            "KALSHI_PRIVATE_KEY is not a private key: paste all of Kalshi's file, with its BEGIN and END lines."
        )
    return key_id, private


def _sign(private: Any, text: str) -> str:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding
    from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey

    if isinstance(private, RSAPrivateKey):
        pss = padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=padding.PSS.DIGEST_LENGTH)
        signature = private.sign(text.encode(), pss, hashes.SHA256())
    else:
        signature = private.sign(text.encode())
    return base64.b64encode(signature).decode()


def _get(client: httpx.Client, key: tuple[str, Any] | None, path: str, params: dict[str, Any]) -> dict[str, Any]:
    if not path.startswith("/") or "?" in path or "#" in path:
        raise ValueError('path starts with "/" and has no query: pass parameters by name.')
    request = client.build_request("GET", _HOST + _PREFIX + path, params=params)
    if key is not None:
        now = str(int(time.time() * 1000))
        request.headers.update({
            "KALSHI-ACCESS-KEY": key[0],
            "KALSHI-ACCESS-TIMESTAMP": now,
            "KALSHI-ACCESS-SIGNATURE": _sign(key[1], f"{now}GET{request.url.raw_path.decode().partition('?')[0]}"),
        })
    try:
        response = client.send(request)
    except httpx.RequestError as exc:
        raise KalshiError(f"Could not reach Kalshi ({type(exc).__name__}).") from None
    if not response.is_success:
        hint = {
            401: "Check KALSHI_API_KEY_ID and KALSHI_PRIVATE_KEY, and that this machine's clock is right.",
            403: "The key may not read this: it needs the read scope.",
            404: "Check the path and the ticker.",
            429: "Rate limit reached. Retry later.",
        }.get(response.status_code, "Try again later.")
        raise KalshiError(f"Kalshi HTTP {response.status_code}{_code(response)}. {hint}")
    try:
        answer = response.json()
    except ValueError:
        answer = None
    if not isinstance(answer, dict):
        raise KalshiError("Invalid Kalshi response.")
    return answer


def _code(response: httpx.Response) -> str:
    """Kalshi's own name for what went wrong, such as `` (header_timestamp_expired)``."""
    try:
        return f" ({response.json()['error']['code']})"
    except (KeyError, TypeError, ValueError):
        return ""


def _table(paths: list[str], field: str, params: dict[str, Any], *, sort: str, unique: str = "") -> pd.DataFrame:
    """Every page of a list, from each of ``paths`` in turn. A row can be in two of them: ``unique`` tells."""
    key = _key()
    rows: list[dict[str, Any]] = []
    with _client() as client:
        for path in paths:
            cursor, seen = "", set()
            while True:
                answer = _get(client, key, path, {**params, "limit": 1000, **({"cursor": cursor} if cursor else {})})
                page, cursor = answer.get(field), answer.get("cursor") or ""
                if not (page is None or isinstance(page, list)) or not isinstance(cursor, str):
                    raise KalshiError(f"Invalid Kalshi {field} response.")
                rows += page or []
                if not cursor:
                    break
                if cursor in seen:
                    raise KalshiError("Kalshi returned a repeated page cursor.")
                seen.add(cursor)
    frame = pd.DataFrame(rows, columns=None if rows else _EMPTY[field])
    try:
        for name in frame.columns:
            if name in _TIMES:
                frame[name] = pd.to_datetime(frame[name], utc=True, format="ISO8601")
            elif name.endswith(("_dollars", "_fp")) or name == "fee_cost":
                frame[name] = pd.to_numeric(frame[name]).astype("float64")
        if unique:
            frame = frame.drop_duplicates(unique)
        return frame.sort_values(sort, kind="stable", ignore_index=True)
    except (KeyError, TypeError, ValueError):
        raise KalshiError(f"Invalid Kalshi {field} response.") from None


# The columns of a table with no rows, so that what reads it still finds them.
_EMPTY = {
    "market_positions": [
        "ticker", "position_fp", "market_exposure_dollars", "total_traded_dollars", "realized_pnl_dollars",
        "fees_paid_dollars", "last_updated_ts",
    ],
    "fills": [
        "fill_id", "order_id", "ticker", "outcome_side", "book_side", "count_fp", "yes_price_dollars", "no_price_dollars",
        "is_taker", "fee_cost", "created_time",
    ],
    "settlements": [
        "ticker", "event_ticker", "market_result", "yes_count_fp", "yes_total_cost_dollars", "no_count_fp",
        "no_total_cost_dollars", "revenue_dollars", "value_dollars", "fee_cost", "settled_time",
    ],
}
