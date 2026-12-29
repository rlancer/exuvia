"""Time to write each answer: the library's call alone, and the whole function."""

from __future__ import annotations

import time

import exuvia
import pandas as pd


# The inputs are only there so that nothing else runs at the same time and disturbs the clock.
@exuvia.node(params=["repeats", "big_rows"])
def bench_encoder(check_values: pd.DataFrame, bench_memory: pd.DataFrame) -> pd.DataFrame:
    from functools import partial
    from statistics import median

    from exuvia.outputs import query_json
    from lib.encoders import EXACT, RAW, encode_written, installed, json_table_duckdb
    from lib.payloads import MIXED, PAYLOADS, answer, big, connect, json_output, sql

    repeats = int(exuvia.param("repeats"))
    big_rows = int(exuvia.param("big_rows"))
    con = connect()

    def ms(f) -> float:
        t = time.perf_counter()
        f()
        return (time.perf_counter() - t) * 1000

    def written(query: str, rows: int) -> bytes:
        return encode_written(json_table_duckdb(con.sql(query), True, rows))

    def timed(jobs: dict, n: int) -> dict:
        """The median of each job, run in turn so that a slow moment hits all of them."""
        times: dict = {k: [] for k in jobs}
        for _ in range(n):
            for k, f in jobs.items():
                times[k].append(ms(f))
        return {k: median(v) for k, v in times.items()}

    payloads = {name: (lambda name=name: answer(con, name)) for name in PAYLOADS}
    payloads[f"mixed_{big_rows // 1000}k"] = lambda: big(con, big_rows)
    payloads["json_output"] = json_output
    out = []
    for payload, make in payloads.items():
        content = make()
        n = repeats * 5 if payload == "page_200" else max(3, repeats // 2) if len(content.get("rows", ())) > 5000 else repeats
        jobs: dict = {}
        for name, encode in installed(EXACT).items():
            jobs[name, "function_ms"] = partial(encode, content)
        for name, encode in installed(RAW).items():
            try:
                encode(content)
            except Exception:  # noqa: BLE001 - it cannot write this answer by itself
                continue
            jobs[name, "alone_ms"] = partial(encode, content)
        if payload in PAYLOADS or payload.startswith("mixed_"):
            query, rows = (sql(payload), PAYLOADS[payload][1]) if payload in PAYLOADS else (MIXED.format(n=big_rows), big_rows)
            jobs["fetch", "fetch_ms"] = partial(query_json, con, query, rows, raw=True)
            jobs["duckdb_sql", "function_ms"] = partial(written, query, rows)
        took = timed(jobs, n)
        fetch = took.pop(("fetch", "fetch_ms"), None)
        size = len(EXACT["pydantic_core"](content))
        for name in dict.fromkeys(k for k, _ in took):
            function = took[name, "function_ms"]
            total = function if name == "duckdb_sql" else None if fetch is None else fetch + function
            out.append({
                "payload": payload, "encoder": name, "answer_kb": round(size / 1024), "repeats": n,
                "alone_ms": took.get((name, "alone_ms")),
                "function_ms": None if name == "duckdb_sql" else function,
                "fetch_and_function_ms": total,
            })
    return pd.DataFrame(out).round(2)
