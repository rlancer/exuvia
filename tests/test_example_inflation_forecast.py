"""examples/inflation_forecast: odds become one number, and the ranking compares like with like."""

from __future__ import annotations

import csv
import importlib.util
from pathlib import Path

import duckdb
import pandas as pd
import pytest

from exuvia.view_bundle import bundle_view_sources

EXAMPLE = Path(__file__).resolve().parent.parent / "examples" / "inflation_forecast"


def node(name: str):
    spec = importlib.util.spec_from_file_location(f"inflation_{name}", EXAMPLE / "nodes" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_odds_become_one_number():
    prices = pd.DataFrame(
        [("core", "2026-02", 0.1, 0.9), ("core", "2026-02", 0.2, 0.4), ("core", "2026-02", 0.3, 0.1)],
        columns=["measure", "month", "above", "chance"],
    )
    [row] = node("kalshi_number").kalshi_number(prices).to_dict("records")
    # 10% on 0.1, 50% on 0.2, 30% on 0.3 and 10% on 0.4.
    assert row["kalshi"] == pytest.approx(0.24)
    assert row["likeliest"] == pytest.approx(0.2)


def test_a_higher_bar_is_never_likelier():
    assert node("kalshi_number").falling([0.9, 0.3, 0.5, 0.1]) == pytest.approx([0.9, 0.4, 0.4, 0.1])


@pytest.mark.parametrize(
    ("bid", "ask", "last", "expected"),
    [("0.40", "0.44", "0.90", 0.42), ("0.10", "0.80", "0.30", 0.30), ("0.10", "0.80", "0.95", 0.80), ("0.00", "0.00", "0.30", 0.30)],
)
def test_a_price_is_the_middle_unless_nobody_agrees_on_one(bid, ask, last, expected):
    candle = {"yes_bid": {"close_dollars": bid}, "yes_ask": {"close_dollars": ask}, "price": {"close_dollars": last}}
    assert node("kalshi_prices").chance([candle]) == pytest.approx(expected)


def test_a_bank_meets_kalshi_only_on_reports_it_forecast():
    db = duckdb.connect()
    db.execute("create table misses(month text, measure text, who text, kind text, miss double, kalshi_miss double)")
    db.execute(
        "insert into misses values ('a','core','Citi','bank',0.10,0.12), ('a','core','Kalshi','market',0.12,0.12), "
        "('b','core','Kalshi','market',0.30,0.30)"
    )
    ranking = db.execute((EXAMPLE / "nodes" / "ranking.sql").read_text()).df().set_index("who")
    assert ranking.loc["Citi", "reports"] == 1
    assert ranking.loc["Citi", "against_kalshi"] == pytest.approx(-0.02)
    assert ranking.loc["Kalshi", "against_kalshi"] == 0


def test_every_forecast_has_a_source_and_came_before_its_report():
    with (EXAMPLE / "data" / "forecasts.csv").open(encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert len({r["month"] for r in rows}) == 20
    assert len({(r["month"], r["bank"], r["measure"]) for r in rows}) == len(rows)
    assert all(r["published"] < r["released"] and r["source"].startswith("https://") for r in rows)


def test_the_scoreboard_compiles():
    folder = EXAMPLE / "views" / "scoreboard"
    files = {p.name: p.read_text(encoding="utf-8") for p in folder.iterdir() if p.suffix in (".ts", ".tsx", ".css")}
    assert not bundle_view_sources("App.tsx", files).get("error")
