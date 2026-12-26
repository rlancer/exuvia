"""examples/sec_research: the index finds what an exact search does, and the themes count what the filings say."""

from __future__ import annotations

import asyncio
import importlib
import json
import shutil
import socket
import sys
import threading
import time
from pathlib import Path

import numpy as np
import pyarrow.parquet as pq
import pytest
from fastapi.testclient import TestClient

from exuvia import render
from exuvia.mail import view_link
from exuvia.server import create_app
from exuvia.workspace import Workspace
from tests.test_render import PATIENCE, Browser, chrome  # noqa: F401 - the fixture

EXAMPLE = Path(__file__).resolve().parent.parent / "examples" / "sec_research"

# Stand-ins for the model and the network. The vector of a text is the sum of
# its words' own random vectors, so texts that share words are close.
MODELS = '''
import re, zlib
import numpy as np
READER, EMBEDDER, DIMENSIONS = "reader", "embedder", 64
def embed(texts):
    out = np.zeros((len(texts), DIMENSIONS))
    for i, text in enumerate(texts):
        for word in set(re.findall(r"[a-z]{4,}", text.lower())):
            out[i] += np.random.default_rng(zlib.crc32(word.encode())).normal(size=DIMENSIONS)
    out[~out.any(axis=1)] = 1
    return np.round(out / np.abs(out).max(axis=1, keepdims=True) * 127).astype(np.int8)
'''
FEED = '''
from pathlib import Path
def ten_k(path, accession):
    return (Path("data") / f"{accession}.html").read_text()
'''
READER = '''
SYSTEM = ""
def read(company, text, themes, model):
    if "unreadable" in text:
        raise RuntimeError("no answer")
    found = [{"theme": t, "weight": 3, "summary": "s", "quote": t} for t in themes if t.lower() in text.lower()]
    return {"mentions": found, "topics": [], "dropped": 0, "usage": {"input_tokens": 1, "output_tokens": 1}}
'''
SUBJECTS = ["foundry wafer capacity", "obesity medicine demand", "drilling permits offshore", "grocery margin freight"]


def ten_k(*subjects: str, extra: str = "") -> str:
    """A 10-K with a contents page, risk factors about ``subjects`` and what follows them."""
    paragraphs = "".join(
        f"<p>{s.capitalize()} could change in case {n}, and our results with it. {'We cannot be sure of it. ' * 45}</p>"
        for s in subjects for n in range(12)
    )
    return (
        "<html><p>Item 1A. Risk Factors</p><p>12</p><p>Item 1B. Unresolved Staff Comments</p>"
        f"<div>Item&#160;1A.&#160;Risk Factors</div>{paragraphs}<p>{extra}</p>"
        "<table><tr><td>2024</td><td>1,234</td></tr></table>"
        "<p>Item 1B. Unresolved Staff Comments</p><p>None, and nothing here is a risk factor.</p></html>"
    )


@pytest.fixture
def lib(monkeypatch):
    """The example's own ``lib`` package."""
    monkeypatch.syspath_prepend(str(EXAMPLE))
    for name in [m for m in sys.modules if m == "lib" or m.startswith("lib.")]:
        monkeypatch.delitem(sys.modules, name)
    yield lambda name: importlib.import_module(f"lib.{name}")
    for name in [m for m in sys.modules if m == "lib" or m.startswith("lib.")]:
        del sys.modules[name]


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "sec_research"
    shutil.copytree(EXAMPLE, root, ignore=shutil.ignore_patterns(".exuvia", "dist"))
    (root / "lib" / "models.py").write_text(MODELS, encoding="utf-8")
    (root / "lib" / "feed.py").write_text(FEED, encoding="utf-8")
    (root / "lib" / "reader.py").write_text(READER, encoding="utf-8")
    (root / "data" / "themes.csv").write_text("theme,what_counts\nfoundry,x\nobesity,x\nabsent,x\n", encoding="utf-8")
    config = json.loads((root / "exuvia.json").read_text(encoding="utf-8"))
    config["params"]["question"]["default"] = "foundry wafer capacity"
    (root / "exuvia.json").write_text(json.dumps(config), encoding="utf-8")
    file(root, "NVDA", "2023-02-01", SUBJECTS[0])
    file(root, "LLY", "2023-02-02", SUBJECTS[1])
    file(root, "NVDA", "2024-02-01", SUBJECTS[0], SUBJECTS[1])
    file(root, "XOM", "2024-02-01", SUBJECTS[2])
    file(root, "WMT", "2024-02-02", SUBJECTS[3])
    return root


def file(root: Path, ticker: str, day: str, *subjects: str, extra: str = "") -> None:
    """File a 10-K: its document, and its row in the list (whose own rows go with the first)."""
    listed, accession = root / "data" / "filings.csv", f"{ticker}-{day}"
    lines = listed.read_text(encoding="utf-8").splitlines()
    kept = [line for line in lines[1:] if line.endswith(",test") and accession not in line]
    listed.write_text("\n".join([lines[0], *kept, f"{ticker},{day},20221231,{accession},test"]) + "\n", encoding="utf-8")
    (root / "data" / f"{accession}.html").write_text(ten_k(*subjects, extra=extra), encoding="utf-8")


def run(root: Path, *nodes: str, force: tuple[str, ...] = (), then=lambda ws: None):
    async def go():
        ws = Workspace(root)
        try:
            ws.bus.bind(asyncio.get_running_loop())
            await ws.run(list(nodes), force=set(force), cascade=False)
            failed = {n: r["error"] for n in ws.graph.nodes if (r := ws.store.last_attempt(n)) and r["status"] == "failed"}
            assert not failed, failed
            return then(ws)
        finally:
            ws.store.close()

    return asyncio.run(go())


def rows(ws: Workspace, sql: str) -> list[dict]:
    answer = ws.query(sql, limit=500)
    names = [c["name"] for c in answer["columns"]]
    return [dict(zip(names, row, strict=True)) for row in answer["rows"]]


def test_project_structure(project):  # a copy: opening a project ends the runs another process has going in it
    with TestClient(create_app(project)) as client:
        project = client.get("/api/project").json()
        assert [n["name"] for n in project["nodes"] if n.get("parse_error")] == []
        staged = {n for stage in json.loads((EXAMPLE / "exuvia.json").read_text())["stages"].values() for n in stage["nodes"]}
        assert staged == {n["name"] for n in project["nodes"]}
        view = next(v for v in project["views"] if v["name"] == "research_desk")
        assert view["parse_error"] is None


def test_the_parts_of_a_10k(lib):
    tenk = lib("tenk")
    parts = tenk.parts_of(ten_k(SUBJECTS[0]))
    assert set(parts) == {"Risk factors"}
    text = parts["Risk factors"]
    assert "Foundry wafer capacity could change in case 11" in text
    assert "1,234" not in text and "nothing here is a risk factor" not in text
    passages = tenk.passages_of(text)
    assert max(map(len, passages)) <= 1500
    assert " ".join(" ".join(passages).split()) == " ".join(text.split())


def test_a_quote_is_kept_only_word_for_word(lib):
    exact, plain = lib("reader").exact, lib("reader").plain
    filing = plain("We depend on one supplier for the wafers we need. It is in Taiwan. A strike there would stop “all” of our production.")
    whole = 'It is in Taiwan. A strike there would stop "all" of our production.'
    assert exact(whole, filing) == whole
    skipping = "We depend on one supplier for the wafers we need. A strike there would stop “all” of our production."
    assert exact(skipping, filing) == "A strike there would stop “all” of our production."
    assert exact("We depend on two suppliers for the wafers that we need.", filing) is None
    assert exact("", filing) is None


def test_search(project):
    def check(ws):
        sql = ws.preview("search")["value"]["sql"]
        found = rows(ws, sql)
        assert {r["ticker"] for r in found[:5]} == {"NVDA"} and "oundry" in found[0]["text"]
        assert found[0]["by_meaning"] and found[0]["by_words"]
        # A filter holds before the ranking, so a company with no good match still has its best.
        only = rows(ws, sql.replace("/* filter */", "and ticker = 'XOM' and year >= 2024"))
        assert only and {r["ticker"] for r in only} == {"XOM"}
        # What makes a search read little: a row group per cluster, and nothing of another cluster in it.
        index = pq.ParquetFile(max((project / ".exuvia/artifacts/vector_index").glob("*.parquet"))).metadata
        column = index.schema.to_arrow_schema().names.index("cluster")
        held = [index.row_group(g).column(column).statistics for g in range(index.num_row_groups)]
        clusters = rows(ws, "select count(*) as n from centroids")[0]["n"]
        assert 1 < len(held) <= clusters and all(s.min == s.max for s in held)

    run(project, "search", "keyword_index", "cluster_contents", then=check)


def test_only_what_changed_is_done_again(project):
    def log(ws, node):
        return ws.store.last_success(node)["log"]

    def first(ws):
        assert "4 of 4 filing days to do" in log(ws, "passage_vectors")
        return rows(ws, "select count(*) as n from passages where ticker = 'LLY'")[0]["n"]

    assert run(project, "keyword_index", "cluster_contents", then=first)

    # One new filing, and one that is no longer in the list.
    file(project, "WMT", "2025-02-02", SUBJECTS[3])
    listed = project / "data" / "filings.csv"
    listed.write_text("".join(li for li in listed.read_text().splitlines(keepends=True) if "LLY" not in li))

    def second(ws):
        assert "1 of 4 filing days to do" in log(ws, "filings")
        # The withdrawn filing is still among the stored partitions and in nothing a search reads.
        for node in ("vector_index", "keyword_index", "cluster_contents"):
            assert {r["ticker"] for r in rows(ws, f"select distinct ticker from {node}")} == {"NVDA", "XOM", "WMT"}, node

    run(project, "filing_list", force=("filing_list",))  # an edited file in data/ does not make a node stale
    run(project, "keyword_index", "cluster_contents", then=second)


def test_theme_trends_count_companies(project):
    file(project, "WMT", "2024-02-02", SUBJECTS[3], extra="unreadable")

    def check(ws):
        trend = {(r["theme"], r["year"]): (r["companies"], r["companies_filed"]) for r in rows(ws, "select * from theme_trends")}
        assert trend == {
            ("foundry", 2023): (1, 2), ("obesity", 2023): (1, 2), ("absent", 2023): (0, 2),
            ("foundry", 2024): (1, 2), ("obesity", 2024): (1, 2), ("absent", 2024): (0, 2),
        }
        assert "2024-02-02" not in ws.store.node_state("readings")["data"]["days"]

    run(project, "theme_trends", then=check)


def test_the_clusters_near_a_question_hold_most_of_its_best_matches(lib):
    index = lib("index")
    rng = np.random.default_rng(3)
    topics = rng.normal(size=(60, 64))
    vectors = topics[rng.integers(60, size=6000)] + 0.7 * rng.normal(size=(6000, 64))
    centres = index.cluster(vectors, 77)
    nearest, points, hits = index.assign(vectors, centres), index.unit(vectors), 0
    for question in index.unit(vectors[:50] + 0.3 * rng.normal(size=(50, 64))):
        best = np.argsort(-points @ question)[:10]
        probed = np.argsort(-centres @ question)[: index.PROBES]
        hits += np.isin(nearest[best], probed).sum()
    assert hits / 500 > 0.9


def test_a_new_question_is_answered_in_the_view(project, chrome, monkeypatch):  # noqa: F811
    import uvicorn

    for name in ("EXUVIA_AUTH", "EXUVIA_BROWSER_AUTH", "EXUVIA_DB", "EXUVIA_API_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    run(project, "search", "keyword_index", "cluster_contents", "theme_trends", "new_topics")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(create_app(project), host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    def until(script: str) -> None:
        """Run ``script`` in the view until it says true."""
        deadline = time.monotonic() + PATIENCE
        while True not in page.frame_eval(script):
            assert time.monotonic() < deadline, script
            b.pump(0.2)

    first = "document.querySelector('.results:not(.old) h3')?.textContent.startsWith(%r) ?? false"
    try:
        while not server.started:
            time.sleep(0.05)
        with Browser(chrome) as b:
            page = render._Page(b, 1000, 700, 1)
            try:
                page.main = page.cmd("Page.navigate", {"url": view_link(f"http://127.0.0.1:{port}/", "research_desk", {})})["frameId"]
                until("document.querySelectorAll('.heat .cell').length === 6")
                until("(document.querySelectorAll('[role=tab]')[1].click(), true)")
                until(first % "NVIDIA")
                until(
                    "(() => { const box = document.querySelector('input[type=search]');"
                    "Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(box, 'drilling permits offshore');"
                    "return box.dispatchEvent(new Event('input', {bubbles: true})); })()"
                )
                until("(document.querySelector('.ask button').click(), true)")
                until(first % "Exxon")
            finally:
                page.close()
    finally:
        server.should_exit = True
        thread.join(10)
