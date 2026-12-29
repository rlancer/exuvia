"""Peak memory of writing the large answer, each encoder in a fresh process."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import exuvia
import pandas as pd


@exuvia.node(params=["big_rows"])
def bench_memory() -> pd.DataFrame:
    import lib.memory
    from lib.encoders import EXACT, installed

    rows = str(int(exuvia.param("big_rows")))
    out = []
    for name in [*installed(EXACT), "duckdb_sql"]:
        done = subprocess.run(
            [sys.executable, str(Path(lib.memory.__file__)), name, rows], capture_output=True, text=True, check=True
        )
        out.append({"encoder": name, "rows": int(rows), **json.loads(done.stdout.splitlines()[-1])})
    return pd.DataFrame(out).round(1)
