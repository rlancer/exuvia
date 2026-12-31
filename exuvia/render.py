"""Pictures for emails, drawn by a browser: views and charts.

A view is React drawing into a page (HTML, CSS, canvas, web fonts), so only a
browser can draw it; a Vega-Lite chart is Vega, which the same browser runs.
exuvia carries no browser of its own. It drives one it is pointed at, over
the Chrome DevTools Protocol (CDP), the way Lightdash and others use a
headless Chrome beside them:

* ``EXUVIA_RENDER_URL`` is the browser: a ``ws://`` or ``wss://`` CDP
  endpoint (a ``browserless/chromium`` container:
  ``ws://browserless:3000?token=...``), or an ``http://`` address of a
  Chrome started with ``--remote-debugging-port`` (its ``/json/version``
  names the endpoint), or an ``https://`` one of a TLS proxy in front of
  that port. deploy/compose.yaml runs browserless as an opt-in profile.
* ``EXUVIA_RENDER_SOURCE_URL`` is where that browser finds this server (by
  default ``EXUVIA_PUBLIC_URL``; beside it in compose, ``http://hub:7420``).

Each picture is one connection and one fresh browser context (no cookies,
no storage), closed when it is taken. ``render_view`` opens a view as an app
(``?app=<view>``) with the headers that let it in (sent to this server's
origin only), waits until the page says
the view rendered (``data-view-phase``, ui/src/AppView.tsx), its requests
have settled and the view says it has drawn what it asked for
(``exuviaDrawn``, ui/src/views/runtime.tsx), and takes the whole view, as
tall as it is, at twice the resolution, without the Tools button (``data-view-tools``); the agent's
``screenshot_view`` takes one the same way, at the size and in the color
mode it asks for. ``render_chart``
draws a Vega-Lite spec with exuvia/static/chart/chart.js on a blank page.

Without a browser, the email links to the view, and a chart the node could
not draw itself (no vl-convert-python) shows its words (mail.py).
"""

from __future__ import annotations

import base64
import contextlib
import itertools
import json
import os
import time
from importlib import resources
from typing import Any
from urllib.parse import urlsplit

PAGE_TIMEOUT = 30.0  # seconds to wait for a view to render
SETTLE = 0.5  # seconds without a request before a view counts as settled
CALM = 5.0  # seconds a page with no request in flight is waited for, in all, until its view says it has drawn
EMPTY_WAIT = 3.0  # seconds a view that has drawn nothing yet is given to draw something
MAX_HEIGHT = 4000  # CSS pixels of a view's picture, at most
CONNECT_TIMEOUT = 10.0

HIDE_TOOLS = (
    "(() => { const s = document.createElement('style');"
    " s.textContent = '[data-view-tools]{display:none !important}';"
    " document.head.appendChild(s); })()"
)
PHASE = (
    "(() => { const el = document.querySelector('[data-view-phase]');"
    " return el ? el.getAttribute('data-view-phase') : null; })()"
)
# Whether the view has the answers it asked for and has drawn them; null in a frame that can't say.
DRAWN = "typeof exuviaDrawn === 'function' ? exuviaDrawn() : null"
# What lets the browser into a page (mail.render_access), for an error that
# says it was not.
LET_IN = (
    "a hub lets it in with a short-lived render pass for a signed-in preview (or a share link for views without "
    "a data policy), the server of a single project with auth (EXUVIA_AUTH=headers or EXUVIA_API_TOKEN) with a "
    "short-lived pass, `exuvia run` with its EXUVIA_API_TOKEN"
)
# How tall a frame's content is. The root's box, not its scrollHeight, which
# is never less than the window: the root holds its children's margins. With
# what is positioned out of the flow, which the root's box leaves out: where
# an absolute box ends on the page, unless a box around it clips it; where a
# fixed one ends on the screen, or, for one reaching the window's foot (a
# bar at the bottom, a whole-window layout), its own height. Hidden ones
# don't count. 0: the view drew nothing.
CONTENT_HEIGHT = """(() => {
  let h = Math.max(Math.ceil(document.documentElement.getBoundingClientRect().height),
                   document.body ? document.body.scrollHeight : 0);
  for (const el of document.querySelectorAll('body *')) {
    const s = getComputedStyle(el);
    if ((s.position !== 'absolute' && s.position !== 'fixed') || s.visibility !== 'visible') continue;
    const r = el.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0) continue;
    let clipped = false;
    for (let p = el.parentElement; p && p !== document.body && !clipped; p = p.parentElement) {
      const ps = getComputedStyle(p);
      clipped = ps.overflowX !== 'visible' || ps.overflowY !== 'visible';
    }
    if (clipped) continue;
    const end = s.position === 'absolute' ? r.bottom + window.scrollY
      : r.bottom < window.innerHeight ? r.bottom : r.height;
    h = Math.max(h, Math.ceil(end));
  }
  return h;
})()"""
SETTLED = (
    "document.fonts.ready.then(() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(() => r(true)))))"
)


def renderer_url() -> str:
    return os.environ.get("EXUVIA_RENDER_URL", "").strip()


def source_url() -> str:
    """Where the browser opens this server."""
    raw = os.environ.get("EXUVIA_RENDER_SOURCE_URL", "").strip() or os.environ.get("EXUVIA_PUBLIC_URL", "").strip()
    return raw.rstrip("/")


def available() -> bool:
    return bool(renderer_url())


def _endpoint(url: str) -> tuple[str, tuple[str, int] | None]:
    """The browser's CDP WebSocket, and where to open it. A ``ws://`` or
    ``wss://`` ``url`` is the endpoint. For an ``http://`` address, its
    ``/json/version`` names the endpoint; Chrome answers that only to a Host
    of ``localhost`` (or an IP), and names itself 127.0.0.1, so both the
    question and the WebSocket say ``localhost`` while the connection goes to
    the address given (``http://chrome:9222`` beside the server). An
    ``https://`` address is a proxy in front of a DevTools port (Chrome
    serves no TLS itself): both go to it by its own name, which its
    certificate is for, and the WebSocket is its ``wss://`` at the path
    Chrome named. Chrome still checks the Host header, so that proxy must
    pass on ``localhost`` (or an IP) as the Host."""
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    if scheme in ("ws", "wss"):
        return url, None
    if scheme not in ("http", "https") or not parts.hostname:
        raise ValueError(f"EXUVIA_RENDER_URL must be a ws://, wss://, http:// or https:// address, not {url!r}")
    import httpx

    port = parts.port or (443 if scheme == "https" else 80)
    own_name = {"Host": f"localhost:{port}"} if scheme == "http" else {}
    r = httpx.get(url.rstrip("/") + "/json/version", headers=own_name, timeout=CONNECT_TIMEOUT)
    r.raise_for_status()
    ws = urlsplit(r.json()["webSocketDebuggerUrl"])
    path = ws.path + (f"?{ws.query}" if ws.query else "")
    if scheme == "https":
        return f"wss://{parts.netloc.rpartition('@')[2]}{path}", None
    return f"ws://localhost:{port}{path}", (parts.hostname, port)


def _origin(url: str) -> str:
    """``scheme://host[:port]`` as a browser writes it: lower case, no default port."""
    parts = urlsplit(url)
    scheme, host = parts.scheme.lower(), (parts.hostname or "").lower()
    host = f"[{host}]" if ":" in host else host
    port = parts.port
    return f"{scheme}://{host}" + (f":{port}" if port and port != {"http": 80, "https": 443}.get(scheme) else "")


class CDPError(RuntimeError):
    pass


def _opening(sock: Any, *args: Any, **kwargs: Any) -> Any:
    """The connection on ``sock``, that ends when the browser does not answer.
    websockets closes the socket then, and waits for its reading thread. Over
    TLS that one can be inside a read of its own, which nothing would end, or
    which would go on with whatever connection gets the socket's number next.
    So the read is ended first: at once by the shutdown, or on Windows, where
    that does not wake it, by the socket's timeout."""
    import socket

    from websockets.sync.client import ClientConnection

    class Opening(ClientConnection):
        def handshake(self, *args: Any, **kwargs: Any) -> None:
            try:
                super().handshake(*args, **kwargs)
            except BaseException:
                with contextlib.suppress(OSError):  # gone already
                    self.socket.shutdown(socket.SHUT_RDWR)
                self.recv_events_thread.join(2)
                raise

    sock.settimeout(CONNECT_TIMEOUT + 1)  # after websockets' own, so that its TimeoutError is what is raised
    return Opening(sock, *args, **kwargs)


class _Browser:
    """One CDP connection, with flat sessions (``sessionId`` on each message)."""

    def __init__(self, url: str) -> None:
        import socket

        from websockets.sync.client import connect

        endpoint, addr = _endpoint(url)
        sock = socket.create_connection(addr, timeout=CONNECT_TIMEOUT) if addr else None
        self._conn = connect(endpoint, sock=sock, max_size=None, open_timeout=CONNECT_TIMEOUT,
                             create_connection=_opening, **({} if sock else {"proxy": None}))
        self._conn.socket.settimeout(None)
        self.ws = self._conn.__enter__()
        self.ids = itertools.count(1)
        self.events: list[dict[str, Any]] = []
        # Called with each event as it arrives, for one that needs an answer
        # at once (Fetch.requestPaused): it may post(), never send().
        self.on_event: Any = None

    def close(self) -> None:
        try:
            self._conn.__exit__(None, None, None)
        except Exception:  # noqa: BLE001 - closing what may be gone already
            pass

    def __enter__(self) -> "_Browser":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def post(self, method: str, params: dict[str, Any] | None = None, session: str | None = None) -> int:
        """Send a command without waiting for its answer; returns its id."""
        mid = next(self.ids)
        msg: dict[str, Any] = {"id": mid, "method": method, "params": params or {}}
        if session:
            msg["sessionId"] = session
        self.ws.send(json.dumps(msg))
        return mid

    def _event(self, data: dict[str, Any]) -> None:
        self.events.append(data)
        if self.on_event is not None:
            self.on_event(data)

    def send(self, method: str, params: dict[str, Any] | None = None, session: str | None = None,
             timeout: float = PAGE_TIMEOUT) -> dict[str, Any]:
        mid = self.post(method, params, session)
        deadline = time.monotonic() + timeout
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                raise TimeoutError(f"the browser did not answer {method}")
            data = json.loads(self.ws.recv(timeout=left))
            if data.get("id") == mid:
                if "error" in data:
                    raise CDPError(f"{method}: {data['error'].get('message')}")
                return data.get("result") or {}
            if "method" in data:
                self._event(data)

    def pump(self, seconds: float) -> None:
        """Take in the events that arrive within ``seconds``."""
        deadline = time.monotonic() + seconds
        while (left := deadline - time.monotonic()) > 0:
            try:
                data = json.loads(self.ws.recv(timeout=left))
            except TimeoutError:
                return
            if "method" in data:
                self._event(data)


class _Page:
    """A fresh browser context with one page in it, closed with it."""

    def __init__(self, b: _Browser, width: int, height: int, scale: int) -> None:
        self.b = b
        self.main = ""
        self.flying: set[str] = set()  # the requests in flight, as of the event `read`
        self.read = 0
        self.calm = CALM
        self.context = b.send("Target.createBrowserContext", {"disposeOnDetach": True})["browserContextId"]
        target = b.send("Target.createTarget", {"url": "about:blank", "browserContextId": self.context})["targetId"]
        self.session = b.send("Target.attachToTarget", {"targetId": target, "flatten": True})["sessionId"]
        for method in ("Page.enable", "Runtime.enable", "Network.enable"):
            self.cmd(method)
        # A sandboxed frame (the view's) can run in a process of its own: attach
        # to it too, to read how tall it is.
        self.cmd("Target.setAutoAttach", {"autoAttach": True, "waitForDebuggerOnStart": False, "flatten": True})
        self.cmd("Emulation.setEmulatedMedia", {"features": [{"name": "prefers-color-scheme", "value": "light"}]})
        self.size(width, height, scale)

    def cmd(self, method: str, params: dict[str, Any] | None = None, timeout: float = PAGE_TIMEOUT) -> dict[str, Any]:
        return self.b.send(method, params, self.session, timeout)

    def size(self, width: int, height: int, scale: int = 2) -> None:
        self.cmd("Emulation.setDeviceMetricsOverride",
                 {"width": width, "height": height, "deviceScaleFactor": scale, "mobile": False})

    def let_in(self, url: str, headers: dict[str, str]) -> None:
        """Send ``headers`` with every request to ``url``'s origin, and with
        no other. (Network.setExtraHTTPHeaders would send them everywhere:
        to any address a view's code sent its frame to, an API token too.)"""
        origin = _origin(url)
        names = {k.lower() for k in headers}

        def paused(e: dict[str, Any]) -> None:
            if e.get("method") != "Fetch.requestPaused" or e.get("sessionId") != self.session:
                return
            p = e["params"]
            go: dict[str, Any] = {"requestId": p["requestId"]}
            if _origin(p["request"]["url"]) == origin:  # what the pattern lets through, checked again
                have = [{"name": k, "value": v} for k, v in p["request"].get("headers", {}).items()
                        if k.lower() not in names]
                go["headers"] = have + [{"name": k, "value": v} for k, v in headers.items()]
            self.b.post("Fetch.continueRequest", go, self.session)

        self.b.on_event = paused
        self.cmd("Fetch.enable", {"patterns": [{"urlPattern": f"{origin}/*", "requestStage": "Request"}]})

    def eval(self, expression: str, context: int | None = None, timeout: float = PAGE_TIMEOUT) -> Any:
        params: dict[str, Any] = {"expression": expression, "awaitPromise": True, "returnByValue": True}
        if context is not None:
            params["contextId"] = context
        r = self.cmd("Runtime.evaluate", params, timeout)
        if "exceptionDetails" in r:
            d = r["exceptionDetails"]
            raise CDPError((d.get("exception") or {}).get("description") or d.get("text") or "script failed")
        return (r.get("result") or {}).get("value")

    def mine(self) -> list[dict[str, Any]]:
        return [e for e in self.b.events if e.get("sessionId") == self.session]

    def frame_sessions(self) -> list[str]:
        """Sessions of the page's frames that run in processes of their own."""
        live: dict[str, None] = {}
        for e in self.mine():
            if e["method"] == "Target.attachedToTarget" and (e["params"].get("targetInfo") or {}).get("type") == "iframe":
                live[e["params"]["sessionId"]] = None
            elif e["method"] == "Target.detachedFromTarget":
                live.pop(e["params"].get("sessionId"), None)
        return list(live)

    def frame_eval(self, expression: str, timeout: float = PAGE_TIMEOUT) -> list[Any]:
        """``expression`` in each of the page's frames but the main one, where it runs."""
        out: list[Any] = []
        for ctx in self.frame_contexts(self.main):
            try:
                out.append(self.eval(expression, ctx, timeout))
            except (CDPError, TimeoutError):
                continue
        for sid in self.frame_sessions():
            try:
                r = self.b.send("Runtime.evaluate", {"expression": expression, "awaitPromise": True, "returnByValue": True},
                                sid, timeout)
                if "exceptionDetails" not in r:
                    out.append((r.get("result") or {}).get("value"))
            except (CDPError, TimeoutError):
                continue
        return out

    def frame_contexts(self, main_frame: str) -> list[int]:
        """The default script contexts of the page's frames other than the main one (the view's)."""
        live: dict[int, str] = {}
        for e in self.mine():
            if e["method"] == "Runtime.executionContextCreated":
                c = e["params"]["context"]
                aux = c.get("auxData") or {}
                if aux.get("isDefault") and aux.get("frameId") != main_frame:
                    live[c["id"]] = aux.get("frameId")
            elif e["method"] == "Runtime.executionContextDestroyed":
                live.pop(e["params"]["executionContextId"], None)
            elif e["method"] == "Runtime.executionContextsCleared":
                live.clear()
        return list(live)

    def requests(self) -> tuple[bool, bool]:
        """Whether a request left, and whether one was done, since this was last asked."""
        left = done = False
        for e in self.b.events[self.read:]:
            if e.get("sessionId") != self.session:
                continue
            m, p = e["method"], e["params"]
            if m == "Network.requestWillBeSent":
                left = True
                if p.get("type") not in ("EventSource", "WebSocket"):
                    self.flying.add(p["requestId"])
            elif m in ("Network.loadingFinished", "Network.loadingFailed") and p["requestId"] in self.flying:
                done = True
                self.flying.discard(p["requestId"])
        self.read = len(self.b.events)
        return left, done

    def drawn(self, timeout: float) -> bool | None:
        """Whether the view says it has drawn what it asked for; None when no frame can say."""
        said = [d for d in self.frame_eval(DRAWN, timeout) if isinstance(d, bool)]
        return all(said) if said else None

    def settle(self, deadline: float | None = None) -> None:
        """Until no request has left for SETTLE seconds, none is in flight,
        and the view has drawn what it asked for, by its own account: the
        network is just as quiet before a request leaves and while its answer
        is read, handed to the view's frame and drawn. For a frame that can't
        say, SETTLE seconds after the last answer. At most until ``deadline``
        (PAGE_TIMEOUT from now), and at most CALM seconds in all of a quiet
        network: a view that never stops asking has its picture taken too.
        Only requests count: a page that logs or animates all the while still
        settles."""
        now = time.monotonic()
        deadline = now + PAGE_TIMEOUT if deadline is None else deadline
        left_at = done_at = now
        self.requests()
        while now < deadline:
            before = now
            self.b.pump(min(SETTLE / 5, deadline - now))
            left, done = self.requests()
            now = time.monotonic()
            if left:
                left_at = now
            if left or done:
                done_at = now
            if self.flying or now - left_at < SETTLE:
                continue
            drawn = self.drawn(max(deadline - now, SETTLE))
            if drawn or (drawn is None and now - done_at >= SETTLE):
                return
            now = time.monotonic()
            self.calm -= now - before
            if self.calm <= 0:
                return

    def height(self) -> int | None:
        """How tall the view is, 0 when it drew nothing; None when its frame can't be measured."""
        return max((h for h in self.frame_eval(CONTENT_HEIGHT) if isinstance(h, int)), default=None)

    def close(self) -> None:
        try:
            self.b.send("Target.disposeBrowserContext", {"browserContextId": self.context}, timeout=5)
        except Exception:  # noqa: BLE001
            pass


def _access_denial(events: list[dict[str, Any]], origin: str) -> str | None:
    """Return an error if the SPA's own access/project request was refused (401/403)."""
    for e in events:
        if e.get("method") != "Network.responseReceived":
            continue
        resp = (e.get("params") or {}).get("response") or {}
        status = resp.get("status")
        if status not in (401, 403):
            continue
        rurl = resp.get("url") or ""
        if _origin(rurl) != origin:
            continue
        rpath = urlsplit(rurl).path
        if rpath.endswith("/api/project") or rpath.endswith("/api/access"):
            return (
                f"the view's access check ({rpath}) answered {status}: "
                "the requesting account is not authorized to preview this view"
            )
    return None


def render_view(
    url: str, headers: dict[str, str], width: int, max_height: int = MAX_HEIGHT, *,
    height: int | None = None, dark: bool = False, scale: int = 2,
) -> bytes:
    """A PNG of the whole view at ``url``, ``width`` CSS pixels wide at
    ``scale`` times the resolution; raises when it can't be drawn.
    ``height``: just the first screen, that many pixels tall, as a window
    of that size shows it. ``dark``: as the view looks in dark mode."""
    with _Browser(renderer_url()) as b:
        page = _Page(b, width, height or 800, scale)
        try:
            if dark:
                page.cmd("Emulation.setEmulatedMedia", {"features": [{"name": "prefers-color-scheme", "value": "dark"}]})
            if headers:
                page.let_in(url, headers)
            nav = page.cmd("Page.navigate", {"url": url})
            if nav.get("errorText"):
                raise RuntimeError(f"the browser could not open {url}: {nav['errorText']}")
            main = page.main = nav["frameId"]
            origin = _origin(url)
            b.pump(0.2)
            for e in page.mine():
                p = e["params"]
                if e["method"] == "Network.responseReceived" and p.get("type") == "Document" and p.get("frameId") == main:
                    status = p["response"]["status"]
                    if status in (401, 403):
                        raise RuntimeError(f"the page answered {status}: the browser was not let in ({LET_IN})")
                    if status >= 400:
                        raise RuntimeError(f"the page answered {status}")
                    break
            deadline = time.monotonic() + PAGE_TIMEOUT
            phase = None
            while time.monotonic() < deadline:
                denied = _access_denial(page.mine(), origin)
                if denied:
                    raise RuntimeError(denied)
                phase = page.eval(PHASE)
                if phase and phase not in ("loading", "compiled"):
                    break
                b.pump(0.1)
            else:
                raise TimeoutError(f"the view did not render within {PAGE_TIMEOUT:.0f} seconds")
            if phase != "rendered":
                raise RuntimeError(f"the view did not render ({phase} error)")
            page.eval(HIDE_TOOLS)
            deadline = time.monotonic() + PAGE_TIMEOUT
            page.settle(deadline)
            tall = page.height()
            if tall == 0:  # it may start on its own time (a timer, an animation)
                until = min(time.monotonic() + EMPTY_WAIT, deadline)
                while tall == 0 and time.monotonic() < until:
                    page.settle(deadline)
                    tall = page.height()
                if tall:  # what it began to draw, whole
                    page.settle(deadline)
                    tall = page.height()
            if height is None:
                # As tall as the view is (it scrolls inside its frame), within
                # max_height: its content's height, not the frame's, which is
                # the window's however short the view.
                if tall == 0:  # not a picture of an empty page as tall as the window
                    raise RuntimeError("the view drew nothing")
                # A view whose frame could not be measured: one window.
                page.size(width, min(tall or 800, max_height), scale)
                page.settle()
            try:
                page.eval(SETTLED, timeout=5)
            except (CDPError, TimeoutError):
                pass
            page.frame_eval(SETTLED, timeout=5)
            shot = page.cmd("Page.captureScreenshot", {"format": "png"})
            return base64.b64decode(shot["data"])
        finally:
            page.close()


def _chart_script() -> str:
    return resources.files("exuvia").joinpath("static/chart/chart.js").read_text(encoding="utf-8")


def render_chart(spec: dict[str, Any]) -> bytes:
    """A PNG of a Vega-Lite ``spec`` (its data inside), at twice its size."""
    script = _chart_script()
    with _Browser(renderer_url()) as b:
        page = _Page(b, 800, 600, 1)
        try:
            page.eval(script)
            url = page.eval(f"window.exuviaChart({json.dumps(spec)}, 2)")
            head, _, data = (url or "").partition(",")
            if not head.startswith("data:image/png;base64"):
                raise RuntimeError("the chart was not drawn")
            return base64.b64decode(data)
        finally:
            page.close()
