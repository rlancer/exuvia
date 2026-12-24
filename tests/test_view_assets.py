"""A view's pictures, fonts, sounds and 3D models (``VIEW_ASSETS`` in
project.py): bytes on disk, a data: URL wherever a view's file is text. Their
limits, history, exports and git mirror; what an agent reads of them; and a
view that draws with them, in the workbench and published."""

import base64
import functools
import http.server
import io
import json
import re
import socket
import struct
import subprocess
import threading
import time
import zipfile
import zlib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from exuvia import render
from exuvia.agent import Agent
from exuvia.mail import view_link
from exuvia.mirror import LocalSource, mirror
from exuvia.project import VIEW_ASSET_MAX_BYTES, Project
from exuvia.server import create_app
from exuvia.view_publish import publish_view
from exuvia.workspace import Workspace
from tests.test_render import PATIENCE, UI, Browser, chrome  # noqa: F401 - the fixture
from tests.test_views import APP, call, manifest, project


def png(width: int = 3, height: int = 2, rgb: tuple[int, int, int] = (255, 0, 0)) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    rows = (b"\0" + bytes(rgb) * width) * height
    head = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", head) + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b"")


def url(data: bytes, mime: str = "image/png") -> str:
    return f"data:{mime};base64,{base64.b64encode(data).decode()}"


RED, BLUE = png(), png(rgb=(0, 0, 255))


def test_an_asset_is_written_and_read_as_a_data_url(tmp_path):
    root = project(tmp_path, {"board": {"view.json": manifest(), "App.tsx": APP}})
    with TestClient(create_app(root)) as client:
        before = client.get("/api/views/board").json()["hash"]
        r = client.put("/api/views/board/files/img/dot.png", json={"source": url(RED)})
        assert r.status_code == 200 and r.json()["files"] == ["App.tsx", "img/dot.png", "view.json"]
        assert r.json()["hash"] != before
        assert (root / "views" / "board" / "img" / "dot.png").read_bytes() == RED
        assert client.get("/api/views/board/files/img/dot.png").json()["source"] == url(RED)
        sources = {f["path"]: f["source"] for f in client.get("/api/views/board").json()["sources"]}
        assert sources["img/dot.png"] == url(RED) and sources["App.tsx"] == APP

        for bad in ("not a picture", "data:image/png,abc", "data:image/png;base64,@@@", "data:image/png;base64"):
            r = client.put("/api/views/board/files/dot.png", json={"source": bad})
            assert r.status_code == 400 and "dot.png is not text: give its bytes as a data: URL" in r.json()["detail"]
        assert client.put("/api/views/board/files/film.mov", json={"source": url(RED)}).status_code == 400

        assert client.delete("/api/views/board/files/img/dot.png").json()["files"] == ["App.tsx", "view.json"]


def test_an_asset_too_big_is_refused_and_named(tmp_path, monkeypatch):
    root = project(tmp_path, {"board": {"view.json": manifest(), "App.tsx": APP}})
    big = b"x" * (VIEW_ASSET_MAX_BYTES + 1024 * 1024)
    with TestClient(create_app(root)) as client:
        r = client.put("/api/views/board/files/earth.webp", json={"source": url(big, "image/webp")})
        assert r.status_code == 400 and "earth.webp is 6 MB" in r.json()["detail"] and "at most 5 MB" in r.json()["detail"]
        assert client.get("/api/views/board").json()["files"] == ["App.tsx", "view.json"]

    # One copied into the folder is an error on the view, and is not kept in the history.
    (root / "views" / "board" / "earth.webp").write_bytes(big)
    ws = Workspace(root)
    assert "earth.webp is 6 MB" in (ws.graph.views["board"].parse_error or "")
    assert ws.code_revisions(path="views/board/earth.webp") == []
    assert [f["path"] for f in ws.read_view("board")["sources"]] == ["App.tsx", "view.json"]
    (root / "views" / "board" / "earth.webp").unlink()

    # And all of a view's together.
    monkeypatch.setattr("exuvia.project.VIEW_ASSETS_MAX_BYTES", 2 * len(RED))
    p = Project(root)
    p.write_view_file("board", "a.png", url(RED))
    p.write_view_file("board", "b.png", url(RED))
    p.write_view_file("board", "b.png", url(RED))  # a replacement counts once
    with pytest.raises(ValueError, match="c.png not written: .*together"):
        p.write_view_file("board", "c.png", url(RED))
    (root / "views" / "board" / "c.png").write_bytes(RED)
    ws.reload()
    assert "together" in (ws.graph.views["board"].parse_error or "")


def test_assets_are_versioned_tagged_exported_and_mirrored_as_bytes(tmp_path):
    root = project(tmp_path / "p", {"board": {"view.json": manifest(), "App.tsx": APP}})
    (root / "views" / "board" / "dot.png").write_bytes(RED)
    path = "views/board/dot.png"
    with TestClient(create_app(root)) as client:
        client.post("/api/code/tags", json={"name": "v1"})
        client.put("/api/views/board/files/dot.png", json={"source": url(BLUE)})
        now, first = client.get("/api/code/revisions", params={"path": path}).json()
        assert now["current"] and not first["current"]
        assert client.get(f"/api/code/blobs/{first['hash']}").json()["source"] == url(RED)
        tag = client.get("/api/code/tags/v1").json()
        assert {f["path"]: f["status"] for f in tag["files"]}[path] == "changed"

        assert client.post("/api/views/board/restore", json={"path": "dot.png", "hash": first["hash"]}).status_code == 200
        assert (root / path).read_bytes() == RED

        with zipfile.ZipFile(io.BytesIO(client.get("/api/code/archive").content)) as zf:
            assert zf.read(next(n for n in zf.namelist() if n.endswith(path))) == RED

    dest = tmp_path / "mirror"
    mirror(LocalSource(root), dest)
    assert (dest / path).read_bytes() == RED
    changed = subprocess.run(["git", "show", f"exuvia~1:{path}"], cwd=dest, capture_output=True, check=True).stdout
    assert changed == BLUE


def test_an_export_with_a_picture_imports(tmp_path):
    from exuvia import transfer

    root = project(tmp_path / "p", {"board": {"view.json": manifest(), "App.tsx": APP}})
    (root / "views" / "board" / "dot.png").write_bytes(RED)
    with TestClient(create_app(root)) as client:
        blob = client.get("/api/code/archive").content
    (tmp_path / "e.zip").write_bytes(blob)
    archive = transfer.read_archive(tmp_path / "e.zip")
    assert "views/board/dot.png" in archive.files


def test_an_agent_reads_what_a_picture_is_and_not_its_bytes(tmp_path):
    agent = Agent(Workspace(project(tmp_path, {"board": {"view.json": manifest(), "App.tsx": APP}})))
    ok, _, _ = call(agent, "write_view_file", {"name": "board", "path": "dot.png", "source": url(RED)})
    assert ok and agent.ws.project.view_file_path("board", "dot.png").read_bytes() == RED
    note = f"(image/png, {len(RED) / 1024:.1f} KB: not text, not shown)"
    ok, text, _ = call(agent, "read_view", {"name": "board"})
    assert ok and f"--- dot.png ---\n{note}" in text and "base64" not in text
    digest = agent.ws.code_revisions(path="views/board/dot.png")[0]["hash"]
    assert call(agent, "read_revision", {"hash": digest})[:2] == (True, note)
    agent.ws.create_tag("v1")
    assert call(agent, "read_tag", {"name": "v1", "path": "views/board/dot.png"})[:2] == (True, note)
    ok, text, _ = call(agent, "edit_view_file", {"name": "board", "path": "dot.png", "old_string": "A", "new_string": "B"})
    assert not ok and "dot.png is not text" in text


DRAWS = """
import { useEffect, useState } from "react";
import dot from "./img/dot.png";
import model from "./model.glb";
import "./styles.css";

async function look() {
  const img = new Image();
  img.src = dot;
  await img.decode();
  const c = document.createElement("canvas");
  c.width = img.naturalWidth;
  c.height = img.naturalHeight;
  const g = c.getContext("2d")!;
  g.drawImage(img, 0, 0);
  const pixel = [...g.getImageData(0, 0, 1, 1).data]; // throws when the picture taints the canvas
  const gl = document.createElement("canvas").getContext("webgl");
  let texture = "no webgl";
  if (gl) {
    gl.bindTexture(gl.TEXTURE_2D, gl.createTexture());
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, img); // throws likewise
    texture = "ok";
  }
  const fonts = await document.fonts.load("16px Drawn", "a");
  const bg = getComputedStyle(document.getElementById("state")!).backgroundImage;
  const back = new Image();
  back.src = /url\\("(.*)"\\)/.exec(bg)![1];
  await back.decode();
  const bytes = (await (await fetch(model)).arrayBuffer()).byteLength;
  return { size: [img.naturalWidth, img.naturalHeight], pixel, texture, fonts: fonts.length, back: back.naturalWidth, bytes };
}

export default function App() {
  const [state, setState] = useState<unknown>(null);
  useEffect(() => {
    look().then(setState, (e) => setState({ error: String(e) }));
  }, []);
  return <pre id="state">{JSON.stringify(state)}</pre>;
}
"""

CSS = '@font-face { font-family: Drawn; src: url("./font.woff2") format("woff2"); }\n#state { background: url(img/dot.png); }\n'

# Of the picture: its size and first pixel; the font loaded; the CSS's picture; the model's bytes.
SEEN = {"size": [3, 2], "pixel": [255, 0, 0, 255], "fonts": 1, "back": 3, "bytes": 5}


def drawing(root: Path) -> Path:
    project(root, {"board": {"view.json": '{"title": "Drawn", "reads": []}', "App.tsx": DRAWS, "styles.css": CSS}})
    base = root / "views" / "board"
    (base / "img").mkdir()
    (base / "img" / "dot.png").write_bytes(RED)
    (base / "model.glb").write_bytes(b"glTF\x02")
    (base / "font.woff2").write_bytes(next((UI.parent / "assets").glob("*.woff2")).read_bytes())
    return root


def seen(b: render._Browser, state) -> dict:
    deadline = time.monotonic() + PATIENCE
    while time.monotonic() < deadline:
        b.pump(0.15)
        text = state()
        if isinstance(text, str) and text != "null":
            got = json.loads(text)
            assert got.pop("texture", "ok") in ("ok", "no webgl")
            return got
    raise AssertionError("the view did not say what it saw")


STATE = "document.getElementById('state')?.textContent ?? null"


@pytest.mark.skipif(not UI.exists(), reason="the UI is not built (python scripts/dev.py ui-build)")
def test_a_view_draws_with_its_assets_in_the_workbench(chrome, tmp_path, monkeypatch):  # noqa: F811
    import uvicorn

    for name in ("EXUVIA_AUTH", "EXUVIA_BROWSER_AUTH", "EXUVIA_DB", "EXUVIA_API_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    app = create_app(drawing(tmp_path / "p"))
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + PATIENCE
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.05)
        address = view_link(f"http://127.0.0.1:{port}/", "board", {})
        with Browser(chrome) as b:
            page = render._Page(b, 800, 600, 1)
            try:
                page.main = page.cmd("Page.navigate", {"url": address})["frameId"]
                got = seen(b, lambda: next((t for t in page.frame_eval(STATE) if isinstance(t, str)), None))
                assert got == SEEN
            finally:
                page.close()
    finally:
        server.should_exit = True
        thread.join(timeout=30)


@pytest.mark.skipif(not UI.exists(), reason="the UI is not built (python scripts/dev.py ui-build)")
def test_a_published_view_draws_with_its_assets(chrome, tmp_path):  # noqa: F811
    out = tmp_path / "out" / "demo"  # below the root: its addresses are relative
    res = publish_view(drawing(tmp_path / "p"), "board", out)
    names = sorted(Path(a["file"]).name for a in res["assets"])
    assert [re.sub(r"\.[0-9A-Z]{8}\.", ".HASH.", n) for n in names] == ["dot.HASH.png", "font.HASH.woff2", "model.HASH.glb"]
    dot = next(n for n in names if n.startswith("dot."))
    assert (out / "assets" / dot).read_bytes() == RED
    assert "base64" not in (out / "index.html").read_text(encoding="utf-8").replace("data:image/svg+xml;base64", "")

    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *a):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=str(out.parent)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with Browser(chrome) as b:
            page = render._Page(b, 800, 600, 1)
            try:
                page.main = page.cmd("Page.navigate", {"url": f"http://127.0.0.1:{server.server_port}/demo/"})["frameId"]
                assert seen(b, lambda: page.eval(STATE)) == SEEN
            finally:
                page.close()
    finally:
        server.shutdown()
        server.server_close()

    # Published again with another picture, the one no longer used goes.
    (tmp_path / "p" / "views" / "board" / "img" / "dot.png").write_bytes(BLUE)
    publish_view(tmp_path / "p", "board", out)
    dots = [p for p in (out / "assets").iterdir() if p.name.startswith("dot.")]
    assert [p.read_bytes() for p in dots] == [BLUE]
