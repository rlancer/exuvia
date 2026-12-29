import asyncio
import json
import re
import textwrap
import time
from pathlib import Path

import pytest

from exuvia.project import Project, sql_deps
from exuvia.workspace import Workspace


def write(root: Path, name: str, body: str) -> None:
    (root / "nodes").mkdir(parents=True, exist_ok=True)
    (root / "nodes" / name).write_text(textwrap.dedent(body).lstrip(), encoding="utf-8")


PY = '''
import exuvia

@exuvia.node({kw})
def {name}({params}):
    {imp}{body}
'''


def py(root, name, params="", body="return pd.DataFrame({'x': [1, 2]})", kw=""):
    imp = "import pandas as pd\n    " if re.search(r"\bpd\b", body) else ""
    write(root, f"{name}.py", PY.format(name=name, params=params, imp=imp, body=body, kw=kw))


def run(ws, *a, **k):
    async def go():
        ws.bus.bind(asyncio.get_running_loop())
        res = await ws.run(*a, **k)
        # let cascade batches spawned by run() finish
        for _ in range(100):
            pending = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
            if not pending:
                break
            await asyncio.gather(*pending)
        return res

    return asyncio.run(go())


def test_sql_description_keeps_its_markdown(tmp_path):
    """A SQL node's header comment is Markdown, as a docstring is: its line
    breaks, blank lines and a nested item's indent survive; its settings don't."""
    text = (
        "-- Latest vol by **sector**.\n"
        "-- schedule: */30 9-16 * * 1-5\n"
        "--\n"
        "-- - one\n"
        "--   - nested\n"
        "--\n"
        "select 1 as x\n"
    )
    write(tmp_path, "s.sql", text)
    node = Project(tmp_path).load().nodes["s"]
    assert node.schedule == "*/30 9-16 * * 1-5"
    assert node.description == "Latest vol by **sector**.\n\n- one\n  - nested"


def test_shared_snapshot_is_computed_once_per_change(tmp_path, monkeypatch):
    """GET /project's snapshot serves every tab from one computation until
    an event says something changed, a view's browser report counts as a
    change, and an answer is never kept past SNAPSHOT_SECONDS."""
    import exuvia.workspace as workspace_mod

    py(tmp_path, "a", body="return {'x': 1}")
    ws = Workspace(tmp_path)
    first = ws.shared_snapshot()
    assert ws.shared_snapshot() is first
    assert first["nodes"][0]["state"] == "new"
    run(ws, ["a"])
    after = ws.shared_snapshot()
    assert after is not first and after["nodes"][0]["state"] == "fresh"
    ws.bus.touch()
    assert ws.shared_snapshot() is not after
    kept = ws.shared_snapshot()
    monkeypatch.setattr(workspace_mod, "SNAPSHOT_SECONDS", 0.0)
    assert ws.shared_snapshot() is not kept


def test_static_parse_and_deps(tmp_path):
    py(tmp_path, "a")
    py(tmp_path, "b", params="a", kw='schedule="*/5 * * * *", cascade=False')
    write(tmp_path, "c.sql", "-- totals\nselect count(*) from b join a using (x)\n")
    g = Project(tmp_path).load()
    assert g.nodes["b"].deps == ["a"]
    assert g.nodes["b"].schedule == "*/5 * * * *"
    assert g.nodes["b"].cascade is False
    assert sorted(g.nodes["c"].deps) == ["a", "b"]
    assert g.nodes["c"].description == "totals"
    assert g.topo_order() == ["a", "b", "c"]


def test_load_parses_again_only_when_a_file_it_reads_changed(tmp_path, monkeypatch):
    """Workspace loads the project at the start of every run, push, cascade
    and tick, on the event loop: an unchanged project costs a stat per file,
    and any change to a node, a helper, a view or exuvia.json is still seen.
    A file changed within SETTLE_NS is never trusted to its stamp."""
    import os

    import exuvia.project as project_mod
    from exuvia import filestamp

    py(tmp_path, "a", body="from lib.util import one\n    return pd.DataFrame({'x': [one()]})")
    py(tmp_path, "b", params="a")
    (tmp_path / "lib").mkdir()
    (tmp_path / "lib" / "util.py").write_text("def one():\n    return 1\n", encoding="utf-8")
    p = Project(tmp_path)
    (tmp_path / "views" / "dash").mkdir(parents=True)
    (tmp_path / "views" / "dash" / "view.json").write_text('{"reads": ["a"]}', encoding="utf-8")

    def age() -> None:  # every file last written a minute ago
        old = time.time() - 60
        for d, dirs, files in os.walk(tmp_path):
            for f in [*files, *dirs]:
                os.utime(os.path.join(d, f), (old, old))
            os.utime(d, (old, old))

    age()
    settle = filestamp.SETTLE_NS
    monkeypatch.setattr(filestamp, "SETTLE_NS", -3600 * 10**9)  # age() cannot set when a file last changed
    g = p.load()
    assert p.load() is g  # nothing changed: the same graph, not parsed again
    parsed = []
    parse_all = Project._parse_all
    monkeypatch.setattr(Project, "_parse_all", lambda self: parsed.append(1) or parse_all(self))

    def edited(path: Path, text: str) -> project_mod.Graph:
        path.write_text(text, encoding="utf-8")
        new = p.load()
        age()
        return new

    g2 = edited(tmp_path / "lib" / "util.py", "def one():\n    return 2\n")
    assert g2 is not g and g2.nodes["a"].code_hash != g.nodes["a"].code_hash
    g3 = edited(tmp_path / "exuvia.json", '{"schedules": {"b": "0 * * * *"}}')
    assert g3.nodes["b"].schedule == "0 * * * *" and p.config["schedules"] == {"b": "0 * * * *"}
    g4 = edited(tmp_path / "views" / "dash" / "App.tsx", "export default () => null\n")
    assert g4.views["dash"].hash != g3.views["dash"].hash
    (tmp_path / "nodes" / "b.py").unlink()
    assert "b" not in p.load().nodes
    assert len(parsed) == 4
    # A file written just now is parsed again on every load until it settles.
    monkeypatch.setattr(filestamp, "SETTLE_NS", settle)
    py(tmp_path, "c")
    assert p.load() is not p.load()
    monkeypatch.setattr(filestamp, "SETTLE_NS", -3600 * 10**9)
    assert p.load() is p.load()


def test_parse_errors_do_not_hide_nodes(tmp_path):
    write(tmp_path, "broken.py", "import exuvia\n@exuvia.node()\ndef broken(:\n")
    py(tmp_path, "orphan", params="missing")
    g = Project(tmp_path).load()
    assert "SyntaxError" in g.nodes["broken"].parse_error
    assert "missing" in g.nodes["orphan"].parse_error


def test_cycle_detected(tmp_path):
    py(tmp_path, "a", params="b")
    py(tmp_path, "b", params="a")
    g = Project(tmp_path).load()
    assert g.nodes["a"].parse_error and "cycle" in g.nodes["a"].parse_error.lower()


def test_sql_deps_ignore_strings_and_comments():
    assert sql_deps("select 'prices' -- returns\n from universe", {"prices", "returns", "universe"}) == ["universe"]


def test_sql_deps_ignore_aliases_columns_ctes_and_expressions():
    names = {"a", "b", "slow", "projects", "tables", "httpfs", "community", "c1", "c2"}
    # Explicit and implicit column aliases (#883)
    assert sql_deps("select count(*) as projects from a group by 1", names) == ["a"]
    assert sql_deps("select count(*) projects from a", names) == ["a"]
    # Column references, EXCLUDE/REPLACE/RENAME, expressions with FROM keyword
    assert sql_deps("select projects, a.projects, a.slow from a where slow > 0 order by projects", names) == ["a"]
    assert sql_deps("select a.* exclude (projects) from a", names) == ["a"]
    assert sql_deps("select a.* replace (1 as projects) from a", names) == ["a"]
    assert sql_deps("select a.* rename (x as projects) from a", names) == ["a"]
    assert sql_deps("select extract(year from slow), trim(both ' ' from projects) from a", names) == ["a"]
    assert sql_deps("select slow(x), {'projects': 1}, list_transform(xs, slow -> slow + 1) from a where x = $slow", names) == ["a"]
    # Table aliases
    assert sql_deps("select projects.x from a as projects", names) == ["a"]
    assert sql_deps("select projects.x from a projects", names) == ["a"]
    assert sql_deps("select projects.x from (select * from a) projects", names) == ["a"]
    assert sql_deps("select * from a as slow join b as projects using (slow)", names) == ["a", "b"]
    # CTEs: normal, chained, nested, self-reading, recursive, and qualified main.<table> bypass
    assert sql_deps("with projects as (select * from a) select * from projects", names) == ["a"]
    assert sql_deps("with a as (select * from a) select * from a", names) == ["a"]
    assert sql_deps("with c1 as (select * from a), c2 as (select * from c1) select * from c2", names) == ["a"]
    assert sql_deps("with projects as (select * from a) select * from main.projects", names) == ["a", "projects"]
    assert sql_deps("with c1 as (select * from a) select * from c1 union all select * from b", names) == ["a", "b"]
    assert sql_deps("select * from (with slow as (select * from a) select * from slow) t", names) == ["a"]
    assert sql_deps(
        "with recursive slow as (select * from a union all select * from slow join b on 1=1) select * from slow",
        names,
    ) == ["a", "b"]
    assert sql_deps(
        "with recursive slow as (select * from slow union all select * from slow) select * from slow",
        names,
    ) == ["slow"]
    # Utility statements, local temp tables/views, and non-table SHOW
    assert sql_deps("show tables", names) == []
    assert sql_deps("install httpfs from community; load httpfs; select * from a", names) == ["a"]
    assert sql_deps("create secret slow (type s3); select * from a", names) == ["a"]
    assert sql_deps("create temp table slow as select * from a; select * from slow join b using (id)", names) == ["a", "b"]
    assert sql_deps("create temp table a as select * from a; select * from a", names) == ["a"]
    assert sql_deps("create temp view slow as select * from a; select * from slow", names) == ["a"]


def test_sql_deps_finds_all_real_table_references():
    names = {"a", "b", "c", "d", "slow", "projects", "rewrites", "by_year", "year", "language"}
    # DuckDB FROM-first, comma joins, join variants, lateral, subqueries, set operations
    assert sql_deps("from a select count(*) as slow", names) == ["a"]
    assert sql_deps("from a, b", names) == ["a", "b"]
    assert sql_deps("from a semi join b using (id) anti join c using (id)", names) == ["a", "b", "c"]
    assert sql_deps("select * from a, lateral (select * from b where b.x = a.x) t", names) == ["a", "b"]
    assert set(
        sql_deps(
            "select (select max(x) from b) as slow from a where id in (select id from c) and exists (select 1 from d)",
            names,
        )
    ) == {"a", "b", "c", "d"}
    assert sql_deps(
        "select * from a union all select * from b intersect select * from c except select * from d",
        names,
    ) == ["a", "b", "c", "d"]
    # Multi-output nodes (schema.part and quoted "node.part") and qualified memory.main.a
    assert sql_deps("select * from rewrites.by_year", names) == ["rewrites"]
    assert sql_deps('select * from "rewrites.by_year"', names) == ["rewrites"]
    assert sql_deps("select * from memory.rewrites.by_year", names) == ["rewrites"]
    assert sql_deps("select * from memory.main.a", names) == ["a"]
    # PIVOT / UNPIVOT / DESCRIBE / SUMMARIZE / SHOW / TABLE / query_table
    assert sql_deps("pivot rewrites.by_year on year using sum(rewrites) group by language", names) == ["rewrites"]
    assert sql_deps("pivot (select count(*) as slow from a) on x using sum(slow)", names) == ["a"]
    assert sql_deps("with slow as (select * from a) pivot slow on x using sum(y)", names) == ["a"]
    assert sql_deps("select * from (pivot a on slow using sum(projects)) join b using (id)", names) == ["a", "b"]
    assert sql_deps("unpivot a on slow, projects into name k value v", names) == ["a"]
    assert sql_deps("from a pivot (sum(projects) for slow in (1, 2))", names) == ["a"]
    assert sql_deps("summarize a", names) == ["a"]
    assert sql_deps("describe a", names) == ["a"]
    assert sql_deps("show a", names) == ["a"]
    assert sql_deps("table a", names) == ["a"]
    assert sql_deps("select * from query_table('a')", names) == ["a"]
    assert sql_deps("select * from query_table(['a', 'b'])", names) == ["a", "b"]
    assert sql_deps("select * from read_parquet('a.parquet')", names) == []
    # Macros and SET VARIABLE with subqueries
    assert sql_deps("create temp macro f(x) as (select max(y) from a where z = x); select f(1) as slow from b", names) == ["a", "b"]
    assert sql_deps("set variable slow = (select max(x) from a); select getvariable('slow') from b", names) == ["a", "b"]
    # Incomplete / syntax-invalid SQL falls back to token-level table scanning (still ignores column aliases)
    assert sql_deps("select count(*) as slow from a where", names) == ["a"]
    assert sql_deps("select extract(year from slow) from a where", names) == ["a"]
    assert sql_deps("install httpfs from community; select * from a where", names | {"httpfs", "community"}) == ["a"]


def test_sql_column_alias_does_not_run_unrelated_node(tmp_path):
    """Regression for #883: a column alias matching another node must not pull that node into the run."""
    py(tmp_path, "a", body="return pd.DataFrame({'x': [1, 2, 3]})")
    py(tmp_path, "slow", body="raise AssertionError('slow should never run')")
    write(tmp_path, "b.sql", "select count(*) as slow from a\n")
    ws = Workspace(tmp_path)
    assert ws.graph.nodes["b"].deps == ["a"]
    finals = run(ws, ["b"])
    assert set(finals) == {"a", "b"}
    assert all(r["status"] == "success" for r in finals.values())
    assert ws.preview("b")["rows"] == [[3]]


def test_run_pulls_stale_upstream_and_becomes_fresh(tmp_path):
    py(tmp_path, "a")
    py(tmp_path, "b", params="a", body="return a.assign(y=a.x * 2)")
    ws = Workspace(tmp_path)
    finals = run(ws, ["b"])
    assert {n: r["status"] for n, r in finals.items()} == {"a": "success", "b": "success"}
    assert ws.status()["b"]["state"] == "fresh"
    assert run(ws, ["b"]) == {}  # nothing to do


def test_code_change_marks_downstream_stale(tmp_path):
    py(tmp_path, "a", body="return {'x': 1}")
    py(tmp_path, "b", params="a", body="return a")
    ws = Workspace(tmp_path)
    run(ws, ["b"])
    py(tmp_path, "a", body="return {'x': 9}")
    ws.reload()
    st = ws.status()
    assert st["a"]["state"] == "stale" and st["a"]["reason"] == "code changed"
    assert st["b"]["state"] == "stale"


def test_cascade_on_changed_output_and_stop_on_same(tmp_path):
    # `a` reads a counter file so a forced re-run can change its output
    (tmp_path / "n.txt").write_text("1")
    py(tmp_path, "a", body="return {'x': int(open('n.txt').read())}")
    py(tmp_path, "b", params="a", body="return a")
    py(tmp_path, "c", params="a", body="return a", kw="cascade=False")
    ws = Workspace(tmp_path)
    run(ws, ["b", "c"])
    b_runs = len(ws.store.runs_for("b"))

    run(ws, ["a"], force={"a"})  # same output -> no cascade
    assert len(ws.store.runs_for("b")) == b_runs

    (tmp_path / "n.txt").write_text("2")
    run(ws, ["a"], force={"a"})  # new output -> b cascades, c (cascade=False) does not
    assert ws.store.runs_for("b")[0]["trigger"] == "cascade"
    st = ws.status()
    assert st["b"]["state"] == "fresh"
    assert st["c"]["state"] == "stale"


def fake_executor(ws, outputs=None, during=None):
    """Runs nodes without a Python process: each writes a JSON output whose
    id is ``outputs[name]`` (a new one each run when not given); ``during``
    is called with the node's name while it runs."""
    import uuid

    from exuvia.executor import ExecResult

    def execute(req, on_log):
        if during is not None:
            during(req.node)
        Path(req.out_dir).mkdir(parents=True, exist_ok=True)
        aid = (outputs or {}).get(req.node) or uuid.uuid4().hex
        path = Path(req.out_dir) / f"{aid}.json"
        path.write_text("[1]", encoding="utf-8")
        return ExecResult(ok=True, artifact_id=aid, artifact_path=str(path), kind="json")

    ws.executor.execute = execute


def test_a_cascade_computes_each_nodes_status_once_not_its_ancestors_again(tmp_path):
    """Each node of a batch checks its own freshness before it runs, with the
    statuses of what the batch already ran carried to it: a chain of n nodes
    costs O(n) store queries, not O(n²)."""
    n = 40
    py(tmp_path, "n0")
    for i in range(1, n):
        py(tmp_path, f"n{i}", params=f"n{i - 1}")
    ws = Workspace(tmp_path)
    fake_executor(ws)
    run(ws, [f"n{n - 1}"])
    computed = []
    last_attempt = ws.store.last_attempt
    ws.store.last_attempt = lambda *a: computed.append(a[0]) or last_attempt(*a)  # once per status computed
    finals = run(ws, [f"n{i}" for i in range(n)], force={"n0"}, pull_upstream=False, recheck={f"n{i}" for i in range(n)})
    assert {r["status"] for r in finals.values()} == {"success"}
    assert len(computed) <= 3 * n, len(computed)  # the batch's start, each check, each end; was n²/2
    assert all(s["state"] == "fresh" for s in ws.status().values())


def test_a_batch_sees_an_input_another_batch_changed_while_it_ran(tmp_path):
    """The statuses a batch carries are checked against each input's newest
    output: one another run changed meanwhile makes the node run, not cache."""
    py(tmp_path, "a")
    py(tmp_path, "b")
    py(tmp_path, "c", params="a, b")
    ws = Workspace(tmp_path)
    fake_executor(ws, outputs={"a": "same-a"})
    run(ws, ["c"])
    b_before = ws.status()["b"]["artifact_id"]

    def during(name):
        if name == "a":  # b gets a new output from elsewhere while a runs
            rid = ws.store.create_run("b", "other", "manual", {}, "", None, None)
            ws.store.update_run(rid, status="success", artifact_id="new-b", kind="json", finished_at=time.time())

    fake_executor(ws, outputs={"a": "same-a"}, during=during)
    finals = run(ws, ["a", "c"], force={"a"}, pull_upstream=False, recheck={"c"}, cascade=False)
    assert b_before != "new-b"
    assert finals["c"]["status"] == "success"  # b changed: c ran again, it was not "cached"


def test_failure_skips_downstream_and_reports_error(tmp_path):
    py(tmp_path, "a", body="raise ValueError('boom')")
    py(tmp_path, "b", params="a", body="return a")
    ws = Workspace(tmp_path)
    finals = run(ws, ["b"])
    assert finals["a"]["status"] == "failed" and "boom" in finals["a"]["error"]
    assert finals["b"]["status"] == "skipped"
    assert "boom" in ws.store.run(finals["a"]["id"])["log"]
    assert ws.status()["a"]["state"] == "failed"


def test_a_cached_run_reports_as_succeeded(tmp_path):
    # #158: a run that finds its output already current ends "cached"; what
    # reads it runs, and run_node / the REST run routes report it as
    # succeeded, with the shape of the run that made the output.
    from exuvia.report import graph_report, node_report

    py(tmp_path, "a", body='import duckdb\n    return duckdb.sql("select * from (values (1), (2)) t(x)")')
    py(tmp_path, "b", params='a: "duckdb.DuckDBPyRelation"', body="return a")
    py(tmp_path, "c", params='b: "duckdb.DuckDBPyRelation"', body='return b.project("x, 1 as y")')
    ws = Workspace(tmp_path)
    run(ws, ["c"])
    finals = run(ws, ["b", "c"], recheck={"b"}, force={"c"})
    assert {n: r["status"] for n, r in finals.items()} == {"b": "cached", "c": "success"}

    ok, report = graph_report(ws, finals)
    assert ok and report["failed"] == []
    # #354: which run made the output a cached node found current.
    made = ws.store.last_success("b")
    assert report["cached"] == {"b": {
        "output_from": made["id"], "trigger": made["trigger"],
        "finished": report["cached"]["b"]["finished"],
    }}
    assert report["cached"]["b"]["finished"].endswith("+00:00") and "c" not in report["cached"]
    ok, report = asyncio.run(node_report(ws, "b", {}, finals))
    assert ok and report["rows"] == 2 and report["head"] == [{"x": 1}, {"x": 2}]


def test_failed_upstream_with_a_good_output_does_not_block_downstream(tmp_path):
    # `src` is a slow source that fetches (here: reads a file) on its own
    # schedule; `fast` runs often and reads it. When a refresh of `src`
    # fails, `fast` keeps reading the last good output instead of retrying
    # `src` on every run and being skipped.
    (tmp_path / "feed.txt").write_text("1")
    py(tmp_path, "src", body="v = open('feed.txt').read()\n    assert v != 'down', 'feed is down'\n    return {'x': int(v)}")
    py(tmp_path, "fast", params="src", body="return {'y': src['x'] + 1}", kw="cascade=False")
    ws = Workspace(tmp_path)
    run(ws, ["fast"])
    good = ws.status()["src"]["artifact_id"]

    (tmp_path / "feed.txt").write_text("down")
    assert run(ws, ["src"], force={"src"})["src"]["status"] == "failed"  # its scheduled refresh
    st = ws.status()
    assert st["src"]["state"] == "failed" and st["src"]["output_current"]
    assert st["fast"]["state"] == "fresh"

    finals = run(ws, ["fast"], force={"fast"})  # fast's scheduled run
    assert list(finals) == ["fast"] and finals["fast"]["status"] == "success"
    assert finals["fast"]["inputs"]["src"] == good

    # Run by name (forced, as the workbench and its schedule run it), it
    # still retries, and recovers once the feed is back.
    assert run(ws, ["src"], force={"src"})["src"]["status"] == "failed"
    (tmp_path / "feed.txt").write_text("2")
    assert run(ws, ["src"], force={"src"})["src"]["status"] == "success"
    assert ws.status()["src"]["state"] == "fresh"


def test_failed_upstream_whose_output_is_out_of_date_still_runs_first(tmp_path):
    py(tmp_path, "src", body="return {'x': 1}")
    py(tmp_path, "fast", params="src", body="return src")
    ws = Workspace(tmp_path)
    run(ws, ["fast"])
    py(tmp_path, "src", body="raise ValueError('boom')")  # new code, so the old output is no longer current
    ws.reload()
    run(ws, ["src"])
    st = ws.status()
    assert st["src"]["state"] == "failed" and not st["src"]["output_current"]
    finals = run(ws, ["fast"], force={"fast"})
    assert finals["src"]["status"] == "failed" and finals["fast"]["status"] == "skipped"


def test_a_failed_node_retries_when_run_unforced_instead_of_reading_as_cached(tmp_path):
    # "Refresh everything stale" (POST /api/run-stale, `exuvia run`) runs
    # failed nodes without forcing them. A failed node whose last good output
    # is still current must run again, not finish as "cached" and drop its
    # failure without having been retried.
    (tmp_path / "feed.txt").write_text("1")
    py(tmp_path, "src", body="v = open('feed.txt').read()\n    assert v != 'down', 'feed is down'\n    return {'x': int(v)}")
    ws = Workspace(tmp_path)
    run(ws, ["src"])
    (tmp_path / "feed.txt").write_text("down")
    run(ws, ["src"], force={"src"})
    assert ws.status()["src"]["state"] == "failed"

    finals = run(ws, ["src"])  # still down: it tries, and stays failed
    assert finals["src"]["status"] == "failed"
    assert ws.status()["src"]["state"] == "failed"

    (tmp_path / "feed.txt").write_text("2")
    assert run(ws, ["src"])["src"]["status"] == "success"
    assert ws.status()["src"]["state"] == "fresh"


def test_a_failure_stands_through_runs_that_did_not_try(tmp_path):
    # A node that failed, then was skipped because its upstream failed, still
    # reads as failed: the skipped run never ran its code.
    (tmp_path / "flag.txt").write_text("ok")
    py(tmp_path, "a", body="assert open('flag.txt').read() == 'ok', 'a is down'\n    return {'x': 1}")
    py(tmp_path, "b", params="a", body="raise ValueError('b is broken')")
    ws = Workspace(tmp_path)
    run(ws, ["b"])
    assert ws.status()["b"]["state"] == "failed"
    (tmp_path / "flag.txt").write_text("down")
    finals = run(ws, ["a", "b"], force={"a", "b"})
    assert finals["a"]["status"] == "failed" and finals["b"]["status"] == "skipped"
    st = ws.status()["b"]
    assert st["state"] == "failed" and "b is broken" in st["reason"]
    assert st["last_run"]["status"] == "skipped"  # the latest run is still what it was


def test_a_node_skipped_before_its_first_run_says_why(tmp_path):
    # issue #700: it read "never run", with the failure it waits on nowhere in sight.
    py(tmp_path, "broken", body="raise ValueError('no')")
    py(tmp_path, "after", params="broken", body="return broken")
    ws = Workspace(tmp_path)
    assert ws.status()["after"]["reason"] == "never run"
    run(ws, ["after"])
    st = ws.status()["after"]
    assert (st["state"], st["reason"]) == ("new", "skipped, upstream failed: broken")


def test_a_node_running_again_doesnt_show_the_last_runs_error(tmp_path):
    # issue #701
    py(tmp_path, "a", body="raise ValueError('a is broken')")
    ws = Workspace(tmp_path)
    run(ws, ["a"])
    st = ws.status()["a"]
    assert st["state"] == "failed" and "a is broken" in st["reason"]
    ws._inflight[("a", "")] = "another-run"
    st = ws.status()["a"]
    assert (st["state"], st["reason"]) == ("running", None)


def test_sql_node_and_query(tmp_path):
    py(tmp_path, "a", body="return pd.DataFrame({'x': [1, 2, 3]})")
    write(tmp_path, "total.sql", "select sum(x) as s from a\n")
    ws = Workspace(tmp_path)
    run(ws, ["total"])
    assert ws.preview("total")["rows"] == [[6]]
    assert ws.query("select count(*) from a join total on true")["rows"] == [[3]]


def test_json_output(tmp_path):
    py(tmp_path, "cfg", body="return {'window': 20}")
    ws = Workspace(tmp_path)
    run(ws, ["cfg"])
    out = ws.preview("cfg")
    assert out["kind"] == "json" and out["value"] == {"window": 20}
    assert out["run_id"] and out["run_params"] == {}


@pytest.mark.parametrize("cron,ok", [("0 17 * * 1-5", True), ("nope", False)])
def test_schedule_validation(tmp_path, cron, ok):
    py(tmp_path, "a", kw=f'schedule="{cron}"')
    err = Project(tmp_path).load().nodes["a"].parse_error
    assert (err is None) == ok


def test_non_table_outputs_are_json_never_pickle(tmp_path):
    body = (
        "import datetime, decimal, numpy as np\n"
        "    return {'n': np.int64(3), 'v': np.array([1.5, 2.5]), 'day': datetime.date(2026, 3, 2), "
        "'d': decimal.Decimal('1.25'), 'tags': {'b', 'a'}}"
    )
    py(tmp_path, "summary", body=body)
    py(tmp_path, "uses", params="summary", body="return pd.DataFrame({'n': [summary['n']], 'day': [summary['day']]})")
    py(tmp_path, "model", body="class Fit: pass\n    return Fit()")
    ws = Workspace(tmp_path)
    finals = run(ws, ["uses", "model"])
    assert finals["summary"]["status"] == "success" and finals["uses"]["status"] == "success"
    assert ws.preview("summary")["value"] == {"n": 3, "v": [1.5, 2.5], "day": "2026-03-02", "d": 1.25, "tags": ["a", "b"]}
    assert ws.preview("uses")["rows"] == [[3, "2026-03-02"]]
    # Anything else fails clearly instead of being pickled or stringified.
    assert finals["model"]["status"] == "failed"
    assert "must return a DataFrame" in finals["model"]["error"] and "Fit" in finals["model"]["error"]
    assert not list(tmp_path.rglob("*.pkl"))


def test_a_pickled_output_from_an_older_version_is_rerun_not_read(tmp_path):
    py(tmp_path, "a", body="return {'x': 1}")
    py(tmp_path, "b", params="a", body="return {'x': a['x']}")
    ws = Workspace(tmp_path)
    run(ws, ["b"])
    # Rewrite `a`'s output as an old pickle row: never loaded, and stale.
    ls = ws.store.last_success("a")
    ws.store.update_run(ls["id"], kind="pickle", artifact_path=".exuvia/artifacts/a/old.pkl")
    st = ws.status()
    assert st["a"]["state"] == "stale" and "pickle" in st["a"]["reason"]
    assert st["b"]["state"] == "stale"
    assert ws.preview("a")["kind"] == "none"
    finals = run(ws, ["b"])
    assert finals["a"]["status"] == "success" and ws.status()["b"]["state"] == "fresh"


def test_table_outputs_use_the_current_parquet_format(tmp_path):
    import pyarrow.parquet as pq

    py(tmp_path, "a")
    ws = Workspace(tmp_path)
    run(ws, ["a"])
    [path] = (tmp_path / ".exuvia" / "artifacts" / "a").glob("*.parquet")
    f = pq.ParquetFile(path)
    col = f.metadata.row_group(0).column(0)
    assert f.metadata.format_version == "2.6"
    assert col.compression == "ZSTD"
    assert col.has_column_index and col.has_offset_index
    assert any(enc in col.encodings for enc in ("RLE_DICTIONARY", "PLAIN"))
    # Data page v2 is what DuckDB (used by previews and SQL nodes) reads back too.
    assert ws.preview("a")["rows"] == [[1], [2]]


def test_a_cached_upstream_does_not_skip_what_reads_it(tmp_path):
    # issue #158: a node whose upstream ended `cached` in the same batch was
    # skipped as "upstream failed"
    py(tmp_path, "src", body="return {'x': 1}")
    py(tmp_path, "mid", params="src", body="return src")
    py(tmp_path, "down", params="mid", body="return mid")
    ws = Workspace(tmp_path)
    run(ws, ["down"])
    res = run(ws, ["mid", "down"], recheck={"mid"}, force={"down"})
    assert res["mid"]["status"] == "cached"
    assert res["down"]["status"] == "success", res["down"]["error"]


def test_json_output_nan_is_null_even_when_stored_before(tmp_path):
    py(tmp_path, "cfg", body="return {'mean': float('nan'), 'n': 0, 'hi': float('inf'), 'name': 'NaN'}")
    ws = Workspace(tmp_path)
    run(ws, ["cfg"])
    want = {"mean": None, "n": 0, "hi": None, "name": "NaN"}
    assert ws.preview("cfg")["value"] == want
    [path] = [p for p in tmp_path.rglob("*.json") if json.loads(p.read_text()) == want]
    # An output written before NaN became null still reads as null.
    path.write_text('{"mean": NaN, "n": 0, "hi": Infinity, "name": "NaN"}')
    assert ws.preview("cfg")["value"] == want


def test_status_batches_store_queries_and_chunks(tmp_path, monkeypatch):
    import exuvia.store as store_mod

    n = 15
    for i in range(n):
        py(tmp_path, f"n{i}", kw='schedule="0 9 * * 1-5"' if i < 4 else "")
    py(tmp_path, "broken", body="raise ValueError('boom')")
    py(tmp_path, "unrun")
    ws = Workspace(tmp_path)
    fake_executor(ws)
    run(ws, [f"n{i}" for i in range(n)])
    # Record a failed attempt on `broken` directly so the test stays fast.
    rid = ws.store.create_run("broken", "b1", "manual", {}, "", None, None)
    ws.store.update_run(rid, status="failed", error="boom", started_at=time.time(), finished_at=time.time())
    # Give every successful run a large log to ensure status() never selects it.
    for i in range(n):
        ls = ws.store.last_success(f"n{i}")
        assert ls is not None
        ws.store.append_log(ls["id"], "x" * 10_000)

    sqls: list[str] = []
    real_query = ws.store.db.query
    monkeypatch.setattr(ws.store.db, "query", lambda sql, args=(): sqls.append(sql) or real_query(sql, args))

    st = ws.status()
    assert len(sqls) <= 6, f"expected batched status queries, ran {len(sqls)}"
    assert not any("select *" in s.lower() for s in sqls)
    assert all(st[f"n{i}"]["state"] == "fresh" for i in range(n))
    assert st["broken"]["state"] == "failed" and st["broken"]["reason"] == "boom"
    assert st["unrun"]["state"] == "new"

    # Batched lookups match single-node lookups, including across chunk boundaries.
    monkeypatch.setattr(store_mod, "_BATCH_CHUNK", 4)
    pairs = [(f"n{i}", "") for i in range(n)] + [("broken", ""), ("unrun", "")]
    batch_s = ws.store.last_successes(pairs)
    batch_r = ws.store.last_runs(pairs)
    batch_a = ws.store.last_attempts(pairs)
    for name, key in pairs:
        single_s = ws.store.last_success(name, key, include_log=False)
        assert batch_s.get((name, key)) == single_s
        assert batch_r.get((name, key)) == ws.store.last_run(name, key)
        assert batch_a.get((name, key)) == ws.store.last_attempt(name, key)

    # Single-query Store.counts() and direct Store.code_tag().
    sqls.clear()
    counts = ws.store.counts()
    assert len(sqls) == 1 and counts["runs"] >= n + 1
    ws.create_tag("v1", "first")
    ws.create_tag("v2", "second")
    assert ws.store.code_tag("v1")["message"] == "first"
    assert ws.store.code_tag("missing") is None


def test_project_load_parses_each_python_file_once(tmp_path, monkeypatch):
    import ast

    (tmp_path / "lib").mkdir(parents=True, exist_ok=True)
    (tmp_path / "lib" / "math_util.py").write_text('"""Helper doc."""\nSCALE = 2\n', encoding="utf-8")
    for i in range(5):
        write(
            tmp_path,
            f"n{i}.py",
            f'"""Node {i} doc."""\nimport exuvia\nfrom lib.math_util import SCALE\n\n@exuvia.node()\ndef n{i}():\n    return SCALE + {i}\n',
        )
    write(tmp_path, "summary.sql", "-- Summary\nselect * from n0\n")

    parses = 0
    real_parse = ast.parse

    def counting_parse(*args, **kwargs):
        nonlocal parses
        parses += 1
        return real_parse(*args, **kwargs)

    monkeypatch.setattr(ast, "parse", counting_parse)
    g = Project(tmp_path).load()
    # 5 Python nodes + 1 helper = 6 files parsed once each (was 3-4x per node).
    assert parses == 6
    assert g.nodes["n0"].helpers == ["lib/math_util.py"]
    assert g.nodes["summary"].deps == ["n0"]
    # Editing only the helper docstring keeps logic_hash unchanged and changes code_hash.
    before_code, before_logic = g.nodes["n0"].code_hash, g.nodes["n0"].logic_hash
    (tmp_path / "lib" / "math_util.py").write_text('"""Updated helper doc."""\nSCALE = 2\n', encoding="utf-8")
    g2 = Project(tmp_path).load()
    assert g2.nodes["n0"].code_hash != before_code
    assert g2.nodes["n0"].logic_hash == before_logic


def test_queries_and_previews_close_duckdb_connections(tmp_path, monkeypatch):
    import duckdb
    import exuvia.outputs as outputs_mod

    py(tmp_path, "a", body="return pd.DataFrame({'x': [1, 2]})")
    ws = Workspace(tmp_path)
    run(ws, ["a"])

    opened = 0
    closed = 0

    class Tracked:
        def __init__(self, inner):
            self._inner = inner
            self._closed = False

        def close(self):
            nonlocal closed
            if not self._closed:
                self._closed = True
                closed += 1
            return self._inner.close()

        def __getattr__(self, name):
            return getattr(self._inner, name)

    real_reader = outputs_mod.reader
    real_pooled_cursor = ws._pooled_cursor

    def tracked_reader():
        nonlocal opened
        opened += 1
        return Tracked(real_reader())

    def tracked_pooled_cursor(*args, **kwargs):
        nonlocal opened
        opened += 1
        cur, key, s3_cfg = real_pooled_cursor(*args, **kwargs)
        return Tracked(cur), key, s3_cfg

    monkeypatch.setattr(outputs_mod, "reader", tracked_reader)
    monkeypatch.setattr(ws, "_pooled_cursor", tracked_pooled_cursor)

    assert ws.preview("a")["rows"] == [[1], [2]]
    assert ws.query("select count(*) from a")["rows"] == [[2]]
    with pytest.raises(duckdb.CatalogException):
        ws.query_arrow("select * from does_not_exist")
    assert opened == 3 and closed == 3

