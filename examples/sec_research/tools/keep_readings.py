"""Save this project's readings in data/readings.parquet, so a new copy of it needs no model for them.

    uv run python examples/sec_research/tools/keep_readings.py

Run it after `readings` has read new filings or a changed list of themes.
"""

from __future__ import annotations

from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from exuvia.workspace import Workspace

PROJECT = Path(__file__).resolve().parent.parent


def main() -> None:
    ws = Workspace(PROJECT)
    try:
        rows = ws.query_arrow("""
            select read_from, kind, theme, weight::tinyint as weight, summary, quote
            from readings semi join filing_list using (accession)
            order by filed_date, ticker, kind, theme""")
        table = pa.ipc.open_stream(b"".join(rows)).read_all()
    finally:
        ws.store.close()
    out = PROJECT / "data" / "readings.parquet"
    pq.write_table(table, out, compression="zstd", compression_level=19)
    print(f"{len(set(table['read_from'].to_pylist()))} filings, {out.stat().st_size / 1e6:.2f} MB in {out}")


if __name__ == "__main__":
    main()
