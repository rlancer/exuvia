"""The filings cut into passages of about 1,400 characters, the unit a search returns.

Only filings still in the list: a day's partition stays stored after its
filing is withdrawn, and a search must not find that one.
"""

from __future__ import annotations

import exuvia
import pandas as pd


@exuvia.node(key="passage_id")
def passages(filings: pd.DataFrame, filing_list: pd.DataFrame) -> pd.DataFrame:
    from lib.tenk import passages_of

    filings = filings[filings["accession"].isin(filing_list["accession"])]
    letters = {"Risk factors": "r", "Management's discussion": "m"}
    rows = [
        {
            "passage_id": f"{f['accession']}-{letters[f['part']]}{n:04d}",
            **{c: f[c] for c in ("accession", "ticker", "company", "sector", "filed_date", "year", "part", "url")},
            "text": text,
        }
        for f in filings.sort_values(["filed_date", "accession", "part"]).to_dict("records")
        for n, text in enumerate(passages_of(f["text"]))
    ]
    return pd.DataFrame(rows)
