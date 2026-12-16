"""Read a granted SQL source on the hub, including for remote executors.

Only this trusted reader gets the connection details, on stdin. It imports
no project code. One process per attempt gives each query a clean session,
a hard timeout and cancellable driver calls. Only metadata crosses back.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Callable

from .executor import ExecRequest, ExecResult


def _query(text: str) -> str:
    lines = text.splitlines()
    for start, line in enumerate(lines):
        if line.strip() and not line.lstrip().startswith("--"):
            sql = "\n".join(lines[start:]).strip().removesuffix(";")
            break
    else:
        return ""
    if ";" in sql or not re.match(r"(select|with)\b", sql, re.I):
        return ""
    # Also constrain the statement to a subquery in the database's own
    # grammar. The database login must itself be limited to read access.
    return f"SELECT * FROM (\n{sql}\n) exuvia_source"


def read_source(resolve: Callable[[str], tuple[str, str] | None] | None,
                name: str, req: ExecRequest) -> ExecResult:
    from .project import sql_header

    if not resolve:
        return ExecResult(False, "Run this SQL source on a hub with access to its connection.")
    try:
        text = (req.root / req.path).read_text(encoding="utf-8")
        if sql_header(text).connection != name:
            return ExecResult(False, "The connection changed while starting the run. Run it again.")
        sql = _query(text)
        if not sql:
            return ExecResult(False, "Use one SELECT or WITH query. Only a final semicolon is supported.")
        source = resolve(name)
        if not source:
            return ExecResult(False, f"Request access to connection {name} in Settings → Environment.")
        if req.is_cancelled():
            return ExecResult(False, "cancelled")
        req.out_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=req.out_dir) as tmp:
            result = _read(req, json.dumps([*source, sql, tmp]).encode())
            if result.ok:
                path = Path(result.artifact_path)
                final = req.out_dir / path.name
                if not final.exists():
                    path.replace(final)
                result.artifact_path = str(final)
            return result
    except Exception:  # noqa: BLE001 - a driver or key error can include credentials
        return ExecResult(False, f"Could not read {name}. Ask an admin to check the connection and hub key.")


def _read(req: ExecRequest, payload: bytes) -> ExecResult:
    deadline = time.monotonic() + req.time_limit
    with subprocess.Popen([sys.executable, "-I", "-m", "exuvia.sources"],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
        try:
            data = payload
            while True:
                if req.is_cancelled():
                    return ExecResult(False, "cancelled")
                if time.monotonic() >= deadline:
                    return ExecResult(False, f"Source query timed out after {req.time_limit:g} seconds.")
                try:
                    out, _ = proc.communicate(data, timeout=0.2)
                    break
                except subprocess.TimeoutExpired:
                    data = None
            if proc.returncode:
                return ExecResult(False, "The hub database reader stopped unexpectedly.")
            return ExecResult.from_runner(json.loads(out))
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.communicate()


def _postgres(value: str, sql: str, dest: Path) -> dict:
    import adbc_driver_postgresql.dbapi as pg

    from .runner import save_artifact

    with pg.connect(value) as conn, conn.cursor() as cursor:
        cursor.execute("SET TRANSACTION READ ONLY")
        cursor.execute(sql)
        with cursor.fetch_record_batch() as reader:
            return save_artifact(reader, dest)


def _oracle(value: str, sql: str, dest: Path) -> dict:
    import oracledb
    import pyarrow as pa

    from .runner import save_artifact

    with oracledb.connect(**json.loads(value)) as conn:
        with conn.cursor() as cursor:
            cursor.execute("SET TRANSACTION READ ONLY")
        frames = conn.fetch_df_batches(statement=sql, size=8192, fetch_decimals=True)
        first = pa.table(next(frames))

        def batches():
            yield from first.to_batches()
            for frame in frames:
                yield from pa.table(frame).to_batches()

        with pa.RecordBatchReader.from_batches(first.schema, batches()) as reader:
            return save_artifact(reader, dest)


def _main() -> dict:
    kind, value, sql, tmp = json.load(sys.stdin.buffer)
    try:
        read = {"postgres": _postgres, "oracle": _oracle}[kind]
        return {"ok": True, **read(value, sql, Path(tmp))}
    except ImportError:
        return {"ok": False, "error": "Install exuvia[sources] on the hub for PostgreSQL and Oracle reads."}
    except Exception as exc:  # noqa: BLE001 - only pass a vendor code, never the driver's message
        code = getattr(exc, "sqlstate", "") or getattr(exc.args[0] if exc.args else None, "full_code", "")
        detail = f" ({code})" if re.fullmatch(r"[A-Z0-9]{5}|[A-Z]{3}-[0-9]{4,5}", str(code)) else ""
        return {"ok": False, "error": f"{kind} read failed{detail}. Check the query, column types and connection."}


if __name__ == "__main__":
    print(json.dumps(_main()))
