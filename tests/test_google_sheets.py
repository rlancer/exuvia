"""Google Sheets as a source, against a stand-in for the Sheets API: what a cell becomes, what SQL and Python nodes
read, what the Data sources page shows, and what a person is told when Google says no."""

from __future__ import annotations

import datetime as dt
import json
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

import duckdb
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from exuvia import attach
from exuvia.connectors import google_sheets as gs
from exuvia.server import create_app

SID = "1AbCdEfGhIjKlMnOpQrStUvWxYz-0123456789_abcd"
LINK = f"https://docs.google.com/spreadsheets/d/{SID}/edit"


class D:
    """A date cell: its serial number, and what it shows."""

    def __init__(self, serial: float, shown: str) -> None:
        self.serial, self.shown = serial, shown


ORDERS = [
    ["Order", "Region", "Total", "Paid", "Day", "At", "Clock", "Took", "Mixed", "", "total"],
    [1, "North", 9.5, True, D(45292, "1/1/2024"), D(45292.5, "1/1/2024 12:00"), D(0.25, "6:00"), D(1.5, "36:00:00"), 7, "", 1],
    ["", "", "", "", "", "", "", "", ""],
    [2, "#N/A", 3, False, D(45293, "1/2/2024"), D(45293.75, "1/2/2024 18:00"), D(0, "0:00"), D(0.5, "12:00:00"), "n/a", "", 2],
    [3, "South", "", "", "", "", "", "", True],
]


class Google:
    """The two calls of the API, over sheets kept here. ``fail`` answers first, once each."""

    def __init__(self) -> None:
        self.tabs: dict[str, list[list[Any]]] = {"Summary": [["a"], [1]], "Q4 'orders'": ORDERS, "Empty": []}
        self.fail: list[tuple[int, dict[str, Any]]] = []
        self.asked: list[str] = []
        self.tokens: set[str] = set()

    def answer(self, path: str, query: dict[str, list[str]]) -> dict[str, Any]:
        self.asked.append(path)
        if "/values/" not in path:
            sheets = [
                {"properties": {"sheetId": i * 10, "title": t, "sheetType": "GRID", "gridProperties": {"rowCount": 1000, "columnCount": 26}}}
                for i, t in enumerate(self.tabs)
            ]
            return {"properties": {"title": "Sales"}, "sheets": [*sheets, {"properties": {"sheetId": 99, "title": "Chart", "sheetType": "OBJECT"}}]}
        assert query["valueRenderOption"] == ["UNFORMATTED_VALUE"]
        name, _, cells = path.split("/values/")[1].partition("!")
        rows = self.tabs[name[1:-1].replace("''", "'")]
        if cells:
            start, stop = cells.split(":")
            rows = rows[int(start) - 1 : int(stop)]
        serial = query["dateTimeRenderOption"] == ["SERIAL_NUMBER"]
        # Google leaves out `values` where there are none.
        shown = [[(c.serial if serial else c.shown) if isinstance(c, D) else c for c in r] for r in rows]
        return {"range": name, **({"values": shown} if shown else {})}


@pytest.fixture
def google(monkeypatch: pytest.MonkeyPatch) -> Iterator[Google]:
    api = Google()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            at = urlsplit(self.path)
            api.tokens.add(self.headers["Authorization"])
            status, body = api.fail.pop(0) if api.fail else (200, api.answer(unquote(at.path), parse_qs(at.query)))
            raw = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, *args: Any) -> None:
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setattr(gs, "_BASE", f"http://127.0.0.1:{srv.server_port}/v4/spreadsheets")
    monkeypatch.setattr(gs.time, "sleep", lambda s: None)
    monkeypatch.setenv(gs.TOKEN_ENV, "ya29.made-up")
    yield api
    srv.shutdown()
    srv.server_close()


def test_a_link_or_an_id_names_a_spreadsheet_and_maybe_its_tab() -> None:
    assert gs.parse_link(SID) == (SID, None)
    assert gs.parse_link(LINK) == (SID, None)
    assert gs.parse_link(f"{LINK}?gid=5#gid=20") == (SID, 20)
    assert gs.parse_link(f"https://docs.google.com/spreadsheets/u/1/d/{SID}") == (SID, None)
    for bad in ("", "Orders", f"https://example.com/spreadsheets/d/{SID}/edit", f"https://docs.google.com/spreadsheets/d/e/{SID}/pubhtml"):
        with pytest.raises(ValueError, match="spreadsheet's link"):
            gs.parse_link(bad)


def test_a_sql_node_reads_the_tab_it_names_with_its_types(google: Google) -> None:
    con = duckdb.connect()
    # A name in a comment is not read, and the tab's is matched whatever its case.
    sql = f'''-- from sheets."{SID}"."Summary"\nselect * from sheets."{SID}"."q4 'ORDERS'" o'''
    attach.Attached(con).attach("sheets", "google_sheets", sql=sql)
    rel = con.sql(sql)
    assert dict(zip(rel.columns, map(str, rel.types), strict=True)) == {
        "Order": "BIGINT", "Region": "VARCHAR", "Total": "DOUBLE", "Paid": "BOOLEAN", "Day": "DATE", "At": "TIMESTAMP",
        "Clock": "TIME", "Took": "VARCHAR", "Mixed": "VARCHAR", "total_2": "BIGINT",
    }
    assert rel.fetchall() == [
        (1, "North", 9.5, True, dt.date(2024, 1, 1), dt.datetime(2024, 1, 1, 12), dt.time(6), "36:00:00", "7", 1),
        (2, None, 3.0, False, dt.date(2024, 1, 2), dt.datetime(2024, 1, 2, 18), dt.time(0), "12:00:00", "n/a", 2),
        (3, "South", None, None, None, None, None, None, "TRUE", None),
    ]
    assert not any("Summary" in p for p in google.asked)
    assert google.tokens == {"Bearer ya29.made-up"}


def test_sql_may_give_the_link_and_read_two_tabs_and_has_to_name_one(google: Google) -> None:
    con = duckdb.connect()
    sql = f'''select count(*) from sheets."{LINK}"."Summary" s, sheets."{SID}"."Q4 'orders'" where s.a = 1'''
    attach.Attached(con).attach("sheets", "google_sheets", sql=sql)
    assert con.sql(sql).fetchall() == [(3,)]
    assert len([p for p in google.asked if "/values/" not in p]) == 1, "the tabs of one spreadsheet are asked for once"
    for sql, said in (
        ("select * from sheets.orders", "Name the spreadsheet and the tab"),
        (f'select * from sheets."{SID}"."Nope"', "has no tab 'Nope'. It has: Summary, Q4 'orders', Empty"),
        (f'select * from sheets."{SID}"."Empty"', "is empty"),
        ('select * from sheets."Sales"."Orders"', "spreadsheet's link"),
    ):
        with pytest.raises(attach.AttachError, match=said):
            attach.Attached(duckdb.connect()).attach("sheets", "google_sheets", sql=sql)


def test_a_python_node_reads_a_dataframe(google: Google, monkeypatch: pytest.MonkeyPatch) -> None:
    df = gs.read(LINK, tab="Q4 'orders'")
    assert df["Order"].tolist() == [1, 2, 3] and str(df["Order"].dtype) == "Int64"
    assert df["Day"].iloc[0] == pd.Timestamp("2024-01-01")
    assert gs.read(f"{LINK}#gid=10").columns[1] == "Region", "the tab the link names"
    assert gs.read(LINK).to_dict("list") == {"a": [1]}, "else the first"
    assert gs.read(SID, "Summary", header=False).to_dict("list") == {"column_1": ["a", "1"]}
    assert gs.read(SID, "Q4 'orders'", range="4:5", header=False).shape == (2, 10)
    assert gs.read(SID, "Empty").empty
    with pytest.raises(ValueError, match="without the tab's name"):
        gs.read(SID, range="Summary!A1:B2")
    with pytest.raises(gs.GoogleSheetsError, match="this link names is not in"):
        gs.read(f"{LINK}#gid=777")
    monkeypatch.setenv("SHEETS_2_TOKEN", "second")
    gs.read(SID, token_env="SHEETS_2_TOKEN")
    assert "Bearer second" in google.tokens
    monkeypatch.delenv(gs.TOKEN_ENV)
    with pytest.raises(gs.GoogleSheetsError, match="Connect Google Sheets in Data"):
        gs.read(SID)


def _error(status: str, reason: str = "") -> dict[str, Any]:
    return {"error": {"status": status, "message": "Said by Google.", "details": [{"reason": reason}] if reason else []}}


def test_a_refusal_says_what_to_do_and_a_limit_is_waited_out(google: Google) -> None:
    google.fail = [(429, _error("RESOURCE_EXHAUSTED")), (503, {})]
    assert len(gs.read(SID)) == 1
    google.fail = [(429, _error("RESOURCE_EXHAUSTED"))] * 6
    with pytest.raises(gs.GoogleSheetsError, match="limit on reads per minute"):
        gs.read(SID)
    for status, body, said in (
        (401, _error("UNAUTHENTICATED"), "Reconnect Google Sheets"),
        (403, _error("PERMISSION_DENIED"), "share it with that account"),
        (403, _error("PERMISSION_DENIED", "SERVICE_DISABLED"), "API is off"),
        (403, _error("PERMISSION_DENIED", "ACCESS_TOKEN_SCOPE_INSUFFICIENT"), "leave the permission ticked"),
        (404, _error("NOT_FOUND"), "no spreadsheet with this ID"),
        (400, _error("FAILED_PRECONDITION"), "Excel file"),
        (400, _error("INVALID_ARGUMENT"), "answered 400: Said by Google"),
    ):
        google.fail = [(status, body)]
        with pytest.raises(gs.GoogleSheetsError, match=said):
            gs.read(SID)
    assert google.fail == [], "none of these is asked again"


def test_the_data_sources_page_opens_a_link_and_previews_a_tab(google: Google, tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    with TestClient(create_app(tmp_path / "proj")) as client:
        def browse(**at: Any) -> Any:
            return client.get("/api/catalogs/google_sheets/browse", params=at)

        first = browse().json()
        assert (first["level"], first["schemas"], first["open_label"]) == ("schemas", [], "Spreadsheet link")
        tabs = browse(schema=f"{LINK}#gid=10").json()
        assert (tabs["schema"], tabs["schema_title"]) == (SID, "Sales")
        assert [t["name"] for t in tabs["tables"]] == ["Q4 'orders'", "Summary", "Empty"], "the link's own tab first"
        got = browse(schema=SID, table="Q4 'orders'", limit=1).json()
        assert got["stored"] is True and len(got["rows"]) == 1 and got["columns"][4] == {"name": "Day", "type": "DATE"}
        assert got["materialized_sql"] == f'''-- attach: sheets = google_sheets\nselect * from sheets."{SID}"."Q4 'orders'"\n'''
        assert browse(schema="nonsense").status_code == 400
        google.fail = [(404, _error("NOT_FOUND"))]
        gone = browse(schema=SID)
        assert gone.status_code == 400 and "no spreadsheet with this ID" in gone.json()["detail"]
        monkeypatch.delenv(gs.TOKEN_ENV)
        unset = browse().json()
        assert unset["needs_config"] is True and unset["note"].startswith("Connect an account in Data")
