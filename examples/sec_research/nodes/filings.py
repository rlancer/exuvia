"""The risk factors and management's discussion of each 10-K, as text.

One partition per filing day. A run fetches only the days whose list of
filings changed, so a new report costs one download.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import exuvia
import pandas as pd


@exuvia.node(partition_by="filed_date", key=["accession", "part"], retries=1)
def filings(filing_list: pd.DataFrame):
    from lib import days
    from lib.feed import ten_k
    from lib.tenk import parts_of

    todo = days.changed(filing_list, ["accession", "ticker", "company", "sector"])
    if todo.empty:
        return None
    records = todo.to_dict("records")
    rows = []
    with ThreadPoolExecutor(6) as pool:
        documents = pool.map(lambda r: parts_of(ten_k(r["path"], r["accession"])), records)
        for n, (record, parts) in enumerate(zip(records, documents, strict=True), 1):
            exuvia.progress(n, len(records), phase="Fetching 10-Ks")
            if "Risk factors" not in parts:
                print(f"no risk factors found in {record['ticker']} {record['filed_date']}")
            rows += [{**record, "part": part, "text": text} for part, text in parts.items()]
    days.done(todo, list(todo.attrs["digests"]))
    return pd.DataFrame(rows).drop(columns="path")
