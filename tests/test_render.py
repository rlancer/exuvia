"""Pictures for emails drawn by a real headless Chrome over CDP
(exuvia/render.py): a chart by the Vega the views use, a view drawn whole
once it says it rendered, one that failed or was turned away not drawn.

Needs a Chrome or Chromium binary, named by EXUVIA_TEST_CHROME (CI uses the
runner's google-chrome), and the chart script the UI build writes
(exuvia/static/chart/chart.js); skipped without them."""

import http.server
import os
import re
import shutil
import struct
import subprocess
import tempfile
import threading
from pathlib import Path

import pandas as pd
import pytest

from exuvia import mail, render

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
# A view whose colors follow the color mode, as the workbench's theme does.
SCHEME = """<!doctype html><meta charset="utf-8">
<style>body{margin:0;background:#ffffff} @media (prefers-color-scheme: dark){body{background:#000000}}</style>
<div data-view-phase="rendered" style="height:2000px"></div>
"""


@pytest.fixture(scope="module")
def chrome():
    """A headless Chrome with its DevTools on a free port, as EXUVIA_RENDER_URL."""
    exe = os.environ.get("EXUVIA_TEST_CHROME", "")
    exe = shutil.which(exe) or exe if exe else ""
    if not exe or not Path(exe).exists():
        pytest.skip("no Chrome to drive: EXUVIA_TEST_CHROME names one")
    profile = tempfile.mkdtemp(prefix="exuvia-chrome-")
    proc = subprocess.Popen(
        [exe, "--headless", "--no-sandbox", "--disable-gpu", "--remote-debugging-port=0", f"--user-data-dir={profile}",
         "about:blank"],
        stderr=subprocess.PIPE, text=True,
    )
    port = None
    assert proc.stderr is not None
    for line in proc.stderr:
        m = re.search(r"DevTools listening on ws://[^:]+:(\d+)/", line)
        if m:
            port = m.group(1)
            break
    if port is None:
        proc.kill()
        pytest.skip(f"{exe} did not open its DevTools")
    threading.Thread(target=proc.stderr.read, daemon=True).start()  # keep its pipe drained
    yield f"http://127.0.0.1:{port}"
    proc.kill()
    proc.wait()
    shutil.rmtree(profile, ignore_errors=True)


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
                   else PAGE.replace("PHASE", phase)).encode()
            if self.path.endswith("/chatty"):  # a page that never stops logging
                out += b"<script>setInterval(() => console.log('tick'), 100)</script>"
            if self.path.endswith("/elsewhere"):  # the same page, with a picture from another origin
                port = self.server.server_address[1]
                out += f'<img src="http://localhost:{port}/picture">'.encode()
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
    import time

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


def test_the_browser_address_forms():
    assert render._endpoint("ws://browserless:3000?token=t") == ("ws://browserless:3000?token=t", None)
    with pytest.raises(ValueError, match="ws://, wss://, http:// or https://"):
        render._endpoint("chrome:9222")


@pytest.fixture
def tls_proxy(chrome, tmp_path, monkeypatch):
    """A TLS proxy in front of Chrome's DevTools port, with a certificate
    this process trusts for its address only (not for localhost, as a
    remote one's is for its own name): ``https://127.0.0.1:<port>``."""
    import datetime
    import ipaddress
    import socket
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
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(pem, key_pem)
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
