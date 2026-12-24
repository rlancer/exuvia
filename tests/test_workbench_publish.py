"""Tests for a project's workbench published as static files (exuvia/workbench_publish.py)."""

from __future__ import annotations

import asyncio
import gzip
import json
import re
from pathlib import Path

import pyarrow.ipc as pa_ipc
import pytest

from exuvia import workbench_publish
from exuvia.project import Project
from exuvia.workbench_publish import PublishWorkbenchError, answer_key, publish_workbench, sample_query
from exuvia.workspace import Workspace

ROOT = Path(__file__).parent.parent

ITEMS = '''"""Items."""
import exuvia

# chart: {"mark": "bar"}
@exuvia.node(params=["region"])
def items():
    import pandas as pd
    print("made by items")
    return pd.DataFrame({"name": [f"item_{i}" for i in range(60)], "val": range(60), "region": exuvia.param("region")})
'''
APP = """import { useQuery, useTable, useJson } from "exuvia";
export default function App() {
  const { data } = useQuery(`select name
    from items where val > 50`);
  const all = useTable("items");
  return <p>{all.data?.numRows}{data?.numRows}{useJson("meta").data?.label}</p>;
}
"""


@pytest.fixture
def static(tmp_path, monkeypatch) -> Path:
    """A built UI, as small as one can be: CI's Python shards have none."""
    root = tmp_path / "static"
    (root / "assets").mkdir(parents=True)
    (root / "view-runtime").mkdir()
    (root / "assets" / "index-abc.js").write_text("//", encoding="utf-8")
    (root / "view-runtime" / "runtime.js").write_text("//", encoding="utf-8")
    (root / "index.html").write_text(
        '<html><head><title>exuvia</title><link href="/assets/index-abc.css" /></head>'
        '<body><script src="/assets/index-abc.js"></script></body></html>', encoding="utf-8")
    monkeypatch.setattr(workbench_publish, "STATIC", root)
    return root


@pytest.fixture
def project(tmp_path) -> Path:
    root = tmp_path / "proj"
    p = Project(root)
    p.update_config(lambda cfg: cfg.update({
        "name": "Sold <items>", "params": {"region": {"type": "string", "default": "us"}},
    }))
    p.write_node("items", ITEMS)
    p.write_node("meta", 'import exuvia\n\n@exuvia.node\ndef meta():\n    return {"label": "Items", "author": "Jane Austen"}\n')
    p.write_doc("notes.md", "# Notes\nWhat this is.\n")
    p.write_view_file("board", "view.json", json.dumps({"title": "Board", "entry": "App.tsx", "reads": ["items", "meta"]}))
    p.write_view_file("board", "App.tsx", APP)
    return root


def run(root: Path) -> Workspace:
    ws = Workspace(root)

    async def go() -> None:
        ws.executor.start()
        try:
            res = await ws.run(["items", "meta"], trigger="cli", cascade=False)
            assert {r["status"] for r in res.values()} == {"success"}, res
        finally:
            ws.executor.close()

    asyncio.run(go())
    return ws


class Published:
    def __init__(self, out: Path) -> None:
        self.out = out
        self.manifest = json.loads((out / "snapshot.json").read_text(encoding="utf-8"))
        self.entries = self.manifest["entries"]

    def json(self, key: str):
        return json.loads((self.out / self.entries[key]["file"]).read_text(encoding="utf-8"))

    def table(self, key: str):
        entry = self.entries[key]
        assert entry["arrow"]
        return pa_ipc.open_stream(gzip.decompress((self.out / entry["file"]).read_bytes())).read_all()


def test_the_workbench_reads_everything_it_shows_from_files(tmp_path, static, project):
    run(project)
    res = publish_workbench(project, tmp_path / "out", docs_url="https://example.com/docs/")
    got = Published(tmp_path / "out")

    assert res["project"] == "Sold <items>" and res["missing"] == []
    assert got.manifest["params"] == {"region": "us"}
    assert [n["name"] for n in got.json("/project")["nodes"]] == ["items", "meta"]
    assert got.json("/nodes/items")["source"] == ITEMS
    assert got.table("/nodes/items/data").num_rows == 60
    assert got.json("/nodes/meta/data")["value"] == {"label": "Items", "author": "Jane Austen"}
    assert got.json("/nodes/items/stats")["rows"] == 60
    (first, *_) = got.json("/nodes/items/runs")
    assert got.manifest["runs"]["items"] == first["id"]
    assert "made by items" in got.json(f"/runs/{first['id']}")["log"]
    assert got.json("/docs/docs/notes.md")["source"].startswith("# Notes")
    for rev in got.json("/code/revisions"):
        assert got.json(f"/code/blobs/{rev['hash']}")["source"] is not None

    # The view: its files, compiled bundle, what its code reads, and the answer to its SQL under the key the page makes.
    assert got.json("/views/board")["name"] == "board"
    bundle = got.json("/views/board/bundle")
    assert bundle["ok"] is True and bundle["code"]
    assert got.table("/views/board/data/items").num_rows == 60
    assert got.table("/views/board/query select name from items where val > 50").num_rows == 9

    page = (tmp_path / "out" / "index.html").read_text(encoding="utf-8")
    assert "<title>Sold &lt;items&gt; · exuvia</title>" in page
    assert 'src="./assets/index-abc.js"' in page and 'href="./assets/index-abc.css"' in page
    assert "https://example.com/docs/" in page and 'name="exuvia-snapshot"' in page
    assert (tmp_path / "out" / "view-runtime" / "runtime.js").is_file()


def test_what_is_private_stays_here(tmp_path, static, project):
    ws = run(project)
    ws.store.create_run("items", "b", "manual", started_by="Ada Lovelace")
    ws.env.set("LEDGER_LOGIN", "hunter2-secret", secret=False)
    publish_workbench(project, tmp_path / "out")
    got = Published(tmp_path / "out")
    assert got.json("/env")["variables"] == [] and got.json("/agent") == {"sessions": []}
    text = "".join(f.read_text(encoding="utf-8") for f in (tmp_path / "out" / "data").glob("*.json"))
    for private in ("Ada Lovelace", "hunter2-secret", "LEDGER_LOGIN", project.as_posix(), json.dumps(str(project))[1:-1]):
        assert private not in text


def test_every_name_of_a_person_goes():
    said = {"revoked_by": "ada", "owners": ["ada"], "nodes": [{"updated_by": "ada", "name": "n"}]}
    assert workbench_publish._without_people(said) == {"revoked_by": None, "owners": [], "nodes": [{"updated_by": None, "name": "n"}]}


def test_a_big_table_has_its_first_rows(tmp_path, static, project, monkeypatch):
    monkeypatch.setattr(workbench_publish, "MAX_ROWS", 50)
    monkeypatch.setattr(workbench_publish, "HEAD_ROWS", 20)
    run(project)
    publish_workbench(project, tmp_path / "out")
    got = Published(tmp_path / "out")
    assert got.entries["/nodes/items/data"]["rows"] == 20
    table = got.table("/nodes/items/data")
    assert table.num_rows == 20 and json.loads(table.schema.metadata[b"exuvia"])["total"] == 60
    # The view's own code gets every row all the same.
    assert got.table("/views/board/data/items").num_rows == 60


def test_publishing_again_replaces_only_what_it_wrote(tmp_path, static, project):
    run(project)
    out = tmp_path / "out"
    publish_workbench(project, out)
    (out / "data" / "old.json").write_text("{}", encoding="utf-8")
    (out / "assets" / "old.js").write_text("//", encoding="utf-8")
    publish_workbench(project, out)
    assert not (out / "data" / "old.json").exists() and not (out / "assets" / "old.js").exists()
    named = {e["file"] for e in Published(out).entries.values()}
    assert named == {f"data/{f.name}" for f in (out / "data").iterdir()}

    other = tmp_path / "other"
    other.mkdir()
    (other / "mine.txt").write_text("keep", encoding="utf-8")
    for folder in (other, project, tmp_path):
        with pytest.raises(PublishWorkbenchError):
            publish_workbench(project, folder)
    assert (other / "mine.txt").read_text(encoding="utf-8") == "keep"


def test_refusals_say_what_to_do(tmp_path, static, project):
    with pytest.raises(PublishWorkbenchError, match="exuvia run"):
        publish_workbench(project, tmp_path / "out")
    assert list((tmp_path / "out").iterdir()) == []  # so that it can be published there after a run
    with pytest.raises(PublishWorkbenchError, match="--docs-url"):
        publish_workbench(project, tmp_path / "out", docs_url="javascript:alert(1)")
    (static / "index.html").unlink()
    with pytest.raises(PublishWorkbenchError, match="ui-build"):
        publish_workbench(project, tmp_path / "out")


def test_the_page_asks_for_what_was_filed():
    """The two sides agree on what they both write: the key of a query, and a big chart's sample."""
    assert answer_key("/views/v/query", " select a\n  from b ") == "/views/v/query select a from b"
    page = (ROOT / "ui/src/NodeOutput.tsx").read_text(encoding="utf-8")
    rows = int(re.search(r"CHART_ROWS = ([\d_]+)", page)[1].replace("_", ""))
    assert rows == workbench_publish.MAX_ROWS
    assert "select * from (${baseQuery(from, ask)}) as q using sample ${CHART_ROWS} rows (reservoir, 1)" in page
    assert sample_query("a", "b") == f'select * from (select * from "a"."b") as q using sample {rows} rows (reservoir, 1)'
