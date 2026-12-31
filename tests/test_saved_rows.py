"""exuvia.save(): the rows a partitioned node finished before its run was stopped (saved_rows.py)."""

import contextlib
import json
import os
import signal
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pandas as pd
import pytest

import exuvia
from exuvia import saved_rows
from exuvia.workspace import Workspace

# Works through data/items.json, saving each; data/stop.json says at which item, and how, it ends early.
# Every item it works on is written to data/log.txt.
WORK = '''
    import json, os, time
    from pathlib import Path
    import pandas as pd
    import exuvia

    @exuvia.node(partition_by="item"{more})
    def work():
        stop = json.loads(Path("data/stop.json").read_text())
        done = set(exuvia.partitions())
        print("have", sorted(done), "state", exuvia.state().to_dict())
        for item in json.loads(Path("data/items.json").read_text()):
            if item in done:
                continue
            if item == stop.get("at"):
                if stop["how"] == "wait":
                    Path("data/pid.txt").write_text(str(os.getpid()))
                    time.sleep(60)
                raise RuntimeError("stopped at " + item)
            with open("data/log.txt", "a") as f:
                f.write(item)
            exuvia.state()["last"] = item
            exuvia.save(pd.DataFrame({{"item": [item, item], "n": [1, 2], "value": [item + "1", item + "2"]}}))
'''
AFTER = "select count(*) as n, count(distinct item) as items from work\n"


def write(root: Path, rel: str, body: str) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(textwrap.dedent(body).lstrip(), encoding="utf-8")


def setup(root: Path, node: str = WORK, *, more: str = "", stop=None, items="abcd") -> Workspace:
    write(root, "nodes/work.py", node.format(more=more))
    write(root, "nodes/after.sql", AFTER)
    write(root, "data/items.json", json.dumps(list(items)))
    write(root, "data/stop.json", json.dumps(stop or {}))
    return Workspace(root)


def stop(ws, at=None, how="fail"):
    write(ws.project.root, "data/stop.json", json.dumps({"at": at, "how": how} if at else {}))


def run(ws, go_async, **kw):
    go_async(ws.run(["work"], force={"work"}, **kw))
    r = ws.store.runs_for("work")[0]
    return r["status"], ws.store.run(r["id"])["log"] or ""


@pytest.fixture
def go_async():
    import asyncio

    return asyncio.run


def worked(ws) -> str:
    p = ws.project.root / "data/log.txt"
    return p.read_text() if p.exists() else ""


def rows(ws) -> pd.DataFrame:
    last = ws.store.last_success("work", "")
    return pd.concat([pd.read_parquet(f) for f in ws.table_files(last)], ignore_index=True).sort_values(["item", "n"])


def kept(ws) -> list[Path]:
    return list((ws.project.state_dir / "kept").glob("work/*/kept.json"))


def test_a_run_that_fails_leaves_its_saved_rows_to_the_next(tmp_path, go_async):
    ws = setup(tmp_path, stop={"at": "c", "how": "fail"})
    status, log = run(ws, go_async)
    assert status == "failed" and "kept the 4 rows saved so far (2 partitions)" in log
    assert ws.store.last_success("work", "") is None  # the output changes only when a run succeeds
    assert ws.store.node_state("work") is None
    stop(ws, "d")
    status, log = run(ws, go_async)
    assert status == "failed" and "have ['a', 'b'] state {'last': 'b'}" in log and "kept the 6 rows" in log
    stop(ws)
    status, log = run(ws, go_async)
    assert status == "success" and "starting from 6 rows saved by a run that did not finish (3 partitions)" in log
    assert worked(ws) == "abcd"  # nothing done twice
    assert rows(ws)["value"].tolist() == ["a1", "a2", "b1", "b2", "c1", "c2", "d1", "d2"]
    assert ws.store.node_state("work")["data"] == {"last": "d"}
    assert not kept(ws) and not list((ws.project.state_dir / "staging").glob("*"))
    assert "have ['a', 'b', 'c', 'd']" in run(ws, go_async)[1]


def test_a_node_stopped_at_its_timeout_keeps_what_it_saved_and_its_retry_goes_on(tmp_path, go_async):
    ws = setup(tmp_path, more=", timeout=4, retries=1, retry_delay=0", stop={"at": "c", "how": "wait"})
    status, log = run(ws, go_async)
    assert status == "failed" and "timed out" in log
    assert log.count("have []") == 1 and log.count("have ['a', 'b']") == 1 and worked(ws) == "ab"
    stop(ws)
    assert run(ws, go_async)[0] == "success" and worked(ws) == "abcd" and len(rows(ws)) == 8


def test_a_run_a_person_cancels_keeps_what_it_saved(tmp_path):
    import asyncio

    ws = setup(tmp_path, stop={"at": "c", "how": "wait"})

    async def go():
        task = asyncio.create_task(ws.run(["work"], force={"work"}))
        until = time.monotonic() + 60
        while worked(ws) != "ab" and time.monotonic() < until:
            await asyncio.sleep(0.05)
        await asyncio.sleep(0.5)  # b's save, after its line in the log
        assert ws.cancel(ws.store.runs_for("work")[0]["id"])
        await task

    asyncio.run(go())
    assert ws.store.runs_for("work")[0]["error"] == "cancelled"
    assert json.loads(kept(ws)[0].read_text())["partitions"] == ["a", "b"]


def test_a_process_that_dies_mid_run_loses_no_saved_rows(tmp_path, go_async):
    setup(tmp_path, stop={"at": "c", "how": "wait"})
    script = """
        import asyncio, sys
        from pathlib import Path
        from exuvia.workspace import Workspace
        asyncio.run(Workspace(Path(sys.argv[1])).run(["work"], force={"work"}))
    """
    proc = subprocess.Popen([sys.executable, "-c", textwrap.dedent(script), str(tmp_path)], start_new_session=True)
    try:
        until = time.monotonic() + 60
        while not (tmp_path / "data/pid.txt").exists() and time.monotonic() < until:
            time.sleep(0.05)
    finally:
        if os.name == "nt":  # /T: with the node's process
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
        else:
            os.killpg(proc.pid, signal.SIGKILL)
        proc.wait()
        with contextlib.suppress(OSError, ValueError):  # the node's process leads a group of its own
            os.kill(int((tmp_path / "data/pid.txt").read_text()), signal.SIGTERM)
    ws = Workspace(tmp_path)
    r = ws.store.runs_for("work")[0]
    assert r["status"] == "failed" and "kept the 4 rows" in ws.store.run(r["id"])["log"] and len(kept(ws)) == 1
    assert not list((tmp_path / ".exuvia/staging").iterdir())
    stop(ws)
    assert run(ws, go_async)[0] == "success" and worked(ws) == "abcd"
    assert len(kept(Workspace(tmp_path))) == 0  # and they don't come back


def test_kept_rows_replace_stored_partitions_and_the_returned_ones_win(tmp_path, go_async):
    node = '''
        import json
        from pathlib import Path
        import pandas as pd
        import exuvia

        @exuvia.node(partition_by="item")
        def work():
            do = json.loads(Path("data/do.json").read_text())
            for item, v in do.get("save", {{}}).items():
                exuvia.save(pd.DataFrame({{"item": [item], "value": [v]}}))
            if do.get("fail"):
                raise RuntimeError("no")
            if do.get("drop"):
                exuvia.drop_partitions(do["drop"])
            back = do.get("back")
            return pd.DataFrame({{"item": list(back), "value": list(back.values()), "extra": 1.5}}) if back else None
    '''
    ws = setup(tmp_path, node)

    def do(**what):
        write(tmp_path, "data/do.json", json.dumps(what))
        return run(ws, go_async)

    def values():
        return dict(zip(rows(ws)["item"], rows(ws)["value"], strict=True)) if len(rows(ws)) else {}

    write(tmp_path, "nodes/after.sql", "select count(*) as n from work\n")

    def rows(ws):
        last = ws.store.last_success("work", "")
        return pd.concat([pd.read_parquet(f) for f in ws.table_files(last)], ignore_index=True)

    assert do(back={"a": "1", "b": "1"})[0] == "success"
    assert do(save={"b": "2", "c": "2", "d": "2"}, fail=True)[0] == "failed"
    assert values() == {"a": "1", "b": "1"}
    assert do(save={"c": "3"}, back={"e": "3", "c": "4"}, drop=["d", "a"])[0] == "success"
    assert values() == {"b": "2", "c": "4", "e": "3"}
    status, log = do(save={"a": "1"}, drop=["a"])
    assert status == "failed" and "was saved with exuvia.save" in log


def test_kept_rows_that_no_longer_fit_are_not_used(tmp_path, go_async):
    ws = setup(tmp_path, stop={"at": "c", "how": "fail"})
    run(ws, go_async)
    meta = json.loads(kept(ws)[0].read_text())
    args = {"partition_by": "item", "version": None, "owner": None}
    folder = kept(ws)[0].parent
    assert saved_rows.load(folder, **args).partitions == ["a", "b"]
    for change in ({"partition_by": "other"}, {"version": 3}, {"owner": "someone"}):
        assert saved_rows.load(folder, **{**args, **change}) is None
    # Someone else's run changed the state meanwhile: it holds, the rows stay good.
    ws.store.set_node_state("work", {"last": "theirs"})
    stop(ws)
    status, log = run(ws, go_async)
    assert status == "success" and "have ['a', 'b'] state {'last': 'theirs'}" in log
    assert meta["state"] == {"last": "b"}


def test_private_kept_rows_go_when_private_outputs_are_cleared(tmp_path, go_async):
    ws = setup(tmp_path, stop={"at": "c", "how": "fail"})
    run(ws, go_async)
    path = kept(ws)[0]
    assert saved_rows.forget_private(ws.project.state_dir) == 0 and path.exists()
    path.write_text(json.dumps({**json.loads(path.read_text()), "owner": "u1"}))
    assert saved_rows.forget_private(ws.project.state_dir) == 1 and not path.parent.exists()


def test_a_full_refresh_starts_from_nothing_and_its_retry_from_its_own(tmp_path, go_async):
    ws = setup(tmp_path, more=", retries=1, retry_delay=0", stop={"at": "b", "how": "fail"})
    status, log = run(ws, go_async)
    assert status == "failed" and log.count("have ['a']") == 1
    stop(ws, "c")
    status, log = run(ws, go_async, full_refresh={"work"})
    assert status == "failed" and log.count("have [] state {}") == 1 and log.count("have ['a', 'b'] state {'last': 'b'}") == 1
    assert json.loads(kept(ws)[0].read_text())["partitions"] == ["a"]  # the ordinary runs' stay as they were
    assert not list((tmp_path / ".exuvia/staging").glob("*"))
    stop(ws)
    assert run(ws, go_async, full_refresh={"work"})[0] == "success" and len(rows(ws)) == 8 and not kept(ws)


MERGE = '''
    import json
    from pathlib import Path
    import pandas as pd
    import exuvia

    @exuvia.node(partition_by="day", key=["day", "id"], merge={merge}{more})
    def work():
        for batch in json.loads(Path("data/batches.json").read_text()):
            if batch == "fail":
                raise RuntimeError("no")
            exuvia.save(pd.DataFrame(batch, columns=["day", "id", "v"]))
'''


def test_a_merge_node_adds_to_a_partition_it_saved(tmp_path, go_async):
    write(tmp_path, "nodes/work.py", MERGE.format(merge=True, more=""))
    ws = Workspace(tmp_path)

    def do(*batches):
        write(tmp_path, "data/batches.json", json.dumps(batches))
        return run(ws, go_async)

    def table():
        last = ws.store.last_success("work", "")
        df = pd.concat([pd.read_parquet(f) for f in ws.table_files(last)])
        return {(d, i): v for d, i, v in df.itertuples(index=False)}

    assert do([["d1", 1, "a"], ["d1", 2, "a"]])[0] == "success"
    assert do([["d1", 2, "b"], ["d1", 3, "b"]], [["d1", 3, "c"], ["d2", 1, "c"]], "fail")[0] == "failed"
    assert do([["d2", 2, "d"]])[0] == "success"
    assert table() == {("d1", 1): "a", ("d1", 2): "b", ("d1", 3): "c", ("d2", 1): "c", ("d2", 2): "d"}
    # Saved rows that break the key are refused with the run, and not kept to break the next one.
    status, log = do([["d3", 1, "x"], ["d3", 1, "y"]])
    assert status == "failed" and "rows saved with exuvia.save() were dropped" in log and not kept(ws)
    assert do([["d3", 1, "x"]])[0] == "success"


def test_the_last_row_of_a_key_is_still_the_last_one_saved(tmp_path, go_async):
    write(tmp_path, "nodes/work.py", MERGE.format(merge=False, more=', on_duplicate="last"'))
    many = [["d1", i % 500, str(i)] for i in range(20_000)]
    write(tmp_path, "data/batches.json", json.dumps([many, [["d2", 1, "x"]]]))
    ws = Workspace(tmp_path)
    assert run(ws, go_async)[0] == "success"
    df = pd.concat([pd.read_parquet(f) for f in ws.table_files(ws.store.last_success("work", ""))])
    assert set(df[df["day"] == "d1"]["v"]) == {str(i) for i in range(19_500, 20_000)}
    # Without merge a partition is replaced whole, so half of one is refused.
    write(tmp_path, "data/batches.json", json.dumps([[["d1", 1, "x"]], [["d1", 2, "x"]]]))
    status, log = run(ws, go_async)
    assert status == "failed" and "d1 was saved already in this run" in log


def test_changed_files_reads_again_only_the_files_not_saved(tmp_path, go_async):
    """changed_files marks every file as read when it is called; a run that is stopped has read some."""
    rt = {"partition_by": "name", "partitions": [], "out_dir": str(tmp_path), "node": "n", "input_names": {}, "code": "c1",
          "state": exuvia.State({"changed_files": {"files": {"files": {"a": "1", "b": "1", "gone": "1", "same": "1"}, "code": "c1"}}})}

    def call(rt, files):
        folder = pd.DataFrame({"name": list(files), "sha256": list(files.values()), "file_id": "x"})
        old, exuvia._runtime = exuvia._runtime, rt
        try:
            return [f["name"] for f in exuvia.changed_files(folder)]
        finally:
            exuvia._runtime = old

    now = {"a": "2", "b": "2", "c": "2", "same": "1"}
    assert call(rt, now) == ["a", "b", "c"]
    saved_rows.write(rt, pd.DataFrame({"name": ["a"]}))
    state = saved_rows.of_run(tmp_path).state
    retry = {**rt, "state": exuvia.State(state), "partitions": ["a", "b", "gone", "same"], "out_dir": str(tmp_path / "2")}
    for k in ("saved_partitions", "saves", "reading", "replaced"):
        retry.pop(k, None)
    assert call(retry, now) == ["b", "c"]
    assert retry["replaced"] == {"b", "c", "gone"}
    assert retry["state"].to_dict()["changed_files"]["files"]["files"] == now


def test_what_save_refuses(tmp_path, monkeypatch):
    rt = {"node": "n", "partition_by": "day", "partitions": ["d0"], "out_dir": str(tmp_path), "state": exuvia.State()}
    monkeypatch.setattr(exuvia, "_runtime", rt)
    exuvia.save(None)
    exuvia.save(pd.DataFrame({"day": []}))
    assert saved_rows.names(tmp_path) == []
    for bad, kind, said in (
        (pd.DataFrame({"x": [1]}), ValueError, "have no `day` column"),
        (pd.DataFrame({"day": ["d1", None]}), ValueError, "every row needs a `day`"),
        ({"day": 1}, TypeError, "one table"),
    ):
        with pytest.raises(kind, match=said):
            exuvia.save(bad)
    exuvia.save(pd.DataFrame({"day": ["d2", "d1"]}))
    assert exuvia.partitions() == ["d0", "d1", "d2"] and saved_rows.names(tmp_path) == ["000001.parquet"]
    with pytest.raises(ValueError, match="d1 was saved with"):
        exuvia.drop_partitions("d1")
    rt["source_files"] = [{}]
    with pytest.raises(RuntimeError, match="attached files"):
        exuvia.save(pd.DataFrame({"day": ["d3"]}))
    monkeypatch.setattr(exuvia, "_runtime", {"node": "n", "state": exuvia.State()})
    with pytest.raises(RuntimeError, match="not partitioned"):
        exuvia.save(pd.DataFrame({"day": ["d3"]}))
    monkeypatch.setattr(exuvia, "_runtime", None)
    exuvia.save(pd.DataFrame({"day": ["d3"]}))


def test_saves_from_threads_are_all_there(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    monkeypatch.setattr(exuvia, "_runtime", {
        "node": "n", "partition_by": "day", "partitions": [], "out_dir": str(tmp_path), "state": exuvia.State()})
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda i: exuvia.save(pd.DataFrame({"day": [f"d{i:03d}"]})), range(60)))
    saved = saved_rows.of_run(tmp_path)
    assert len(saved.files) == 60
    assert saved_rows.combine(saved.files, tmp_path / "all.parquet", "day", None) == ([f"d{i:03d}" for i in range(60)], 60)
