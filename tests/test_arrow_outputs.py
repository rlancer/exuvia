"""A node that returns a pyarrow table (or a polars frame) is stored as Arrow,
not through pandas, so its column types are what every reader sees: pandas
has no plain nullable integer, and would have stored an int16 column with a
null as float64."""

import datetime as dt
from decimal import Decimal

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from exuvia import runner
from exuvia.pushing import encode, save_pushed
from exuvia.workspace import Workspace

from test_engine import py, run

TYPED = """return pa.table({
        "small": pa.array([1, None], pa.int16()),
        "amount": pa.array([Decimal("12.34"), None], pa.decimal128(10, 2)),
        "ts": pa.array([dt.datetime(2026, 11, 27, 9, 30, tzinfo=dt.timezone.utc), None], pa.timestamp("us", "UTC")),
        "tags": pa.array([["a", "b"], []], pa.list_(pa.string())),
    })"""


def typed_node(root, name="typed"):
    py(root, name, body="import datetime as dt\n    from decimal import Decimal\n    import pyarrow as pa\n    " + TYPED)


def test_a_returned_pyarrow_table_keeps_its_column_types(tmp_path):
    typed_node(tmp_path)
    py(tmp_path, "reads", params="typed", body="return typed")  # a pandas node downstream still gets a DataFrame
    (tmp_path / "nodes" / "summed.sql").write_text("select small, amount from typed where small is null", encoding="utf-8")
    ws = Workspace(tmp_path)
    finals = run(ws, ["typed", "reads", "summed"])
    assert {n: r["status"] for n, r in finals.items()} == {"typed": "success", "reads": "success", "summed": "success"}

    [path] = (tmp_path / ".exuvia" / "artifacts" / "typed").glob("*.parquet")
    schema = pq.read_schema(path)
    assert schema.field("small").type == pa.int16()
    assert schema.field("amount").type == pa.decimal128(10, 2)
    assert schema.field("ts").type == pa.timestamp("us", "UTC")
    assert schema.field("tags").type == pa.list_(pa.string())
    t = pq.read_table(path)
    assert t.column("small").to_pylist() == [1, None]
    assert t.column("amount").to_pylist() == [Decimal("12.34"), None]

    # The run records the Arrow types, and DuckDB (previews, SQL, the data API) reads them back.
    assert finals["typed"]["rows"] == 2
    assert ws.status()["typed"]["schema"][:2] == [
        {"name": "small", "type": "int16"}, {"name": "amount", "type": "decimal128(10, 2)"},
    ]
    cols = {c["name"]: c["type"] for c in ws.preview("typed")["columns"]}
    assert cols["small"] == "SMALLINT" and cols["amount"] == "DECIMAL(10,2)"
    assert cols["ts"] == "TIMESTAMP WITH TIME ZONE" and cols["tags"] == "VARCHAR[]"
    # and so does a SQL node downstream
    assert ws.status()["summed"]["schema"] == [{"name": "small", "type": "SMALLINT"}, {"name": "amount", "type": "DECIMAL(10,2)"}]


def test_the_same_table_through_save_artifact_and_as_a_part(tmp_path):
    table = pa.table({"small": pa.array([1, None], pa.int16()), "amount": pa.array([Decimal("1.50"), None], pa.decimal128(10, 2))})
    out = runner.save_artifact(table, tmp_path / "one")
    assert out["kind"] == "table" and out["rows"] == 2
    assert pq.read_schema(out["artifact_path"]).field("small").type == pa.int16()
    assert runner.save_artifact(table, tmp_path / "again")["artifact_id"] == out["artifact_id"]  # same bytes

    multi = runner.save_artifact({"t": table, "meta": {"n": 2}}, tmp_path / "multi")
    assert multi["schema"][0] == {
        "name": "t", "type": "table", "rows": 2,
        "columns": [{"name": "small", "type": "int16"}, {"name": "amount", "type": "decimal128(10, 2)"}],
    }
    manifest = runner.read_manifest(multi["artifact_path"])
    t_entry = next(e for e in manifest["parts"] if e["name"] == "t")
    part = pq.read_table(runner.manifest_part_path(multi["artifact_path"], t_entry))
    assert part.schema.field("amount").type == pa.decimal128(10, 2) and part.column("small").to_pylist() == [1, None]

    # A record batch and a lone array are tables too; the array is column "0", as pandas names it.
    batch = runner.save_artifact(table.to_batches()[0], tmp_path / "batch")
    assert pq.read_schema(batch["artifact_path"]).field("small").type == pa.int16()
    arr = runner.save_artifact(pa.array([1, None], pa.int16()), tmp_path / "arr")
    assert arr["schema"] == [{"name": "0", "type": "int16"}]


def test_pandas_frames_are_stored_as_before(tmp_path):
    # pandas still has no nullable int in a plain frame: what it holds is what is stored.
    out = runner.save_artifact(pd.DataFrame({"x": [1, None]}), tmp_path / "pd")
    assert out["schema"] == [{"name": "x", "type": "float64"}]
    # An index becomes a column; the frame returned is left as it was.
    df = pd.DataFrame({0: [1, 2]}, index=pd.Index(["a", "b"], name="k"))
    out = runner.save_artifact(df, tmp_path / "idx")
    assert pq.read_table(out["artifact_path"]).column_names == ["k", "0"]
    assert list(df.columns) == [0] and df.index.name == "k"
    # A pyarrow table made from such a frame goes through pandas, so its index is a column the same way.
    from_pd = runner.save_artifact(pa.Table.from_pandas(df), tmp_path / "from_pd")
    assert from_pd["artifact_id"] == out["artifact_id"]


def test_duplicate_column_names_are_refused(tmp_path):
    t = pa.table([pa.array([1]), pa.array([2])], names=["a", "a"])
    with pytest.raises(ValueError, match="Duplicate column names"):
        runner.save_artifact(t, tmp_path)


def test_a_pushed_pyarrow_table_keeps_its_types(tmp_path):
    table = pa.table({"small": pa.array([1, None], pa.int16()), "amount": pa.array([Decimal("2.25"), None], pa.decimal128(10, 2))})
    data, fmt = encode(table)
    assert fmt == "parquet"
    upload = tmp_path / "upload.parquet"
    upload.write_bytes(data)
    out = save_pushed(upload, "parquet", tmp_path / "out")
    schema = pq.read_schema(out["artifact_path"])
    assert schema.field("small").type == pa.int16() and schema.field("amount").type == pa.decimal128(10, 2)
    # A parquet file pandas wrote is stored as it was before, index and all.
    upload.write_bytes(encode(pd.DataFrame({"x": [1, 2]}, index=pd.Index([5, 6], name="k")))[0])
    pushed = save_pushed(upload, "parquet", tmp_path / "pd")
    assert pq.read_table(pushed["artifact_path"]).column_names == ["k", "x"]


def test_a_polars_frame_keeps_its_types(tmp_path):
    pl = pytest.importorskip("polars")
    frame = pl.DataFrame({
        "small": pl.Series([1, None], dtype=pl.Int16),
        "amount": pl.Series([Decimal("1.20"), None], dtype=pl.Decimal(10, 2)),
        "when": [dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc), None],
    })
    out = runner.save_artifact(frame, tmp_path / "frame")
    schema = pq.read_schema(out["artifact_path"])
    assert schema.field("small").type == pa.int16()
    assert schema.field("amount").type == pa.decimal128(10, 2)
    assert schema.field("when").type == pa.timestamp("us", "UTC")
    series = runner.save_artifact(pl.Series("n", [1, None], dtype=pl.Int16), tmp_path / "series")
    assert series["schema"] == [{"name": "n", "type": "int16"}]


class ArrowStream:
    """A table from a library exuvia does not know, that only exports Arrow
    through the PyCapsule interface (as nanoarrow or arro3 do)."""

    def __init__(self, data):
        self.data = data
        self.reads = 0

    def __arrow_c_stream__(self, requested_schema=None):
        self.reads += 1
        return self.data.__arrow_c_stream__(requested_schema)


class ArrowArray:
    def __init__(self, data):
        self.data = data

    def __arrow_c_array__(self, requested_schema=None):
        return self.data.__arrow_c_array__(requested_schema)


def test_any_arrow_exporting_table_keeps_its_types(tmp_path):
    table = pa.table({"small": pa.array([1, None], pa.int16()), "amount": pa.array([Decimal("1.50"), None], pa.decimal128(10, 2))})
    direct = runner.save_artifact(table, tmp_path / "direct")

    stream = ArrowStream(table)
    out = runner.save_artifact(stream, tmp_path / "stream")
    assert out["kind"] == "table" and out["rows"] == 2
    assert out["artifact_id"] == direct["artifact_id"]  # the same bytes as the pyarrow table itself
    assert stream.reads == 1  # read once: a DuckDB relation runs its query each time
    assert runner.save_artifact(ArrowArray(table.to_batches()[0]), tmp_path / "array")["artifact_id"] == direct["artifact_id"]

    # One column rather than a table is column "0", as an unnamed pyarrow array is.
    col = runner.save_artifact(ArrowStream(pa.chunked_array([[1, None]], pa.int16())), tmp_path / "col")
    assert col["schema"] == [{"name": "0", "type": "int16"}]
    # An empty table keeps its columns.
    empty = runner.save_artifact(ArrowStream(table.slice(0, 0)), tmp_path / "empty")
    assert empty["rows"] == 0 and [c["name"] for c in empty["schema"]] == ["small", "amount"]

    # It is a table as a part of several outputs, and when pushed.
    multi = runner.save_artifact({"t": ArrowStream(table), "meta": {"n": 2}}, tmp_path / "multi")
    assert multi["kind"] == "multi" and multi["schema"][0]["rows"] == 2
    assert encode(ArrowStream(table)) == encode(table)


def test_a_node_can_return_a_duckdb_relation(tmp_path):
    py(
        tmp_path, "rel",
        body="import duckdb\n    return duckdb.sql(\"select 1::smallint as small, 2.50::decimal(10, 2) as amount union all select null, null\")",
    )
    py(tmp_path, "reads", params="rel", body="return rel")  # a pandas node downstream still gets a DataFrame
    ws = Workspace(tmp_path)
    finals = run(ws, ["rel", "reads"])
    assert {n: r["status"] for n, r in finals.items()} == {"rel": "success", "reads": "success"}
    assert finals["rel"]["rows"] == 2
    assert ws.status()["rel"]["schema"] == [{"name": "small", "type": "int16"}, {"name": "amount", "type": "decimal128(10, 2)"}]


def test_a_polars_lazy_frame_is_collected(tmp_path):
    pl = pytest.importorskip("polars")
    lazy = pl.LazyFrame({"small": pl.Series([1, None], dtype=pl.Int16)}).with_columns(double=pl.col("small") * 2)
    out = runner.save_artifact(lazy, tmp_path / "lazy")
    assert out["kind"] == "table" and out["rows"] == 2
    assert out["schema"] == [{"name": "small", "type": "int16"}, {"name": "double", "type": "int16"}]
    assert runner.save_artifact({"t": lazy}, tmp_path / "multi")["kind"] == "multi"


def test_a_pyarrow_record_batch_reader_is_a_table(tmp_path):
    """What ``duckdb.sql(...).fetch_record_batch()`` (and other streaming
    readers) hand back: read once, stored with its types."""
    table = pa.table({"small": pa.array([1, None], pa.int16()), "amount": pa.array([Decimal("1.50"), None], pa.decimal128(10, 2))})
    direct = runner.save_artifact(table, tmp_path / "direct")
    reader = pa.RecordBatchReader.from_batches(table.schema, table.to_batches())
    out = runner.save_artifact(reader, tmp_path / "reader")
    assert out["kind"] == "table" and out["artifact_id"] == direct["artifact_id"]
    parts = runner.save_artifact({"t": pa.RecordBatchReader.from_batches(table.schema, table.to_batches())}, tmp_path / "multi")
    assert parts["kind"] == "multi" and parts["schema"][0]["rows"] == 2


def test_a_partitioned_node_reads_its_table_once(tmp_path):
    """The partition check does not read the returned value: a stream that
    can be read once (or a query that runs each time) is read only to store it."""
    stream = ArrowStream(pa.table({"p": ["a", "b", "a"], "x": [1, 2, 3]}))
    runner._check_partitioned(stream, "p")
    assert stream.reads == 0
    with pytest.raises(TypeError, match="returns one table"):
        runner._check_partitioned({"n": 1}, "p")
