"""The numbers behind the compare page's two servers (src/components/Servers.astro).

    uv run --with "psycopg[binary]" --with sqlalchemy python site/tools/firm.py

Runs the same twelve made-up apps both ways, on this machine, and writes what
was measured to src/assets/firm.json. Each app answers one question about one
made-up table of orders: 10 million rows and 9 columns, in Postgres.

    service   an app as a web server of its own (FastAPI and pandas) that reads
              the table from Postgres (pandas.read_sql) and keeps it: the
              seconds that takes, the most memory it needs meanwhile, and what
              the process holds after it, once what the read no longer needs has
              been given back. `table_mb` is the table alone, as pandas counts
              it, and that is what the page draws: the least a copy can take. One is run; the others
              would hold the same table
    hub       `exuvia hub` with one project per app: a SQL node that keeps the
              table as Parquet, and a view that asks for its answer with SQL.
              `held_mb` is every process of the hub, before any app is opened
              and after each one; `apps` has what each got: the rows, the bytes,
              the seconds the first time, and the answer itself, to draw

Memory is PSS (what a process holds, with its share of what it shares), in MB
of 2**20 bytes. The hub's nodes read a Parquet file of the same table, not
Postgres, since only what opening an app takes is told of. Needs Linux, for
/proc, Postgres's own programs (it starts a server of its own, in a temporary
folder) and `python scripts/dev.py sync`. Takes about two minutes.
"""

from __future__ import annotations

import io
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

import duckdb
import pyarrow as pa

SITE = Path(__file__).resolve().parent.parent
ROWS = 10_000_000
PORT = 7611
HUB = f"http://127.0.0.1:{PORT + 1}"
#: What each app shows: a question about the same orders. The second column is drawn.
APPS = {
    "Sales by region": "select region, sum(price * quantity) as v from orders group by 1 order by v desc",
    "Margins": "select product, sum((price - cost) * quantity) as v from orders group by 1 order by v desc limit 20",
    "Returns": "select product, avg(returned::int) as v from orders group by 1 order by v desc limit 20",
    "Top customers": "select customer_id, sum(price * quantity) as v from orders group by 1 order by v desc limit 25",
    "Sales by month": "select date_trunc('month', order_date) as m, sum(price * quantity) as v from orders group by 1 order by 1",
    "Basket size": "select quantity, count(*) as v from orders group by 1 order by 1",
    "Last two weeks": "select order_date, count(*) as v from orders where order_date >= date '2025-12-18' group by 1 order by 1",
    "Price bands": "select floor(price / 20) * 20 as band, count(*) as v from orders group by 1 order by 1",
    "Weekdays": "select isodow(order_date) as d, count(*) as v from orders group by 1 order by 1",
    "Loss makers": "select product, sum((cost - price) * quantity) as v from orders where price < cost group by 1 order by v desc limit 15",
    "Online share": "select date_trunc('month', order_date) as m, avg((region = 'Online')::int) as v from orders group by 1 order by 1",
    "Order value": "select date_trunc('month', order_date) as m, avg(price * quantity) as v from orders group by 1 order by 1",
}

SERVICE = '''
import ctypes, gc, sys, time
import pandas as pd
import uvicorn
from fastapi import FastAPI
from sqlalchemy import create_engine

began = time.perf_counter()
orders = pd.read_sql("select * from orders", create_engine(sys.argv[1]))
took = time.perf_counter() - began
gc.collect()
ctypes.CDLL("libc.so.6").malloc_trim(0)
app = FastAPI()

@app.get("/")
def page():
    sales = (orders.price * orders.quantity).groupby(orders.region).sum()
    table = int(orders.memory_usage(deep=True).sum())
    return {"sales": sales.to_dict(), "rows": len(orders), "took": took, "table": table}

uvicorn.run(app, port=int(sys.argv[2]), log_level="error")
'''


def make_orders(path: Path) -> None:
    """Orders with some shape to them: a year has seasons, and some regions and products sell more."""
    duckdb.sql(f"""
        copy (
            with made as (
                select i as order_id, hash(i, 1) % 100 as r, hash(i, 2) % 400 as p,
                       date '2024-01-01' + cast(hash(i, 8) % 731 as integer) as day, *
                from range({ROWS} * 9 // 5) t(i)
            ),
            kept as (
                select * from made
                where hash(i, 9) % 1000 < 560 + 190 * sin((dayofyear(day) - 170) / 58.1) + 60 * (isodow(day) - 4) + 0.08 * (day - date '2024-01-01')
                order by i limit {ROWS}
            )
            select cast(row_number() over (order by day, i) as bigint) as order_id,
                   day as order_date,
                   case when r < 14 + (day - date '2024-01-01') / 40 then 'Online' when r < 48 then 'North'
                        when r < 71 then 'South' when r < 88 then 'East' else 'West' end as region,
                   'Product ' || lpad(cast(p as varchar), 3, '0') as product,
                   cast(floor(200000 * pow((hash(i, 3) % 1000000) / 1e6, 1.6)) as integer) as customer_id,
                   cast(1 + floor(8 * pow((hash(i, 4) % 1000) / 1e3, 2.2)) as integer) as quantity,
                   round(4 + 150 * pow((p * 37 % 400) / 400, 2) + (hash(i, 5) % 2000) / 100, 2) as price,
                   round((4 + 150 * pow((p * 37 % 400) / 400, 2)) * (0.45 + (p * 61 % 100) / 160) + 4, 2) as cost,
                   hash(i, 7) % 1000 < 20 + p * 53 % 90 as returned
            from kept order by day, i
        ) to '{path}' (format parquet, compression zstd)
    """)
    [(rows, last)] = duckdb.sql(f"select count(*), max(order_date) from '{path}'").fetchall()
    print(f"{rows:,} orders until {last}")
    assert rows == ROWS


def family(pid: int) -> list[int]:
    """A process and every process it started."""
    kids: dict[int, list[int]] = {}
    for stat in Path("/proc").glob("[0-9]*/stat"):
        try:
            kids.setdefault(int(stat.read_text().rsplit(")", 1)[1].split()[1]), []).append(int(stat.parent.name))
        except OSError:
            continue
    found = [pid]
    for one in found:
        found += kids.get(one, [])
    return found


def memory(pid: int) -> float:
    """MB held by a process and those it started."""
    total = 0
    for one in family(pid):
        try:
            text = Path(f"/proc/{one}/smaps_rollup").read_text()
        except OSError:
            continue
        total += next((int(line.split()[1]) for line in text.splitlines() if line.startswith("Pss:")), 0)
    return total / 1024


class Peak:
    """The most memory a process and its children hold while this is open."""

    def __init__(self, pid: int) -> None:
        self.pid, self.most, self.open = pid, 0.0, True

    def __enter__(self) -> Peak:
        self.thread = threading.Thread(target=self.watch)
        self.thread.start()
        return self

    def watch(self) -> None:
        while self.open:
            self.most = max(self.most, memory(self.pid))
            time.sleep(0.05)

    def __exit__(self, *_: object) -> None:
        self.open = False
        self.thread.join()


def ask(url: str, body: object = None, accept: str = "application/json") -> bytes:
    data = None if body is None else json.dumps(body).encode()
    headers = {"Accept": accept, "Content-Type": "application/json"}
    with urllib.request.urlopen(urllib.request.Request(url, data, headers), timeout=300) as answer:
        return answer.read()


def wait(url: str) -> None:
    for _ in range(600):
        try:
            ask(url)
            return
        except OSError:
            time.sleep(0.1)
    raise SystemExit(f"{url} did not answer")


def service(folder: Path, orders: Path) -> dict[str, float]:
    programs = sorted(Path("/usr/lib/postgresql").glob("*/bin"))
    if not programs:
        raise SystemExit("Postgres is not installed (/usr/lib/postgresql)")
    data, port = folder / "pg", str(PORT + 2)
    # Postgres refuses to run as root, which is what a container often is.
    who = {"user": "postgres"} if os.geteuid() == 0 else {}
    if who:
        folder.chmod(0o755)
        data.mkdir()
        shutil.chown(data, "postgres")
    quiet = {"check": True, "stdout": subprocess.DEVNULL, "cwd": "/", **who}
    subprocess.run([programs[-1] / "initdb", "-D", data, "-U", "reader", "--auth", "trust"], **quiet)
    options = f"-p {port} -k {data} -c listen_addresses=127.0.0.1 -c fsync=off -c max_wal_size=8GB"
    subprocess.run([programs[-1] / "pg_ctl", "-D", data, "-o", options, "-w", "-l", data / "log", "start"], **quiet)
    try:
        psql = ["psql", "-h", "127.0.0.1", "-p", port, "-U", "reader", "-d", "postgres", "-q", "-v", "ON_ERROR_STOP=1", "-c"]
        csv = folder / "orders.csv"
        duckdb.sql(f"copy (from '{orders}') to '{csv}' (header false)")
        subprocess.run(
            [*psql, "create table orders (order_id bigint, order_date date, region text, product text, customer_id int,"
             " quantity int, price float8, cost float8, returned bool)"], check=True)
        with csv.open() as rows:
            subprocess.run([*psql, "copy orders from stdin (format csv)"], stdin=rows, check=True)
        csv.unlink()
        address = f"postgresql+psycopg://reader@127.0.0.1:{port}/postgres"
        running = subprocess.Popen([sys.executable, "-c", SERVICE, address, str(PORT)])
        try:
            with Peak(running.pid) as peak:
                wait(f"http://127.0.0.1:{PORT}/docs")
            held = memory(running.pid)
            page = json.loads(ask(f"http://127.0.0.1:{PORT}/"))
            assert page["rows"] == ROWS
            return {
                "read_s": round(page["took"], 1), "peak_mb": round(peak.most), "held_mb": round(held),
                "table_mb": round(page["table"] / 2**20),
            }
        finally:
            running.terminate()
            running.wait()
    finally:
        subprocess.run([programs[-1] / "pg_ctl", "-D", data, "-m", "immediate", "stop"], **quiet)


def serve(root: Path) -> subprocess.Popen:
    env = {k: v for k, v in os.environ.items() if not k.startswith("EXUVIA_")}
    command = [sys.executable, "-m", "exuvia.cli", "hub", str(root), "--port", str(PORT + 1), "--scheduler", "external"]
    running = subprocess.Popen(command, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    wait(f"{HUB}/api/projects")
    return running


def hub(folder: Path, orders: Path) -> dict[str, object]:
    root = folder / "hub"
    ids = {name: name.lower().replace(" ", "-") for name in APPS}
    for name, sql in APPS.items():
        project = root / ids[name]
        (project / "nodes").mkdir(parents=True)
        (project / "views" / "app").mkdir(parents=True)
        (project / "exuvia.json").write_text(json.dumps({"name": name}))
        (project / "nodes" / "orders.sql").write_text(
            f"-- schedule: 0 6 * * *\nselect * from read_parquet('{orders}') order by order_date\n"
        )
        (project / "views" / "app" / "view.json").write_text(
            json.dumps({"title": name, "runtime": "react", "entry": "App.tsx", "reads": ["orders"]})
        )
        (project / "views" / "app" / "App.tsx").write_text(
            'import { rows, useQuery } from "exuvia";\n'
            f"export default () => <pre>{{JSON.stringify(rows(useQuery({json.dumps(sql)}).data))}}</pre>;\n"
        )
    running = serve(root)
    try:
        for project in ids.values():
            ask(f"{HUB}/p/{project}/api/run", {})
            while (status := json.loads(ask(f"{HUB}/p/{project}/api/nodes/orders/runs"))[0]["status"]) != "success":
                if status not in ("queued", "running"):
                    raise SystemExit(f"{project}: its node's run ended {status}")
                time.sleep(0.1)
    finally:
        running.terminate()
        running.wait()

    # A hub that has just started, so that nothing is left over from the runs.
    running = serve(root)
    try:
        time.sleep(4)  # its warm runners
        held, apps = [round(memory(running.pid))], []
        with Peak(running.pid) as peak:
            for name, sql in APPS.items():
                began = time.perf_counter()
                got = ask(f"{HUB}/p/{ids[name]}/api/views/app/query", {"sql": sql}, "application/vnd.apache.arrow.stream")
                took = time.perf_counter() - began
                answer = pa.ipc.open_stream(io.BytesIO(got)).read_all()
                values = [float(v) for v in answer.column("v").to_pylist()]
                held.append(round(memory(running.pid)))
                apps.append({
                    "name": name, "open_s": round(took, 2), "rows": answer.num_rows, "bytes": len(got),
                    "answer": [round(v / max(values), 3) for v in values],
                })
        return {"held_mb": held, "peak_mb": max(round(peak.most), *held), "apps": apps}
    finally:
        running.terminate()
        running.wait()


def main() -> None:
    with tempfile.TemporaryDirectory() as made:
        folder = Path(made)
        orders = folder / "orders.parquet"
        make_orders(orders)
        found = {
            "rows": ROWS,
            "machine": f"{os.cpu_count()} CPUs, Python {platform.python_version()}",
            "service": service(folder, orders),
            "hub": hub(folder, orders),
        }
    text = re.sub(r"\[[^\[\]{}]*\]", lambda m: " ".join(m[0].split()), json.dumps(found, indent=2))
    (SITE / "src" / "assets" / "firm.json").write_text(text + "\n")
    print(text)


if __name__ == "__main__":
    main()
