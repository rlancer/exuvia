"""Writes film/data.json, what the film shows of the answers, from examples/privacy_laws/data.

    uv run python video/help/privacy-laws/data.py
"""

import json
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
DATA = HERE.parents[2] / "examples" / "privacy_laws" / "data"
found, judged = pd.read_parquet(DATA / "findings.parquet"), pd.read_parquet(DATA / "judged.parquet")
states = {}
for r in found.itertuples():
    states.setdefault(r.state, {})[r.field] = {"value": r.value, "quote": r.quote, "url": r.url}
out = {
    "read_on": found["read_on"].max(),
    "states": states,
    "answers": len(found),
    "on_the_page": int((found["quote_check"] == "on the page").sum()),
    "supported": int((judged["verdict"] == "supported").sum()),
}
(HERE / "film" / "data.json").write_text(json.dumps(out, separators=(",", ":"), ensure_ascii=False) + "\n", encoding="utf-8")
print({k: v for k, v in out.items() if k != "states"})
