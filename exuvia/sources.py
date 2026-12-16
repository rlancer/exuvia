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
                name: str, req: ExecRequest, on_log: Callable[[str], None] | None = None) -> ExecResult:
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
            result = _read(req, json.dumps([*source, sql, tmp]).encode(), on_log)
            if result.ok:
                path = Path(result.artifact_path)
                final = req.out_dir / path.name
                if not final.exists():
                    path.replace(final)
                result.artifact_path = str(final)
            return result
    except Exception:  # noqa: BLE001 - a driver or key error can include credentials
        return ExecResult(False, f"Could not read {name}. Ask an admin to check the connection and hub key.")


def _read(req: ExecRequest, payload: bytes, on_log: Callable[[str], None] | None = None) -> ExecResult:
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
            result = json.loads(out)
            for note in result.get("notes") or [] if on_log else []:
                on_log(note)
            return ExecResult.from_runner(result)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.communicate()


class SourceError(Exception):
    """A problem with the query's result, about its columns only: shown as is."""


def _decimal(typmod: int):
    """The Arrow decimal for PostgreSQL's numeric(p,s) type modifier, or None
    when there is no modifier or the precision is above 38 digits: DuckDB
    reads a wider Parquet decimal as a binary float, losing digits."""
    import pyarrow as pa

    if typmod < 4:  # -1: unconstrained numeric, any precision and scale
        return None
    precision = ((typmod - 4) >> 16) & 0xFFFF
    scale = (((typmod - 4) & 0x7FF) ^ 1024) - 1024  # 11-bit signed since PostgreSQL 15
    # A negative scale rounds to tens, hundreds, ...: whole numbers with that
    # many more digits. A scale above the precision has only fraction digits.
    precision, scale = max(precision - min(scale, 0), scale), max(scale, 0)
    return pa.decimal128(precision, scale) if 1 <= precision <= 38 else None


def _typed(reader, notes: list[str]):
    """ADBC returns NUMERIC as text, since its precision can exceed any Arrow
    decimal. A column declared numeric(p,s) becomes that exact decimal (never
    a binary float); one without a declared precision, or wider than 38
    digits, stays plain text."""
    import pyarrow as pa

    fields, casts = [], {}
    for i, field in enumerate(reader.schema):
        meta = field.metadata or {}
        if meta.get(b"POSTGRESQL:type") == b"numeric":
            try:
                target = _decimal(int(meta.get(b"POSTGRESQL:typmod", b"-1")))
            except ValueError:
                target = None
            if target is None:
                notes.append(f"exuvia: column {field.name} is numeric without a precision of at most 38, "
                             "so it is stored as text. Cast it in the query, e.g. to numeric(18,2), "
                             "to store a decimal.\n")
            casts[i] = target or pa.string()
            field = field.with_type(casts[i])
        fields.append(field)
    if not casts:
        return reader
    schema = pa.schema(fields, metadata=reader.schema.metadata)

    def batches():
        for batch in reader:
            columns = list(batch.columns)
            for i, target in casts.items():
                text = columns[i].storage if isinstance(columns[i], pa.ExtensionArray) else columns[i]
                try:
                    columns[i] = text.cast(target)
                except pa.ArrowInvalid:
                    raise SourceError(
                        f"Column {schema.field(i).name} has a value {target} cannot hold, such as NaN. "
                        "Filter it out or cast the column to float8 or text in the query.") from None
            yield pa.RecordBatch.from_arrays(columns, schema=schema)

    return pa.RecordBatchReader.from_batches(schema, batches())


def _postgres(value: str, sql: str, dest: Path) -> dict:
    import adbc_driver_postgresql.dbapi as pg

    from .runner import save_artifact

    notes: list[str] = []
    with pg.connect(value) as conn, conn.cursor() as cursor:
        cursor.execute("SET TRANSACTION READ ONLY")
        cursor.execute(sql)
        with cursor.fetch_record_batch() as reader:
            return {**save_artifact(_typed(reader, notes), dest), "notes": notes}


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
    except SourceError as exc:
        return {"ok": False, "error": str(exc)}
    except Exception as exc:  # noqa: BLE001 - only pass a vendor code, never the driver's message
        code = getattr(exc, "sqlstate", "") or getattr(exc.args[0] if exc.args else None, "full_code", "")
        detail = f" ({code})" if re.fullmatch(r"[A-Z0-9]{5}|[A-Z]{3}-[0-9]{4,5}", str(code)) else ""
        return {"ok": False, "error": f"{kind} read failed{detail}. Check the query, column types and connection."}


if __name__ == "__main__":
    print(json.dumps(_main()))
