"""The agent's look into a project's data files (datafiles.py, `read_data_file`)."""

import asyncio
import json
import os

import pytest
from fastapi.testclient import TestClient

from exuvia import datafiles
from exuvia.agent import TOOLS, VIEWER_TOOLS, Agent
from exuvia.project import Project
from exuvia.server import create_app
from exuvia.workspace import Workspace

ORDERS = "order_id,date,status,price\n1,2026-01-02,paid,2.5\n2,2026-01-03,cancelled,\n3,2026-01-03,paid,4\n"


@pytest.fixture
def root(tmp_path):
    Project(tmp_path)
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "orders.csv").write_text(ORDERS)
    return tmp_path


def call(root, name, args):
    async def go():
        return await Agent(Workspace(root)).call_tool(name, args)

    return asyncio.run(go())


def test_it_says_what_values_a_column_has(root):
    """#715: a node filtered on 'canceled' where the file says 'cancelled'."""
    ok, text, _ = call(root, "read_data_file", {"path": "data/orders.csv"})
    out = json.loads(text)
    assert ok and out["rows"] == 3 and "note" not in out
    columns = {c["name"]: c for c in out["columns"]}
    assert columns["status"]["values"] == [{"value": "paid", "rows": 2}, {"value": "cancelled", "rows": 1}]
    assert columns["date"]["type"] == "DATE" and columns["price"]["nulls"] == 1
    assert out["first_rows"][0] == {"order_id": 1, "date": "2026-01-02", "status": "paid", "price": 2.5}


def test_it_points_out_one_word_spelled_differently(root):
    values = ("cancelled", "CANCELED", "Paid", "paid", "active", "inactive")
    (root / "data" / "s.csv").write_text("s,q\n" + "".join(f"{s},Q{i}{i}\n" for i, s in enumerate(values)))
    out = datafiles.look(root, "data/s.csv")
    assert list(out).index("check") < list(out).index("columns")
    cancelled, paid = sorted(out["check"])
    assert """lower(trim("s")) in ('canceled', 'cancelled'); lower() alone leaves them different""" in cancelled
    assert """lower(trim("s")) in ('paid')""" in paid and "leaves them" not in paid
    clean = datafiles.look(root, "data/orders.csv")
    assert "check" not in clean and "the next one may differ" in clean["for_the_node"]
    assert "return the values as the file has them" in clean["for_the_node"]


def test_a_column_of_many_values_is_a_range(root):
    (root / "data" / "many.csv").write_text("n\n" + "\n".join(map(str, range(100))) + "\n")
    column = datafiles.look(root, "data/many.csv")["columns"][0]
    assert column == {"name": "n", "type": "BIGINT", "distinct": 100, "min": 0, "max": 99}


def test_other_formats(root):
    import duckdb

    duckdb.sql(f"copy (select 'x' as a, 1 as \"b \"\"c\") to '{(root / 'data' / 'it''s.parquet').as_posix().replace(chr(39), chr(39) * 2)}'")
    names = [f["path"] for f in datafiles.listing(root)["files"]]
    parquet = next(n for n in names if n.endswith(".parquet"))
    assert datafiles.look(root, parquet)["first_rows"] == [{"a": "x", 'b "c': 1}]
    (root / "data" / "t.tsv").write_text("a\tb\n1\t2\n")
    assert datafiles.look(root, "data/t.tsv")["first_rows"] == [{"a": 1, "b": 2}]
    (root / "data" / "e.jsonl").write_text('{"a": 1, "b": {"c": 2}}\n{"a": 2, "b": {"c": 3}}\n')
    assert datafiles.look(root, "data/e.jsonl")["rows"] == 2


def test_a_file_whose_types_change_further_down(root, monkeypatch):
    (root / "data" / "mixed.csv").write_text("n\n" + "1\n" * 30000 + "n/a\n")
    out = datafiles.look(root, "data/mixed.csv")
    assert out["rows"] == 30001 and "read as text" in out["note"]
    assert {"value": "n/a", "rows": 1} in out["columns"][0]["values"]
    monkeypatch.setattr(datafiles, "ROWS_MAX", 2)
    out = datafiles.look(root, "data/orders.csv")
    assert out["rows"] == "more than 2" and "first 2 rows" in out["note"]


def test_only_data_files_of_the_project(root, tmp_path_factory):
    outside = tmp_path_factory.mktemp("elsewhere") / "secret.csv"
    outside.write_text("a\n1\n")
    (root / ".hidden").mkdir()
    (root / ".hidden" / "x.csv").write_text("a\n1\n")
    (root / "key.json").write_text('{"private_key": "x"}')
    (root / "data" / ".env").write_text("A=1")
    if os.name != "nt":
        (root / "data" / "out.csv").symlink_to(outside)
        (root / "data" / "in.csv").symlink_to(root / "key.json")
    assert [f["path"] for f in datafiles.listing(root)["files"]] == ["data/orders.csv"]
    for path in (".hidden/x.csv", "key.json", "data/.env", "data/out.csv", "data/in.csv", str(outside), "exuvia.json",
                 "data/../key.json", f"data/../../{outside.parent.name}/secret.csv", "data/*.csv", "data/nope.csv"):
        ok, text, _ = call(root, "read_data_file", {"path": path})
        assert not ok and "with no `path` this lists them" in text.lower(), path


def test_the_tools_that_cannot_read_it_name_the_one_that_can(root):
    ok, text, _ = call(root, "query_data", {"sql": "select * from 'data/orders.csv'"})
    assert not ok and "`read_data_file`" in text
    ok, text, _ = call(root, "read_file", {"path": "data/orders.csv"})
    assert not ok and "`read_data_file`" in text
    ok, text, _ = call(root, "read_file", {"path": "notes.py"})
    assert not ok and "read_data_file" not in text


def test_viewers_do_not_get_it(root):
    assert "read_data_file" in {t["name"] for t in TOOLS} and "read_data_file" not in VIEWER_TOOLS


def test_over_http(root):
    with TestClient(create_app(root)) as client:
        r = client.post("/api/tools/read_data_file", json={}).json()
        expected_bytes = (root / "data" / "orders.csv").stat().st_size
        assert r["ok"] and json.loads(r["text"])["files"] == [{"path": "data/orders.csv", "bytes": expected_bytes}]
