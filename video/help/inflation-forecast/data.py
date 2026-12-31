"""Writes film/data.json, every number the film shows, from a copy of examples/inflation_forecast that has run.

    uv run python video/help/inflation-forecast/data.py /tmp/inflation
"""

import importlib.util
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

PROJECT, HERE = Path(sys.argv[1]), Path(__file__).resolve().parent


def output(node):
    newest = max((PROJECT / ".exuvia" / "artifacts" / node).glob("*.parquet"), key=lambda p: p.stat().st_mtime)
    return pd.read_parquet(newest)


def node(name):
    spec = importlib.util.spec_from_file_location(name, PROJECT / "nodes" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


misses, ranking, prices = output("misses"), output("ranking"), output("kalshi_prices")
draws = node("draws")
core = misses[misses.measure == "core"]
out = {"releases": []}
for month, g in core.groupby("month"):
    actual, kalshi = g.actual.iloc[0], g[g.who == "Kalshi"].forecast.iloc[0]
    banks = g[g.kind == "bank"]
    side = "high" if banks.forecast.min() > actual + 0.005 else "low" if banks.forecast.max() < actual - 0.005 else ""
    out["releases"].append(
        dict(ref=month, actual=round(actual, 3), kalshi=round(kalshi, 4), kside="high" if kalshi > actual else "low",
             all_missed=side, banks=dict(zip(banks.who, banks.forecast)))
    )

one = prices[(prices.measure == "core") & (prices.month == "2026-02")].sort_values("above")
above, over = [round(a, 1) for a in one.above], node("kalshi_number").falling(one.chance.clip(0, 1))
odds = {above[0]: 1 - over[0], round(above[-1] + 0.1, 1): over[-1], **{b: p - q for b, p, q in zip(above[1:], over, over[1:])}}
out["odds"] = dict(ref="2026-02", mean=round(sum(v * p for v, p in odds.items()), 3), bins={f"{v:.1f}": round(p, 3) for v, p in sorted(odds.items())})

for measure in ("core", "headline"):
    rows = {r.who: r for r in ranking[ranking.measure == measure].itertuples()}
    best = sorted((rows[b] for b in draws.BANKS), key=lambda r: r.against_kalshi)
    out[measure] = [dict(bank=r.who, diff=round(r.against_kalshi, 4), n=r.reports, miss=round(r.miss, 4)) for r in best]
    for key, who in (("kalshi", "Kalshi"), ("consensus", "Consensus"), ("median", "Middle bank")):
        out[f"{measure}_{key}"] = round(rows[who].miss, 4)
out["draws"] = dict(banks=draws.BANKS, first=draws.first_places(core, np.random.default_rng(7)).tolist())
(HERE / "film" / "data.json").write_text(json.dumps(out, separators=(",", ":")) + "\n", encoding="utf-8")
print({b: round(out["draws"]["first"].count(i) / draws.DRAWS, 3) for i, b in enumerate(draws.BANKS)}, out["odds"])
