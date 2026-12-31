"""Pictures for emails drawn by a real headless Chrome over CDP
(exuvia/render.py): a chart by the Vega the views use, a view drawn whole
once it says it rendered, one that failed or was turned away not drawn.

Needs a Chrome or Chromium binary, named by EXUVIA_TEST_CHROME (CI uses the
runner's google-chrome), and the chart script the UI build writes
(exuvia/static/chart/chart.js); skipped without them."""

import contextlib
import http.server
import re
import struct
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import pandas as pd
import pytest

from exuvia import mail, render
from tests.test_mail import relay  # noqa: F401 - the fixture

CHART_JS = Path(__file__).parent.parent / "exuvia" / "static" / "chart" / "chart.js"

PAGE = """<!doctype html><meta charset="utf-8">
<style>body{margin:0} iframe{border:0;width:100%;height:100vh;display:block}</style>
<div data-view-phase="loading">
  <iframe sandbox="allow-scripts" srcdoc="<body style='margin:0'><div style='height:1500px;background:linear-gradient(#fff,#ddd)'>view</div></body>"></iframe>
  <div data-view-tools style="position:fixed;right:0;bottom:0;width:80px;height:80px;background:red"></div>
</div>
<script>setTimeout(() => document.querySelector('[data-view-phase]').setAttribute('data-view-phase', PHASE), 300)</script>
"""
# A view of one line of text, in a frame as tall as the window.
SHORT = """<!doctype html><meta charset="utf-8">
<style>body{margin:0} iframe{border:0;width:100%;height:100vh;display:block}</style>
<div data-view-phase="rendered">
  <iframe sandbox="allow-scripts" srcdoc="<!doctype html><body style='margin:0'><p style='margin:16px'>hi</p></body>"></iframe>
</div>
"""
# A view whose frame's body is BODY.
FRAME = """<!doctype html><meta charset="utf-8">
<style>body{margin:0} iframe{border:0;width:100%;height:100vh;display:block}</style>
<div data-view-phase="rendered">
  <iframe sandbox="allow-scripts" srcdoc="<!doctype html><body style='margin:0'>BODY</body>"></iframe>
</div>
"""
LINE = "<p style='margin:16px'>hi</p>"
# Out of the flow, which the root's box leaves out (#429): a box placed 300 px down.
PLACED = {
    "/empty": "",  # a view that drew nothing
    "/absolute": LINE + "<div style='position:absolute;top:300px;left:0;width:50px;height:200px;background:red'></div>",
    "/fixed": LINE + "<div style='position:fixed;top:300px;left:0;width:50px;height:200px;background:red'></div>",
    # A bar at the window's foot stays one: the picture is as tall as the line.
    "/bar": LINE + "<div style='position:fixed;bottom:0;left:0;right:0;height:30px;background:red'></div>",
    # What a box around it clips, and what is hidden, take no room.
    "/clipped": LINE + "<div style='position:relative;overflow:hidden;height:20px'>"
                       "<div style='position:absolute;top:300px;width:50px;height:200px'></div></div>"
                       "<div style='position:absolute;top:900px;width:50px;height:200px;visibility:hidden'></div>",
}
# A view whose colors follow the color mode, as the workbench's theme does.
SCHEME = """<!doctype html><meta charset="utf-8">
<style>body{margin:0;background:#ffffff} @media (prefers-color-scheme: dark){body{background:#000000}}</style>
<div data-view-phase="rendered" style="height:2000px"></div>
"""

# Runs Chrome until this process closes the pipe to it, which its end does too, however it ends (a run
# interrupted or killed, pytest-timeout's thread method): then Chrome is closed and its profile removed.
KEEPER = """
import os, shutil, signal, subprocess, sys, threading, time
profile, *cmd = sys.argv[1:]
chrome = subprocess.Popen(cmd, stdin=subprocess.DEVNULL)
signal.signal(signal.SIGINT, signal.SIG_IGN)  # Ctrl-C ends the run, which closes the pipe
def close():
    os.read(0, 1)
    if os.name == "nt":  # with its helpers: some outlive it by minutes there, and hold the profile
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(chrome.pid)], capture_output=True)
    chrome.kill()
threading.Thread(target=close, daemon=True).start()
chrome.wait()
for _ in range(120):  # a process on its way out still holds its files
    shutil.rmtree(profile, ignore_errors=True)
    if not os.path.exists(profile):
        break
    time.sleep(1)
"""


# Seconds to wait for the server or the browser: only a guard against one that stopped answering. A loaded
# machine (4 CPUs, 8 busy processes) took over 30 s to open the hub's home page.
PATIENCE = 120
# Seconds a browser has to open its DevTools, and then for each step of loading a page of one word: a guard against
# one that never does, said once instead of by each test's own wait running out (#767).
START = 30
# A new profile gets the extensions the machine installs for everyone, and Chrome's own: processes started beside the
# test's page, which some Chromes on a loaded Windows machine then waited over a minute for.
NO_EXTENSIONS = ("--disable-extensions", "--disable-component-extensions-with-background-pages")


class Browser(render._Browser):
    """render.py's, with ``patience`` seconds to connect and for each answer."""

    patience: float = PATIENCE

    def __init__(self, url):
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(render, "CONNECT_TIMEOUT", self.patience)
            super().__init__(url)

    def send(self, method, params=None, session=None, timeout=0.0):
        return super().send(method, params, session, max(timeout, self.patience))


def loads_a_page(url: str, patience: float) -> None:
    class Starting(Browser):
        pass

    Starting.patience = patience
    with Starting(url) as b:
        page = render._Page(b, 400, 300, 1)  # gone with the connection
        page.cmd("Page.navigate", {"url": "data:text/html,<body>check</body>"})
        deadline = time.monotonic() + patience
        while (text := page.eval("document.body?.innerText")) != "check":
            assert time.monotonic() < deadline, f"it shows {text!r}, not the page's one word"
            time.sleep(0.02)


@contextlib.contextmanager
def running(cmd: list[str], start: float = START, load: float = START):
    """The browser ``cmd`` starts, headless, with its DevTools on a free port:
    their http:// address. One that does not start, or can't load a page of
    one word, fails here and says which."""
    profile = tempfile.mkdtemp(prefix="exuvia-chrome-")
    proc = subprocess.Popen(
        [sys.executable, "-c", KEEPER, profile,
         *cmd, "--headless", "--no-sandbox", "--disable-gpu", *NO_EXTENSIONS, "--remote-debugging-port=0",
         f"--user-data-dir={profile}", "about:blank"],
        stdin=subprocess.PIPE, stderr=subprocess.PIPE, text=True, errors="replace",
    )
    assert proc.stdin is not None and proc.stderr is not None
    stderr, port, said, known = proc.stderr, [], [], threading.Event()

    def read() -> None:  # to its end: its pipe must not fill up
        for line in stderr:
            if port:
                continue
            said.append(line)
            if m := re.search(r"DevTools listening on ws://[^:]+:(\d+)/", line):
                port.append(m.group(1))
                known.set()
        known.set()

    threading.Thread(target=read, daemon=True).start()
    try:
        if not known.wait(start):
            pytest.fail(f"the browser {cmd[0]} did not open its DevTools in {start:g} s; it said: {''.join(said)[-2000:]!r}")
        if not port:
            pytest.fail(f"the browser {cmd[0]} ended without opening its DevTools; it said: {''.join(said)[-2000:]!r}")
        url = f"http://127.0.0.1:{port[0]}"
        try:
            loads_a_page(url, load)
        except Exception as e:  # noqa: BLE001 - whatever stopped it, the browser is what does not work
            pytest.fail(f"the browser {cmd[0]} started but can't load a page of one word: {type(e).__name__}: {e}")
        yield url
    finally:
        proc.stdin.close()
        with contextlib.suppress(subprocess.TimeoutExpired):  # Windows can take minutes to end a Chrome: left to the keeper
            proc.wait(10)


@pytest.fixture(scope="session")
def chrome(_shared_chrome):
    """A headless Chrome with its DevTools on a free port, as EXUVIA_RENDER_URL."""
    return _shared_chrome


@pytest.mark.parametrize(("does", "waits", "message"), [
    ("sys.exit('no usable sandbox')", {}, "ended without opening its DevTools; it said: 'no usable sandbox"),
    ("time.sleep(600)", {"start": 1}, "did not open its DevTools in 1 s"),
    # DevTools that take the connection and never answer.
    ("s = socket.create_server(('127.0.0.1', 0)); "
     "print(f'DevTools listening on ws://127.0.0.1:{s.getsockname()[1]}/x', file=sys.stderr, flush=True); time.sleep(600)",
     {"load": 1}, "started but can't load a page of one word: ReadTimeout"),
])
def test_a_browser_that_does_not_work_is_named(does, waits, message):
    """In words, not by a test's own wait running out (#767)."""
    with pytest.raises(pytest.fail.Exception, match=re.escape(message)):
        with running([sys.executable, "-c", f"import socket, sys, time; {does}"], **waits):
            pass


def test_ci_gives_a_browser_to_every_test_that_drives_one():
    """One left out of ci.yml's or platform-tests.yml's step is only skipped there, and nobody sees it."""
    workflows = Path(__file__).parents[1] / ".github" / "workflows"
    drive = {p.name for p in Path(__file__).parent.glob("test_*.py")
             if re.search(r"^def \w+\((?:.*, )?(?:chrome|browser)\b", p.read_text(encoding="utf-8"), re.M)}
    assert {"test_render.py", "test_view_publish.py"} <= drive
    for filename, marker in (
        ("ci.yml", "EXUVIA_TEST_CHROME: google-chrome"),
        ("platform-tests.yml", "EXUVIA_TEST_CHROME: ${{ matrix.platform.chrome }}"),
    ):
        text = (workflows / filename).read_text(encoding="utf-8")
        step = text.partition(marker)[2].partition("- name:")[0]
        assert drive == set(re.findall(r"tests/(test_\w+\.py)", step)), filename


@pytest.fixture
def browser(chrome, monkeypatch):
    monkeypatch.setenv("EXUVIA_RENDER_URL", chrome)
    return chrome


@pytest.fixture(scope="module")
def site():
    asked: list[dict] = []

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            asked.append({**self.headers, "path": self.path})
            phase = "'rendered'" if self.path.startswith("/fine") else "'runtime'"
            out = (SCHEME if self.path.startswith("/scheme") else SHORT if self.path.startswith("/short")
                   else FRAME.replace("BODY", PLACED[self.path]) if self.path in PLACED
                   else PAGE.replace("PHASE", phase)).encode()
            if self.path.endswith("/chatty"):  # a page that never stops logging
                out += b"<script>setInterval(() => console.log('tick'), 100)</script>"
            if self.path.endswith("/elsewhere"):  # the same page, with a picture from another origin
                port = self.server.server_address[1]
                out += f'<img src="http://localhost:{port}/picture">'.encode()
            self.send_response(401 if self.path.startswith("/locked") else 200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(out)))
            with contextlib.suppress(BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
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


@pytest.mark.skipif(not CHART_JS.exists(), reason="the chart script is not built (cd ui && bun run build)")
def test_a_chart_is_drawn_by_vega(browser):
    desks = pd.DataFrame({"desk": ["Rates", "FX", "Credit"], "pnl": [12.5, -3.0, 7.25]})
    spec = mail.chart_spec(desks, {"mark": "bar", "encoding": {
        "x": {"field": "desk", "type": "nominal"}, "y": {"field": "pnl", "type": "quantitative"}}}, height=200)
    w, h = size(render.render_chart(spec))
    assert w == 2 * mail.CONTENT_WIDTH and 380 <= h <= 520  # twice over, the plot and its axes


@pytest.mark.skipif(not CHART_JS.exists(), reason="the chart script is not built (cd ui && bun run build)")
def test_a_chart_loads_nothing_its_spec_names(browser, site):
    # The renderer runs beside the server: a spec's data.url is not fetched from there.
    base, asked = site
    desks = pd.DataFrame({"desk": ["Rates", "FX"], "pnl": [12.5, -3.0]})
    spec = mail.chart_spec(desks, {"layer": [
        {"mark": "bar", "encoding": {"x": {"field": "desk", "type": "nominal"}, "y": {"field": "pnl", "type": "quantitative"}}},
        {"data": {"url": f"{base}/rows.json"}, "mark": "point", "encoding": {"x": {"field": "desk", "type": "nominal"}}},
    ]}, height=200)
    w, _ = size(render.render_chart(spec))
    assert w == 2 * mail.CONTENT_WIDTH
    assert not [a for a in asked if a["path"] == "/rows.json"]


def test_a_view_is_drawn_whole_once_it_rendered(browser, site):
    base, asked = site
    png = render.render_view(f"{base}/fine", {"X-Exuvia-Link": "exs_x"}, 592)
    assert size(png) == (2 * 592, 2 * 1500)  # as tall as the view inside its frame
    assert asked[-1]["X-Exuvia-Link"] == "exs_x"  # the page opened with the headers it was given
    assert size(render.render_view(f"{base}/fine", {}, 400, max_height=600)) == (800, 1200)


def test_a_short_view_is_drawn_as_tall_as_it_is(browser, site):
    """Not the window's height: one line of text is a picture of one line
    (its margins included)."""
    base, _ = site
    w, h = size(render.render_view(f"{base}/short", {}, 400, scale=1))
    assert w == 400 and 40 <= h <= 60


def test_what_is_out_of_the_flow_counts_toward_the_height(browser, site):
    """An absolute or fixed box is in the picture (#429), not cut off below
    the line of text; a bar fixed to the window's foot, a clipped box and a
    hidden one don't make it taller."""
    base, _ = site
    for path in ("/absolute", "/fixed"):
        assert size(render.render_view(f"{base}{path}", {}, 400, scale=1)) == (400, 500), path
    w, h = size(render.render_view(f"{base}/bar", {}, 400, scale=1))
    assert w == 400 and 40 <= h <= 60
    w, h = size(render.render_view(f"{base}/clipped", {}, 400, scale=1))
    assert w == 400 and 60 <= h <= 80  # the line and the 20 px box that clips


def test_a_view_that_drew_nothing_has_no_picture(browser, site):
    """Not a blank picture as tall as the window (#429): the email says why it has none."""
    base, _ = site
    with pytest.raises(RuntimeError, match="the view drew nothing"):
        render.render_view(f"{base}/empty", {}, 592)
    # One screen of a set height is still that screen.
    assert size(render.render_view(f"{base}/empty", {}, 390, height=300, scale=1)) == (390, 300)


def test_the_headers_go_to_this_server_only(browser, site):
    """What lets the browser in (an API token, a share link) is sent with
    requests to the page's own origin, not to anywhere its code points the
    browser at (here a picture from another origin: localhost, not 127.0.0.1)."""
    base, asked = site
    render.render_view(f"{base}/fine/elsewhere", {"Authorization": "Bearer secret"}, 400, height=300, scale=1)
    [page] = [a for a in asked if a["path"] == "/fine/elsewhere"]
    assert page["Authorization"] == "Bearer secret"
    [picture] = [a for a in asked if a["path"] == "/picture"]
    assert "Authorization" not in picture


def test_a_page_that_keeps_logging_still_settles(browser, site):
    """Settled means no request in flight for a moment, whatever else the page
    does meanwhile (here, a console line every 100 ms)."""

    base, _ = site
    started = time.monotonic()
    render.render_view(f"{base}/fine/chatty", {}, 400, scale=1)
    assert time.monotonic() - started < 10


def first_pixel(png: bytes) -> tuple[int, int, int]:
    """The top-left pixel: on the first row every PNG filter leaves it as stored."""
    import zlib

    data, at = b"", 8
    while at < len(png):
        n = struct.unpack(">I", png[at:at + 4])[0]
        if png[at + 4:at + 8] == b"IDAT":
            data += png[at + 8:at + 8 + n]
        at += 12 + n
    row = zlib.decompress(data)
    return row[1], row[2], row[3]


def test_a_screen_of_a_view_in_either_color_mode(browser, site):
    """screenshot_view's picture: one screen of a given height, light or dark."""
    base, _ = site
    light = render.render_view(f"{base}/scheme", {}, 390, height=700, scale=1)
    assert size(light) == (390, 700)  # the first screen only, at one pixel per CSS pixel
    assert first_pixel(light) == (255, 255, 255)
    dark = render.render_view(f"{base}/scheme", {}, 390, height=700, dark=True, scale=1)
    assert first_pixel(dark) == (0, 0, 0)


def test_a_view_that_failed_or_was_turned_away_is_not_drawn(browser, site):
    base, _ = site
    with pytest.raises(RuntimeError, match=r"did not render \(runtime error\)"):
        render.render_view(f"{base}/fail", {}, 592)
    with pytest.raises(RuntimeError, match="the page answered 401: the browser was not let in .*EXUVIA_API_TOKEN"):
        render.render_view(f"{base}/locked", {}, 592)


UI = Path(__file__).parent.parent / "exuvia" / "static" / "index.html"
SIGNED_IN = r'''
import exuvia

@exuvia.node(params=["as_of"])
def report(level):
    exuvia.email("desk@example.com", "With a picture", "# Today", view="board", picture=True)
    return level
'''


@pytest.mark.skipif(not UI.exists(), reason="the UI is not built (python scripts/dev.py ui-build)")
def test_a_picture_behind_a_sign_in_proxy_without_a_token(browser, tmp_path, monkeypatch, relay):  # noqa: F811
    """#376: a single project behind a sign-in proxy (EXUVIA_AUTH=headers),
    with no API token, lets the browser in with a pass of its own for the
    picture, and the pass is nowhere in the run's log or the email."""
    import socket

    import httpx
    import uvicorn

    from exuvia.server import create_app
    from tests.test_node_email import parts, project

    for name in ("EXUVIA_API_TOKEN", "EXUVIA_BROWSER_AUTH", "EXUVIA_AUTH_USER_HEADER", "EXUVIA_AUTH_EMAIL_HEADER",
                 "EXUVIA_AUTH_TRUSTED_PROXIES", "EXUVIA_DB", "EXUVIA_MAIL_DOMAINS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("EXUVIA_AUTH", "headers")
    root = project(tmp_path / "p")
    (root / "nodes" / "report.py").write_text(SIGNED_IN.lstrip(), encoding="utf-8")
    (root / "views" / "board" / "App.tsx").write_text(
        "export default function App() { return <p style={{margin: 16}}>Level board</p>; }\n", encoding="utf-8")
    sock = socket.create_server(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    monkeypatch.setenv("EXUVIA_RENDER_SOURCE_URL", base)
    app = create_app(root)
    passes: list[tuple] = []
    access = mail.render_access
    monkeypatch.setattr(mail, "render_access", lambda ws: passes.append(made := access(ws)) or made)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 30
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.05)
        alice = {"X-Forwarded-User": "alice", "X-Forwarded-Email": "alice@example.com"}
        r = httpx.post(f"{base}/api/nodes/report/run", json={"wait": 120}, headers=alice, timeout=150)
        assert r.status_code == 200, r.text
        [m] = relay.take()
        _, html, _ = parts(m["msg"])
        [png] = [p.get_content() for p in m["msg"].walk() if p.get_content_type() == "image/png"]
        w, h = size(png)
        assert w == 2 * mail.CONTENT_WIDTH and 40 <= h <= 200  # one line of text, at twice the resolution
        assert 'alt="Desk board"' in html
        [(made, done)] = passes
        token = made["X-Exuvia-Render"]
        run = httpx.get(f"{base}/api/runs", headers=alice).json()[0]
        log = httpx.get(f"{base}/api/runs/{run['id']}", headers=alice).json().get("log") or ""
        assert "no picture" not in log and token not in log and token not in m["msg"].as_string()
        # Revoked once the picture was taken.
        assert httpx.get(f"{base}/api/project", headers=made).status_code == 401
    finally:
        server.should_exit = True
        thread.join(10)
        sock.close()


@pytest.mark.skipif(not UI.exists(), reason="the UI is not built (python scripts/dev.py ui-build)")
def test_a_picture_with_an_api_token_takes_a_pass_not_the_token(browser, tmp_path, monkeypatch, relay):  # noqa: F811
    """A single project with EXUVIA_API_TOKEN lets the browser in with a
    pass of its own, not the token (the view's code runs in that browser):
    a view that reads its data with useTable and useQuery is drawn, and
    neither the token nor the pass is in the run's log or the email."""
    import asyncio
    import socket

    import httpx
    import uvicorn

    from exuvia.server import create_app
    from tests.test_node_email import parts, project

    for name in ("EXUVIA_AUTH", "EXUVIA_BROWSER_AUTH", "EXUVIA_DB", "EXUVIA_MAIL_DOMAINS"):
        monkeypatch.delenv(name, raising=False)
    secret = "s3cret-operator-token"
    monkeypatch.setenv("EXUVIA_API_TOKEN", secret)
    root = project(tmp_path / "p")
    (root / "nodes" / "report.py").write_text(SIGNED_IN.lstrip(), encoding="utf-8")
    # Drawn only once both reads answered: 7 * 20 pixels tall (level.txt says 7).
    (root / "views" / "board" / "App.tsx").write_text(
        'import { useTable, useQuery, rows } from "exuvia";\n'
        "export default function App() {\n"
        '  const t = useTable("level"); const q = useQuery("select v from level");\n'
        "  if (t.error || q.error) return <p>failed</p>;\n"
        "  if (!t.data || !q.data) return null;\n"
        "  const v = Number(rows(t.data)[0].v) + Number(rows(q.data)[0].v);\n"
        "  return <div style={{height: v * 10, background: 'black'}} />;\n"
        "}\n", encoding="utf-8")
    sock = socket.create_server(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    monkeypatch.setenv("EXUVIA_RENDER_SOURCE_URL", base)
    app = create_app(root)
    passes: list[tuple] = []
    access = mail.render_access
    monkeypatch.setattr(mail, "render_access", lambda ws: passes.append(made := access(ws)) or made)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 30
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.05)
        operator = {"Authorization": f"Bearer {secret}"}
        # A scheduled run (the operator has no address for a manual run's test email), on the server's loop.
        ws = app.state.ws
        done_run = asyncio.run_coroutine_threadsafe(
            ws.run(["level", "report"], force={"level", "report"}, trigger="schedule"), ws.bus._loop).result(150)
        assert done_run["report"]["status"] == "success", done_run
        run = httpx.get(f"{base}/api/runs", headers=operator).json()[0]
        log = httpx.get(f"{base}/api/runs/{run['id']}", headers=operator).json().get("log") or ""
        sent = relay.take()
        assert len(sent) == 1, log
        [m] = sent
        _, html, _ = parts(m["msg"])
        assert "no picture" not in log, log  # first: it says why there is none (#672)
        [png] = [p.get_content() for p in m["msg"].walk() if p.get_content_type() == "image/png"]
        w, h = size(png)
        assert w == 2 * mail.CONTENT_WIDTH and h >= 2 * 140  # both reads answered
        assert 'alt="Desk board"' in html
        [(made, done)] = passes
        assert list(made) == ["X-Exuvia-Render"]
        token = made["X-Exuvia-Render"]
        email = m["msg"].as_string()
        for secret_text in (secret, token):
            assert secret_text not in log and secret_text not in email
        # Revoked once the picture was taken.
        assert httpx.get(f"{base}/api/project", headers=made).status_code == 401
    finally:
        server.should_exit = True
        thread.join(10)
        sock.close()


# Views of a project whose `level` is one row, v = 7. BOX: 280 px tall, drawn from what was read.
BOX = "<div style={{height: Number(rows(DATA)[0].v) * 40, background: 'black'}} />"
READING = {
    # Reads twice and draws nothing until both answered.
    "blank": 'const t = useTable("level"); const q = useQuery("select v from level");\n'
             "  return t.data && q.data ? " + BOX.replace("DATA", "q.data") + " : null;",
    # Says that it is loading: a picture of that raises nothing.
    "loading": 'const t = useTable("level");\n'
               "  return t.data ? " + BOX.replace("DATA", "t.data") + " : <p>Loading</p>;",
    # A second read, asked for by what the first one draws.
    "chained": 'const t = useTable("level");\n  return t.data ? <Then /> : <p>Loading</p>;',
    # Draws nothing, and reads nothing, until a second after it rendered.
    "late": "const [on, setOn] = useState(false);\n"
            "  useEffect(() => { setTimeout(() => setOn(true), 1000); }, []);\n  return on ? <Then /> : null;",
    # Asks for the same thing for ever, faster than the page goes quiet, and once a frame for its cached table.
    "polling": "const [n, setN] = useState(0); const [t, setT] = useState<Table | null>(null);\n"
               '  useEffect(() => { table("level").then((x) => { setT(x); setTimeout(() => setN(n + 1), 16); }); }, [n]);\n'
               "  return t ? " + BOX.replace("DATA", "t") + " : null;",
    # Never the same question twice, so none can be told from one the view waits for.
    "restless": "const [n, setN] = useState(0); const [t, setT] = useState<Table | null>(null);\n"
                "  useEffect(() => { doc(`none-${n}`).catch(() => setTimeout(() => setN(n + 1), 16)); }, [n]);\n"
                '  useEffect(() => { table("level").then(setT); }, []);\n'
                "  return t ? " + BOX.replace("DATA", "t") + " : null;",
    "plain": "return <div style={{height: 280}}>plain</div>;",
    "nothing": "return null;",
}
APP = """import { useEffect, useState } from "react";
import { doc, rows, table, useQuery, useTable, type Table } from "exuvia";
function Then() {
  const q = useQuery("select v from level");
  return q.data ? """ + BOX.replace("DATA", "q.data") + """ : <p>Loading</p>;
}
export default function App() {
  %s
}
"""
# Holds the page back around each read of a view, by HOLD ms: before its
# request leaves, after its answer is in, or both, as a page short of CPU does.
# No request is in flight meanwhile.
HELD = """(() => {
  const real = window.fetch, HOLD = %d, WHEN = %r;
  const wait = () => new Promise((r) => setTimeout(r, HOLD));
  window.fetch = async (...a) => {
    if (!/\\/views\\/[^/]+\\/(data|query)/.test(String(a[0]?.url ?? a[0]))) return real(...a);
    if (WHEN !== "after") await wait();
    const r = await real(...a);
    const body = await r.arrayBuffer();
    if (WHEN !== "before") await wait();
    return new Response(body, { status: r.status, headers: r.headers });
  };
})()"""


@pytest.fixture(scope="module")
def reading(tmp_path_factory):
    """A server with the views of READING: ``(shot, answer)``. ``shot(view)``
    is the size of its picture, in CSS pixels, and how long it took; while
    ``answer`` is not set, a view's reads are not answered."""
    import asyncio
    import json
    import socket

    import httpx
    import uvicorn

    from exuvia.server import create_app
    from tests.test_node_email import project

    names = ("EXUVIA_AUTH", "EXUVIA_API_TOKEN", "EXUVIA_BROWSER_AUTH", "EXUVIA_DB", "EXUVIA_PUBLIC_URL")
    with pytest.MonkeyPatch.context() as mp:
        for name in names:
            mp.delenv(name, raising=False)
        root = project(tmp_path_factory.mktemp("reading") / "p")
        for name, body in READING.items():
            folder = root / "views" / name
            folder.mkdir()
            (folder / "view.json").write_text(json.dumps({"title": name, "reads": ["level"]}), encoding="utf-8")
            (folder / "App.tsx").write_text(APP % body, encoding="utf-8")
        app = create_app(root)
        answer = threading.Event()
        answer.set()

        async def served(scope, receive, send):
            if scope["type"] == "http" and re.search(r"/views/[^/]+/(data|query)", scope["path"]):
                while not answer.is_set():
                    await asyncio.sleep(0.01)
            await app(scope, receive, send)

        sock = socket.create_server(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        base = f"http://127.0.0.1:{port}"
        server = uvicorn.Server(uvicorn.Config(served, host="127.0.0.1", port=port, log_level="warning"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 30
            while not server.started and time.monotonic() < deadline:
                time.sleep(0.05)
            r = httpx.post(f"{base}/api/nodes/level/run", json={"wait": 120}, timeout=150)
            assert r.status_code == 200, r.text

            def shot(view: str, **kw) -> tuple[tuple[int, int], float]:
                began = time.monotonic()
                png = render.render_view(mail.view_link(f"{base}/", view, {}), {}, 400, scale=1, **kw)
                return size(png), time.monotonic() - began

            yield shot, answer
        finally:
            server.should_exit = True
            thread.join(10)
            sock.close()


@pytest.fixture
def held(monkeypatch):
    """``held(ms, when)``: every page the renderer opens from then on runs HELD."""
    opened = render._Page.__init__

    def hold(ms: int, when: str) -> None:
        def init(self, *a, **kw):
            opened(self, *a, **kw)
            self.cmd("Page.addScriptToEvaluateOnNewDocument", {"source": HELD % (ms, when)})

        monkeypatch.setattr(render._Page, "__init__", init)

    return hold


built = pytest.mark.skipif(not UI.exists(), reason="the UI is not built (python scripts/dev.py ui-build)")


@built
@pytest.mark.parametrize("view", ["blank", "loading", "chained"])
@pytest.mark.parametrize("when", ["before", "after"])
def test_a_picture_waits_for_what_the_view_reads(browser, reading, held, view, when):
    """#672: a page slow to ask, or slow to hand the answer to the view and
    draw it, has no request in flight meanwhile, for longer than SETTLE. The
    picture is of the data all the same: not refused as empty, nor of the
    view's loading state."""
    shot, _ = reading
    held(int(render.SETTLE * 1000) + 300, when)
    assert shot(view)[0] == (400, 280)


@built
def test_a_view_has_its_time_to_draw_a_late_answer(browser, reading, held, monkeypatch):
    """#672: an answer that lands when the page has asked for nothing new for
    a while, and is drawn a moment later."""
    shot, answer = reading
    held(400, "after")
    settle = render._Page.settle
    timers = []

    def settling(self, *a):
        if not timers:  # the page is looked at every SETTLE seconds at most: land just before the second time
            timers.append(threading.Timer(2 * render.SETTLE - 0.15, answer.set))
            timers[0].start()
        settle(self, *a)

    monkeypatch.setattr(render._Page, "settle", settling)
    answer.clear()
    try:
        assert shot("blank")[0] == (400, 280)
    finally:
        answer.set()


@built
def test_a_view_that_starts_late_is_drawn(browser, reading):
    shot, _ = reading
    assert shot("late")[0] == (400, 280)
    assert shot("late", height=300)[0] == (400, 300)


@built
@pytest.mark.parametrize("view", ["polling", "restless"])
def test_a_view_that_never_stops_asking_gets_its_picture(browser, reading, view):
    shot, _ = reading
    took = shot(view)
    assert took[0] == (400, 280)
    assert took[1] < render.CALM + 8  # not PAGE_TIMEOUT


@built
def test_a_view_that_draws_nothing_is_refused_soon(browser, reading):
    shot, _ = reading
    began = time.monotonic()
    with pytest.raises(RuntimeError, match="the view drew nothing"):
        shot("nothing")
    assert time.monotonic() - began < render.EMPTY_WAIT + 8  # not PAGE_TIMEOUT


def test_the_browser_address_forms():
    assert render._endpoint("ws://browserless:3000?token=t") == ("ws://browserless:3000?token=t", None)
    with pytest.raises(ValueError, match="ws://, wss://, http:// or https://"):
        render._endpoint("chrome:9222")


@pytest.fixture
def tls(tmp_path, monkeypatch):
    """A server's TLS, with a certificate this process trusts, for 127.0.0.1."""
    import datetime
    import ipaddress
    import ssl

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "127.0.0.1")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
        .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(hours=1))
        .not_valid_after(now + datetime.timedelta(hours=1))
        .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), True)
        .sign(key, hashes.SHA256())
    )
    pem = tmp_path / "cert.pem"
    pem.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_pem = tmp_path / "key.pem"
    key_pem.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                          serialization.NoEncryption()))
    monkeypatch.setenv("SSL_CERT_FILE", str(pem))  # httpx and the WebSocket's TLS trust it
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(pem, key_pem)
    return context


def test_a_browser_that_never_answers_over_tls_does_not_hold_the_render(tls, monkeypatch):
    """Many at once: a reader that outlives its connection would take the
    bytes of another one, which then ends in some other error."""
    import socket

    monkeypatch.setattr(render, "CONNECT_TIMEOUT", 0.5)
    listener = socket.create_server(("127.0.0.1", 0), backlog=64)
    held, ended = [], []

    def serve():
        with contextlib.suppress(OSError):  # closed, at the end
            while True:
                raw = listener.accept()[0]
                threading.Thread(target=answer_tls_only, args=(raw,), daemon=True).start()

    def answer_tls_only(raw):
        with contextlib.suppress(OSError):  # gave up before this was done
            held.append(tls.wrap_socket(raw, server_side=True))

    def ask():
        for _ in range(4):
            try:
                render._Browser(f"wss://127.0.0.1:{listener.getsockname()[1]}/devtools/browser/x")
            except Exception as e:  # noqa: BLE001 - which one it is, is the test
                ended.append(type(e).__name__)

    threading.Thread(target=serve, daemon=True).start()
    asking = [threading.Thread(target=ask, daemon=True) for _ in range(12)]
    for t in asking:
        t.start()
    for t in asking:
        t.join(30)
    assert ended == ["TimeoutError"] * 48
    for s in (*held, listener):
        s.close()


@pytest.fixture
def tls_proxy(chrome, tls):
    """A TLS proxy in front of Chrome's DevTools port, with a certificate
    this process trusts for its address only (not for localhost, as a
    remote one's is for its own name): ``https://127.0.0.1:<port>``."""
    import socket

    upstream = int(chrome.rsplit(":", 1)[1])
    listener = socket.create_server(("127.0.0.1", 0))
    stop = threading.Event()

    def pipe(a, b):
        try:
            while data := a.recv(65536):
                b.sendall(data)
        except OSError:
            pass
        finally:
            for s in (a, b):
                try:
                    s.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

    def serve():
        while not stop.is_set():
            try:
                raw, _ = listener.accept()
                client = tls.wrap_socket(raw, server_side=True)
            except OSError:
                continue
            back = socket.create_connection(("127.0.0.1", upstream))
            threading.Thread(target=pipe, args=(client, back), daemon=True).start()
            threading.Thread(target=pipe, args=(back, client), daemon=True).start()

    threading.Thread(target=serve, daemon=True).start()
    yield f"https://127.0.0.1:{listener.getsockname()[1]}"
    stop.set()
    listener.close()


def test_a_browser_behind_a_tls_proxy(tls_proxy, site, monkeypatch):
    """An https:// address: the proxy is asked by its own name, the one its
    certificate is for, and the WebSocket goes to it over TLS."""
    endpoint, addr = render._endpoint(tls_proxy)
    assert endpoint.startswith(f"wss://{tls_proxy.removeprefix('https://')}/devtools/browser/") and addr is None
    monkeypatch.setenv("EXUVIA_RENDER_URL", tls_proxy)
    base, _ = site
    assert size(render.render_view(f"{base}/scheme", {}, 390, height=300, scale=1)) == (390, 300)
