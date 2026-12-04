"""The renderer (exuvia/render.py) with a real headless Chromium: a chart drawn
by the Vega the views use, a view drawn whole once it says it rendered, and
one that failed turned away. Skipped where Playwright or its browser is not
installed (`uv sync --extra render && uv run playwright install
chromium-headless-shell`; EXUVIA_RENDER_CHROMIUM names another browser)."""

import http.server
import struct
import threading
from pathlib import Path

import pandas as pd
import pytest

pytest.importorskip("playwright")
if not (Path(__file__).parent.parent / "exuvia" / "static" / "chart" / "chart.js").exists():
    pytest.skip("the chart script is not built (cd ui && bun run build)", allow_module_level=True)

from fastapi.testclient import TestClient

from exuvia import mail, render

PAGE = """<!doctype html><meta charset="utf-8">
<style>body{margin:0} iframe{border:0;width:100%;height:100vh;display:block}</style>
<div data-view-phase="loading">
  <iframe srcdoc="<body style='margin:0'><div style='height:1500px;background:linear-gradient(#fff,#ddd)'>view</div></body>"></iframe>
  <div data-view-tools style="position:fixed;right:0;bottom:0;width:80px;height:80px;background:red"></div>
</div>
<script>setTimeout(() => document.querySelector('[data-view-phase]').setAttribute('data-view-phase', PHASE), 300)</script>
"""


@pytest.fixture(scope="module")
def client():
    try:
        with TestClient(render.app()) as c:
            yield c
    except Exception as e:  # noqa: BLE001 - no browser here
        pytest.skip(f"no headless Chromium: {type(e).__name__}: {str(e).splitlines()[0]}")


@pytest.fixture(scope="module")
def site():
    asked: list[dict] = []

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            asked.append(dict(self.headers))
            phase = "'rendered'" if self.path.startswith("/fine") else "'runtime'"
            out = PAGE.replace("PHASE", phase).encode()
            self.send_response(401 if self.path.startswith("/locked") else 200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

        def log_message(self, *a):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}", asked
    server.shutdown()


def size(png: bytes) -> tuple[int, int]:
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    return struct.unpack(">II", png[16:24])


def test_a_chart_is_drawn_by_vega(client):
    desks = pd.DataFrame({"desk": ["Rates", "FX", "Credit"], "pnl": [12.5, -3.0, 7.25]})
    spec = mail.chart_spec(desks, {"mark": "bar", "encoding": {
        "x": {"field": "desk", "type": "nominal"}, "y": {"field": "pnl", "type": "quantitative"}}}, height=200)
    r = client.post("/render/chart", json={"spec": spec})
    assert r.status_code == 200, r.text
    w, h = size(r.content)
    assert w == 2 * mail.CONTENT_WIDTH and 380 <= h <= 520  # twice over, the plot and its axes


def test_a_view_is_drawn_whole_once_it_rendered(client, site):
    base, asked = site
    r = client.post("/render/view", json={"url": f"{base}/fine", "headers": {"X-Exuvia-Link": "exl_x"}, "width": 592})
    assert r.status_code == 200, r.text
    assert size(r.content) == (2 * 592, 2 * 1500)  # as tall as the view inside its frame
    assert asked[-1]["X-Exuvia-Link"] == "exl_x"  # the page opened with the headers it was given
    capped = client.post("/render/view", json={"url": f"{base}/fine", "width": 400, "max_height": 600})
    assert size(capped.content) == (800, 1200)


def test_a_view_that_failed_is_not_drawn(client, site):
    base, _ = site
    r = client.post("/render/view", json={"url": f"{base}/fail", "width": 592})
    assert r.status_code == 422 and "did not render (runtime error)" in r.json()["detail"]
    locked = client.post("/render/view", json={"url": f"{base}/locked", "width": 592})
    assert locked.status_code == 422 and "the page answered 401" in locked.json()["detail"]


def test_the_renderer_wants_its_token(monkeypatch):
    monkeypatch.setenv("EXUVIA_RENDER_TOKEN", "s3cret")
    app = render.app()
    # No browser is started for this: the lifespan runs only in a with-block.
    c = TestClient(app)
    assert c.post("/render/chart", json={"spec": {}}).status_code == 401
