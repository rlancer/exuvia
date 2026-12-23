"""A project's workbench as a folder of static files, to look at without a server.

``exuvia publish-workbench`` asks the project's own API (the app ``exuvia
serve`` runs, in this process) everything the workbench reads to show the
project, and writes each answer to a file beside a copy of the built UI:

* ``index.html``: the workbench's page, with a meta tag (``exuvia-snapshot``)
  that has it read the files instead of a server (``ui/src/snapshot.ts``).
* ``snapshot.json``: which file answers which request, by a key both sides
  make the same way (`answer_key`).
* ``data/<hash>.<ext>``: the answers, by their content. Tables are Arrow
  streams, gzipped here since few static hosts compress them.

Nothing of the UI is hidden. What only a server can do (run a node, save,
query, ask the agent) has no file, and the page says so with a link to the
docs. A table of more than ``MAX_ROWS`` rows has its first ``HEAD_ROWS``.

What is published is public: the code and its history, run logs and outputs.
Left out are the project's environment variables, its agent conversations, the
package installer's log, who ran or wrote what, and where the project's folder
is on this machine.
"""

from __future__ import annotations

import asyncio
import gzip
import hashlib
import html
import json
import os
import re
import shutil
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

from .arrowstream import MEDIA_TYPE as ARROW_STREAM
from .project import is_asset
from .view_publish import _atomic_write_bytes, _normalize_sql, analyze_view_sources

STATIC = Path(__file__).parent / "static"
DOCS_URL = "https://exuvia.run/docs/getting-started/"
# As many rows as a chart draws (CHART_ROWS in ui/src/NodeOutput.tsx).
MAX_ROWS = 50_000
HEAD_ROWS = 2_000
# What names a person, wherever it is in an answer.
PEOPLE = {
    "started_by", "started_by_user", "authorized_by", "authorized_by_user", "revoked_by", "restricted_to_user", "owners",
    "author", "author_user", "updated_by", "connected_by",
}


class PublishWorkbenchError(RuntimeError):
    """The workbench cannot be published."""


def answer_key(path: str, sql: str | None = None) -> str:
    """What a request's answer is filed under: its path after ``/api``, its
    query without what does not change the answer here, and its SQL. The page
    makes the same key (``answerKey`` in ui/src/snapshot.ts)."""
    return path if sql is None else f"{path} {_normalize_sql(sql)}"


def _without_people(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: ([] if isinstance(v, list) else None) if k in PEOPLE else _without_people(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_without_people(v) for v in value]
    return value


class _Snapshot:
    def __init__(self, client: httpx.AsyncClient, root: Path, project_id: str, data: Path) -> None:
        self.client = client
        self.data = data
        self.entries: dict[str, dict[str, Any]] = {}
        self.files: set[str] = set()
        # The folder as a path is written: Windows' with either slash. Longest first.
        self.places = sorted({str(root), root.as_posix()}, key=len, reverse=True)
        self.project_id = project_id

    def _file(self, payload: bytes, ext: str) -> str:
        name = f"{hashlib.sha256(payload).hexdigest()[:16]}.{ext}"
        if name not in self.files:
            _atomic_write_bytes(self.data / name, payload)
            self.files.add(name)
        return f"data/{name}"

    def _scrub(self, value: Any) -> Any:
        if isinstance(value, dict):
            return {k: self._scrub(v) for k, v in value.items()}
        if isinstance(value, list):
            return [self._scrub(v) for v in value]
        if isinstance(value, str):
            for place in self.places:
                value = value.replace(place, self.project_id)
        return value

    def put_json(self, key: str, value: Any, *, output: bool = False) -> None:
        """``output``: a node's own data, where an "author" is a value like any other."""
        value = self._scrub(value if output else _without_people(value))
        raw = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()
        self.entries[key] = {"file": self._file(raw, "json")}

    async def json(self, path: str, *, key: str | None = None) -> Any:
        """File the JSON answer to a GET, and return it; None (and no file) for an error answer."""
        res = await self.client.get(f"/api{path}")
        if res.status_code != 200:
            return None
        value = res.json()
        self.put_json(key or answer_key(path), value)
        return value

    async def output(self, path: str, *, rows: int | None, key: str | None = None) -> None:
        """File a node's output, as the page reads it: a table's rows as Arrow (its first when there are too many), a JSON value as JSON."""
        kept = HEAD_ROWS if rows is not None and rows > MAX_ROWS else None
        url = f"/api{path}" + (f"{'&' if '?' in path else '?'}limit={kept}" if kept else "")
        res = await self.client.get(url, headers={"Accept": f"{ARROW_STREAM}, application/json"})
        if res.status_code != 200:
            return
        key = key or answer_key(path)
        if not res.headers["content-type"].startswith(ARROW_STREAM):
            self.put_json(key, res.json(), output=True)
            return
        self.put_arrow(key, res.content, rows=kept)

    async def query(self, path: str, sql: str, body: dict[str, Any]) -> None:
        res = await self.client.post(f"/api{path}", json={"sql": sql, **body}, headers={"Accept": ARROW_STREAM})
        if res.status_code != 200:
            raise PublishWorkbenchError(f"A query the workbench needs failed ({path}): {res.text[:500]}\n{sql}")
        self.put_arrow(answer_key(path, sql), res.content)

    def put_arrow(self, key: str, stream: bytes, *, rows: int | None = None) -> None:
        # mtime=0: the same rows make the same bytes, so the same name.
        entry: dict[str, Any] = {"file": self._file(gzip.compress(stream, 9, mtime=0), "bin"), "arrow": True}
        if rows is not None:
            entry["rows"] = rows
        self.entries[key] = entry


def _q(name: str) -> str:
    return quote(name, safe="")


def sample_query(node: str, part: str | None = None) -> str:
    """What the page asks for a chart of more rows than it draws (`useChartData` in ui/src/NodeOutput.tsx)."""
    names = [node, part] if part else [node]
    table = ".".join('"' + n.replace('"', '""') + '"' for n in names)
    return f"select * from (select * from {table}) as q using sample {MAX_ROWS} rows (reservoir, 1)"


async def _capture(root: Path, data: Path) -> tuple[_Snapshot, dict[str, Any]]:
    from .server import create_app

    app = create_app(root)
    token = os.environ.get("EXUVIA_API_TOKEN")
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1", headers=headers, timeout=None) as client:
        res = await client.get("/api/project")
        if res.status_code != 200:
            raise PublishWorkbenchError(f"Could not read the project ({res.status_code}): {res.text[:300]}")
        project = res.json()
        if not any(n.get("artifact_id") for n in project["nodes"]):
            raise PublishWorkbenchError(f"No node has an output yet. Run `exuvia run {root}` before publishing.")
        snap = _Snapshot(client, root, project["id"], data)
        snap.put_json("/project", project)

        # The page asks for the agent only where there is one: here it is shown, and says it needs a server.
        config = (await client.get("/api/config")).json()
        snap.put_json("/config", {**config, "ai_enabled": True, "model": ""})
        snap.put_json("/env", {"variables": [], "requests": [], "changes": [], "group": None, "inherited": []})
        snap.put_json("/agent", {"sessions": []})
        packages = (await client.get("/api/packages")).json()
        snap.put_json("/packages", {**packages, "log": "", "requests": []})
        for path in ("/me", "/access"):
            snap.put_json(path, {**(await client.get(f"/api{path}")).json(), "user": None})
        for path in (
            "/about", "/schedule", "/storage", "/npm", "/backfill", "/files", "/docs",
            "/catalogs", "/sql/tables", "/sql/dictionary", "/timeline", "/timeline?by_hand=true",
        ):
            await snap.json(path)

        # History: every version of every file, listed for the project and for each node and view.
        blobs: set[str] = set()
        for path in ["/code/revisions", *(f"/code/revisions?node={_q(n['name'])}" for n in project["nodes"]),
                     *(f"/code/revisions?view={_q(v['name'])}" for v in project["views"])]:
            blobs |= {r["hash"] for r in await snap.json(path) or [] if r.get("hash")}
        for tag in await snap.json("/code/tags") or []:
            detail = await snap.json(f"/code/tags/{_q(tag['name'])}") or {}
            for f in detail.get("files", []):
                blobs |= {f[k] for k in ("hash", "current_hash") if isinstance(f.get(k), str)}
        for digest in sorted(blobs):
            await snap.json(f"/code/blobs/{digest}")
        for area in ("files", "docs"):
            listed = (await client.get(f"/api/{area}")).json()[area]
            for f in listed:
                await snap.json(f"/{area}/{quote(f['path'])}")

        runs = {r["id"]: r for r in await snap.json("/runs") or []}
        for node in project["nodes"]:
            name = _q(node["name"])
            await snap.json(f"/nodes/{name}")
            await snap.json(f"/timeline?node={name}")
            runs |= {r["id"]: r for r in await snap.json(f"/nodes/{name}/runs") or []}
            if not node.get("artifact_id"):
                continue
            await _node_output(snap, node)
        for batch in sorted({r["batch_id"] for r in runs.values() if r.get("batch_id")}):
            await snap.json(f"/runs?batch={_q(batch)}")
        for rid in sorted(runs):
            await snap.json(f"/runs/{_q(rid)}")

        ws = app.state.ws
        for view in project["views"]:
            await _view(snap, ws, view)
        return snap, project


async def _node_output(snap: _Snapshot, node: dict[str, Any]) -> None:
    name = _q(node["name"])
    data = f"/nodes/{name}/data"
    if node.get("output_kind") != "multi":
        await snap.json(f"/nodes/{name}/stats")
        await snap.output(data, rows=node.get("rows"))
        if node.get("chart") and (node.get("rows") or 0) > MAX_ROWS:
            await snap.query("/query", sample_query(node["name"]), {"limit": MAX_ROWS, "offset": 0})
        return
    top = await snap.json(data) or {}
    for part in top.get("parts") or []:
        q = f"?part={_q(part['name'])}"
        stats = await snap.json(f"/nodes/{name}/stats{q}") or {}
        rows = stats.get("rows")
        await snap.output(data + q, rows=rows)
        if node.get("chart") and (rows or 0) > MAX_ROWS:
            await snap.query("/query", sample_query(node["name"], part["name"]), {"limit": MAX_ROWS, "offset": 0})


async def _view(snap: _Snapshot, ws: Any, view: dict[str, Any]) -> None:
    """A view: its files, its compiled bundle, its packages, the outputs its code reads and the answers to its SQL."""
    base = f"/views/{_q(view['name'])}"
    await snap.json(base)
    await snap.json(f"{base}/packages")
    if view.get("parse_error"):
        return
    await snap.json(f"{base}/bundle")
    sources = {f: ws.project.read_view_file(view["name"], f) for f in view["files"] if not is_asset(f)}
    for f in view["files"]:
        if is_asset(f):
            await snap.json(f"{base}/files/{quote(f)}")
    found = analyze_view_sources(sources)
    for out in view["outputs"]:
        if not out.get("artifact_id"):
            continue
        path = f"{base}/data/{_q(out['node'])}"
        parts = out.get("parts") or []
        used = found.used_tables | found.used_json
        if found.dynamic_data_calls or out["node"] in used or any(f"{out['node']}.{p['name']}" in used for p in parts):
            # Whole, however many rows: the view's code works on all of them.
            for q in [f"?part={_q(p['name'])}" for p in parts] or [""]:
                await snap.output(path + q, rows=None)
    for sql in found.static_queries:
        await snap.query(f"{base}/query", sql, {"params": None})


_ASSET_REF = re.compile(r'((?:src|href)=")/(?=assets/)')


def _page(title: str, docs_url: str) -> str:
    page = (STATIC / "index.html").read_text(encoding="utf-8")
    page = _ASSET_REF.sub(r"\1./", page)
    about = html.escape(json.dumps({"docs": docs_url}), quote=True)
    head = f'<meta name="exuvia-snapshot" content="{about}" />\n    <link rel="preload" href="./snapshot.json" as="fetch" crossorigin />\n  </head>'
    page = page.replace("</head>", head, 1)
    return re.sub(r"<title>.*?</title>", lambda _: f"<title>{html.escape(title)} · exuvia</title>", page, count=1)


def publish_workbench(root: Path | str, out_dir: Path | str, *, docs_url: str = DOCS_URL) -> dict[str, Any]:
    """Write the workbench of the project in ``root`` to ``out_dir`` as static
    files. ``docs_url`` is where the page sends someone who tries what needs a
    server. Returns what was written."""
    root, out = Path(root).resolve(), Path(out_dir).resolve()
    if not (STATIC / "index.html").is_file() or not (STATIC / "view-runtime" / "runtime.js").is_file():
        raise PublishWorkbenchError("The workbench's UI is not built: run `python scripts/dev.py ui-build` in the exuvia checkout.")
    if not re.match(r"https?://", docs_url):
        raise PublishWorkbenchError(f"--docs-url {docs_url!r} has to start with https:// or http://.")
    if out == root or out in root.parents:
        raise PublishWorkbenchError(f"{out} holds the project itself: give a folder of its own with --out.")
    if out.is_dir() and any(out.iterdir()) and not (out / "snapshot.json").is_file():
        raise PublishWorkbenchError(f"{out} has files that are not a published workbench: give an empty folder with --out.")
    data = out / "data"
    again = (out / "snapshot.json").is_file()
    data.mkdir(parents=True, exist_ok=True)
    try:
        snap, project = asyncio.run(_capture(root, data))
    except BaseException:
        if not again:  # or the next try finds a folder with files in it, and no workbench
            shutil.rmtree(data, ignore_errors=True)
        raise

    for old in data.iterdir():  # an earlier publish's
        if old.name not in snap.files:
            old.unlink()
    for folder in ("assets", "view-runtime"):
        shutil.rmtree(out / folder, ignore_errors=True)
        shutil.copytree(STATIC / folder, out / folder)
    manifest = {
        "version": 1,
        "params": {p["name"]: p["value"] for p in project["params"]},
        "runs": {n["name"]: n["last_run"]["id"] for n in project["nodes"] if n.get("last_run")},
        "entries": snap.entries,
    }
    _atomic_write_bytes(out / "snapshot.json", json.dumps(manifest, ensure_ascii=False, separators=(",", ":")).encode())
    _atomic_write_bytes(out / "index.html", _page(project["name"], docs_url).encode())
    sizes = {p.relative_to(out).as_posix(): p.stat().st_size for p in out.rglob("*") if p.is_file()}
    largest = max(sizes, key=lambda p: sizes[p])
    return {
        "project": project["name"],
        "out": str(out),
        "files": len(sizes),
        "bytes": sum(sizes.values()),
        "data_bytes": sum(n for p, n in sizes.items() if p.startswith("data/")),
        "largest": {"path": largest, "bytes": sizes[largest]},
        "missing": [n["name"] for n in project["nodes"] if not n.get("artifact_id")],
    }
