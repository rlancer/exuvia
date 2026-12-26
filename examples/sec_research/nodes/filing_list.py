"""Every 10-K the companies in data/companies.csv filed since 2021, from the SEC's own lists."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import exuvia
import pandas as pd

SINCE = "2021-01-01"


@exuvia.node(key="accession", retries=1, retry_delay=15)
def filing_list() -> pd.DataFrame:
    from lib.feed import ten_ks

    companies = pd.read_csv("data/companies.csv").to_dict("records")
    with ThreadPoolExecutor(6) as pool:
        found = pool.map(lambda c: [{**c, **f} for f in ten_ks(int(c["cik"]), SINCE)], companies)
        table = pd.DataFrame([row for rows in found for row in rows])
    for column in ("filed_date", "period_end"):
        table[column] = pd.to_datetime(table[column]).dt.date
    table["year"] = pd.to_datetime(table["filed_date"]).dt.year
    return table.sort_values(["filed_date", "ticker"], ignore_index=True)
