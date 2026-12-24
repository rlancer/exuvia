"""Alpaca Connect, historical bars and the example's next-open accounting."""

from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
import pandas as pd
import pytest

import exuvia
from examples.alpaca.nodes.backtest import backtest
from examples.alpaca.nodes.performance_summary import performance_summary
from exuvia.connectors import alpaca
from exuvia.view_bundle import bundle_view_sources
from tests.test_integrations import ALICE, _make_hub


def test_alpaca_project_oauth(tmp_path, monkeypatch):
    _, client = _make_hub(tmp_path, monkeypatch)
    callback = "https://hub.example.test/api/integrations/alpaca/callback"

    def exchange(req):
        assert str(req.url) == "https://api.alpaca.markets/oauth/token"
        assert parse_qs(req.content.decode()) == {
            "grant_type": ["authorization_code"],
            "client_id": ["client"],
            "client_secret": ["secret"],
            "code": ["code"],
            "redirect_uri": [callback],
        }
        return httpx.Response(
            200, json={"access_token": "private-token", "token_type": "bearer", "scope": "data"}
        )

    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(exchange)))
    with client:
        assert client.post("/api/projects", headers=ALICE, json={"id": "p1", "name": "P1"}).is_success
        result = client.post(
            "/api/admin/integrations/install",
            headers=ALICE,
            json={
                "plugin": "alpaca",
                "client_id": "client",
                "client_secret": "secret",
            },
        )
        assert result.is_success, result.text
        url = client.post("/api/projects/p1/integrations/alpaca/start", headers=ALICE).json()["url"]
        assert url.startswith("https://app.alpaca.markets/oauth/authorize?")
        query = parse_qs(urlsplit(url).query)
        assert query["scope"] == ["data"]
        assert query["redirect_uri"] == [callback]
        assert "code_challenge" not in query
        cb = client.get(
            "/api/integrations/alpaca/callback",
            headers=ALICE,
            params={"code": "code", "state": query["state"][0]},
        )
        assert "Connected Alpaca" in cb.text
        listing = client.get("/api/projects/p1/integrations", headers=ALICE)
        assert "private-token" not in listing.text
        assert listing.json()[0]["connected"]
        assert listing.json()[0]["env_var"] == "ALPACA_ACCESS_TOKEN"


def mock_api(monkeypatch, handler):
    real = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    monkeypatch.setenv("ALPACA_ACCESS_TOKEN", "private-token")


def test_stock_pagination(monkeypatch):
    def serve(req):
        assert req.method == "GET" and req.url.path == "/v2/stocks/bars"
        assert req.headers["Authorization"] == "Bearer private-token"
        params = dict(req.url.params)
        cursor = params.pop("page_token", None)
        assert params == dict(
            symbols="AAPL,SPY",
            timeframe="1Min",
            feed="sip",
            adjustment="all",
            start="2024-01-02",
            end="2024-01-05",
            limit="10000",
        )
        bar = dict(t="2024-01-02T15:00:00Z", o=1, h=3, l=1, c=2, v=400, n=20, vw=1.75)
        assert cursor in (None, "+/=")
        return httpx.Response(
            200,
            json={
                "bars": {"SPY" if cursor else "AAPL": [bar]},
                "next_page_token": None if cursor else "+/=",
            },
        )

    mock_api(monkeypatch, serve)
    df = alpaca.stock_bars(["aapl", "SPY"], start="2024-01-02", end="2024-01-05", timeframe="1Min")
    assert df.symbol.tolist() == ["AAPL", "SPY"]
    assert df.timestamp.iloc[0] == pd.Timestamp("2024-01-02T15:00:00Z")
    assert df.close.tolist() == [2, 2]
    assert df.trade_count.tolist() == [20, 20]


def test_default_stock_bars(monkeypatch):
    # AAPL SIP example from https://docs.alpaca.markets/us/docs/market-data-faq
    bar = dict(
        t="2023-09-29T04:00:00Z", o=172.02, h=173.07, l=170.341, c=171.21, v=51861083, n=535134, vw=171.599691
    )

    def serve(req):
        assert req.url.params["timeframe"] == "1Day"
        return httpx.Response(200, json={"bars": {"AAPL": [bar]}, "next_page_token": None})

    mock_api(monkeypatch, serve)
    data = alpaca.stock_bars("AAPL", start="2023-09-29", end="2023-09-30")
    assert data.iloc[0].tolist() == [
        "AAPL",
        pd.Timestamp(bar["t"]),
        172.02,
        173.07,
        170.341,
        171.21,
        51861083,
        535134,
        171.599691,
    ]


def test_public_crypto_and_empty_history(monkeypatch):
    def serve(req):
        assert req.url.path == "/v1beta3/crypto/us/bars"
        assert req.url.params["symbols"] == "BTC/USD"
        assert "authorization" not in req.headers
        assert "feed" not in req.url.params
        return httpx.Response(200, json={"bars": {}, "next_page_token": None})

    mock_api(monkeypatch, serve)
    data = alpaca.crypto_bars("BTC/USD", start="2024-01-01", end="2024-01-02")
    assert data.empty and "timestamp" in data and "close" in data


def test_no_token(monkeypatch):
    monkeypatch.delenv("ALPACA_ACCESS_TOKEN", raising=False)
    with pytest.raises(alpaca.AlpacaError, match="ALPACA_ACCESS_TOKEN"):
        alpaca.stock_bars("SPY", start="2024-01-01", end="2024-01-02")


@pytest.mark.parametrize(
    "status,body,reason",
    [
        (401, {}, "Reconnect"),
        (403, {}, "15 minutes"),
        (429, {}, "Rate limit"),
        (200, {"bars": {}, "next_page_token": "same"}, "repeated"),
        (200, {"bars": {"SPY": [{}]}}, "Invalid"),
    ],
)
def test_reject_partial_or_failed_history(monkeypatch, status, body, reason):
    mock_api(monkeypatch, lambda req: httpx.Response(status, json=body))
    with pytest.raises(alpaca.AlpacaError, match=reason):
        alpaca.stock_bars("SPY", start="2024-01-01", end="2024-01-02")


def test_next_open_and_costs(monkeypatch):
    monkeypatch.setattr(exuvia, "param", {"fee_bps": 40, "slippage_bps": 60}.__getitem__)
    bars = pd.DataFrame(
        {
            "symbol": "SPY",
            "timestamp": pd.date_range("2024-01-01", periods=53, tz="UTC"),
            "open": [100] * 50 + [100, 120, 80],
            "close": [100] * 50 + [110, 90, 100],
        }
    )
    result = backtest(bars)
    trend = result[result.strategy == "Trend"]
    # Miss the first rally, enter at 120, hold through the gap down and sell at 80.
    assert trend.position.tolist() == [0, 1, 0]
    assert trend.equity.tolist() == pytest.approx([1, 0.99 * 90 / 120, 0.99**2 * 80 / 120])
    stats = performance_summary(result).set_index("strategy")
    assert stats.loc["Trend", "max_drawdown"] == pytest.approx(0.99**2 * 80 / 120 - 1)
    assert stats.loc["Buy and hold", "total_return"] == pytest.approx(-0.01)
    assert stats.loc["Buy and hold", "fills"] == 1


def test_example_view_compiles():
    root = Path(__file__).resolve().parents[1] / "examples/alpaca/views/performance"
    bundle = bundle_view_sources("App.tsx", {p.name: p.read_text(encoding="utf-8") for p in root.glob("*.*")})
    assert bundle["ok"], bundle["error"]
