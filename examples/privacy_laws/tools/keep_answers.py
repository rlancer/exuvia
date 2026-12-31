"""Keep the answers of the last run with the example (data/*.parquet), so it opens with them and needs no key.

    uv run python examples/privacy_laws/tools/keep_answers.py
"""

from pathlib import Path

import pandas as pd

from exuvia.workspace import Workspace

ROOT = Path(__file__).resolve().parent.parent

if __name__ == "__main__":
    ws = Workspace(ROOT, recover_interrupted=False)
    for node in ("findings", "judged"):
        last = ws.store.last_success(node, "")
        table = pd.concat([pd.read_parquet(f) for f in ws.table_files(last)]).sort_values(["state", "field"], ignore_index=True)
        # Of a page that is not a government's own, only the words quoted go out with the example.
        table["passage"] = table["passage"].where(table["official"], table["quote"])
        table.to_parquet(ROOT / "data" / f"{node}.parquet", compression="zstd", index=False)
        print(node, len(table), "rows")
    # What changed so far, or a fresh copy (the live page is one) would start with none.
    if (last := ws.store.last_success("changes", "")) and (files := ws.table_files(last)):
        table = pd.concat([pd.read_parquet(f) for f in files]).sort_values(["seen_on", "state", "field"], ignore_index=True)
        table.astype("string").to_parquet(ROOT / "data" / "changes.parquet", compression="zstd", index=False)
        print("changes", len(table), "rows")
