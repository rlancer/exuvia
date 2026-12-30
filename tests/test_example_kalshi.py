"""examples/kalshi: its requests are signed as Kalshi checks them, and its graph runs with a key and without."""

from __future__ import annotations

import asyncio
import base64
import json
import shutil
import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from examples.kalshi.lib import kalshi
from exuvia.view_bundle import bundle_view_sources
from exuvia.workspace import Workspace

EXAMPLE = Path(__file__).resolve().parent.parent / "examples" / "kalshi"
PSS = padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=padding.PSS.DIGEST_LENGTH)
CLOSE = datetime(2026, 12, 1, 5, 0, tzinfo=timezone.utc)


def pem(key) -> str:
    return key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    ).decode()


def market(day: int, strike: int, result: str) -> dict:
    return {
        "ticker": f"KXHIGHNY-D{day}-T{strike}", "event_ticker": f"KXHIGHNY-D{day}", "title": f"Above {strike} on day {day}?",
        "close_time": (CLOSE + timedelta(days=day)).isoformat().replace("+00:00", "Z"), "result": result, "volume_fp": "10.00",
    }


def position(ticker: str, contracts: str, profit: str, fees: str) -> dict:
    return {
        "ticker": ticker, "position_fp": contracts, "market_exposure_dollars": "5.0000",
        "realized_pnl_dollars": profit, "fees_paid_dollars": fees,
    }


# Two days: 25 cents came true on one of them, and one market was settled at a value in between.
MARKETS = [market(0, 50, "yes"), market(0, 60, "no"), market(1, 50, "no"), market(1, 60, "scalar")]
MOVED = position("KXFED-A", "0.00", "9.0000", "1.0000")


class Kalshi(BaseHTTPRequestHandler):
    """The paths the example reads, with account paths behind a signature check like Kalshi's."""

    key = Ed25519PrivateKey.generate()
    tried: set[str] = set()

    def log_message(self, *args):
        pass

    def answer(self, status: int, body: dict):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        url = urlparse(self.path)
        query = {k: v[0] for k, v in parse_qs(url.query).items()}
        path = url.path.removeprefix("/trade-api/v2")
        if path.startswith("/portfolio") or path == "/historical/positions":
            signed = f"{self.headers['KALSHI-ACCESS-TIMESTAMP']}GET{url.path}".encode()
            try:
                self.key.public_key().verify(base64.b64decode(self.headers["KALSHI-ACCESS-SIGNATURE"] or ""), signed)
            except InvalidSignature:
                return self.answer(401, {"error": {"code": "authentication_error"}})
        if path not in self.tried:  # the first request of each kind is turned away, as a busy Kalshi does
            self.tried.add(path)
            return self.answer(429, {"error": {"code": "too_many_requests"}})
        if path == "/markets" and query["series_ticker"] != "KXHIGHNY":
            return self.answer(200, {"markets": [], "cursor": ""})
        if path == "/markets":
            second = query.get("cursor") == "next"
            return self.answer(200, {"markets": MARKETS[2:] if second else MARKETS[:2], "cursor": "" if second else "next"})
        if path == "/markets/candlesticks":
            asked = [m for m in MARKETS if m["ticker"] in query["market_tickers"].split(",")]
            quote = {"yes_bid": {"close_dollars": "0.2400"}, "yes_ask": {"close_dollars": "0.2600"}, "volume_fp": "1.00"}
            return self.answer(200, {"markets": [
                {"market_ticker": m["ticker"], "candlesticks": [
                    {"end_period_ts": int(datetime.fromisoformat(m["close_time"]).timestamp()) - h * 3600, **quote} for h in (24, 12)
                ]} for m in asked
            ]})
        if path == "/portfolio/balance":
            return self.answer(200, {"balance_dollars": "120.5000", "portfolio_value_dollars": "30.0000"})
        if path == "/portfolio/positions":
            assert query["settlement_status"] == "all"
            return self.answer(200, {"market_positions": [position("KXHIGHNY-A", "3.00", "-2.5000", "0.5000"), MOVED]})
        if path == "/historical/positions":
            return self.answer(200, {"market_positions": [position("KXFED-B", "0.00", "1.0000", "0.2500"), MOVED]})
        self.answer(404, {})


@pytest.fixture
def project(tmp_path):
    Kalshi.tried = set()
    server = ThreadingHTTPServer(("127.0.0.1", 0), Kalshi)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    root = tmp_path / "kalshi"
    shutil.copytree(EXAMPLE, root, ignore=shutil.ignore_patterns(".exuvia", "dist"))
    client = root / "lib" / "kalshi.py"
    code = client.read_text(encoding="utf-8")
    for host in kalshi.HOSTS.values():
        code = code.replace(host, f"http://127.0.0.1:{server.server_port}")
    client.write_text(code, encoding="utf-8")
    yield root
    server.shutdown()
    server.server_close()


@pytest.fixture(autouse=True)
def no_key(monkeypatch):
    monkeypatch.delenv(kalshi.KEY_ID, raising=False)
    monkeypatch.delenv(kalshi.PRIVATE_KEY, raising=False)


def run(root: Path, *tables: str) -> dict[str, list[dict]]:
    async def go():
        ws = Workspace(root)
        try:
            ws.bus.bind(asyncio.get_running_loop())
            done = await ws.run(["scores", "calibration", "pnl_by_series"])
            assert {r["status"] for r in done.values()} == {"success"}, {n: r["error"] for n, r in done.items()}
            found = {}
            for t in tables:
                answer = ws.query(f"select * from {t}")
                names = [c["name"] for c in answer["columns"]]
                found[t] = [dict(zip(names, row, strict=True)) for row in answer["rows"]]
            return found
        finally:
            ws.store.close()

    return asyncio.run(go())


def test_the_odds_need_no_key(project):
    out = run(project, "settled_markets", "calibration", "scores", "account", "positions", "pnl_by_series")
    assert len(out["settled_markets"]) == 3  # neither yes nor no is left out
    assert [r["hours_left"] for r in out["calibration"]] == [12, 24]
    for r in out["calibration"]:
        assert (r["from_price"], r["to_price"], r["markets"], r["events"]) == (0.2, 0.3, 3, 2)
        assert r["avg_price"] == pytest.approx(0.25) and r["happened"] == pytest.approx(1 / 3)
        assert 0 < r["low"] < 1 / 3 < r["high"] < 1
    assert out["scores"][0]["brier"] == pytest.approx((0.75**2 + 2 * 0.25**2) / 3)
    assert [r["connected"] for r in out["account"]] == [False]
    assert out["positions"] == out["pnl_by_series"] == []


def test_an_account_is_read_with_a_signature(project, monkeypatch):
    monkeypatch.setenv(kalshi.KEY_ID, "key-id")
    monkeypatch.setenv(kalshi.PRIVATE_KEY, pem(Kalshi.key))
    out = run(project, "account", "positions", "pnl_by_series")
    assert out["account"] == [{"connected": True, "environment": "production", "cash": 120.5, "in_positions": 30.0}]
    assert len(out["positions"]) == 3  # one is on both lists while Kalshi moves it to the archive
    assert [(r["series"], r["markets"], r["profit"]) for r in out["pnl_by_series"]] == [("KXFED", 2, 8.75), ("KXHIGHNY", 1, -3.0)]


@pytest.mark.parametrize("one_line", [False, True], ids=["pem", "one-line"])
def test_an_rsa_key_signs_the_path(monkeypatch, one_line):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    text = pem(key)
    monkeypatch.setenv(kalshi.KEY_ID, " key-id\n")
    monkeypatch.setenv(kalshi.PRIVATE_KEY, text.replace("\n", "\\n") if one_line else text)
    headers = kalshi._signed("/trade-api/v2/portfolio/balance")
    assert headers["KALSHI-ACCESS-KEY"] == "key-id"
    message = f"{headers['KALSHI-ACCESS-TIMESTAMP']}GET/trade-api/v2/portfolio/balance".encode()
    key.public_key().verify(base64.b64decode(headers["KALSHI-ACCESS-SIGNATURE"]), message, PSS, hashes.SHA256())


def test_a_wrong_key_says_what_to_do(monkeypatch):
    monkeypatch.setenv(kalshi.KEY_ID, "key-id")
    with pytest.raises(kalshi.KalshiError, match="KALSHI_PRIVATE_KEY is not set"):
        kalshi.has_key()
    monkeypatch.setenv(kalshi.PRIVATE_KEY, "not-a-key-hunter2")
    with pytest.raises(kalshi.KalshiError, match="BEGIN and END") as raised:
        kalshi.get("/portfolio/balance", account="production")
    assert "hunter2" not in str(raised.value)
    with pytest.raises(kalshi.KalshiError, match="Use production or demo"):
        kalshi.get("/portfolio/balance", account="live")
    monkeypatch.setenv(kalshi.PRIVATE_KEY, pem(Kalshi.key))
    monkeypatch.setattr(kalshi.httpx, "get", lambda *a, **k: kalshi.httpx.Response(401, json={}))
    with pytest.raises(kalshi.KalshiError, match="did not accept the key for demo.*kalshi_env parameter to production"):
        kalshi.get("/portfolio/balance", account="demo")


@pytest.mark.parametrize("view", ["odds", "account"])
def test_views_compile(view):
    folder = EXAMPLE / "views" / view
    bundle = bundle_view_sources("App.tsx", {p.name: p.read_text(encoding="utf-8") for p in folder.glob("*.*")})
    assert bundle["ok"], bundle["error"]
