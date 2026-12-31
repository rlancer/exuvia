"""Tests for static/edge view publishing (#638) and dynamic useQuery(sql) (#639)."""

from __future__ import annotations

import asyncio
import contextlib
import gzip
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from exuvia import render
from exuvia.project import Project
from exuvia.server import create_app
from exuvia.view_publish import PublishViewError, _read_card, analyze_view_sources, publish_view
from exuvia.workspace import Workspace
from tests.links import link_folder
from tests.test_render import PATIENCE, Browser, chrome  # noqa: F401 - the fixture


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _make_sample_project(root: Path, *, dynamic_sql: bool = False, publish_cfg: dict | None = None) -> Path:
    p = Project(root)
    p.update_config(lambda cfg: cfg.update({
        "name": "Edge Demo",
        "params": {"region": {"type": "string", "default": "us", "description": "Region filter"}},
    }))
    p.write_node(
        "items",
        '''"""Sample items table."""
import duckdb
import exuvia

@exuvia.node(params=["region"])
def items():
    region = exuvia.param("region")
    scale = 1 if region == "us" else 10
    return duckdb.sql(
        f"select 'item_' || i as name, (i * {scale})::bigint as val, '{region}' as region from range(60) t(i)"
    )
''',
    )
    p.write_node(
        "meta",
        '''"""Sample JSON summary."""
import exuvia

@exuvia.node(params=["region"])
def meta():
    region = exuvia.param("region")
    return {"region": region, "label": f"Region {region.upper()}"}
''',
    )
    p.write_doc("notes.md", "# Methodology\nPublished edge view notes.\n")

    manifest: dict = {
        "title": "Edge Demo View",
        "description": "Test static/edge view",
        "runtime": "react",
        "entry": "App.tsx",
        "reads": ["items", "meta"],
        "docs": ["notes"],
        "actions": ["copyLink"],
    }
    if publish_cfg is not None:
        manifest["publish"] = publish_cfg
    p.write_view_manifest("demo", manifest)

    if dynamic_sql:
        app_tsx = '''
import { useState } from "react";
import { rows, useJson, useQuery } from "exuvia";
import "./styles.css";

export default function App() {
  const [minVal, setMinVal] = useState(5);
  const metaQ = useJson<{ region: string; label: string }>("meta");
  const staticQ = useQuery("select count(*) as total from items");
  const dynQ = useQuery(`select name, val from items where val >= ${minVal} order by val desc limit 5`);
  const total = rows<{ total: number }>(staticQ.data)[0]?.total ?? 0;
  const filtered = rows<{ name: string; val: number }>(dynQ.data);
  return (
    <main className="demo">
      <h1>{metaQ.data?.label ?? "Loading"}</h1>
      <p data-total={total}>Total: {total}</p>
      <button onClick={() => setMinVal(20)}>Filter</button>
      <ul data-count={filtered.length}>
        {filtered.map((r) => <li key={r.name}>{r.name}:{r.val}</li>)}
      </ul>
    </main>
  );
}
'''
    else:
        app_tsx = '''
import { rows, useDark, useDoc, useJson, useParams, useQuery, useTable } from "exuvia";
import "./styles.css";

const TOP_SQL = `
  select name, val
  from items
  order by val desc
  limit 3
`;

export default function App() {
  const [params] = useParams();
  const dark = useDark();
  const tbl = useTable("items");
  const metaQ = useJson<{ region: string; label: string }>("meta");
  const docQ = useDoc("notes");
  const topQ = useQuery(TOP_SQL);
  const sumQ = useQuery("select sum(val) as s from items");
  const allRows = rows<{ name: string; val: number }>(tbl.data);
  const topRows = rows<{ name: string; val: number }>(topQ.data);
  const totalSum = rows<{ s: number }>(sumQ.data)[0]?.s ?? 0;
  return (
    <main className="demo" data-dark={String(dark)} data-region={String(params.region ?? "")}>
      <h1>{metaQ.data?.label ?? "Loading"}</h1>
      <p id="summary">rows={allRows.length} sum={totalSum} top={topRows[0]?.name ?? ""} doc={docQ.data?.title ?? ""}</p>
    </main>
  );
}
'''
    p.write_view_file("demo", "App.tsx", app_tsx)
    p.write_view_file("demo", "styles.css", ".demo { padding: 16px; color: var(--text); }\n")
    return root


def _run_project(root: Path, params: dict | None = None) -> Workspace:
    ws = Workspace(root)

    async def go():
        ws.executor.start()
        try:
            res = await ws.run(list(ws.graph.nodes), params=params, trigger="cli", cascade=False)
            for name, r in res.items():
                assert (r or {}).get("status") == "success", f"{name} failed: {r}"
        finally:
            ws.executor.close()

    asyncio.run(go())
    return ws


# -- Analyzer unit tests ------------------------------------------------------


def test_analyze_view_sources_static_and_dynamic():
    sources = {
        "App.tsx": """
            import { useQuery, query as runSql } from "exuvia";
            import * as ex from "exuvia";
            const STATIC_CONST = `select 1 as a`;
            const CONCAT_CONST = "select " + "2 as b";
            export default function App() {
              // useQuery("ignored in comment")
              const a = useQuery("select * from t1");
              const b = useQuery(`select * from t2`);
              const c = useQuery(STATIC_CONST);
              const d = useQuery(CONCAT_CONST);
              const e = useQuery("select " + "3 as c");
              const dyn1 = useQuery(`select * from t1 where x = ${val}`);
              const dyn2 = runSql(buildSql());
              const dyn3 = ex.query(cond ? "select 1" : "select 2");
              const notOurs = otherObj.query(dynamicThing);
              return null;
            }
        """,
    }
    res = analyze_view_sources(sources)
    assert res.static_queries == [
        "select * from t1",
        "select * from t2",
        "select 1 as a",
        "select 2 as b",
        "select 3 as c",
    ]
    assert len(res.dynamic_queries) == 3
    assert [d.call for d in res.dynamic_queries] == ["useQuery", "runSql", "query"]
    assert not res.uses_arrow
    assert not res.uses_vega


def test_analyze_view_sources_detects_arrow_and_vega():
    res = analyze_view_sources({
        "Chart.tsx": 'import embed from "vega-embed";\nimport { Table } from "apache-arrow";\nexport default () => null;',
    })
    assert res.uses_arrow is True
    assert res.uses_vega is True


# -- End-to-end publishing, tree-shaking, inlining, multi-params, data-only ---


def test_publish_view_static_columnar_treeshakes_and_inlines(tmp_path):
    proj = _make_sample_project(tmp_path / "proj")
    _run_project(proj, {"region": "us"})
    _run_project(proj, {"region": "eu"})

    out = tmp_path / "out"
    res = publish_view(
        proj,
        "demo",
        out,
        inline_limit=512,  # small enough that `items` spills to data/<hash>.col.json while `meta` & `sumQ` inline
        param_sets=[{"region": "eu"}],
    )

    assert res["ok"] is True
    assert res["query_mode"] == "static"
    assert res["format"] == "columnar"
    assert res["static_queries"] == 2
    assert res["dynamic_queries"] == []
    assert res["param_sets"] == 2
    # Unused builtins (vega-embed, apache-arrow, sucrase) are completely excluded.
    assert "apache-arrow" not in res["bundled_packages"]
    assert "vega-embed" not in res["bundled_packages"]
    assert "sucrase" not in res["bundled_packages"]
    assert "react" in res["bundled_packages"]

    index_html = (out / "index.html").read_text(encoding="utf-8")
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["version"] == 1
    assert manifest["queryMode"] == "static"
    assert len(manifest["paramSets"]) == 2
    assert "notes" in manifest["docs"]
    assert manifest["docs"]["notes"]["text"].startswith("# Methodology")
    # CSS, favicon, and manifest are inlined directly in index.html.
    assert ".demo { padding: 16px;" in index_html or ".demo{" in index_html
    assert 'rel="icon" href="data:image/svg+xml,' in index_html
    assert 'id="__exuvia_manifest__"' in index_html
    assert '<link rel="preload" as="fetch" crossorigin href="./data/' in index_html

    # `items` table spilled to content-addressed .col.json while small `sum` query inlined.
    default_ps = manifest["paramSets"][manifest["defaultKey"]]
    assert default_ps["tables"]["items"]["format"] == "columnar"
    assert default_ps["tables"]["items"]["path"].startswith("data/")
    assert (out / default_ps["tables"]["items"]["path"]).is_file()
    sum_ref = default_ps["queries"]["select sum(val) as s from items"]
    assert "inline" in sum_ref
    assert sum_ref["inline"]["c"] == [[sum(range(60))]]

    # EU parameter set has 10x values.
    eu_ps = next(ps for ps in manifest["paramSets"].values() if ps["params"]["region"] == "eu")
    eu_sum_ref = eu_ps["queries"]["select sum(val) as s from items"]
    assert eu_sum_ref["inline"]["c"] == [[sum(i * 10 for i in range(60))]]


@pytest.mark.parametrize("path", ["../../nodes/items.txt", "ABSOLUTE", "NATIVE"])
def test_a_published_view_is_made_of_its_own_files(tmp_path, path):
    """On a hub, a path out of the view's folder leads to other projects."""
    proj = _make_sample_project(tmp_path / "proj")
    _run_project(proj, {"region": "us"})
    (proj / "nodes" / "items.txt").write_text("not the view's")
    if path == "ABSOLUTE":
        path = (proj / "nodes" / "items.txt").as_posix()
    elif path == "NATIVE":  # with backslashes on Windows, escaped as in any string
        path = str(proj / "nodes" / "items.txt").replace("\\", "\\\\")
    app = proj / "views" / "demo" / "App.tsx"
    app.write_text(f'import other from "{path}";\nconsole.log(other);\n' + app.read_text(encoding="utf-8"), encoding="utf-8")
    with pytest.raises(PublishViewError, match="outside the view's folder"):
        publish_view(proj, "demo", tmp_path / "out")


def test_publish_view_arrow_format(tmp_path):
    proj = _make_sample_project(tmp_path / "proj")
    _run_project(proj)
    out = tmp_path / "out-arrow"
    res = publish_view(proj, "demo", out, table_format="arrow", inline_limit=0)
    assert res["format"] == "arrow"
    assert "apache-arrow" in res["bundled_packages"]
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    default_ps = manifest["paramSets"][manifest["defaultKey"]]
    assert default_ps["tables"]["items"]["format"] == "arrow"
    assert default_ps["tables"]["items"]["path"].endswith(".arrow")
    assert (out / default_ps["tables"]["items"]["path"]).is_file()


def test_publish_view_data_only_and_post_run_hook(tmp_path):
    out = tmp_path / "published"
    proj = _make_sample_project(tmp_path / "proj", publish_cfg={"out": str(out), "inline_limit": 512, "public_url": "https://example.com/hub"})
    _run_project(proj)

    res1 = publish_view(proj, "demo", out, inline_limit=512)
    js_path = out / res1["js_file"]
    js_bytes_before = js_path.read_bytes()
    js_mtime_before = js_path.stat().st_mtime_ns
    manifest1 = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    sum1 = manifest1["paramSets"][manifest1["defaultKey"]]["queries"]["select sum(val) as s from items"]["inline"]["c"][0][0]
    assert sum1 == sum(range(60))

    # Modify `items` node to double every value and run it -> post-run hook should refresh data-only!
    p = Project(proj)
    p.write_node(
        "items",
        '''"""Sample items table (doubled)."""
import duckdb
import exuvia

@exuvia.node(params=["region"])
def items():
    region = exuvia.param("region")
    return duckdb.sql(
        f"select 'item_' || i as name, (i * 2)::bigint as val, '{region}' as region from range(60) t(i)"
    )
''',
    )
    time.sleep(0.02)
    _run_project(proj)

    # JS bundle was NOT rebuilt or modified by the post-run data-only refresh.
    assert js_path.read_bytes() == js_bytes_before
    assert js_path.stat().st_mtime_ns == js_mtime_before

    # Manifest and inlined HTML manifest reflect the updated doubled sum!
    manifest2 = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    sum2 = manifest2["paramSets"][manifest2["defaultKey"]]["queries"]["select sum(val) as s from items"]["inline"]["c"][0][0]
    assert sum2 == sum(i * 2 for i in range(60))
    html = (out / "index.html").read_text(encoding="utf-8")
    assert str(sum2) in html
    assert _tags(out / "index.html")["og:url"] == "https://example.com/hub/"  # `public_url` in `publish`

    # Explicit --data-only CLI refresh also succeeds without touching JS.
    res2 = publish_view(proj, "demo", out, data_only=True, inline_limit=512)
    assert res2["data_only"] is True
    assert js_path.stat().st_mtime_ns == js_mtime_before



# -- The card a link shows: og: and twitter: tags (#662) ----------------------


JPEG = bytes.fromhex("ffd8ffe000104a46494600010100000100010000ffc0000b08027604b00101110000ffd9")  # a header: 1200x630


def test_a_table_that_never_had_a_row_and_an_editable_one_publish(tmp_path):
    root = tmp_path / "p"
    p = Project(root)
    p.write_node("news", "import exuvia\nimport pandas as pd\n\n"
                         "@exuvia.node(partition_by='day')\ndef news():\n    return pd.DataFrame({'day': []})\n", "python")
    p.write_node("notes", "import exuvia\n\n@exuvia.node(key='id', editable={'id': 'text', 'note': 'text'})\ndef notes():\n    \"\"\"Notes.\"\"\"\n", "python")
    p.write_view_manifest("board", {"title": "Board", "reads": ["news"], "edits": ["notes"]})
    p.write_view_file("board", "App.tsx", """import { EditableTable, rows, useEditable, useTable } from "exuvia";
export default function App() {
  const news = useTable("news");
  const notes = useEditable("notes");
  return <main>{rows(news.data).length}{notes.canEdit && <EditableTable table="notes" />}</main>;
}
""")
    ws = Workspace(root)
    assert asyncio.run(ws.run(["news"])) and ws.store.runs_for("news")[0]["status"] == "success"
    out = tmp_path / "dist"
    publish_view(ws, "board", out, chrome="none")
    tables = next(iter(json.loads((out / "manifest.json").read_text(encoding="utf-8"))["paramSets"].values()))["tables"]
    assert tables["news"]["rows"] == 0
    code = "".join(f.read_text(encoding="utf-8") for f in (out / "assets").glob("*.js"))
    assert "Editable tables can't be read or changed" in code


def _bare_project(root: Path, **manifest) -> Path:
    """A project whose view reads nothing, so nothing has to run."""
    p = Project(root)
    p.write_view_manifest("board", {"title": "Board", **manifest})
    p.write_view_file("board", "App.tsx", "export default function App() { return <p>hi</p>; }\n")
    return root


def _tags(index: Path) -> dict[str, str]:
    """The page's title, canonical address and named tags, as a browser reads them."""
    from html.parser import HTMLParser

    found: dict[str, str] = {}

    class Head(HTMLParser):
        in_title = False

        def handle_starttag(self, tag, attrs):
            a = dict(attrs)
            self.in_title = tag == "title"
            name = a.get("property") or a.get("name") if tag == "meta" else a.get("rel") if tag == "link" else None
            if name:
                assert name not in found or name in ("icon", "preload"), f"{name} twice"
                found[name] = a.get("content") or a.get("href") or ""

        def handle_data(self, data):
            if self.in_title:
                found["title"] = data
                self.in_title = False

    Head().feed(index.read_text(encoding="utf-8"))
    return found


def _cards(out: Path) -> list[str]:
    return sorted(p.name for p in (out / "assets").glob("card.*"))


def test_a_published_page_has_a_card_with_its_title_and_description(tmp_path):
    root = _bare_project(tmp_path / "p", title='Q&A "live" <b>', description="Bids & asks,\n\"now\" </head>")
    res = publish_view(root, "board", tmp_path / "out")
    tags = _tags(tmp_path / "out" / "index.html")
    assert tags["title"] == tags["og:title"] == 'Q&A "live" <b>'
    assert tags["description"] == tags["og:description"] == 'Bids & asks,\n"now" </head>'
    assert tags["og:type"] == "website" and tags["twitter:card"] == "summary"
    # Without the page's address, nothing that needs it.
    assert not {"og:url", "og:image", "canonical"} & set(tags)
    assert res["card"] is None and res["public_url"] is None and res["warnings"] == []

    publish_view(_bare_project(tmp_path / "plain"), "board", tmp_path / "plain-out")
    tags = _tags(tmp_path / "plain-out" / "index.html")
    assert tags["og:title"] == "Board" and "og:description" not in tags and "description" not in tags


def test_a_card_picture_is_copied_and_named_by_its_whole_address(tmp_path):
    from tests.test_view_assets import png

    root, out = _bare_project(tmp_path / "p", card="img/card.png"), tmp_path / "out"
    img = root / "views" / "board" / "img"
    img.mkdir()
    (img / "card.png").write_bytes(png(1200, 630))
    for given in ("https://example.com/demos/a%20b", " https://example.com/demos/a b/ ", "https://example.com/demos/a b/index.html"):
        res = publish_view(root, "board", out, public_url=given)
        assert res["public_url"] == "https://example.com/demos/a%20b/"
    (name,) = _cards(out)
    assert (out / "assets" / name).read_bytes() == png(1200, 630)
    tags = _tags(out / "index.html")
    assert tags["og:image"] == f"https://example.com/demos/a%20b/assets/{name}" == res["card"]["url"]
    assert (tags["og:image:type"], tags["og:image:width"], tags["og:image:height"]) == ("image/png", "1200", "630")
    assert tags["og:image:alt"] == "Board" and tags["twitter:card"] == "summary_large_image"
    assert tags["og:url"] == tags["canonical"] == "https://example.com/demos/a%20b/"
    assert res["warnings"] == []

    # Another picture takes its place, served as what it is and not as what it is called.
    (img / "card.png").write_bytes(JPEG)
    res = publish_view(root, "board", out, public_url="http://localhost:8080")
    (now,) = _cards(out)
    assert now != name and now.endswith(".jpg") and (out / "assets" / now).read_bytes() == JPEG
    tags = _tags(out / "index.html")
    assert tags["og:image"] == f"http://localhost:8080/assets/{now}" and tags["og:image:type"] == "image/jpeg"
    assert (tags["og:image:width"], tags["og:image:height"]) == ("1200", "630")

    # A view that no longer names one leaves none behind.
    Project(root).write_view_manifest("board", {"title": "Board"})
    publish_view(root, "board", out, public_url="http://localhost:8080")
    assert _cards(out) == [] and "og:image" not in _tags(out / "index.html")


def test_the_views_own_picture_called_card_is_left_alone(tmp_path):
    from tests.test_view_assets import png

    root, out = _bare_project(tmp_path / "p", card="card.png"), tmp_path / "out"
    p = Project(root)
    (root / "views" / "board" / "card.png").write_bytes(png(1200, 630))
    p.write_view_file("board", "App.tsx", 'import c from "./card.png";\nexport default function App() { return <img src={c} />; }\n')
    for data_only in (False, False, True):
        res = publish_view(root, "board", out, public_url="https://example.com", data_only=data_only)
        imported = [n for n in _cards(out) if n != Path(res["card"]["file"]).name]
        assert len(_cards(out)) == 2 and len(imported) == 1
        assert imported[0] in next((out / "assets").glob("app.*.js")).read_text(encoding="utf-8")


def test_a_card_without_the_public_address_says_which_flag_it_needs(tmp_path):
    from tests.test_view_assets import png

    root, out = _bare_project(tmp_path / "p", card="card.png"), tmp_path / "out"
    (root / "views" / "board" / "card.png").write_bytes(png(1200, 630))
    cmd = [sys.executable, "-m", "exuvia", "publish-view", str(root), "board", "--out", str(out)]
    said = subprocess.run(cmd, capture_output=True, text=True, check=True)
    assert "views/board/card.png" in said.stderr and "--public-url" in said.stderr
    assert "og:image" not in _tags(out / "index.html") and len(_cards(out)) == 1
    res = json.loads(subprocess.run([*cmd, "--json"], capture_output=True, text=True, check=True).stdout)
    assert "--public-url" in res["warnings"][0] and res["card"]["url"] is None
    said = subprocess.run([*cmd, "--public-url", "https://example.com/x"], capture_output=True, text=True, check=True)
    assert said.stderr == "" and "og:image" in _tags(out / "index.html")


@pytest.mark.parametrize("url", [
    "example.com/app", "ftp://example.com/", "https://", "/demos/app/", "https://me:secret@example.com/",
    "https://example.com/?a=1", "https://example.com/#top", "https://example.com:port/", 'https://exam"ple.com/',
])
def test_a_public_url_that_is_not_a_web_address_is_refused(tmp_path, url):
    root = _bare_project(tmp_path / "p")
    with pytest.raises(PublishViewError, match="--public-url"):
        publish_view(root, "board", tmp_path / "out", public_url=url)
    assert not (tmp_path / "out").exists()


def test_a_card_that_is_no_picture_stops_the_publish_and_is_named(tmp_path):
    from tests.test_view_assets import png

    root, out = _bare_project(tmp_path / "p", card="card.png"), tmp_path / "out"
    file = root / "views" / "board" / "card.png"

    def refused(match: str) -> None:
        with pytest.raises(PublishViewError, match=match):
            publish_view(root, "board", out, public_url="https://example.com")
        assert not out.exists()

    refused(r"views/board/card\.png does not exist")
    for data in (b"", b"GIF89a\x01\x00\x01\x00", b"<svg/>", png()[:20], JPEG[:4], JPEG[:22], JPEG[:20] + b"\xff\xc0\x00"):
        file.write_bytes(data)
        refused(r"views/board/card\.png .*is not a PNG or JPEG")
    file.write_bytes(png() + b"\0" * 5 * 1024 * 1024)
    refused(r"card\.png is 5\.?\d* MB")
    # One that some sites would not show is published, and said.
    file.write_bytes(png(1200, 630) + b"\0" * 700_000)
    (warning,) = publish_view(root, "board", out, public_url="https://example.com")["warnings"]
    assert "views/board/card.png" in warning and "WhatsApp" in warning


def test_a_card_cannot_name_a_file_outside_the_view(tmp_path):
    from tests.test_view_assets import png

    root = _bare_project(tmp_path / "p")
    p = Project(root)
    for bad in ("../card.png", "/etc/card.png", "C:/card.png", "a\\b.png", "card.svg", "card.webp", "card.gif", "card", "", 3, ["card.png"]):
        with pytest.raises(ValueError, match="`card` must be"):
            p.write_view_manifest("board", {"card": bad})
    (tmp_path / "elsewhere").mkdir()
    (tmp_path / "elsewhere" / "card.png").write_bytes(png(1200, 630))
    p.write_view_manifest("board", {"card": "img/card.png"})
    link_folder(root / "views" / "board" / "img", tmp_path / "elsewhere")
    with pytest.raises(PublishViewError, match="outside"):
        publish_view(root, "board", tmp_path / "out", public_url="https://example.com")
    assert not (tmp_path / "out").exists()


def test_data_only_keeps_what_the_bundle_was_published_with(tmp_path):
    """Its JS was built for these: a refresh that said nothing of them turned the
    floating pill back on, and a page that asks its origin into one that does not."""
    proj = _make_sample_project(tmp_path / "proj")
    _run_project(proj)
    out = tmp_path / "out"
    kept = ("chrome", "queryMode", "origin", "duckdb")

    def published(**kw):
        publish_view(proj, "demo", out, **kw)
        manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
        return {k: manifest.get(k) for k in kept}

    first = published(
        chrome="none", query_mode="hybrid", origin_url="https://hub.example.com", duckdb_url="https://cdn.example.com/duckdb.mjs",
    )
    assert first == {
        "chrome": "none", "queryMode": "hybrid", "origin": {"url": "https://hub.example.com", "view": "demo"},
        "duckdb": {"bundleUrl": "https://cdn.example.com/duckdb.mjs"},
    }
    assert published(data_only=True) == first
    assert published(data_only=True, chrome="minimal", origin_url="https://b.example.com") == {
        **first, "chrome": "minimal", "origin": {"url": "https://b.example.com", "view": "demo"},
    }
    # A full publish starts afresh.
    assert published()["chrome"] == "minimal"


def test_data_only_keeps_the_address_and_brings_the_card_up_to_date(tmp_path):
    from tests.test_view_assets import png

    root, out = _bare_project(tmp_path / "p", card="card.png"), tmp_path / "out"
    file = root / "views" / "board" / "card.png"
    file.write_bytes(png(1200, 630))
    publish_view(root, "board", out, public_url="https://example.com/a/")
    before = _tags(out / "index.html")
    res = publish_view(root, "board", out, data_only=True)
    assert _tags(out / "index.html") == before and res["public_url"] == "https://example.com/a/" and res["warnings"] == []

    file.write_bytes(png(1000, 500))
    Project(root).write_view_manifest("board", {"title": "New", "card": "card.png"})
    publish_view(root, "board", out, data_only=True)
    tags, (name,) = _tags(out / "index.html"), _cards(out)
    assert tags["og:image"] == f"https://example.com/a/assets/{name}" and tags["og:image:width"] == "1000"
    assert tags["title"] == tags["og:title"] == "New"
    publish_view(root, "board", out, data_only=True, public_url="https://example.com/b")
    assert _tags(out / "index.html")["og:image"] == f"https://example.com/b/assets/{name}"

    # A full publish is what its own flags say.
    publish_view(root, "board", out)
    assert "og:url" not in _tags(out / "index.html")

    # A page from before these tags gets them, and nothing twice (_tags checks).
    index = out / "index.html"
    html = re.sub(r"<!--EXUVIA_ABOUT_START-->.*?<!--EXUVIA_ABOUT_END-->",
                  '<title>Old &lt;1&gt;</title>\n<meta name="description" content="Old &quot;one&quot;">', index.read_text(encoding="utf-8"), flags=re.S)
    index.write_text(html, encoding="utf-8")
    publish_view(root, "board", out, data_only=True, public_url="https://example.com/b")
    tags = _tags(index)
    assert tags["title"] == "New" and "description" not in tags and tags["og:image"].endswith(name)


def test_every_demo_on_the_site_has_a_card(monkeypatch):
    from scripts.publish_demo import compile_demo, public_url

    repo = Path(__file__).parent.parent
    workflow = (repo / ".github" / "workflows" / "deploy-site.yml").read_text(encoding="utf-8")
    demos = re.findall(r"^ +publish_demo (\w+) (\w+) ", workflow, re.MULTILINE)
    assert len(demos) == workflow.count("publish_demo ") == 8
    assert 'scripts/publish_demo.py' in workflow and '"site/dist/demos/${project//_/-}"' in workflow
    for example, name in demos:
        # The production address, and only in the build that is given it.
        slug = example.replace("_", "-")
        monkeypatch.setenv("SITE_URL", "")
        assert public_url(slug) is None
        monkeypatch.setenv("SITE_URL", "https://exuvia.run")
        assert public_url(slug) == ("https://slop.exuvia.run/" if slug == "slopdex" else f"https://exuvia.run/demos/{slug}/")
        p = Project(repo / "examples" / example)
        view = p.load().views[name]
        _data, card = _read_card(p, view)
        assert (card["width"], card["height"]) == (1200, 630) and card["bytes"] < 400_000, (example, card)
        code = compile_demo(p.view_dir(name), view.entry, view.files)
        assert 'from "react/jsx-runtime"' in code and 'import "./styles.css"' in code
        if name == "since_sputnik":
            assert 'from "./day.webp"' in code


def test_the_node_server_serves_the_card_as_a_picture(tmp_path):
    from tests.test_view_assets import png

    root, out = _bare_project(tmp_path / "p", card="card.png"), tmp_path / "srv"
    (root / "views" / "board" / "card.png").write_bytes(png(1200, 630))
    port = _free_port()
    res = publish_view(root, "board", out, server=True, public_url=f"http://127.0.0.1:{port}")
    assert res["precompressed"] and _cards(out / "dist") == [Path(res["card"]["file"]).name]  # no .br or .gz of it
    proc = subprocess.Popen(
        [shutil.which("node") or "node", str(out / "server.mjs")], cwd=out, env={**os.environ, "PORT": str(port), "HOST": "127.0.0.1"},
    )
    try:
        deadline = time.monotonic() + 20
        while True:
            try:
                httpx.get(f"http://127.0.0.1:{port}/healthz", timeout=1.0)
                break
            except httpx.HTTPError:
                assert time.monotonic() < deadline, "the server did not start"
                time.sleep(0.05)
        r = httpx.get(_tags(out / "dist" / "index.html")["og:image"], headers={"Accept-Encoding": "br, gzip"})
        assert r.status_code == 200 and r.headers["content-type"] == "image/png" and "content-encoding" not in r.headers
        assert "immutable" in r.headers["cache-control"] and r.content == png(1200, 630)
    finally:
        proc.terminate()
        proc.wait(timeout=5)


# -- Dynamic useQuery(sql) modes (#639) ---------------------------------------


def test_dynamic_query_auto_duckdb_wasm_and_origin_modes(tmp_path):
    proj = _make_sample_project(tmp_path / "proj", dynamic_sql=True)
    _run_project(proj)

    # 1. Auto mode without origin -> selects duckdb-wasm and exports Parquet artifacts.
    out_wasm = tmp_path / "out-wasm"
    res_wasm = publish_view(proj, "demo", out_wasm)
    assert res_wasm["query_mode"] == "duckdb-wasm"
    assert res_wasm["static_queries"] == 1
    assert len(res_wasm["dynamic_queries"]) == 1
    m_wasm = json.loads((out_wasm / "manifest.json").read_text(encoding="utf-8"))
    ps_wasm = m_wasm["paramSets"][m_wasm["defaultKey"]]
    assert "items" in ps_wasm["parquet"]
    assert ps_wasm["parquet"]["items"].endswith(".parquet")
    assert (out_wasm / ps_wasm["parquet"]["items"]).is_file()

    # 2. Auto mode WITH origin_url -> selects origin and skips Parquet export.
    out_origin = tmp_path / "out-origin"
    res_origin = publish_view(proj, "demo", out_origin, origin_url="https://origin.example.com/p/demo/")
    assert res_origin["query_mode"] == "origin"
    m_origin = json.loads((out_origin / "manifest.json").read_text(encoding="utf-8"))
    assert m_origin["origin"] == {"url": "https://origin.example.com/p/demo", "view": "demo"}
    assert "parquet" not in m_origin["paramSets"][m_origin["defaultKey"]]
    assert m_origin["paramSets"][m_origin["defaultKey"]]["fingerprint"]

    # 3. Hybrid mode requires origin_url and exports Parquet + origin.
    with pytest.raises(PublishViewError, match="requires --origin-url"):
        publish_view(proj, "demo", tmp_path / "bad", query_mode="hybrid")
    out_hybrid = tmp_path / "out-hybrid"
    res_hybrid = publish_view(proj, "demo", out_hybrid, query_mode="hybrid", origin_url="https://origin.example.com")
    assert res_hybrid["query_mode"] == "hybrid"
    m_hybrid = json.loads((out_hybrid / "manifest.json").read_text(encoding="utf-8"))
    assert "parquet" in m_hybrid["paramSets"][m_hybrid["defaultKey"]]
    assert m_hybrid["origin"]["url"] == "https://origin.example.com"


def test_origin_view_query_public_cache_header(tmp_path, monkeypatch):
    proj = _make_sample_project(tmp_path / "proj")
    ws = _run_project(proj)
    from exuvia import outputs

    fp = outputs.outputs_fingerprint(ws, ws.resolve_params(None), only=["items", "meta"])
    monkeypatch.setenv("EXUVIA_PUBLIC_VIEW_CACHE", "1")
    app = create_app(proj)
    with TestClient(app) as client:
        r = client.get("/api/views/demo/query", params={"sql": "select count(*) as n from items", "v": fp})
        assert r.status_code == 200
        assert r.headers["cache-control"] == "public, max-age=31536000, immutable"
        assert r.json()["rows"] == [[60]]


# -- Node 22 static server target + Brotli/Gzip + immutable headers -----------


def test_publish_view_server_target_and_http_serving(tmp_path):
    proj = _make_sample_project(tmp_path / "proj")
    _run_project(proj)
    out = tmp_path / "srv"
    res = publish_view(proj, "demo", out, server=True, inline_limit=512)
    assert res["server"] is True
    assert res["precompressed"] is True
    assert res["cold_load_br_bytes"] is not None
    assert res["cold_load_br_bytes"] < res["cold_load_raw_bytes"]
    assert (out / "server.mjs").is_file()
    assert (out / "package.json").is_file()
    assert (out / "dist" / "index.html.br").is_file()
    assert (out / "dist" / "index.html.gz").is_file()

    port = _free_port()
    env = {**os.environ, "PORT": str(port), "HOST": "127.0.0.1"}
    proc = subprocess.Popen(
        [shutil.which("node") or "node", str(out / "server.mjs")],
        cwd=out,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        base = f"http://127.0.0.1:{port}"
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            try:
                if httpx.get(f"{base}/healthz", timeout=1.0).status_code == 200:
                    break
            except httpx.HTTPError:
                time.sleep(0.05)
        else:
            raise AssertionError("Node static server did not become ready in time")

        # Root HTML: Brotli negotiated, must-revalidate, ETag + 304.
        with httpx.Client() as client:
            r_br = client.get(f"{base}/", headers={"Accept-Encoding": "br, gzip"})
            assert r_br.status_code == 200
            assert r_br.headers.get("content-encoding") == "br"
            assert r_br.headers["cache-control"] == "public, max-age=0, must-revalidate"
            etag = r_br.headers["etag"]
            assert etag
            assert r_br.content == (out / "dist" / "index.html.br").read_bytes()

            r_304 = client.get(f"{base}/", headers={"If-None-Match": etag})
            assert r_304.status_code == 304

            r_gz = client.get(f"{base}/", headers={"Accept-Encoding": "gzip"})
            assert r_gz.status_code == 200
            assert r_gz.headers.get("content-encoding") == "gzip"
            assert "<!doctype html>" in r_gz.text.lower()
            # Verify raw gzip stream on disk matches
            assert gzip.decompress((out / "dist" / "index.html.gz").read_bytes()).decode("utf-8").startswith("<!doctype html>")

            # Hashed JS bundle & data artifacts get immutable caching.
            r_js = client.get(f"{base}/{res['js_file']}", headers={"Accept-Encoding": "br"})
            assert r_js.status_code == 200
            assert r_js.headers["cache-control"] == "public, max-age=31536000, immutable"
            assert r_js.headers.get("content-encoding") == "br"

            manifest = json.loads((out / "dist" / "manifest.json").read_text(encoding="utf-8"))
            items_path = manifest["paramSets"][manifest["defaultKey"]]["tables"]["items"]["path"]
            r_data = client.get(f"{base}/{items_path}", headers={"Accept-Encoding": "br"})
            assert r_data.status_code == 200
            assert r_data.headers["cache-control"] == "public, max-age=31536000, immutable"

            # Security: never serve server.mjs, package.json, traversal paths, or raw .br sidecars.
            assert client.get(f"{base}/server.mjs").status_code == 404
            assert client.get(f"{base}/../server.mjs").status_code in (400, 404)
            assert client.get(f"{base}/index.html.br").status_code == 404
    finally:
        proc.terminate()
        proc.wait(timeout=5)


def test_cli_publish_view_json_and_data_only(tmp_path):
    proj = _make_sample_project(tmp_path / "proj")
    _run_project(proj)
    out = tmp_path / "cli-out"

    r1 = subprocess.run(
        [sys.executable, "-m", "exuvia", "publish-view", str(proj), "demo", "--out", str(out), "--server", "--json"],
        capture_output=True,
        text=True,
        check=True,
    )
    info1 = json.loads(r1.stdout)
    assert info1["ok"] is True
    assert info1["server"] is True
    assert info1["data_only"] is False

    r2 = subprocess.run(
        [sys.executable, "-m", "exuvia", "publish-view", str(proj), "demo", "--out", str(out), "--data-only", "--json"],
        capture_output=True,
        text=True,
        check=True,
    )
    info2 = json.loads(r2.stdout)
    assert info2["ok"] is True
    assert info2["data_only"] is True
    assert info2["js_file"] == info1["js_file"]


# Before the page's own code: the waits it asks for are noted and pass at once, and what it still waits for (a
# request, a timer) is counted. In the page, because Chrome's own way to do it (--virtual-time-budget with --dump-dom)
# never ends in some builds (#767).
HURRY = """
window.__waits = [];
window.__asked = 0;  // files of data
window.__pending = 0;
const later = window.setTimeout.bind(window), ask = window.fetch.bind(window);
window.setTimeout = (f, ms = 0, ...args) => {
  window.__waits.push(ms);
  window.__pending++;
  return later(() => { try { f(...args); } finally { window.__pending--; } }, 0);
};
window.fetch = (...args) => {
  if (String(args[0]).includes("/data/")) window.__asked++;
  window.__pending++;
  return ask(...args).finally(() => { window.__pending--; });
};
"""


@contextlib.contextmanager
def _page(browser: str, before: str = ""):
    with Browser(browser) as b:
        page = render._Page(b, 1024, 768, 1)
        try:
            if before:
                page.cmd("Page.addScriptToEvaluateOnNewDocument", {"source": before})
            yield page
        finally:
            page.close()


def _errors(page) -> list[str]:
    """What the page threw or logged as an error."""
    return [
        str(e["params"]) for e in page.mine()
        if e["method"] == "Runtime.exceptionThrown"
        or (e["method"] == "Runtime.consoleAPICalled" and e["params"].get("type") == "error")
    ]


def _wait(page, js: str, done, *, detail: str = ""):
    """``js`` in the page once ``done`` says so of its value."""
    deadline = time.monotonic() + PATIENCE
    while not done(got := page.eval(js)):
        extra = f"; {detail}" if detail else ""
        assert time.monotonic() < deadline, f"{js} is still {got!r}; the page's errors: {_errors(page)}{extra}"
        time.sleep(0.05)
    return got


SUMMARY = "document.getElementById('summary')?.textContent ?? ''"


@pytest.mark.parametrize("misses", [2, 99])
def test_a_published_view_asks_again_for_a_file_that_is_not_there_yet(chrome, tmp_path, misses):  # noqa: F811
    """Right after a deploy the page can be there before its files, and a host may let the browser keep the 404 (#685)."""
    from collections import Counter
    from functools import partial
    from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

    proj = _make_sample_project(tmp_path / "proj")
    _run_project(proj, {"region": "us"})
    out = tmp_path / "out"
    publish_view(proj, "demo", out, inline_limit=0, precompress=False)
    asked: Counter[str] = Counter()

    class Late(SimpleHTTPRequestHandler):
        def do_GET(self):
            if self.path.startswith("/data/"):
                asked[self.path] += 1
                if asked[self.path] <= misses:
                    self.send_response(404)
                    self.send_header("Cache-Control", "public, max-age=31536000, immutable")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
            super().do_GET()

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(Late, directory=str(out)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with _page(chrome, HURRY) as page:
            page.cmd("Page.navigate", {"url": f"http://127.0.0.1:{server.server_port}/"})
            if misses == 2:
                _wait(page, SUMMARY, lambda t: "rows=60 sum=1770 top=item_59" in t)
            # Until it has asked for its files and waits for nothing more: no answer, no next try.
            _wait(page, "[window.__asked, window.__pending]", lambda got: got[0] > 0 and got[1] == 0)
            shown, waits = page.eval(SUMMARY), page.eval("window.__waits")
    finally:
        server.shutdown()
        server.server_close()
    assert asked
    if misses == 2:
        assert "rows=60 sum=1770 top=item_59" in shown
        assert set(asked.values()) == {3}
    else:
        assert "rows=0" in shown  # the page is there, without its rows
        assert max(asked.values()) == 6
        assert sum(waits) <= 90_000 * len(asked)  # the tries for a file are over in a minute and a half


def test_publish_view_renders_in_chrome_and_origin_fallback(chrome, tmp_path, monkeypatch):  # noqa: F811
    import uvicorn

    proj = _make_sample_project(tmp_path / "proj")
    _run_project(proj, {"region": "us"})
    _run_project(proj, {"region": "eu"})

    out_static = tmp_path / "srv-static"
    publish_view(proj, "demo", out_static, server=True, inline_limit=512, param_sets=[{"region": "eu"}])

    # Also set up a dynamic-SQL view backed by a live Exuvia origin server (#639).
    proj_dyn = _make_sample_project(tmp_path / "proj-dyn", dynamic_sql=True)
    _run_project(proj_dyn)
    origin_port = _free_port()
    monkeypatch.setenv("EXUVIA_CORS_ORIGINS", "*")
    monkeypatch.setenv("EXUVIA_PUBLIC_VIEW_CACHE", "1")
    origin_app = create_app(proj_dyn)
    origin_srv = uvicorn.Server(uvicorn.Config(origin_app, host="127.0.0.1", port=origin_port, log_level="error"))
    origin_thread = threading.Thread(target=origin_srv.run, daemon=True)
    origin_thread.start()

    out_dyn = tmp_path / "srv-dyn"
    publish_view(proj_dyn, "demo", out_dyn, server=True, origin_url=f"http://127.0.0.1:{origin_port}")

    static_port = _free_port()
    dyn_port = _free_port()
    node = shutil.which("node") or "node"
    p_static = subprocess.Popen([node, str(out_static / "server.mjs")], cwd=out_static, env={**os.environ, "PORT": str(static_port), "HOST": "127.0.0.1"})
    p_dyn = subprocess.Popen([node, str(out_dyn / "server.mjs")], cwd=out_dyn, env={**os.environ, "PORT": str(dyn_port), "HOST": "127.0.0.1"})

    try:
        for url in (
            f"http://127.0.0.1:{static_port}/healthz",
            f"http://127.0.0.1:{dyn_port}/healthz",
            f"http://127.0.0.1:{origin_port}/api/config",
        ):
            deadline = time.monotonic() + PATIENCE
            while time.monotonic() < deadline:
                try:
                    if httpx.get(url, timeout=5.0).status_code == 200:
                        break
                except httpx.HTTPError:
                    time.sleep(0.05)
            else:
                raise AssertionError(f"Service did not start: {url}")

        static_manifest = json.loads((out_static / "dist" / "manifest.json").read_text(encoding="utf-8"))
        default_sum = static_manifest["paramSets"][static_manifest["defaultKey"]]["queries"].get(
            "select sum(val) as s from items"
        )
        with _page(chrome) as page:
            # 1. Static published view (default US params)
            page.cmd("Page.navigate", {"url": f"http://127.0.0.1:{static_port}/"})
            _wait(
                page,
                SUMMARY,
                lambda t: "rows=60 sum=1770 top=item_59 doc=Methodology" in t,
                detail=f"manifest sum entry: {default_sum!r}",
            )
            assert not _errors(page)

            # 2. Switch to exported EU parameter set via URL query param
            page.cmd("Page.navigate", {"url": f"http://127.0.0.1:{static_port}/?region=eu"})
            _wait(page, SUMMARY, lambda t: "rows=60 sum=17700" in t and "doc=Methodology" in t)
            assert not _errors(page)

            # 3. Dynamic useQuery(sql) view hitting live origin GET /api/views/demo/query
            page.cmd("Page.navigate", {"url": f"http://127.0.0.1:{dyn_port}/"})
            _wait(page, "document.querySelector('ul')?.textContent ?? ''", lambda t: "item_59:59" in t)
            assert not _errors(page)
    finally:
        origin_srv.should_exit = True
        origin_thread.join(timeout=5)
        for p in (p_static, p_dyn):
            p.terminate()
            try:
                p.wait(timeout=5)
            except subprocess.TimeoutExpired:
                p.kill()


def test_outputs_pool_evicts_dead_workspace_on_gc_and_publish_view(tmp_path):
    """A garbage-collected or temporary Workspace must not leave its pooled
    DuckDB database behind where a later Workspace reusing the same id() and
    folder basename would read the old project's outputs (#960)."""
    import gc

    from exuvia import outputs

    outputs.outputs_pool().clear()

    # Two distinct projects with the same folder basename ("proj") and different values.
    p_double = _make_sample_project(tmp_path / "first" / "proj")
    Project(p_double).write_node(
        "items",
        '''"""Doubled items."""
import duckdb
import exuvia

@exuvia.node(params=["region"])
def items():
    region = exuvia.param("region")
    return duckdb.sql(
        f"select 'item_' || i as name, (i * 2)::bigint as val, '{region}' as region from range(60) t(i)"
    )
''',
    )
    _run_project(p_double, {"region": "us"})

    p_single = _make_sample_project(tmp_path / "second" / "proj")
    _run_project(p_single, {"region": "us"})

    # 1. Direct Workspace usage: GC finalizer evicts the dead workspace's pool entries.
    ws1 = Workspace(p_double)
    ws1_id = id(ws1)
    assert ws1.view_query("demo", "select sum(val) as s from items", params={"region": "us"})["rows"] == [[3540]]
    assert any(len(k) > 2 and k[2] == ws1_id for k in outputs.outputs_pool()._cons)

    del ws1
    gc.collect()
    assert not any(len(k) > 2 and k[2] == ws1_id for k in outputs.outputs_pool()._cons)

    # 2. publish_view(Path, ...) retires its temporary Workspace's pool entries immediately.
    before_keys = set(outputs.outputs_pool()._cons)
    out1 = tmp_path / "out1"
    publish_view(p_double, "demo", out1, inline_limit=512, precompress=False)
    m1 = json.loads((out1 / "manifest.json").read_text(encoding="utf-8"))
    assert m1["paramSets"][m1["defaultKey"]]["queries"]["select sum(val) as s from items"]["inline"]["c"] == [[3540]]
    assert set(outputs.outputs_pool()._cons) == before_keys

    out2 = tmp_path / "out2"
    publish_view(p_single, "demo", out2, inline_limit=512, precompress=False)
    m2 = json.loads((out2 / "manifest.json").read_text(encoding="utf-8"))
    assert m2["paramSets"][m2["defaultKey"]]["queries"]["select sum(val) as s from items"]["inline"]["c"] == [[1770]]
    assert set(outputs.outputs_pool()._cons) == before_keys

    # 3. Non-blocking invalidation (used by GC finalizer) never deadlocks when the
    #    pool lock is held and still evicts before the next lookup.
    pool = outputs.OutputsPool()
    fake_id = 987654321
    key = ("ws", "proj", fake_id, "view", ("items",), '{"region": "us"}', None, False, False, True)
    stamp = (fake_id, 0, False)
    cur, _ = pool.open(
        key,
        stamp=stamp,
        creds_fp=None,
        fingerprint_fn=lambda: "fp1",
        build_fn=lambda: (outputs.outputs_connection(), ""),
        projects=frozenset({"proj"}),
    )
    cur.close()
    hit = pool.kept(key, stamp, None)
    assert hit is not None
    hit[0].close()
    with pool._lock:
        pool.invalidate_workspace(fake_id, blocking=False)
    assert pool.kept(key, stamp, None) is None
    assert not pool._cons

