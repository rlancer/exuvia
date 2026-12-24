"""ClickHouse: the login, the client and the types that reading a hub
connection (sources.py) and publishing (destinations.py) share.

A login is one URL of ClickHouse's HTTP interface,
``https://user:password@host:8443/database``. Rows travel as Arrow. Some of
ClickHouse's types leave it as something else, without an error: a DateTime
as a plain integer, an Enum as its number, an IPv4 address as an integer. A
JSON or Dynamic column can't leave at all. So a read asks for the result's
types first, and has ClickHouse convert those columns.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

URL_HINT = ("https://user:password@host:8443/database, with special characters in the user and password "
            "percent-encoded")
# Seconds to wait for the server's next bytes. A read is stopped by its own
# time limit (sources.py), which this must not cut short.
READ_WAIT_S = 86_400
WRITE_WAIT_S = 3_600


def parse(url: str) -> dict[str, Any]:
    """The client's arguments for a login. The ValueError never quotes it."""
    try:
        u = urlsplit(url)
        ok = u.scheme in ("http", "https") and u.hostname and not u.query and not u.fragment
        port = u.port
    except ValueError:
        ok = port = None
    database = u.path.strip("/") if ok else ""
    if not ok or "/" in database or re.search(r"[\s\x00-\x1f]", url):
        raise ValueError(f"A ClickHouse login is one URL: {URL_HINT}.")
    return {
        "host": u.hostname, "port": port or (8443 if u.scheme == "https" else 8123), "interface": u.scheme,
        "username": unquote(u.username or "default"), "password": unquote(u.password or ""),
        "database": unquote(database) or None,
    }


def connect(url: str, wait: int, settings: dict[str, Any]) -> Any:
    """A client with ``settings``, less the ones the server doesn't know or
    the account may not change: one whose profile has ``readonly=1`` may
    change none, and needs none of them to be read-only."""
    import clickhouse_connect

    client = clickhouse_connect.get_client(**parse(url), send_receive_timeout=wait)
    for name, value in settings.items():
        known = client.server_settings.get(name)
        if known is not None and not known.readonly:
            client.set_client_setting(name, value)
    return client


def ident(name: str) -> str:
    return "`" + name.replace("\\", "\\\\").replace("`", "\\`") + "`"


def text(value: str) -> str:
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


class ReadError(Exception):
    """A problem with a query's result, about its columns only: shown as is."""


# -- types ---------------------------------------------------------------------
_QUOTED = r"'(?:[^'\\]|\\.|'')*'|`(?:[^`\\]|\\.)*`"
_TOKEN = re.compile(rf"{_QUOTED}|[(),]|[^'`(),]+", re.S)
_ELEMENT = re.compile(r"(`(?:[^`\\]|\\.)*`|[A-Za-z_]\w*)\s+(.+)", re.S)
_WIDE = ("Int128", "UInt128", "Int256", "UInt256")
_AS_TEXT = ("FixedString", "Enum8", "Enum16", "UUID", "IPv4", "IPv6", "JSON", "Object", "Nothing")


class NoArrowType(ValueError):
    """A type whose values mean nothing outside ClickHouse."""


def split_type(kind: str) -> tuple[str, list[str]]:
    """``Map(String, Array(Int8))`` -> ``("Map", ["String", "Array(Int8)"])``."""
    name, bracket, rest = kind.strip().partition("(")
    if not bracket:
        return name, []
    args, depth = [""], 0
    for token in _TOKEN.findall(rest[:rest.rindex(")")]):
        depth += (token == "(") - (token == ")")
        if token == "," and not depth:
            args.append("")
        else:
            args[-1] += token
    return name.strip(), [a.strip() for a in args]


def base_type(kind: str) -> str:
    """The type inside ``Nullable`` and ``LowCardinality``."""
    name, args = split_type(kind)
    return base_type(args[0]) if name in ("Nullable", "LowCardinality") else kind.strip()


def arrow_type(kind: str, wide: list[str]) -> str:
    """The ClickHouse type to convert ``kind`` to so that Arrow and Parquet
    keep its values. Numbers with more digits than a decimal holds become
    text, and are added to ``wide``."""
    name, args = split_type(kind)
    if name in _WIDE or (name == "Decimal" and int(args[0]) > 38):
        wide.append(kind)
        return "String"
    if name in _AS_TEXT:
        return "String"
    if name in ("Variant", "Dynamic"):  # any of their values can be null
        return "Nullable(String)"
    if name == "DateTime":
        return f"DateTime64({', '.join(['0', *args])})"
    if name == "BFloat16":
        return "Float32"
    if name == "LowCardinality":
        return arrow_type(args[0], wide)
    if name == "SimpleAggregateFunction":
        return arrow_type(args[1], wide)
    if name == "AggregateFunction":
        raise NoArrowType(kind)
    if name == "Nullable":
        inner = arrow_type(args[0], wide)
        return inner if inner.startswith("Nullable(") else f"Nullable({inner})"
    if name in ("Array", "Map"):
        return f"{name}({', '.join(arrow_type(a, wide) for a in args)})"
    if name in ("Tuple", "Nested"):
        elements = []
        for a in args:
            named = _ELEMENT.fullmatch(a)
            elements.append(f"{named[1]} {arrow_type(named[2], wide)}" if named else arrow_type(a, wide))
        return f"{name}({', '.join(elements)})"
    return kind.strip()


# -- reading -------------------------------------------------------------------
def read(url: str, sql: str, dest: Path) -> dict:
    """Run ``sql``, one SELECT, and store its rows (sources.py)."""
    import pyarrow as pa

    from .runner import save_artifact

    client = connect(url, READ_WAIT_S, {
        "readonly": 2,  # no writes; 1 would also refuse the next setting
        # A cancelled or timed out run kills this process: stop its query too.
        "cancel_http_readonly_queries_on_client_close": 1,
    })
    try:
        notes, replace = [], []
        for name, kind, *_ in client.query(f"DESCRIBE TABLE (\n{sql}\n)").result_rows:
            wide: list[str] = []
            try:
                to = arrow_type(kind, wide)
            except NoArrowType:
                raise ReadError(f"Column {name} is an unfinished aggregate. Finish it in the query, "
                                "with the function's -Merge form or finalizeAggregation.") from None
            if to != kind:
                replace.append(f"CAST({ident(name)} AS {to}) AS {ident(name)}")
            if wide:
                notes.append(f"exuvia: column {name} is {kind}, which can have more than the 38 digits a decimal "
                             "holds, so it is stored as text. Cast it in the query, e.g. to Decimal(38, 2), "
                             "to store a decimal.\n")
        if replace:
            sql = f"SELECT * REPLACE ({', '.join(replace)}) FROM (\n{sql}\n)"
        with pa.ipc.open_stream(client.raw_stream(sql, fmt="ArrowStream")) as stream:
            with pa.RecordBatchReader.from_batches(stream.schema, _checked(stream)) as rows:
                return {**save_artifact(rows, dest), "notes": notes}
    finally:
        client.close()


def _checked(stream: Any) -> Any:
    """``stream``'s batches. ClickHouse has already answered "200 OK" when a
    query fails after its first rows, and its strings can hold any bytes."""
    import pyarrow as pa
    from urllib3.exceptions import HTTPError

    while True:
        try:
            batch = stream.read_next_batch()
        except StopIteration:
            return
        except (HTTPError, OSError, pa.ArrowInvalid):
            raise ReadError("ClickHouse stopped part-way through the result: the query failed after its first "
                            "rows, or the connection was lost. The server's system.query_log says which.") from None
        for field, column in zip(batch.schema, batch.columns, strict=True):
            try:
                column.validate(full=True)
            except pa.ArrowInvalid:
                raise ReadError(f"Column {field.name} has bytes that are not UTF-8 text. "
                                "Read it with hex() or base64Encode() in the query.") from None
        yield batch


def error_code(exc: Exception) -> str:
    """ClickHouse's own name for what went wrong, such as UNKNOWN_TABLE: the
    rest of its message stays on the hub."""
    found = re.search(r"\bcode: (\d+)\b.*\(([A-Z][A-Z0-9_]+)\)", str(exc), re.S)
    return f"{found[2]}, code {found[1]}" if found else ""
