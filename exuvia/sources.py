"""Read a granted SQL source on the hub, including for remote executors.

Only this trusted reader gets the connection details, on stdin. It imports
no project code. By default, each attempt uses a pre-warmed, single-use
process with a fresh database session, a hard timeout and cancellable driver
calls. Only metadata crosses back.

Opt-in PostgreSQL session reuse (``EXUVIA_SOURCE_REUSE_SESSIONS=1``) keeps
per-project, credential-keyed reader subprocesses between attempts and runs
``ROLLBACK`` and ``DISCARD ALL`` after each read-only transaction, discarding
the session on any error, timeout, cancellation, revocation or rotation.
"""

from __future__ import annotations

import hashlib
import importlib
import json
import os
import queue
import re
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

from . import clickhouse
from .credfiles import CredentialFileError

if TYPE_CHECKING:
    from .executor import ExecRequest, ExecResult

_WARM_IMPORTS = (
    "pyarrow",
    "pyarrow.parquet",
    "adbc_driver_postgresql",
    "adbc_driver_manager",
    "oracledb",
    "clickhouse_connect",
)

SESSION_IDLE_S = 60.0
SESSION_MAX_AGE_S = 600.0
SESSION_MAX_USES = 100
SESSION_POOL_MAX = 4
SESSION_RESET_TIMEOUT_S = 5.0


def warm_source_readers() -> int:
    """Idle single-use source readers kept warm on a hub (default 2, 0 disables)."""
    raw = os.environ.get("EXUVIA_SOURCE_WARM_READERS", "").strip()
    if not raw:
        return 2
    try:
        return max(0, min(int(raw), 8))
    except ValueError:
        return 2


def reuse_sessions() -> bool:
    """Whether opt-in PostgreSQL session reuse is enabled (off by default)."""
    return os.environ.get("EXUVIA_SOURCE_REUSE_SESSIONS", "").strip().lower() in ("1", "true", "yes", "on")


def _kill_proc(proc: subprocess.Popen[bytes]) -> None:
    from .pool import kill

    kill(proc)
    try:
        proc.wait(timeout=2)
    except subprocess.TimeoutExpired:
        proc.kill()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            pass


@dataclass
class _PooledSession:
    proc: subprocess.Popen[bytes]
    created_at: float
    last_used_at: float
    uses: int = 0


class SourcePool:
    """Pre-warmed, single-use source reader processes, plus opt-in per-project
    PostgreSQL session reuse when ``EXUVIA_SOURCE_REUSE_SESSIONS=1``."""

    def __init__(self, size: int | None = None):
        self.size = max(0, warm_source_readers() if size is None else size)
        self._idle: list[subprocess.Popen[bytes]] = []
        self._sessions: dict[tuple[str, str, str], list[_PooledSession]] = {}
        self._lock = threading.Lock()
        self._closed = False
        self._refilling = False
        self._generation = 0
        self._project_gen: dict[str, int] = {}

    def _spawn(self) -> subprocess.Popen[bytes]:
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        return subprocess.Popen(
            [sys.executable, "-I", "-m", "exuvia.sources", "--warm"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            creationflags=flags,
            start_new_session=sys.platform != "win32",
        )

    def _refill(self) -> None:
        try:
            while True:
                with self._lock:
                    self._idle = [p for p in self._idle if p.poll() is None]
                    if self._closed or len(self._idle) >= self.size:
                        self._refilling = False
                        return
                proc = self._spawn()
                with self._lock:
                    if self._closed:
                        _kill_proc(proc)
                        self._refilling = False
                        return
                    self._idle.append(proc)
        except BaseException:
            with self._lock:
                self._refilling = False
            raise

    def _start_refill(self) -> None:
        with self._lock:
            if self._refilling or self._closed or not self.size:
                return
            self._refilling = True
        threading.Thread(target=self._refill, daemon=True).start()

    def start(self) -> None:
        self._start_refill()

    def idle(self) -> int:
        with self._lock:
            return sum(1 for p in self._idle if p.poll() is None)

    def take(self) -> subprocess.Popen[bytes]:
        """One warm, single-use source reader (or a freshly started one)."""
        with self._lock:
            while self._idle:
                proc = self._idle.pop(0)
                if proc.poll() is None:
                    break
            else:
                proc = None
        self._start_refill()
        return proc or self._spawn()

    def _gen(self, project: str) -> tuple[int, int]:
        return self._generation, self._project_gen.get(project, 0)

    def _prune_locked(self, now: float) -> list[subprocess.Popen[bytes]]:
        drop: list[subprocess.Popen[bytes]] = []
        for key in list(self._sessions):
            kept: list[_PooledSession] = []
            for s in self._sessions[key]:
                expired = (
                    s.proc.poll() is not None
                    or now - s.last_used_at >= SESSION_IDLE_S
                    or now - s.created_at >= SESSION_MAX_AGE_S
                    or s.uses >= SESSION_MAX_USES
                )
                if expired:
                    drop.append(s.proc)
                else:
                    kept.append(s)
            if kept:
                self._sessions[key] = kept
            else:
                del self._sessions[key]
        return drop

    def _drop_others(self, connection: tuple[str, str], keep: tuple[str, str, str] | None) -> list[subprocess.Popen[bytes]]:
        """Take out the idle sessions of a project's connection that logged in
        with anything but the login it has now (``keep``)."""
        with self._lock:
            old = [k for k in self._sessions if k[:2] == connection and k != keep]
            return [s.proc for k in old for s in self._sessions.pop(k)]

    def drop_connection(self, project: str, name: str) -> None:
        """Its login can't be read any more: end the sessions that used it."""
        for proc in self._drop_others((project, name), None):
            _kill_proc(proc)

    def take_session(self, key: tuple[str, str, str]) -> tuple[_PooledSession | None, tuple[int, int]]:
        """Take an idle verified session for ``(project, resource_name, value_hash)``."""
        now = time.monotonic()
        drop = self._drop_others(key[:2], key)
        with self._lock:
            drop += self._prune_locked(now)
            gen = self._gen(key[0])
            bucket = self._sessions.get(key)
            session = bucket.pop() if bucket else None
            if bucket is not None and not bucket:
                del self._sessions[key]
        for proc in drop:
            _kill_proc(proc)
        return session, gen

    def release_session(self, key: tuple[str, str, str], session: _PooledSession, gen: tuple[int, int]) -> None:
        """Wait in the background for ``ROLLBACK`` + ``DISCARD ALL`` confirmation,
        then return the session to the idle pool — or kill it if anything is uncertain."""

        def _finish() -> None:
            ok = False
            try:
                assert session.proc.stdout is not None
                line, err = _readline_until(
                    session.proc.stdout,
                    time.monotonic() + SESSION_RESET_TIMEOUT_S,
                    lambda: self._closed,
                )
                if err is None and line:
                    ok = json.loads(line).get("reset") is True
            except Exception:  # noqa: BLE001 - uncertain cleanup always discards the session
                ok = False
            if not ok or session.proc.poll() is not None:
                _kill_proc(session.proc)
                return
            now = time.monotonic()
            session.last_used_at = now
            drop: list[subprocess.Popen[bytes]] = []
            with self._lock:
                if (
                    self._closed
                    or self._gen(key[0]) != gen
                    or session.uses >= SESSION_MAX_USES
                    or now - session.created_at >= SESSION_MAX_AGE_S
                ):
                    drop.append(session.proc)
                else:
                    drop.extend(self._prune_locked(now))
                    self._sessions.setdefault(key, []).append(session)
                    # Cap total idle sessions across the hub by evicting the oldest-used.
                    while sum(len(v) for v in self._sessions.values()) > SESSION_POOL_MAX:
                        oldest_key = min(self._sessions, key=lambda k: self._sessions[k][0].last_used_at)
                        victim = self._sessions[oldest_key].pop(0)
                        if not self._sessions[oldest_key]:
                            del self._sessions[oldest_key]
                        drop.append(victim.proc)
            for proc in drop:
                _kill_proc(proc)

        threading.Thread(target=_finish, daemon=True).start()

    def session_count(self) -> int:
        with self._lock:
            return sum(len(v) for v in self._sessions.values())

    def invalidate(self, projects: list[str] | None = None) -> None:
        """Drop and kill idle pooled sessions on revocation, rotation or deletion,
        and prevent in-flight sessions from returning to the pool."""
        drop: list[subprocess.Popen[bytes]] = []
        with self._lock:
            if projects is None:
                self._generation += 1
                for bucket in self._sessions.values():
                    drop.extend(s.proc for s in bucket)
                self._sessions.clear()
            else:
                target = set(projects)
                for pid in target:
                    self._project_gen[pid] = self._project_gen.get(pid, 0) + 1
                for key in list(self._sessions):
                    if key[0] in target:
                        drop.extend(s.proc for s in self._sessions.pop(key))
        for proc in drop:
            _kill_proc(proc)

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._generation += 1
            idle, self._idle = self._idle, []
            sessions = [s.proc for bucket in self._sessions.values() for s in bucket]
            self._sessions.clear()
        for p in (*idle, *sessions):
            _kill_proc(p)


def _readline_until(stream: Any, deadline: float, is_cancelled: Callable[[], bool]) -> tuple[bytes | None, str | None]:
    """Read one line from ``stream`` while honouring cancellation and ``deadline``.
    Returns ``(line, None)`` on read/EOF or ``(None, reason)`` on cancel/timeout."""
    box: queue.Queue[bytes] = queue.Queue(maxsize=1)

    def _reader() -> None:
        try:
            box.put(stream.readline())
        except Exception:  # noqa: BLE001 - closed pipe after kill
            box.put(b"")

    threading.Thread(target=_reader, daemon=True).start()
    while True:
        if is_cancelled():
            return None, "cancelled"
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return None, "timeout"
        try:
            return box.get(timeout=min(0.2, remaining)), None
        except queue.Empty:
            continue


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


def read_source(
    resolve: Callable[[str], tuple[str, str] | None] | None,
    name: str,
    req: ExecRequest,
    on_log: Callable[[str], None] | None = None,
    pool: SourcePool | None = None,
    *,
    project: str | None = None,
) -> ExecResult:
    from .executor import ExecResult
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
        try:
            source = resolve(name)
        except CredentialFileError as e:
            if pool is not None and project:
                pool.drop_connection(project, name)
            return ExecResult(False, f"The credential file for connection {name} {e}. Ask the hub's operator to check it.")
        if not source:
            return ExecResult(False, f"Request access to connection {name} in Settings → Environment.")
        if req.is_cancelled():
            return ExecResult(False, "cancelled")
        req.out_dir.mkdir(parents=True, exist_ok=True)
        kind, value = source
        with tempfile.TemporaryDirectory(dir=req.out_dir) as tmp:
            if pool is not None and project and kind == "postgres" and reuse_sessions():
                result = _read_session(req, pool, project, name, value, sql, tmp, on_log)
            else:
                payload = json.dumps([kind, value, sql, tmp]).encode() + b"\n"
                result = _read(req, payload, on_log, pool)
            if result.ok:
                path = Path(result.artifact_path)
                final = req.out_dir / path.name
                if not final.exists():
                    path.replace(final)
                result.artifact_path = str(final)
            return result
    except Exception:  # noqa: BLE001 - a driver or key error can include credentials
        return ExecResult(False, f"Could not read {name}. Ask an admin to check the connection and hub key.")


def _finish_result(raw: bytes, on_log: Callable[[str], None] | None) -> ExecResult:
    from .executor import ExecResult

    result = json.loads(raw)
    for note in result.get("notes") or [] if on_log else []:
        on_log(note)
    return ExecResult.from_runner(result)


def _read(
    req: ExecRequest,
    payload: bytes,
    on_log: Callable[[str], None] | None = None,
    pool: SourcePool | None = None,
) -> ExecResult:
    from .executor import ExecResult

    deadline = time.monotonic() + req.time_limit
    if pool is not None:
        proc = pool.take()
    else:
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        proc = subprocess.Popen(
            [sys.executable, "-I", "-m", "exuvia.sources"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            creationflags=flags,
            start_new_session=sys.platform != "win32",
        )
    try:
        assert proc.stdin is not None and proc.stdout is not None
        try:
            proc.stdin.write(payload)
            proc.stdin.close()
        except OSError:
            return ExecResult(False, "The hub database reader stopped unexpectedly.")
        line, reason = _readline_until(proc.stdout, deadline, req.is_cancelled)
        if reason == "cancelled":
            return ExecResult(False, "cancelled")
        if reason == "timeout":
            return ExecResult(False, f"Source query timed out after {req.time_limit:g} seconds.")
        if not line:
            return ExecResult(False, "The hub database reader stopped unexpectedly.")
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            pass
        if proc.returncode:
            return ExecResult(False, "The hub database reader stopped unexpectedly.")
        return _finish_result(line, on_log)
    finally:
        if proc.poll() is None:
            _kill_proc(proc)


def _read_session(
    req: ExecRequest,
    pool: SourcePool,
    project: str,
    name: str,
    value: str,
    sql: str,
    tmp: str,
    on_log: Callable[[str], None] | None = None,
) -> ExecResult:
    from .executor import ExecResult

    key = (project, name, hashlib.sha256(value.encode()).hexdigest())
    deadline = time.monotonic() + req.time_limit

    for attempt in range(2):
        session, gen = pool.take_session(key)
        reused = session is not None
        if session is None:
            now = time.monotonic()
            session = _PooledSession(pool.take(), created_at=now, last_used_at=now)
            msg = json.dumps({"mode": "session", "kind": "postgres", "value": value, "sql": sql, "tmp": tmp}).encode() + b"\n"
        else:
            msg = json.dumps({"sql": sql, "tmp": tmp}).encode() + b"\n"
        proc = session.proc
        released = False
        try:
            assert proc.stdin is not None and proc.stdout is not None
            try:
                proc.stdin.write(msg)
                proc.stdin.flush()
            except OSError:
                _kill_proc(proc)
                if reused and attempt == 0:
                    continue
                return ExecResult(False, "The hub database reader stopped unexpectedly.")
            line, reason = _readline_until(proc.stdout, deadline, req.is_cancelled)
            if reason == "cancelled":
                return ExecResult(False, "cancelled")
            if reason == "timeout":
                return ExecResult(False, f"Source query timed out after {req.time_limit:g} seconds.")
            if not line:
                _kill_proc(proc)
                if reused and attempt == 0:
                    continue
                return ExecResult(False, "The hub database reader stopped unexpectedly.")
            result = json.loads(line)
            if result.get("ok") and result.get("reusable"):
                session.uses += 1
                pool.release_session(key, session, gen)
                released = True
            for note in result.get("notes") or [] if on_log else []:
                on_log(note)
            return ExecResult.from_runner(result)
        finally:
            if not released:
                _kill_proc(proc)
    return ExecResult(False, "The hub database reader stopped unexpectedly.")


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


def _pg_exec(conn: Any, sql: str) -> None:
    import adbc_driver_manager

    with adbc_driver_manager.AdbcStatement(conn) as stmt:
        stmt.set_sql_query(sql)
        stmt.execute_update()


def _postgres_query(conn: Any, sql: str, dest: Path) -> dict:
    import adbc_driver_manager
    import pyarrow as pa

    from .runner import save_artifact

    notes: list[str] = []
    _pg_exec(conn, "BEGIN TRANSACTION READ ONLY")
    with adbc_driver_manager.AdbcStatement(conn) as stmt:
        stmt.set_sql_query(sql)
        stream, _ = stmt.execute_query()
        with pa.RecordBatchReader._import_from_c(stream.address) as reader:
            return {**save_artifact(_typed(reader, notes), dest), "notes": notes}


def _postgres(value: str, sql: str, dest: Path) -> dict:
    import adbc_driver_manager
    import adbc_driver_postgresql

    db = adbc_driver_postgresql.connect(value)
    conn = None
    try:
        conn = adbc_driver_manager.AdbcConnection(db)
        return _postgres_query(conn, sql, dest)
    finally:
        if conn is not None:
            conn.close()
        db.close()


def _oracle_projection(sql, columns, driver):
    """Describe before fetching. The driver's Arrow schema has already lost
    the distinction between NUMBER and DOUBLE, and between timestamp kinds.
    Ask Oracle for exact text only for the columns the driver would round.
    """
    # A signed year keeps BC dates from being parsed as AD. The leading
    # space Oracle emits for positive years is not part of an ISO timestamp.
    timestamp_format = "'SYYYY-MM-DD HH24:MI:SS.FF9', 'NLS_CALENDAR=Gregorian'"
    select = []
    conversions = {}
    for index, col in enumerate(columns):
        name = '"' + col.name.replace('"', '""') + '"'
        ref = f"src.{name}"
        kind = col.type_code
        precision, scale = col.precision or 0, col.scale or 0
        if kind == driver.DB_TYPE_NUMBER and not (1 <= precision <= 38 and 0 <= scale <= precision):
            select.append(f"TO_CHAR({ref}, 'TM9', 'NLS_NUMERIC_CHARACTERS=''.,''') AS {name}")
            conversions[index] = "number"
        elif kind in (driver.DB_TYPE_TIMESTAMP_TZ, driver.DB_TYPE_TIMESTAMP_LTZ):
            if kind == driver.DB_TYPE_TIMESTAMP_LTZ:
                ref = f"CAST({ref} AS TIMESTAMP(9) WITH TIME ZONE)"
            select.append(f"LTRIM(TO_CHAR(SYS_EXTRACT_UTC({ref}), {timestamp_format})) AS {name}")
            conversions[index] = "utc"
        elif kind == driver.DB_TYPE_TIMESTAMP and scale > 6:
            select.append(f"LTRIM(TO_CHAR({ref}, {timestamp_format})) AS {name}")
            conversions[index] = "ns"
        else:
            select.append(ref)
    if conversions:
        sql = f"SELECT {', '.join(select)} FROM (\n{sql}\n) src"
    return sql, conversions


def _oracle_table(frame, conversions, schema=None):
    """Keep one Parquet schema across batches. Never rescale with rounding."""
    from decimal import Decimal, InvalidOperation

    import pyarrow as pa

    table = pa.table(frame)
    for index, kind in conversions.items():
        column = table.column(index)
        if kind == "number":
            try:
                values = [None if v is None else Decimal(v) for v in column.to_pylist()]
                if schema is None:
                    scale = max((-v.as_tuple().exponent for v in values if v is not None), default=0)
                    if scale > 38:
                        raise ValueError("Scale exceeds Parquet precision")
                    dtype = pa.decimal128(38, max(scale, 0))
                else:
                    dtype = schema.field(index).type
                exact = pa.array(values, type=dtype)
            except (InvalidOperation, ValueError, OverflowError) as exc:
                raise SourceError(
                    f"Oracle NUMBER column {table.column_names[index]} does not fit the decimal "
                    "precision or scale chosen from the first batch. "
                    "Cast to an appropriate NUMBER(p,s) or use TO_CHAR in the source query."
                ) from exc
        else:
            try:
                exact = column.cast(pa.timestamp("ns"))
                if kind == "utc":
                    # DuckDB's TIMESTAMPTZ represents instants in microseconds.
                    exact = exact.cast(pa.timestamp("us", tz="UTC"))
            except ValueError as exc:
                raise SourceError(
                    f"Oracle timestamp column {table.column_names[index]} exceeds the supported "
                    "nanosecond range or UTC microsecond precision. "
                    "Use SYS_EXTRACT_UTC for zoned values and TO_CHAR with FF9 for exact text."
                ) from exc
        table = table.set_column(index, table.column_names[index], exact)
    return table


def _oracle(value: str, sql: str, dest: Path) -> dict:
    import oracledb
    import pyarrow as pa

    from .runner import save_artifact

    # A cached parse can reuse the default NUMBER conversion even when
    # fetch_df_batches requests decimals. Each connection runs one query.
    with oracledb.connect(**json.loads(value), stmtcachesize=0) as conn:
        with conn.cursor() as cursor:
            cursor.execute("SET TRANSACTION READ ONLY")
            cursor.parse(sql)
            sql, conversions = _oracle_projection(sql, cursor.description, oracledb)
        frames = conn.fetch_df_batches(statement=sql, size=8192, fetch_decimals=True)
        first = _oracle_table(next(frames), conversions)

        def batches():
            yield from first.to_batches()
            for frame in frames:
                yield from _oracle_table(frame, conversions, first.schema).to_batches()

        with pa.RecordBatchReader.from_batches(first.schema, batches()) as reader:
            return save_artifact(reader, dest)


def _error_result(kind: str, exc: Exception) -> dict:
    if isinstance(exc, ImportError):
        return {"ok": False, "error": "Install exuvia[sources] on the hub for database reads."}
    if isinstance(exc, (SourceError, clickhouse.ReadError)):
        return {"ok": False, "error": str(exc)}
    # Only pass a vendor code, never the driver's message (which can include credentials).
    code = getattr(exc, "sqlstate", "") or getattr(exc.args[0] if exc.args else None, "full_code", "")
    if not re.fullmatch(r"[A-Z0-9]{5}|[A-Z]{3}-[0-9]{4,5}", str(code)):
        code = clickhouse.error_code(exc) if kind == "clickhouse" else ""
    detail = f" ({code})" if code else ""
    return {"ok": False, "error": f"{kind} read failed{detail}. Check the query, column types and connection."}


def _run_once(kind: str, value: str, sql: str, tmp: str) -> dict:
    try:
        read = {"postgres": _postgres, "oracle": _oracle, "clickhouse": clickhouse.read}[kind]
        return {"ok": True, **read(value, sql, Path(tmp))}
    except Exception as exc:  # noqa: BLE001 - sanitized in _error_result
        return _error_result(kind, exc)


def _write_line(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()


def _session_loop(first: dict) -> None:
    """Serve repeated read-only PostgreSQL queries on one session, resetting
    with ``ROLLBACK`` and ``DISCARD ALL`` after each successful run and exiting
    immediately on any error or failed reset."""
    db = conn = None
    try:
        import adbc_driver_manager
        import adbc_driver_postgresql

        db = adbc_driver_postgresql.connect(first["value"])
        conn = adbc_driver_manager.AdbcConnection(db)
        req: dict | None = first
        while req is not None:
            try:
                saved = _postgres_query(conn, req["sql"], Path(req["tmp"]))
            except Exception as exc:  # noqa: BLE001 - sanitized in _error_result; never reuse after an error
                _write_line({**_error_result("postgres", exc), "reusable": False})
                return
            _write_line({"ok": True, **saved, "reusable": True})
            try:
                _pg_exec(conn, "ROLLBACK")
                _pg_exec(conn, "DISCARD ALL")
            except Exception:  # noqa: BLE001 - uncertain reset: signal discard and exit
                _write_line({"reset": False})
                return
            _write_line({"reset": True})
            line = sys.stdin.buffer.readline()
            if not line:
                return
            req = json.loads(line)
    except Exception as exc:  # noqa: BLE001 - sanitized in _error_result
        _write_line({**_error_result("postgres", exc), "reusable": False})
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:  # noqa: BLE001 - best-effort close on exit
                pass
        if db is not None:
            try:
                db.close()
            except Exception:  # noqa: BLE001 - best-effort close on exit
                pass


def _warm() -> None:
    for mod in _WARM_IMPORTS:
        try:
            importlib.import_module(mod)
        except ImportError:
            pass
    try:
        from .runner import save_artifact  # noqa: F401 - pre-import for first read
    except ImportError:
        pass
    line = sys.stdin.buffer.readline()
    if not line:
        return
    req = json.loads(line)
    if isinstance(req, dict) and req.get("mode") == "session" and req.get("kind") == "postgres":
        _session_loop(req)
        return
    kind, value, sql, tmp = req
    _write_line(_run_once(kind, value, sql, tmp))


def _main() -> dict:
    kind, value, sql, tmp = json.load(sys.stdin.buffer)
    return _run_once(kind, value, sql, tmp)


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--warm":
        _warm()
    else:
        print(json.dumps(_main()))
