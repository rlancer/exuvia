"""Read Google Sheets, read-only, from Exuvia SQL and Python nodes.

In a SQL node, name the spreadsheet by its ID or its link, then the tab::

    -- attach: sheets = google_sheets
    select * from sheets."1BxiMVs0XRA5nFMdKvBdBZjgmUUqptlbs74OgvE2upms"."Orders"

In a Python node::

    from exuvia.connectors import google_sheets

    @exuvia.node()
    def orders():
        return google_sheets.read("https://docs.google.com/spreadsheets/d/<id>/edit", tab="Orders")

``GOOGLE_SHEETS_ACCESS_TOKEN`` is the OAuth 2.0 token both use: a hub's Google
Sheets integration sets it when a person connects an account in
Data → Connections & OAuth.

A tab is read whole on each run. Its first row names the columns. A column's
type is what all of its cells are: whole numbers, numbers, true/false, dates,
dates with a time, times; a column that mixes them is text. An empty cell and
one that shows an error (``#N/A``) are null.
"""

from __future__ import annotations

import datetime as dt
import math
import os
import random
import re
import time
from typing import Any, Mapping
from urllib.parse import parse_qs, quote, urlsplit

import httpx

from exuvia.attach import AttachError, Connector
from exuvia.nethttp import client_options

TOKEN_ENV = "GOOGLE_SHEETS_ACCESS_TOKEN"
CONNECT = "Data → Connections & OAuth"
_BASE = "https://sheets.googleapis.com/v4/spreadsheets"
# Google ends a request of its own after 180 seconds.
_TIMEOUT = 190.0
# The read quota is counted by the minute, so a run waits for up to about one.
_RETRIES = 5
_ID = re.compile(r"[A-Za-z0-9_-]{20,128}")
_LINK_ID = re.compile(r"/spreadsheets/(?:u/\d+/)?d/([A-Za-z0-9_-]{20,128})(?:/|$)")
_ERRORS = frozenset({"#N/A", "#REF!", "#VALUE!", "#DIV/0!", "#NAME?", "#NUM!", "#NULL!", "#ERROR!"})
_EPOCH = dt.datetime(1899, 12, 30)


class GoogleSheetsError(AttachError):
    """A spreadsheet could not be read."""


def parse_link(spreadsheet: str) -> tuple[str, int | None]:
    """``(spreadsheet ID, tab ID)`` of a link or an ID; the tab is the one a link names, else None."""
    text = str(spreadsheet or "").strip()
    if _ID.fullmatch(text):
        return text, None
    parts = urlsplit(text)
    found = _LINK_ID.search(parts.path) if parts.hostname == "docs.google.com" else None
    if not found:
        raise ValueError(
            "Give a spreadsheet's link (https://docs.google.com/spreadsheets/d/…) or the ID in it. "
            "A link published to the web (/d/e/…) is not one the Sheets API reads."
        )
    gid = (parse_qs(parts.fragment).get("gid") or parse_qs(parts.query).get("gid") or [""])[0]
    return found.group(1), int(gid) if gid.isdecimal() else None


def _failure(r: httpx.Response) -> str:
    """What a person can do about an answer that is not the data."""
    message, status, reasons = "", "", set()
    try:
        error = r.json()["error"]
        message, status = str(error.get("message") or ""), str(error.get("status") or "")
        reasons = {d.get("reason") for d in error.get("details") or () if isinstance(d, dict)}
    except (ValueError, KeyError, TypeError, AttributeError):
        pass
    if r.status_code == 401:
        return f"Google did not accept the sign-in. Reconnect Google Sheets in {CONNECT}."
    if "SERVICE_DISABLED" in reasons:
        return "The Google Sheets API is off in the Google Cloud project of the sign-in: its admin enables it under APIs & Services."
    if "ACCESS_TOKEN_SCOPE_INSUFFICIENT" in reasons:
        return f"The sign-in may not read spreadsheets. Reconnect Google Sheets in {CONNECT} and leave the permission ticked."
    if r.status_code == 403:
        return "The connected Google account can't open this spreadsheet: share it with that account."
    if r.status_code == 404:
        return "There is no spreadsheet with this ID that the connected Google account can open."
    if r.status_code == 429:
        return "Google's limit on reads per minute is used up. Try again in a minute."
    if status == "FAILED_PRECONDITION":
        return "Google can't read this file as a spreadsheet. An Excel file in Drive has to be saved as Google Sheets first."
    return f"Google Sheets answered {r.status_code}{': ' + message[:300] if message else ''}"


class _Api:
    """The two reads of the Sheets API, over one connection."""

    def __init__(self, env: Mapping[str, str] | None = None, *, retries: int = _RETRIES, token_env: str = TOKEN_ENV) -> None:
        token = (os.environ if env is None else env).get(token_env, "").strip()
        if not token:
            raise GoogleSheetsError(f"Connect Google Sheets in {CONNECT}, or set {token_env}.")
        self.retries = retries
        self.client = httpx.Client(timeout=_TIMEOUT, headers={"Authorization": f"Bearer {token}"}, **client_options(_BASE))

    def __enter__(self) -> _Api:
        return self

    def __exit__(self, *exc: Any) -> None:
        self.client.close()

    def get(self, path: str, params: dict[str, str]) -> dict[str, Any]:
        for attempt in range(self.retries + 1):
            last = attempt == self.retries
            try:
                r = self.client.get(f"{_BASE}/{path}", params=params)
            except httpx.RequestError as e:
                if last:
                    raise GoogleSheetsError(f"Could not reach Google Sheets ({type(e).__name__}).") from None
            else:
                if r.is_success:
                    try:
                        body = r.json()
                    except ValueError:
                        body = None
                    if not isinstance(body, dict):
                        raise GoogleSheetsError("Google Sheets gave an answer that can't be read.")
                    return body
                if last or r.status_code not in (429, 500, 502, 503, 504):
                    raise GoogleSheetsError(_failure(r))
            time.sleep(2**attempt + random.random())
        raise AssertionError("unreachable")

    def tabs(self, sid: str) -> tuple[str, list[dict[str, Any]]]:
        """``(the spreadsheet's title, its tabs that hold cells)``."""
        got = self.get(sid, {"fields": "properties.title,sheets.properties(sheetId,title,sheetType,hidden,gridProperties(rowCount,columnCount))"})
        tabs = [s.get("properties") or {} for s in got.get("sheets") or ()]
        return str((got.get("properties") or {}).get("title") or ""), [
            t for t in tabs if t.get("sheetType", "GRID") == "GRID"
        ]

    def values(self, sid: str, cells: str) -> tuple[list[list[Any]], list[list[Any]]]:
        """The cells twice: with a date as a serial number, and as the text it shows."""
        path = f"{sid}/values/{quote(cells, safe='')}"
        serial, shown = (
            self.get(path, {"valueRenderOption": "UNFORMATTED_VALUE", "dateTimeRenderOption": option}).get("values") or []
            for option in ("SERIAL_NUMBER", "FORMATTED_STRING")
        )
        return serial, shown


def _is_number(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _text(v: Any) -> str:
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    return str(int(v)) if isinstance(v, float) and v.is_integer() else str(v)


def _column(serial: list[Any], shown: list[Any]) -> Any:
    """One column as an Arrow array. ``None`` is a cell with nothing to read."""
    import pyarrow as pa

    held = [(v, s) for v, s in zip(serial, shown, strict=True) if v is not None]
    # Only a date or a time is a number in one reading and text in the other.
    dated = [_is_number(v) and isinstance(s, str) for v, s in held]
    if held and all(dated):
        numbers = [v for v, _ in held]
        moments = None
        try:
            if all(0 <= n < 1 for n in numbers):
                kind, moments = pa.time64("us"), [None if v is None else _moment(v).time() for v in serial]
            elif all(float(n).is_integer() for n in numbers):
                kind, moments = pa.date32(), [None if v is None else _moment(v).date() for v in serial]
            elif all(abs(n) >= 366 for n in numbers):
                kind, moments = pa.timestamp("us"), [None if v is None else _moment(v) for v in serial]
        except OverflowError:
            moments = None
        if moments is not None:
            return pa.array(moments, kind)
        # Durations (26:30:00), or a mix: what the sheet shows says more than a number.
    elif held and not any(dated):
        numbers = [v for v, _ in held]
        if all(isinstance(v, bool) for v in numbers):
            return pa.array(serial, pa.bool_())
        if all(_is_number(v) for v in numbers):
            if all(float(v).is_integer() and abs(v) < 2**63 for v in numbers):
                return pa.array([None if v is None else int(v) for v in serial], pa.int64())
            return pa.array([None if v is None else float(v) for v in serial], pa.float64())
    return pa.array([None if v is None else _text(s) for v, s in zip(serial, shown, strict=True)], pa.string())


def _moment(serial: float) -> dt.datetime:
    # A serial number holds a time to about a microsecond: to the millisecond it is exact.
    return _EPOCH + dt.timedelta(milliseconds=round(serial * 86_400_000))


def _names(first: list[Any], width: int) -> list[str]:
    """A name for each column, each used once whatever its case, as DuckDB tells them apart."""
    out: list[str] = []
    seen: set[str] = set()
    for i in range(width):
        cell = first[i] if i < len(first) else None
        base = " ".join(_text(cell).split()) if cell is not None else ""
        base = base or f"column_{i + 1}"
        name, n = base, 2
        while name.lower() in seen:
            name, n = f"{base}_{n}", n + 1
        seen.add(name.lower())
        out.append(name)
    return out


def _table(serial: list[list[Any]], shown: list[list[Any]], header: bool) -> Any:
    """The cells as an Arrow table, without the rows and the nameless columns that hold nothing."""
    import pyarrow as pa

    width = max((len(r) for r in (*serial, *shown)), default=0)

    def clean(v: Any) -> Any:
        if v is None or v == "" or (isinstance(v, str) and v in _ERRORS) or (isinstance(v, float) and not math.isfinite(v)):
            return None
        return v

    def full(rows: list[list[Any]], n: int) -> list[list[Any]]:
        padded = [[*r, *([None] * (width - len(r)))] for r in rows] + [[None] * width for _ in range(n - len(rows))]
        return [[clean(v) for v in r] for r in padded]

    n = max(len(serial), len(shown))
    a, b = full(serial, n), full(shown, n)
    first: list[Any] = []
    if header and n:
        first, a, b = b[0], a[1:], b[1:]  # a date in the header is named as it shows
    # A cell someone cleared between the two readings holds nothing.
    kept = [
        ([v if s is not None else None for v, s in zip(r, t, strict=True)], t)
        for r, t in zip(a, b, strict=True)
        if any(v is not None and s is not None for v, s in zip(r, t, strict=True))
    ]
    names = _names(first, width)
    columns = {}
    for i, name in enumerate(names):
        cells = [r[i] for r, _ in kept]
        if (i >= len(first) or first[i] is None) and all(v is None for v in cells):
            continue
        columns[name] = _column(cells, [t[i] for _, t in kept])
    return pa.table(columns)


def _pick(title: str, tabs: list[dict[str, Any]], tab: str | None, gid: int | None) -> str:
    """The title of the tab asked for: by name, by the link's, else the first."""
    names = [str(t.get("title") or "") for t in tabs]
    if not names:
        raise GoogleSheetsError(f"The spreadsheet {title!r} has no tab of cells.")
    if tab:
        for name in names:
            if name == tab:
                return name
        for name in names:
            if name.lower() == tab.lower():
                return name
        raise GoogleSheetsError(f"The spreadsheet {title!r} has no tab {tab!r}. It has: {', '.join(names[:20])}.")
    if gid is not None:
        for t, name in zip(tabs, names, strict=True):
            if t.get("sheetId", 0) == gid:
                return name
        raise GoogleSheetsError(f"The tab this link names is not in the spreadsheet {title!r} any more. It has: {', '.join(names[:20])}.")
    return names[0]


def _cells(tab: str, cells: str = "") -> str:
    quoted = "'" + tab.replace("'", "''") + "'"
    return f"{quoted}!{cells}" if cells else quoted


def read(
    spreadsheet: str,
    tab: str | None = None,
    *,
    range: str | None = None,
    header: bool = True,
    token_env: str = TOKEN_ENV,
) -> Any:
    """A tab of a spreadsheet as a pandas DataFrame.

    ``spreadsheet`` is its link or its ID. ``tab`` is the tab's name; without
    one it is the tab the link names, else the first. ``range`` reads some of
    its cells (``"A3:F"``: columns A to F from row 3 on). ``header=False`` is
    for cells with no row of names: the columns are ``column_1``, ``column_2``…
    ``token_env`` is the variable of another connection, such as a second
    account's.
    """
    import pandas as pd

    sid, gid = parse_link(spreadsheet)
    if range is not None and not re.fullmatch(r"[A-Za-z]{0,3}[0-9]{0,8}(:[A-Za-z]{0,3}[0-9]{0,8})?", range.strip() or "!"):
        raise ValueError(f"range is cells such as 'A3:F' or 'B2:D40', without the tab's name, not {range!r}.")
    with _Api(token_env=token_env) as api:
        name = _pick(*api.tabs(sid), tab, gid)
        table = _table(*api.values(sid, _cells(name, (range or "").strip())), header)
    import pyarrow as pa

    whole = {pa.int64(): pd.Int64Dtype(), pa.bool_(): pd.BooleanDtype()}
    return table.to_pandas(types_mapper=whole.get, date_as_object=False)


def _references(sql: str, alias: str) -> list[tuple[str, str]]:
    """Each ``alias."spreadsheet"."tab"`` that ``sql`` names, once."""
    import duckdb

    from exuvia.sqltokens import tokenize

    tokens = [t for t in tokenize(sql) if t.kind != duckdb.token_type.comment]
    out: dict[tuple[str, str], None] = {}
    for i, t in enumerate(tokens[:-4]):
        if (t.name or "").lower() != alias.lower() or (i and tokens[i - 1].text == "."):
            continue
        if tokens[i + 1].text == "." and tokens[i + 3].text == ".":
            schema, tab = tokens[i + 2].name, tokens[i + 4].name
            if schema and tab:
                out[schema, tab] = None
    return list(out)


def _q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _attach(con: Any, alias: str, *, sql: str | None = None, env: Mapping[str, str] | None = None) -> None:
    """An in-memory database holding the tabs ``sql`` names: DuckDB asks for
    no table's name before it reads, so what to fetch is read from the SQL."""
    con.execute(f"ATTACH ':memory:' AS {_q(alias)}")
    asked = _references(sql, alias) if sql else []
    if not asked:
        if sql:
            raise GoogleSheetsError(
                f'Name the spreadsheet and the tab, each in double quotes: select * from {alias}."<spreadsheet ID or link>"."<tab>"'
            )
        return
    with _Api(env) as api:
        opened: dict[str, tuple[str, list[dict[str, Any]]]] = {}
        made: set[tuple[str, str]] = set()
        for schema, tab in asked:
            if (schema.lower(), tab.lower()) in made:
                continue
            made.add((schema.lower(), tab.lower()))
            try:
                sid, _gid = parse_link(schema)
            except ValueError as e:
                raise GoogleSheetsError(f"{alias}.{_q(schema)}: {e}") from None
            if sid not in opened:
                opened[sid] = api.tabs(sid)
            table = _table(*api.values(sid, _cells(_pick(*opened[sid], tab, None))), True)
            if not table.num_columns:
                raise GoogleSheetsError(f"The tab {tab!r} of the spreadsheet {opened[sid][0]!r} is empty.")
            con.execute(f"CREATE SCHEMA IF NOT EXISTS {_q(alias)}.{_q(schema)}")
            con.register("_exuvia_sheet", table)
            try:
                con.execute(f"CREATE TABLE {_q(alias)}.{_q(schema)}.{_q(tab)} AS SELECT * FROM _exuvia_sheet")
            finally:
                con.unregister("_exuvia_sheet")


class _GoogleSheetsConnector(Connector):
    """Attach Google Sheets to a SQL node (``-- attach: sheets = google_sheets``)."""

    def attach(self, con: Any, alias: str, *, sql: str | None = None) -> None:
        _attach(con, alias, sql=sql)

    def browse(
        self, manifest: dict[str, Any], *, schema: str | None, table: str | None, limit: int, env: Mapping[str, str]
    ) -> dict[str, Any]:
        """For the Data sources page (``catalogs.browse_catalog``): a schema is
        a spreadsheet, by its link or ID, and a table is one of its tabs."""
        import duckdb

        from exuvia.catalogs import _make_node_sql, _preview_query

        cid, alias = manifest["id"], manifest["default_alias"]
        out: dict[str, Any] = {"catalog": cid, "name": manifest["name"]}
        if not schema:
            # What an account can open is a list Google gives only with access to all of Drive.
            return {
                **out,
                "level": "schemas",
                "schemas": [],
                "open_label": "Spreadsheet link",
                "open_hint": "Paste the link of a spreadsheet the connected account can open.",
            }
        sid, gid = parse_link(schema)
        with _Api(env, retries=1) as api:
            title, tabs = api.tabs(sid)
            out.update(schema=sid, schema_title=title)
            if not table:
                rows = []
                for t in sorted(tabs, key=lambda t: gid is not None and t.get("sheetId", 0) != gid):
                    grid = t.get("gridProperties") or {}
                    size = f"{grid.get('rowCount', 0):,} rows × {grid.get('columnCount', 0):,} columns"
                    rows.append(
                        {
                            "schema": sid,
                            "name": t["title"],
                            "kind": "table",
                            "format": "hidden tab" if t.get("hidden") else "tab",
                            "description": size,
                            "qualified": f"{alias}.{_q(sid)}.{_q(t['title'])}",
                        }
                    )
                return {**out, "level": "tables", "stored": True, "tables": rows}
            name = _pick(title, tabs, table, None)
            found = _table(*api.values(sid, _cells(name, f"1:{limit + 1}")), True)
        if not found.num_columns:
            raise GoogleSheetsError(f"The tab {name!r} is empty.")
        con = duckdb.connect()
        try:
            con.register("_exuvia_sheet", found)
            columns, preview = _preview_query(con, "SELECT * FROM _exuvia_sheet", limit)
        finally:
            con.close()
        q = f"{alias}.{_q(sid)}.{_q(name)}"
        return {
            **out,
            "level": "preview",
            "stored": True,
            "table": name,
            "description": f"The tab {name} of the spreadsheet {title}.",
            "qualified": q,
            "columns": columns,
            "rows": preview,
            "limit": limit,
            "sql": _make_node_sql(alias, cid, q, view=True),
            "materialized_sql": f"-- attach: {alias} = {cid}\nselect * from {q}\n",
        }


CONNECTOR = _GoogleSheetsConnector()
