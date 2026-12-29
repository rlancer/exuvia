"""POST /api/query on a running workbench: one client at a time, then eight."""

from __future__ import annotations

import http.client
import json
import socket
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import exuvia
import pandas as pd

CLIENTS = 8
SECONDS = 2.0


@exuvia.node(params=["requests"])
def bench_requests(bench_encoder: pd.DataFrame) -> pd.DataFrame:
    from statistics import median

    import lib.workbench
    from lib.encoders import EXACT, installed
    from lib.payloads import PAYLOADS

    count = int(exuvia.param("requests"))
    names = [*installed(EXACT), "duckdb_sql"]
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]

    def ask(con: http.client.HTTPConnection, encoder: str, payload: str) -> tuple[float, bytes]:
        body = json.dumps({"sql": f"select * from {payload}", "limit": PAYLOADS[payload][1]})
        t = time.perf_counter()
        con.request("POST", "/api/query", body, {"Content-Type": "application/json", "X-Encoder": encoder})
        res = con.getresponse()
        data = res.read()
        took = (time.perf_counter() - t) * 1000
        if res.status != 200:
            raise RuntimeError(f"{res.status}: {data[:300]!r}")
        return took, data

    def connect() -> http.client.HTTPConnection:
        return http.client.HTTPConnection("127.0.0.1", port, timeout=60)

    out = []
    with tempfile.TemporaryDirectory(prefix="exuvia_json_", ignore_cleanup_errors=True) as tmp:
        server = subprocess.Popen([sys.executable, str(Path(lib.workbench.__file__)), str(Path(tmp) / "p"), str(port)])
        try:
            for _ in range(600):
                try:
                    ask(connect(), "pydantic_core", "page_200")
                    break
                except OSError:
                    if server.poll() is not None:
                        raise RuntimeError("the workbench stopped") from None
                    time.sleep(0.1)
            con = connect()
            for payload in ("page_200", "mixed_5k", "wide_numeric_5k", "text_5k", "typed_nan_5k"):
                want = json.loads(ask(con, "pydantic_core", payload)[1])
                for name in names:
                    if json.loads(ask(con, name, payload)[1]) != want:
                        raise RuntimeError(f"{name} answers {payload} differently")
                times: dict[str, list[float]] = {n: [] for n in names}
                for _ in range(count):
                    for name in names:
                        times[name].append(ask(con, name, payload)[0])
                for name in names:
                    t = sorted(times[name])
                    out.append({
                        "payload": payload, "encoder": name, "clients": 1, "p50_ms": median(t),
                        "p95_ms": t[int(0.95 * (len(t) - 1))], "requests_per_s": 1000 / median(t),
                    })

            def client(name: str) -> list[float]:
                c, took, end = connect(), [], time.perf_counter() + SECONDS
                while time.perf_counter() < end:
                    took.append(ask(c, name, "mixed_5k")[0])
                return took

            for name in names:
                began = time.perf_counter()
                with ThreadPoolExecutor(CLIENTS) as pool:
                    t = sorted(x for took in pool.map(client, [name] * CLIENTS) for x in took)
                out.append({
                    "payload": "mixed_5k", "encoder": name, "clients": CLIENTS, "p50_ms": median(t),
                    "p95_ms": t[int(0.95 * (len(t) - 1))], "requests_per_s": len(t) / (time.perf_counter() - began),
                })
        finally:
            server.terminate()
            server.wait()
    return pd.DataFrame(out).round(2)
