"""What each 10-K's risk factors say about each theme, with the sentence that says it.

A model reads every filing once. A quote that is not in the filing word for
word is thrown away with its theme. Changing data/themes.csv reads them all
again. A filing the model fails on is left for the next run.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import exuvia
import pandas as pd


@exuvia.node(partition_by="filed_date", key=["accession", "kind", "theme"], timeout=3600)
def readings(filings: pd.DataFrame, themes: pd.DataFrame):
    from lib import days
    from lib.models import READER
    from lib.reader import SYSTEM, read

    wanted = dict(zip(themes["theme"], themes["what_counts"], strict=True))
    risks = filings[filings["part"] == "Risk factors"]
    todo = days.changed(risks, ["accession", "text"], recipe=f"{READER}{SYSTEM}{wanted}")
    if todo.empty:
        return None

    def one(filing):
        try:
            return read(filing.company, filing.text, wanted, READER)
        except Exception as e:  # noqa: BLE001 - one filing's failure should not lose the others' answers
            return e

    records = list(todo.itertuples(index=False))
    rows, failed, dropped, tokens = [], set(), 0, 0
    with ThreadPoolExecutor(24) as pool:
        for n, (f, answer) in enumerate(zip(records, pool.map(one, records), strict=True), 1):
            exuvia.progress(n, len(records), unit="filings", phase="Reading risk factors")
            if isinstance(answer, Exception):
                print(f"{f.ticker} {f.filed_date}: {answer}")
                failed.add(f.filed_date)
                continue
            dropped += answer["dropped"]
            tokens += answer["usage"]["input_tokens"] + answer["usage"]["output_tokens"]
            about = {c: getattr(f, c) for c in ("filed_date", "year", "accession", "ticker", "company", "sector")}
            # A row for the filing itself: the shares in theme_trends are of the filings read.
            rows.append({**about, "kind": "read", "theme": "", "weight": None, "summary": None, "quote": None})
            rows += [
                {**about, "kind": "theme", "theme": m["theme"], "weight": m["weight"], "summary": m["summary"], "quote": m["quote"]}
                for m in answer["mentions"]
            ]
            rows += [
                {**about, "kind": "new topic", "theme": t["topic"], "weight": None, "summary": None, "quote": t["quote"]}
                for t in answer["topics"]
            ]
    kept = sum(r["kind"] != "read" for r in rows)
    print(f"{kept} kept, {dropped} dropped for a quote that is not in the filing, {tokens:,} tokens")
    if len(failed) == todo["filed_date"].nunique():
        raise RuntimeError("the model answered for none of the filings; the log says why")
    table = pd.DataFrame(rows).astype({"weight": "Int64"})
    # A day is done, and replaced, only when all of its filings were read.
    table = table[~table["filed_date"].isin(failed)]
    days.done(todo, [d for d in todo.attrs["digests"] if d not in set(map(str, failed))])
    return table
