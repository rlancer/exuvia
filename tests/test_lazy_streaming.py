"""Lazy typed inputs, streaming Parquet writes, and DuckDB spill/memory limits.

Python nodes keep pandas DataFrames as the untyped default, and opt into lazy
or Arrow/Polars inputs via explicit parameter type annotations
(``duckdb.DuckDBPyRelation``, ``pyarrow.dataset.Dataset``,
``pyarrow.RecordBatchReader``, ``pyarrow.Table``, ``polars.LazyFrame``,
``polars.DataFrame``). Returning a DuckDB relation, a pyarrow
RecordBatchReader or a polars LazyFrame streams directly to Parquet without
materializing the full table in Python memory.
"""

from __future__ import annotations

import io
import json
import signal
import subprocess
import sys
import textwrap
from decimal import Decimal
from pathlib import Path

import duckdb
import pandas as pd
import pyarrow as pa
import pyarrow.dataset as ds
import pyarrow.parquet as pq
import pytest

from exuvia import runner
from exuvia.workspace import Workspace

from test_engine import run


def write(root: Path, rel: str, body: str) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(textwrap.dedent(body).lstrip(), encoding="utf-8")


def test_duckdb_relation_inputs_join_and_stream_without_pandas(tmp_path):
    write(tmp_path, "nodes/accounts.py", """
        import duckdb
        import exuvia

        @exuvia.node()
        def accounts():
            return duckdb.sql("select 1 as id, 'pro' as plan union all select 2, 'free'")
    """)
    write(tmp_path, "nodes/events.py", """
        import duckdb
        import exuvia

        @exuvia.node()
        def events():
            return duckdb.sql(
                "select 1 as id, 10.50::decimal(10, 2) as amt "
                "union all select 1, 2.25::decimal(10, 2) "
                "union all select 2, 5.00::decimal(10, 2)"
            )
    """)
    write(tmp_path, "nodes/summary.py", """
        import duckdb
        import exuvia

        @exuvia.node()
        def summary(events: duckdb.DuckDBPyRelation, accounts: duckdb.DuckDBPyRelation):
            assert isinstance(events, duckdb.DuckDBPyRelation)
            assert isinstance(accounts, duckdb.DuckDBPyRelation)
            return duckdb.sql(
                "select a.plan, count(*) as n, sum(e.amt) as total "
                "from events e join accounts a using (id) "
                "group by 1 order by 1"
            )
    """)
    ws = Workspace(tmp_path)
    finals = run(ws, ["summary"])
    assert {n: r["status"] for n, r in finals.items()} == {
        "accounts": "success",
        "events": "success",
        "summary": "success",
    }
    assert ws.preview("summary")["rows"] == [["free", 1, "5.00"], ["pro", 2, "12.75"]]
    assert ws.status()["summary"]["schema"] == [
        {"name": "plan", "type": "string"},
        {"name": "n", "type": "int64"},
        {"name": "total", "type": "decimal128(38, 2)"},
    ]


def test_load_artifact_lazy_duckdb_never_calls_pandas_read_parquet(tmp_path, monkeypatch):
    p = tmp_path / "data.parquet"
    pq.write_table(pa.table({"x": [1, 2, 3]}), p)

    def boom(*_args, **_kwargs):
        raise AssertionError("pandas.read_parquet must not be called for lazy inputs")

    monkeypatch.setattr(pd, "read_parquet", boom)
    rel = runner.load_artifact(str(p), "table", hint=duckdb.DuckDBPyRelation)
    assert isinstance(rel, duckdb.DuckDBPyRelation)
    assert rel.fetchall() == [(1,), (2,), (3,)]

    dataset = runner.load_artifact(str(p), "table", hint=ds.Dataset)
    assert isinstance(dataset, ds.Dataset)
    assert dataset.to_table().column("x").to_pylist() == [1, 2, 3]

    reader = runner.load_artifact(str(p), "table", hint=pa.RecordBatchReader)
    assert isinstance(reader, pa.RecordBatchReader)
    assert reader.read_all().column("x").to_pylist() == [1, 2, 3]

    tbl = runner.load_artifact(str(p), "table", hint=pa.Table)
    assert isinstance(tbl, pa.Table)
    assert tbl.column("x").to_pylist() == [1, 2, 3]


def test_duckdb_relation_input_from_partitioned_node_with_schema_evolution(tmp_path):
    write(tmp_path, "nodes/daily.py", """
        import exuvia
        import pandas as pd

        @exuvia.node(partition_by="day")
        def daily():
            have = exuvia.partitions()
            if not have:
                return pd.DataFrame({"day": ["2026-01-01"], "v": [10]})
            return pd.DataFrame({"day": ["2026-01-02"], "v": [20], "note": ["added"]})
    """)
    write(tmp_path, "nodes/totals.py", """
        import duckdb
        import exuvia

        @exuvia.node()
        def totals(daily: duckdb.DuckDBPyRelation):
            assert isinstance(daily, duckdb.DuckDBPyRelation)
            return duckdb.sql("select day, v, note from daily order by day")
    """)
    ws = Workspace(tmp_path)
    run(ws, ["daily"], cascade=False)
    run(ws, ["daily"], force={"daily"}, cascade=False)
    finals = run(ws, ["totals"])
    assert finals["totals"]["status"] == "success", ws.store.run(finals["totals"]["id"])["error"]
    assert ws.preview("totals")["rows"] == [
        ["2026-01-01", 10, None],
        ["2026-01-02", 20, "added"],
    ]


def test_empty_partitioned_input_behavior_by_target(tmp_path):
    with pytest.raises(ValueError, match="no partitions yet"):
        runner.load_artifact(None, "table", paths=[], hint=duckdb.DuckDBPyRelation, dep="daily")
    assert runner.load_artifact(None, "table", paths=[], hint=ds.Dataset).count_rows() == 0
    assert runner.load_artifact(None, "table", paths=[], hint=pa.RecordBatchReader).read_all().num_rows == 0
    assert runner.load_artifact(None, "table", paths=[], hint=pa.Table).num_rows == 0


def test_custom_duckdb_connection_empty_and_duplicate_columns(tmp_path):
    con = duckdb.connect()
    try:
        con.execute("create temp table items as select 42::smallint as small, 3.50::decimal(10, 2) as amount")
        out = runner.save_artifact(con.table("items"), tmp_path / "custom")
        assert out["kind"] == "table" and out["rows"] == 1
        assert out["schema"] == [{"name": "small", "type": "int16"}, {"name": "amount", "type": "decimal128(10, 2)"}]
        assert pq.read_table(out["artifact_path"]).to_pydict() == {"small": [42], "amount": [Decimal("3.50")]}

        empty = runner.save_artifact(con.sql("select 1::smallint as small where false"), tmp_path / "empty")
        assert empty["rows"] == 0 and empty["schema"] == [{"name": "small", "type": "int16"}]

        with pytest.raises(ValueError, match="Duplicate column names"):
            runner.save_artifact(con.sql("select 1 as a, 2 as a"), tmp_path / "dup")
    finally:
        con.close()


def test_record_batch_reader_streams_multi_batch_and_empty(tmp_path):
    schema = pa.schema([("id", pa.int32()), ("val", pa.decimal128(10, 2))])
    b1 = pa.record_batch([pa.array([1, 2], pa.int32()), pa.array([Decimal("1.10"), None], pa.decimal128(10, 2))], schema=schema)
    b2 = pa.record_batch([pa.array([3], pa.int32()), pa.array([Decimal("3.30")], pa.decimal128(10, 2))], schema=schema)
    reader = pa.RecordBatchReader.from_batches(schema, [b1, b2])
    out = runner.save_artifact(reader, tmp_path / "multi_batch")
    assert out["kind"] == "table" and out["rows"] == 3
    assert out["schema"] == [{"name": "id", "type": "int32"}, {"name": "val", "type": "decimal128(10, 2)"}]
    assert pq.read_table(out["artifact_path"]).to_pydict() == {
        "id": [1, 2, 3],
        "val": [Decimal("1.10"), None, Decimal("3.30")],
    }

    empty_reader = pa.RecordBatchReader.from_batches(schema, [])
    empty_out = runner.save_artifact(empty_reader, tmp_path / "empty_reader")
    assert empty_out["rows"] == 0 and empty_out["schema"] == [
        {"name": "id", "type": "int32"},
        {"name": "val", "type": "decimal128(10, 2)"},
    ]

    dup_schema = pa.schema([("a", pa.int32()), ("a", pa.int32())])
    dup_reader = pa.RecordBatchReader.from_batches(dup_schema, [])
    with pytest.raises(ValueError, match="Duplicate column names"):
        runner.save_artifact(dup_reader, tmp_path / "dup_reader")


def test_pyarrow_dataset_reader_and_table_inputs_end_to_end(tmp_path):
    write(tmp_path, "nodes/src.py", """
        import exuvia
        import pyarrow as pa

        @exuvia.node(partition_by="p")
        def src():
            have = exuvia.partitions()
            if not have:
                return pa.table({"p": ["a", "a"], "x": pa.array([1, 2], pa.int32())})
            return pa.table({"p": ["b"], "x": pa.array([3], pa.int64()), "y": ["hi"]})
    """)
    write(tmp_path, "nodes/via_dataset.py", """
        from __future__ import annotations

        import exuvia
        import pyarrow as pa
        import pyarrow.dataset as ds

        @exuvia.node()
        def via_dataset(src: ds.Dataset) -> "UnresolvableReturnType":
            assert isinstance(src, ds.Dataset)
            return src.scanner(columns=["p", "x"]).to_reader()
    """)
    write(tmp_path, "nodes/via_reader.py", """
        from __future__ import annotations

        import exuvia
        import pyarrow as pa

        @exuvia.node()
        def via_reader(via_dataset: pa.RecordBatchReader | None):
            assert isinstance(via_dataset, pa.RecordBatchReader)
            total = sum(sum(b.column("x").to_pylist()) for b in via_dataset)
            return {"total": total}
    """)
    write(tmp_path, "nodes/via_table.py", """
        import exuvia
        import pyarrow as pa

        @exuvia.node()
        def via_table(src: pa.Table):
            assert isinstance(src, pa.Table)
            return {"rows": src.num_rows, "cols": sorted(src.column_names)}
    """)
    ws = Workspace(tmp_path)
    run(ws, ["src"], cascade=False)
    run(ws, ["src"], force={"src"}, cascade=False)
    finals = run(ws, ["via_reader", "via_table"])
    assert finals["via_dataset"]["status"] == "success", ws.store.run(finals["via_dataset"]["id"])["error"]
    assert finals["via_reader"]["status"] == "success", ws.store.run(finals["via_reader"]["id"])["error"]
    assert finals["via_table"]["status"] == "success", ws.store.run(finals["via_table"]["id"])["error"]
    assert ws.preview("via_reader")["value"] == {"total": 6}
    assert ws.preview("via_table")["value"] == {"rows": 3, "cols": ["p", "x", "y"]}


def test_multi_output_lazy_dataclass_and_streaming_zip(tmp_path):
    write(tmp_path, "lib/models.py", """
        import dataclasses
        import duckdb

        @dataclasses.dataclass
        class LazyFit:
            preds: duckdb.DuckDBPyRelation
            coefs: duckdb.DuckDBPyRelation
            metrics: dict
    """)
    write(tmp_path, "nodes/fit.py", """
        import duckdb
        import exuvia

        @exuvia.node()
        def fit():
            return {
                "preds": duckdb.sql("select 1 as x, 2.0 as yhat union all select 2, 4.0"),
                "coefs": duckdb.sql("select 'slope' as term, 2.0 as val"),
                "metrics": {"r2": 0.99},
            }
    """)
    write(tmp_path, "nodes/eval_fit.py", """
        from __future__ import annotations

        import duckdb
        import exuvia
        from lib.models import LazyFit

        @exuvia.node()
        def eval_fit(fit: LazyFit):
            assert isinstance(fit, LazyFit)
            assert isinstance(fit.preds, duckdb.DuckDBPyRelation)
            assert isinstance(fit.coefs, duckdb.DuckDBPyRelation)
            preds = fit.preds
            coefs = fit.coefs
            # Returning a lazy relation referencing extracted multi parts verifies
            # the scratch dir stays alive across both fn() and save_artifact().
            return duckdb.sql(
                f"select count(*) as n, max(c.val) as slope, {fit.metrics['r2']} as r2 "
                "from preds cross join coefs c"
            )
    """)
    ws = Workspace(tmp_path)
    finals = run(ws, ["eval_fit"])
    assert finals["fit"]["status"] == "success"
    assert finals["eval_fit"]["status"] == "success", ws.store.run(finals["eval_fit"]["id"])["error"]
    assert ws.preview("eval_fit")["rows"] == [[2, "2.0", "0.99"]]


def test_duckdb_spill_temp_directory_and_memory_limit(tmp_path, monkeypatch):
    monkeypatch.setenv("EXUVIA_DUCKDB_MEMORY_LIMIT", "256MB")
    write(tmp_path, "nodes/py_settings.py", """
        import os
        import duckdb
        import exuvia

        @exuvia.node()
        def py_settings():
            assert "EXUVIA_DUCKDB_MEMORY_LIMIT" not in os.environ
            [(temp_dir,)] = duckdb.sql("select current_setting('temp_directory')").fetchall()
            [(mem,)] = duckdb.sql("select current_setting('memory_limit')").fetchall()
            return {"temp_dir": temp_dir, "memory_limit": mem}
    """)
    write(tmp_path, "nodes/sql_settings.sql", """
        select
            current_setting('temp_directory') as temp_dir,
            current_setting('memory_limit') as memory_limit
    """)
    ws = Workspace(tmp_path)
    finals = run(ws, ["py_settings", "sql_settings"])
    assert finals["py_settings"]["status"] == "success"
    assert finals["sql_settings"]["status"] == "success"

    py_val = ws.preview("py_settings")["value"]
    assert "duckdb-tmp" in py_val["temp_dir"]
    assert "244" in py_val["memory_limit"] or "256" in py_val["memory_limit"]

    sql_row = ws.preview("sql_settings")["rows"][0]
    assert "duckdb-tmp" in sql_row[0]
    assert "244" in sql_row[1] or "256" in sql_row[1]


def test_table_target_recognizes_forward_reference_strings():
    assert runner._table_target("duckdb.DuckDBPyRelation") == "duckdb"
    assert runner._table_target("DuckDBPyRelation | None") == "duckdb"
    assert runner._table_target("polars.LazyFrame") == "polars_lazy"
    assert runner._table_target("pl.LazyFrame | None") == "polars_lazy"
    assert runner._table_target("pl.DataFrame") == "polars_frame"
    assert runner._table_target("pyarrow.dataset.Dataset") == "pyarrow_dataset"
    assert runner._table_target("ds.Dataset") == "pyarrow_dataset"
    assert runner._table_target("pa.RecordBatchReader") == "pyarrow_reader"
    assert runner._table_target("pa.Table") == "pyarrow_table"
    assert runner._table_target("pd.DataFrame") is None
    assert runner._table_target(None) is None


def test_polars_lazy_and_frame_inputs_and_sink_parquet(tmp_path):
    pl = pytest.importorskip("polars")
    p1 = tmp_path / "p1.parquet"
    p2 = tmp_path / "p2.parquet"
    pq.write_table(pa.table({"k": ["a"], "v": pa.array([1], pa.int16())}), p1)
    pq.write_table(pa.table({"k": ["b"], "v": pa.array([2], pa.int16()), "extra": ["x"]}), p2)

    lf = runner.load_artifact(str(p1), "table", hint=pl.LazyFrame)
    assert isinstance(lf, pl.LazyFrame)
    out = runner.save_artifact(lf.with_columns(doubled=pl.col("v") * 2), tmp_path / "out")
    assert out["kind"] == "table" and out["rows"] == 1
    assert [c["name"] for c in out["schema"]] == ["k", "v", "doubled"]
    assert out["schema"][0]["type"] in ("string", "large_string")
    assert out["schema"][1:] == [{"name": "v", "type": "int16"}, {"name": "doubled", "type": "int16"}]
    assert duckdb.read_parquet(out["artifact_path"]).fetchall() == [("a", 1, 2)]

    part_lf = runner.load_artifact(None, "table", paths=[str(p1), str(p2)], hint=pl.LazyFrame)
    assert isinstance(part_lf, pl.LazyFrame)
    collected = part_lf.collect().sort("k")
    assert collected["k"].to_list() == ["a", "b"]
    assert collected["extra"].to_list() == [None, "x"]

    df = runner.load_artifact(str(p1), "table", hint=pl.DataFrame)
    assert isinstance(df, pl.DataFrame) and df["v"].to_list() == [1]

    part_df = runner.load_artifact(None, "table", paths=[str(p1), str(p2)], hint=pl.DataFrame)
    assert isinstance(part_df, pl.DataFrame) and part_df.height == 2


def test_hub_duckdb_connections_honor_memory_limit_and_spill(tmp_path, monkeypatch):
    from exuvia import keys, outputs, partitioned

    monkeypatch.setenv("EXUVIA_DUCKDB_MEMORY_LIMIT", "256MB")

    # outputs_connection honors EXUVIA_DUCKDB_MEMORY_LIMIT
    con = outputs.outputs_connection()
    try:
        [(mem,)] = con.execute("select current_setting('memory_limit')").fetchall()
        assert "244" in mem or "256" in mem
    finally:
        con.close()

    # partitioned.Writer sets temp_directory and memory_limit, and cleans up scratch on close
    with partitioned.Writer(tmp_path / "out", lambda p: p.name, lambda s: s) as w:
        [(temp_dir, mem)] = w.con.execute(
            "select current_setting('temp_directory'), current_setting('memory_limit')"
        ).fetchall()
        assert Path(temp_dir).is_dir()
        assert "244" in mem or "256" in mem
        scratch_path = Path(temp_dir)
    assert not scratch_path.exists()

    # keys.enforce_file runs cleanly with spill temp_directory + memory_limit
    p = tmp_path / "dups.parquet"
    pq.write_table(pa.table({"k": ["a", "a", "b"], "v": [1, 2, 3]}), p)
    res = keys.enforce_file(str(p), ["k"], "last")
    assert res is not None
    final_path, _, rows, dropped = res
    assert rows == 2 and dropped == 1
    assert pq.read_table(final_path).to_pydict() == {"k": ["a", "b"], "v": [2, 3]}


def test_large_pandas_load_warns_only_for_untyped_pandas_inputs(tmp_path, monkeypatch, capsys):
    p = tmp_path / "big.parquet"
    pq.write_table(pa.table({"x": [1, 2, 3]}), p)
    monkeypatch.setattr(runner, "LARGE_PANDAS_BYTES", 1)

    # Lazy DuckDB input does NOT warn
    rel = runner.load_artifact(str(p), "table", hint=duckdb.DuckDBPyRelation, dep="big")
    assert rel.fetchall() == [(1,), (2,), (3,)]
    assert capsys.readouterr().out == ""

    # Untyped pandas input logs the actionable hint
    df = runner.load_artifact(str(p), "table", dep="big")
    assert len(df) == 3
    out = capsys.readouterr().out
    assert "loading big" in out and "duckdb.DuckDBPyRelation" in out

    # Multi-output pandas load streams via ZipExtFile and warns when large
    multi = runner.save_artifact({"t": pd.DataFrame({"x": [1, 2]}), "meta": {"n": 2}}, tmp_path / "multi")
    parts = runner.load_artifact(multi["artifact_path"], "multi", dep="m")
    assert parts["t"]["x"].tolist() == [1, 2]
    assert "loading m.t" in capsys.readouterr().out


@pytest.mark.skipif(not hasattr(signal, "SIGKILL"), reason="SIGKILL is POSIX-only")
def test_sigkill_logs_actionable_oom_hint(tmp_path):
    write(tmp_path, "nodes/oom.py", """
        import os
        import signal
        import exuvia

        @exuvia.node()
        def oom():
            os.kill(os.getpid(), signal.SIGKILL)
    """)
    ws = Workspace(tmp_path)
    finals = run(ws, ["oom"])
    assert finals["oom"]["status"] == "failed"
    stored = ws.store.run(finals["oom"]["id"])
    assert "SIGKILL" in (stored["error"] or "")
    assert "duckdb.DuckDBPyRelation" in (stored["log"] or "")
    assert "EXUVIA_DUCKDB_MEMORY_LIMIT" in (stored["log"] or "")


@pytest.mark.parametrize("kind", ["python", "sql"])
def test_exit_code_neg9_logs_actionable_oom_hint(tmp_path, kind):
    """Cross-platform check for LocalExecutor's SIGKILL (-9) OOM hint logging."""
    from exuvia.executor import ExecRequest, LocalExecutor

    class FakeProc:
        def __init__(self):
            self.stdin = io.BytesIO()
            self.stdout = io.BytesIO(b"")

        def wait(self):
            return -9

    class FakePool:
        def take(self):
            return FakeProc()

    ex = LocalExecutor(tmp_path, 1, pool=FakePool())
    logs: list[str] = []
    req = ExecRequest(
        run_id="r-oom",
        root=tmp_path,
        node="big",
        kind=kind,
        path=f"nodes/big.{'py' if kind == 'python' else 'sql'}",
        inputs={},
        params={},
        env={},
        out_dir=tmp_path / "out",
        timeout=30.0,
    )
    res = ex.execute(req, on_log=logs.append)
    assert not res.ok
    assert "SIGKILL" in (res.error or "") and "out of memory" in (res.error or "")
    joined = "".join(logs)
    assert "EXUVIA_DUCKDB_MEMORY_LIMIT" in joined
    if kind == "python":
        assert "duckdb.DuckDBPyRelation" in joined


def test_peak_rss_mb_helper():
    peak = runner._peak_rss_mb()
    assert peak is None or (isinstance(peak, int) and peak > 0)


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux /proc/self/status VmHWM check")
def test_peak_rss_mb_uses_linux_vmhwm_not_parent_fork_rss():
    """On Linux, _peak_rss_mb() reads VmHWM so a runner spawned from a large hub
    or pytest worker does not inherit the parent's high-water ru_maxrss (#534)."""
    probe = textwrap.dedent("""
        import json, resource, subprocess, sys
        buf = bytearray(128 * 1024 * 1024)
        for i in range(0, len(buf), 4096):
            buf[i] = 1
        parent_ru_mb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024
        child_out = subprocess.check_output([
            sys.executable, "-c",
            "import json, resource; from exuvia import runner; "
            "print(json.dumps({'peak': runner._peak_rss_mb(), "
            "'ru': resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024}))",
        ], text=True)
        child = json.loads(child_out)
        print(json.dumps({"parent_ru": parent_ru_mb, **child}))
    """)
    out = subprocess.check_output([sys.executable, "-c", probe], text=True)
    data = json.loads(out)
    assert data["parent_ru"] >= 120
    assert data["peak"] is not None
    # Child's VmHWM stays at the child's own footprint, far below the parent's 128 MB buffer.
    assert data["peak"] < data["parent_ru"] - 60, data


def test_save_pushed_streams_parquet_without_read_table(tmp_path, monkeypatch):
    from exuvia.pushing import UnreadablePush, encode, save_pushed

    schema = pa.schema([("id", pa.int16()), ("amt", pa.decimal128(10, 2))])
    b1 = pa.record_batch([pa.array([1, None], pa.int16()), pa.array([Decimal("1.25"), None], pa.decimal128(10, 2))], schema=schema)
    b2 = pa.record_batch([pa.array([3], pa.int16()), pa.array([Decimal("4.50")], pa.decimal128(10, 2))], schema=schema)
    upload = tmp_path / "upload.parquet"
    with pq.ParquetWriter(upload, schema) as w:
        w.write_batch(b1)
        w.write_batch(b2)

    def boom(*_args, **_kwargs):
        raise AssertionError("pq.read_table should not be called for streaming save_pushed")

    monkeypatch.setattr(pq, "read_table", boom)
    out = save_pushed(upload, "parquet", tmp_path / "out")
    assert out["kind"] == "table" and out["rows"] == 3
    assert out["schema"] == [{"name": "id", "type": "int16"}, {"name": "amt", "type": "decimal128(10, 2)"}]
    assert duckdb.read_parquet(out["artifact_path"]).fetchall() == [(1, Decimal("1.25")), (None, None), (3, Decimal("4.50"))]

    # Corrupt parquet still raises UnreadablePush without leaking the server path
    bad = tmp_path / "secret_server_dir" / "bad.parquet"
    bad.parent.mkdir()
    bad.write_bytes(b"not a parquet file")
    with pytest.raises(UnreadablePush) as exc:
        save_pushed(bad, "parquet", tmp_path / "out_bad")
    assert "secret_server_dir" not in str(exc.value)

    # Duplicate column names still raise ValueError
    dup = tmp_path / "dup.parquet"
    pq.write_table(pa.table([pa.array([1]), pa.array([2])], names=["a", "a"]), dup)
    with pytest.raises(ValueError, match="Duplicate column names"):
        save_pushed(dup, "parquet", tmp_path / "out_dup")

    # Pandas-indexed parquet still turns its index into a column
    idx_upload = tmp_path / "idx.parquet"
    idx_upload.write_bytes(encode(pd.DataFrame({"x": [1, 2]}, index=pd.Index([5, 6], name="k")))[0])
    pushed = save_pushed(idx_upload, "parquet", tmp_path / "out_idx")
    assert [c["name"] for c in pushed["schema"]] == ["k", "x"]


