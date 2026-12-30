"""The Kalshi connector: signed reads of an account, and nothing but reads."""

import base64
import time

import httpx
import pandas as pd
import pytest
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, padding, rsa

from exuvia.connectors import kalshi
from exuvia.connectors.kalshi import KalshiError

ED = ed25519.Ed25519PrivateKey.generate()
RSA = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def pem(key, fmt=serialization.PrivateFormat.PKCS8):
    return key.private_bytes(serialization.Encoding.PEM, fmt, serialization.NoEncryption()).decode()


def verify(req, key):
    """Kalshi's side: the timestamp, the method and the path without its query."""
    stamp = req.headers["KALSHI-ACCESS-TIMESTAMP"]
    assert abs(int(stamp) - time.time() * 1000) < 30_000 and req.headers["KALSHI-ACCESS-KEY"] == "key-id"
    text, signature = f"{stamp}GET{req.url.path}".encode(), base64.b64decode(req.headers["KALSHI-ACCESS-SIGNATURE"])
    if key is RSA:
        pss = padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=32)
        key.public_key().verify(signature, text, pss, hashes.SHA256())
    else:
        key.public_key().verify(signature, text)


@pytest.fixture
def api(monkeypatch):
    """Answers by path: a list of pages, each served for the cursor before it."""
    pages, seen = {}, []

    def serve(req):
        assert req.method == "GET" and req.url.host == "external-api-read.kalshi.com"
        seen.append(req)
        path = req.url.path.removeprefix("/trade-api/v2")
        answer = pages[path][int(req.url.params.get("cursor") or 0)]
        return answer if isinstance(answer, httpx.Response) else httpx.Response(200, json=answer)

    real = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(serve), **kw))
    monkeypatch.setenv("KALSHI_API_KEY_ID", "key-id")
    monkeypatch.setenv("KALSHI_PRIVATE_KEY", pem(ED))
    return pages, seen


@pytest.mark.parametrize("key,text", [
    (ED, pem(ED)),
    (RSA, pem(RSA)),
    (RSA, pem(RSA, serialization.PrivateFormat.TraditionalOpenSSL)),
    (ED, pem(ED).replace("\n", "\\n")),  # as a .env file keeps it
], ids=["ed25519", "rsa", "rsa-pkcs1", "one-line"])
def test_a_request_is_signed_with_either_kind_of_key(api, monkeypatch, key, text):
    pages, seen = api
    pages["/portfolio/positions"] = [{"market_positions": []}]
    monkeypatch.setenv("KALSHI_PRIVATE_KEY", text)
    assert kalshi.positions().empty
    verify(seen[0], key)
    assert seen[0].url.query  # which the signature leaves out
    with pytest.raises((InvalidSignature, ValueError)):
        verify(seen[0], ED if key is RSA else ed25519.Ed25519PrivateKey.generate())


def test_balance(api):
    api[0]["/portfolio/balance"] = [
        {"balance": 1234, "balance_dollars": "12.3456", "portfolio_value_dollars": "7.0000", "updated_ts": 1798660000},
    ]
    row = kalshi.balance().iloc[0]
    assert (row.balance_dollars, row.portfolio_value_dollars) == (12.3456, 7.0)
    assert row.updated_at == pd.Timestamp(1798660000, unit="s", tz="UTC")


def test_positions_reads_every_page_as_numbers_and_times(api):
    pages, seen = api

    def held(ticker, n):
        return {"ticker": ticker, "position_fp": n, "market_exposure_dollars": "1.50", "last_updated_ts": "2026-12-01T10:00:00.5Z"}

    pages["/portfolio/positions"] = [
        {"market_positions": [held("B", "-3.00")], "cursor": "1"}, {"market_positions": [held("A", "10.25")], "cursor": ""},
    ]
    df = kalshi.positions()
    assert df.ticker.tolist() == ["A", "B"] and df.position_fp.tolist() == [10.25, -3.0]
    assert df.last_updated_ts.iloc[0] == pd.Timestamp("2026-12-01T10:00:00.5Z")
    assert seen[0].url.params["count_filter"] == "position" and len(seen) == 2


def test_fills_joins_the_recent_and_the_old_ones(api):
    pages, seen = api

    def fill(n, day):
        return {"fill_id": n, "ticker": "T", "count_fp": "1.00", "fee_cost": "0.0200", "created_time": f"2026-11-{day}T00:00:00Z"}

    pages["/portfolio/fills"] = [{"fills": [fill("c", 28), fill("b", 25)], "cursor": ""}]
    pages["/historical/fills"] = [{"fills": [fill("b", 25), fill("a", 10)], "cursor": ""}]
    df = kalshi.fills(start="2026-11-01", end="2026-12-01T00:00:00-05:00", ticker="T")
    assert df.fill_id.tolist() == ["a", "b", "c"] and df.fee_cost.sum() == pytest.approx(0.06)
    for req in seen:
        assert req.url.params["min_ts"] == str(int(pd.Timestamp("2026-11-01", tz="UTC").timestamp()))
        assert req.url.params["max_ts"] == str(int(pd.Timestamp("2026-12-01T05:00Z").timestamp()))
        assert req.url.params["ticker"] == "T"


def test_settlements_of_one_market_are_all_kept(api):
    row = {"ticker": "T", "market_result": "yes", "revenue_dollars": "5.00", "settled_time": "2026-12-01T00:00:00Z"}
    api[0]["/portfolio/settlements"] = [{"settlements": [row, row]}]  # one for each subaccount
    assert kalshi.settlements().revenue_dollars.tolist() == [5.0, 5.0]


def test_an_empty_account_has_the_columns(api):
    pages, _ = api
    pages["/portfolio/fills"] = pages["/historical/fills"] = [{"fills": [], "cursor": ""}]
    pages["/portfolio/settlements"] = [{"settlements": None}]
    assert {"ticker", "count_fp", "created_time"} <= set(kalshi.fills().columns)
    df = kalshi.settlements()
    assert df.empty and str(df.settled_time.dtype).endswith("UTC]") and df.revenue_dollars.dtype == "float64"


def test_market_data_needs_no_key(api, monkeypatch):
    pages, seen = api
    pages["/markets"] = [{"markets": [], "cursor": ""}]
    monkeypatch.delenv("KALSHI_API_KEY_ID")
    monkeypatch.delenv("KALSHI_PRIVATE_KEY")
    assert kalshi.get("/markets", status="open") == {"markets": [], "cursor": ""}
    assert "KALSHI-ACCESS-KEY" not in seen[0].headers
    with pytest.raises(KalshiError, match="Set KALSHI_API_KEY_ID"):
        kalshi.positions()
    for path in ("markets", "/markets?limit=1", "/markets#x"):
        with pytest.raises(ValueError):
            kalshi.get(path)


@pytest.mark.parametrize("text", ["not a key", pem(ED)[:60], pem(ec.generate_private_key(ec.SECP256R1()))], ids=["text", "cut-off", "another-kind"])
def test_a_bad_key_is_named_and_never_shown(api, monkeypatch, text):
    monkeypatch.setenv("KALSHI_PRIVATE_KEY", text)
    with pytest.raises(KalshiError, match="KALSHI_PRIVATE_KEY is not a private key") as e:
        kalshi.balance()
    assert text not in str(e.value) and e.value.__cause__ is None


def test_errors_say_what_to_do(api):
    pages, _ = api
    pages["/portfolio/balance"] = [httpx.Response(401, json={"error": {"code": "header_timestamp_expired"}})]
    with pytest.raises(KalshiError, match=r"HTTP 401 \(header_timestamp_expired\).*clock"):
        kalshi.balance()
    pages["/portfolio/positions"] = [httpx.Response(403, text="no")]
    with pytest.raises(KalshiError, match="read scope"):
        kalshi.positions()
    pages["/portfolio/positions"] = [{"market_positions": [], "cursor": "0"}]
    with pytest.raises(KalshiError, match="repeated"):
        kalshi.positions()
    pages["/portfolio/positions"] = [{"market_positions": "x"}]
    with pytest.raises(KalshiError, match="Invalid"):
        kalshi.positions()
