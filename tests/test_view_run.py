"""End-to-end browser tests for view ``run()``: it starts at once, its outcomes,
request tracking and explicit upstream refresh (#642).

Runs against a live Exuvia server and a real headless Chrome over CDP
(``EXUVIA_TEST_CHROME``; skipped without Chrome or without the UI build)."""

import json
import socket
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from exuvia import render
from exuvia.mail import view_link
from tests.test_render import PATIENCE, UI, Browser, chrome  # noqa: F401 - the fixture

VIEW_APP = """
import { useState } from "react";
import { run, useJson, useRun, useSession } from "exuvia";

export default function App() {
  const { actions } = useSession();
  const vol = useJson<{ as_of: string; vol: number }>("rolling_vol");
  const [results, setResults] = useState<unknown[]>([]);
  const [requestId, setRequestId] = useState<string | null>(null);
  const tracked = useRun(requestId);

  async function doRun() {
    const res = await run();
    setResults((prev) => [...prev, res]);
    if (res.requestId) setRequestId(res.requestId);
  }

  async function doRefresh() {
    const res = await run(["rolling_vol"], { refresh: true });
    setResults((prev) => [...prev, res]);
    if (res.requestId) setRequestId(res.requestId);
  }

  return (
    <div style={{ padding: 16 }}>
      <button id="btn-run" disabled={!actions.run} onClick={doRun}>Run</button>
      <button id="btn-refresh" disabled={!actions.run} onClick={doRefresh}>Refresh</button>
      <pre id="state">{JSON.stringify({ results, tracked, vol: vol.data ?? null })}</pre>
    </div>
  );
}
"""


def _make_project(root: Path) -> Path:
    (root / "nodes").mkdir(parents=True)
    (root / "exuvia.json").write_text(
        json.dumps({"name": "vol", "params": {"as_of": {"type": "date", "default": "2026-03-01"}}}),
        encoding="utf-8",
    )
    counter = root / "count.txt"
    (root / "nodes" / "prices.py").write_text(
        "import pathlib, time, exuvia\n\n"
        "@exuvia.node(params=['as_of'])\n"
        "def prices():\n"
        "    as_of = exuvia.param('as_of')\n"
        f"    p = pathlib.Path({str(counter)!r})\n"
        "    n = int(p.read_text()) + 1 if p.exists() else 1\n"
        "    p.write_text(str(n))\n"
        "    while p.with_name('hold').exists():\n"  # as long as the test wants the run to go on
        "        time.sleep(0.02)\n"
        "    return {'as_of': str(as_of), 'n': n}\n",
        encoding="utf-8",
    )
    (root / "nodes" / "rolling_vol.py").write_text(
        "import exuvia\n\n"
        "@exuvia.node()\n"
        "def rolling_vol(prices):\n"
        "    return {'as_of': prices['as_of'], 'vol': prices['n'] * 10}\n",
        encoding="utf-8",
    )
    board = root / "views" / "board"
    board.mkdir(parents=True)
    (board / "view.json").write_text(
        json.dumps({"title": "Volatility", "reads": ["prices", "rolling_vol"], "actions": ["run"]}),
        encoding="utf-8",
    )
    (board / "App.tsx").write_text(VIEW_APP.lstrip(), encoding="utf-8")
    return root


def _click_at(page: render._Page, x: float, y: float) -> None:
    page.cmd("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y})
    page.cmd("Input.dispatchMouseEvent", {"type": "mousePressed", "x": x, "y": y, "button": "left", "clickCount": 1})
    page.cmd("Input.dispatchMouseEvent", {"type": "mouseReleased", "x": x, "y": y, "button": "left", "clickCount": 1})


def _click_iframe_button(page: render._Page, btn_id: str) -> None:
    frame_rect = page.eval(
        "(() => { const f = document.querySelector('iframe'); const r = f.getBoundingClientRect(); "
        "return {x: r.left, y: r.top}; })()"
    )
    btn_rects = [
        r for r in page.frame_eval(
            f"(() => {{ const el = document.getElementById({json.dumps(btn_id)}); "
            "if (!el) return null; const r = el.getBoundingClientRect(); "
            "return {x: r.left + r.width / 2, y: r.top + r.height / 2}; })()"
        )
        if isinstance(r, dict)
    ]
    assert btn_rects, f"button #{btn_id} not found in view frame"
    _click_at(page, frame_rect["x"] + btn_rects[0]["x"], frame_rect["y"] + btn_rects[0]["y"])


def _wait_view_state(page: render._Page, b: render._Browser, pred: Any) -> dict[str, Any]:
    deadline = time.monotonic() + PATIENCE
    last: dict[str, Any] | None = None
    while time.monotonic() < deadline:
        b.pump(0.15)
        found = [t for t in page.frame_eval("document.getElementById('state')?.textContent ?? null") if isinstance(t, str)]
        if found:
            last = json.loads(found[0])
            if pred(last):
                return last
    raise AssertionError(f"timed out waiting for view state; last={last!r}")


def _dialog_text(page: render._Page) -> str | None:
    """What the open dialog says, if one is open (closed ones stay in the page)."""
    return page.eval(
        "(() => { const d = document.querySelector('dialog[open]'); "
        "return d ? d.textContent : null; })()"
    )


def _wait_dialog(page: render._Page, b: render._Browser) -> str:
    deadline = time.monotonic() + PATIENCE
    while time.monotonic() < deadline:
        b.pump(0.1)
        text = _dialog_text(page)
        if isinstance(text, str) and text.strip():
            return text
    raise AssertionError("confirmation dialog did not appear")


def _wait_text(page: render._Page, b: render._Browser, text: str) -> None:
    """Wait until the page around the view says ``text`` (a notice)."""
    deadline = time.monotonic() + PATIENCE
    while text not in (shown := page.eval("document.body?.innerText ?? ''")):
        assert time.monotonic() < deadline, f"the page shows {shown[:600]!r}"
        b.pump(0.05)


def _click_dialog_button(page: render._Page, label: str) -> None:
    rect = page.eval(
        f"(() => {{ const d = document.querySelector('dialog[open]'); "
        f"if (!d) return null; const btn = [...d.querySelectorAll('button')].find(b => b.textContent.trim() === {json.dumps(label)}); "
        "if (!btn) return null; const r = btn.getBoundingClientRect(); "
        "return {x: r.left + r.width / 2, y: r.top + r.height / 2}; })()"
    )
    assert isinstance(rect, dict), f"dialog button {label!r} not found"
    _click_at(page, rect["x"], rect["y"])


@pytest.mark.skipif(not UI.exists(), reason="the UI is not built (python scripts/dev.py ui-build)")
def test_view_run_outcomes_tracking_and_upstream_refresh_in_chrome(chrome, tmp_path, monkeypatch):  # noqa: F811
    import uvicorn

    from exuvia.server import create_app

    for name in ("EXUVIA_AUTH", "EXUVIA_BROWSER_AUTH", "EXUVIA_DB", "EXUVIA_API_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    root = _make_project(tmp_path / "p")
    app = create_app(root)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + PATIENCE
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.05)
        url = view_link(f"{base}/", "board", {})
        assert url is not None
        with Browser(chrome) as b:
            page = render._Page(b, 1024, 720, 1)
            try:
                page.main = page.cmd("Page.navigate", {"url": url})["frameId"]
                _wait_view_state(page, b, lambda s: s["results"] == [])

                # 1. A click runs the missing nodes at once, with no dialog, tracked through to succeeded.
                _click_iframe_button(page, "btn-run")
                _wait_text(page, b, "Running prices, rolling_vol")
                assert _dialog_text(page) is None
                st = _wait_view_state(
                    page,
                    b,
                    lambda s: len(s["results"]) == 1
                    and s["tracked"] is not None
                    and s["tracked"]["status"] == "succeeded"
                    and s["vol"] == {"as_of": "2026-03-01", "vol": 10},
                )
                req1 = st["results"][0]
                assert req1["outcome"] == "started"
                assert req1["started"] == ["prices", "rolling_vol"]
                assert req1["requestId"]
                assert req1["params"] == {"as_of": "2026-03-01"}
                assert st["tracked"]["id"] == req1["requestId"]
                assert st["tracked"]["progress"]["completed"] == 2
                assert st["tracked"]["progress"]["total"] == 2
                assert st["tracked"]["nodes"] == {"prices": "succeeded", "rolling_vol": "succeeded"}

                # 2. With all outputs fresh, clicking the same Run button returns outcome="already_fresh".
                _click_iframe_button(page, "btn-run")
                st = _wait_view_state(page, b, lambda s: len(s["results"]) == 2)
                assert st["results"][1] == {
                    "outcome": "already_fresh",
                    "started": [],
                    "requestId": None,
                    "params": {"as_of": "2026-03-01"},
                }

                # 3. Explicit refresh of rolling_vol re-runs it and its upstream (prices) even when fresh, with no dialog;
                # a second click before it ends starts nothing more (vol would be 30).
                hold = root / "hold"
                hold.touch()
                try:
                    _click_iframe_button(page, "btn-refresh")
                    _click_iframe_button(page, "btn-refresh")
                    _wait_text(page, b, "Refreshing rolling_vol")
                    assert _dialog_text(page) is None
                    _wait_view_state(page, b, lambda s: len(s["results"]) == 4)  # both clicks answered
                finally:
                    hold.unlink()
                st = _wait_view_state(
                    page,
                    b,
                    lambda s: len(s["results"]) == 4
                    and s["tracked"] is not None
                    and s["tracked"]["status"] == "succeeded"
                    and s["vol"] == {"as_of": "2026-03-01", "vol": 20},
                )
                req2, again = sorted(st["results"][2:], key=lambda r: r["outcome"] != "started")
                assert again["outcome"] == "already_running"
                assert again["requestId"] is None
                assert st["tracked"]["id"] == req2["requestId"]
                assert req2["outcome"] == "started"
                assert req2["refresh"] is True
                assert req2["requestId"] and req2["requestId"] != req1["requestId"]
                assert st["tracked"]["progress"]["completed"] == 2
                assert st["tracked"]["progress"]["total"] == 2
            finally:
                page.close()
    finally:
        server.should_exit = True
        thread.join(10)


@pytest.mark.skipif(not UI.exists(), reason="the UI is not built (python scripts/dev.py ui-build)")
def test_a_project_that_asks_before_each_run_still_asks_for_a_views(chrome, tmp_path, monkeypatch):  # noqa: F811
    import httpx
    import uvicorn

    from exuvia import locks
    from exuvia.server import create_hub_app

    for name in ("EXUVIA_AUTH", "EXUVIA_BROWSER_AUTH", "EXUVIA_DB", "EXUVIA_API_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv(locks.ENV, json.dumps({"etl": {"source": "git: acme", "run_confirm": "Runs write the warehouse."}}))
    _make_project(tmp_path / "templates" / "vol")
    app = create_hub_app(tmp_path / "hub", tmp_path / "templates")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + PATIENCE
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.05)
        r = httpx.post(f"{base}/api/projects", json={"id": "etl", "template": "vol"}, timeout=PATIENCE)
        assert r.status_code == 200, r.text
        url = view_link(f"{base}/p/etl/", "board", {})
        assert url is not None
        with Browser(chrome) as b:
            page = render._Page(b, 1024, 720, 1)
            try:
                page.main = page.cmd("Page.navigate", {"url": url})["frameId"]
                _wait_view_state(page, b, lambda s: s["results"] == [])

                # Saying no starts nothing, and the view hears "declined".
                _click_iframe_button(page, "btn-refresh")
                assert "Runs write the warehouse." in _wait_dialog(page, b)
                _click_dialog_button(page, "Cancel")
                st = _wait_view_state(page, b, lambda s: len(s["results"]) == 1)
                assert st["results"][0]["outcome"] == "declined"
                assert httpx.get(f"{base}/p/etl/api/nodes/rolling_vol/runs").json() == []

                # Asking again is a new request; one yes is enough to start it.
                _click_iframe_button(page, "btn-refresh")
                _wait_dialog(page, b)
                _click_dialog_button(page, "Start run")
                st = _wait_view_state(
                    page, b, lambda s: s["tracked"] is not None and s["tracked"]["status"] == "succeeded"
                )
                assert [r["outcome"] for r in st["results"]] == ["declined", "started"]
            finally:
                page.close()
    finally:
        server.should_exit = True
        thread.join(10)


PROGRESS_VIEW_APP = """
import { useEffect, useState } from "react";
import { onRun, run, runStatus, useJson, useRun, useSession, type RunRequest } from "exuvia";

export default function App() {
  const { actions } = useSession();
  const data = useJson<{ files: number }>("ingest");
  const [requestId, setRequestId] = useState<string | null>(null);
  const tracked = useRun(requestId);
  const [events, setEvents] = useState<RunRequest[]>([]);

  useEffect(() => onRun((r) => setEvents((prev) => [...prev, r])), []);

  async function start() {
    const res = await run(["ingest"]);
    if (res.requestId) setRequestId(res.requestId);
  }

  const fromStatus = requestId ? runStatus(requestId) : null;
  return (
    <div style={{ padding: 16 }}>
      <button id="btn-run" disabled={!actions.run} onClick={start}>Run</button>
      <pre id="state">
        {JSON.stringify({
          requestId,
          tracked,
          fromStatus,
          eventCount: events.length,
          data: data.data ?? null,
        })}
      </pre>
    </div>
  );
}
"""


@pytest.mark.skipif(not UI.exists(), reason="the UI is not built (python scripts/dev.py ui-build)")
def test_view_and_workbench_node_progress_in_chrome(chrome, tmp_path, monkeypatch):  # noqa: F811
    import uvicorn

    from exuvia.server import create_app

    for name in ("EXUVIA_AUTH", "EXUVIA_BROWSER_AUTH", "EXUVIA_DB", "EXUVIA_API_TOKEN", "EXUVIA_EXECUTOR_URL"):
        monkeypatch.delenv(name, raising=False)
    root = tmp_path / "prog"
    (root / "nodes").mkdir(parents=True)
    gate_dir = tmp_path / "gates"
    gate_dir.mkdir()
    (root / "nodes" / "secret_raw.py").write_text(
        "import exuvia\n\n"
        "@exuvia.node()\n"
        "def secret_raw():\n"
        "    exuvia.progress(completed=10, total=20, unit='secrets', phase='Private upstream')\n"
        "    return {'raw': 1}\n",
        encoding="utf-8",
    )
    (root / "nodes" / "ingest.py").write_text(
        "import pathlib, time, exuvia\n\n"
        "@exuvia.node()\n"
        "def ingest(secret_raw):\n"
        "    exuvia.progress(completed=320, total=500, unit='files', phase='Parsing')\n"
        f"    g = pathlib.Path({str(gate_dir)!r})\n"
        "    (g / 'reached').write_text('1')\n"
        "    while not (g / 'release').exists():\n"
        "        time.sleep(0.05)\n"
        "    exuvia.progress(completed=500, total=500, unit='files', phase='Done')\n"
        "    return {'files': 500}\n",
        encoding="utf-8",
    )
    board = root / "views" / "board"
    board.mkdir(parents=True)
    # Only `ingest` is in reads; `secret_raw` is an undeclared upstream node.
    (board / "view.json").write_text(
        json.dumps({"title": "Ingest", "reads": ["ingest"], "actions": ["run"]}),
        encoding="utf-8",
    )
    (board / "App.tsx").write_text(PROGRESS_VIEW_APP.lstrip(), encoding="utf-8")

    app = create_app(root)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + PATIENCE
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.05)
        url = view_link(f"{base}/", "board", {})
        assert url is not None
        with Browser(chrome) as b:
            page = render._Page(b, 1024, 720, 1)
            wb = render._Page(b, 1280, 800, 1)
            try:
                page.main = page.cmd("Page.navigate", {"url": url})["frameId"]
                _wait_view_state(page, b, lambda s: s["requestId"] is None)

                _click_iframe_button(page, "btn-run")

                # Wait for intermediate progress before the node finishes.
                mid = _wait_view_state(
                    page,
                    b,
                    lambda s: s["tracked"] is not None
                    and s["tracked"]["status"] == "running"
                    and s["tracked"]["nodeProgress"].get("ingest", {}).get("completed") == 320,
                )
                assert mid["tracked"]["nodeProgress"]["ingest"]["total"] == 500
                assert mid["tracked"]["nodeProgress"]["ingest"]["unit"] == "files"
                assert mid["tracked"]["nodeProgress"]["ingest"]["phase"] == "Parsing"
                assert "secret_raw" not in mid["tracked"]["nodeProgress"]
                assert "secret_raw" not in mid["tracked"]["nodes"]
                assert mid["fromStatus"]["nodeProgress"]["ingest"]["completed"] == 320

                # Open the workbench while the node is paused at 320/500 and verify progress renders there too.
                wb.main = wb.cmd("Page.navigate", {"url": f"{base}/"})["frameId"]
                wb_deadline = time.monotonic() + PATIENCE
                while "Parsing · 320 / 500 files" not in (shown := wb.eval("document.body?.innerText ?? ''")):
                    assert time.monotonic() < wb_deadline, f"the workbench shows {shown[:600]!r}"
                    b.pump(0.15)

                # Release the gate and confirm completion clears nodeProgress and loads output.
                (gate_dir / "release").write_text("go")
                done = _wait_view_state(
                    page,
                    b,
                    lambda s: s["tracked"] is not None
                    and s["tracked"]["status"] == "succeeded"
                    and s["data"] == {"files": 500},
                )
                assert done["tracked"]["nodeProgress"] == {}
                assert done["tracked"]["progress"]["completed"] == 2
                assert done["tracked"]["progress"]["total"] == 2
            finally:
                wb.close()
                page.close()
    finally:
        server.should_exit = True
        thread.join(10)

