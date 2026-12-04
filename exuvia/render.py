"""Pictures for emails, drawn by a browser: the renderer sidecar.

A view is React drawing into a page (HTML, CSS, canvas, web fonts), so only a
browser engine can draw it; a Vega-Lite chart is Vega, which the same engine
runs. Rather than put a browser into every install, exuvia sends that work to
a renderer: ``exuvia renderer`` (the ``exuvia-renderer`` image, which is
exuvia with Playwright and Chromium's headless shell) serving

* ``POST /render/view`` ``{"url", "headers", "width", "max_height"}``: open
  ``url`` (a view as an app, ``?app=<view>``) with ``headers`` on every
  request, wait for the view to render (``data-view-phase``, ui/src/AppView.tsx)
  and for its requests to settle, and answer a PNG of the whole view at
  ``width`` CSS pixels, twice over for sharp screens, cut at ``max_height``.
* ``POST /render/chart`` ``{"spec"}``: a Vega-Lite spec (its data inside)
  drawn twice over as a PNG, by exuvia/static/chart/chart.js.

``EXUVIA_RENDER_TOKEN``, when set, is a secret both sides know: the server
sends it, the renderer turns away requests without it.

The server's side (``render_view``, ``render_chart``) is used when it sends
what a node emailed (mail.send_run): ``EXUVIA_RENDER_URL`` says where the
renderer is, and ``EXUVIA_RENDER_SOURCE_URL`` where the renderer finds this
server (by default ``EXUVIA_PUBLIC_URL``; in a compose file, ``http://hub:7420``).
Without a renderer the email links to the view, and a chart exuvia could not
draw in the node (no vl-convert-python there) shows its words.
"""

from __future__ import annotations

import asyncio
import base64
import hmac
import json
import os
import sys
from importlib import resources
from typing import Any

from fastapi import Request
from pydantic import BaseModel, Field

TIMEOUT = 60.0  # one picture, from the server's side
PAGE_TIMEOUT = 30_000  # ms the renderer waits for a view to render
MAX_HEIGHT = 4000  # CSS pixels of a view's picture, at most
CONCURRENCY = 3  # pictures the renderer draws at once


def renderer_url() -> str:
    return os.environ.get("EXUVIA_RENDER_URL", "").strip().rstrip("/")


def source_url() -> str:
    """Where the renderer opens this server."""
    raw = os.environ.get("EXUVIA_RENDER_SOURCE_URL", "").strip() or os.environ.get("EXUVIA_PUBLIC_URL", "").strip()
    return raw.rstrip("/")


def available() -> bool:
    return bool(renderer_url())


def _post(path: str, body: dict[str, Any]) -> bytes:
    import httpx

    headers = {}
    token = os.environ.get("EXUVIA_RENDER_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    r = httpx.post(f"{renderer_url()}{path}", json=body, headers=headers, timeout=TIMEOUT)
    if r.status_code != 200:
        try:
            detail = r.json().get("detail")
        except ValueError:
            detail = r.text[:300]
        raise RuntimeError(f"the renderer answered {r.status_code}: {detail}")
    if r.content[:8] != b"\x89PNG\r\n\x1a\n":
        raise RuntimeError("the renderer answered with something that is not a PNG")
    return r.content


def render_view(url: str, headers: dict[str, str], width: int, max_height: int = MAX_HEIGHT) -> bytes:
    """A PNG of the view at ``url`` (raises when the renderer can't draw it)."""
    return _post("/render/view", {"url": url, "headers": headers, "width": width, "max_height": max_height})


def render_chart(spec: dict[str, Any]) -> bytes:
    """A PNG of a Vega-Lite ``spec`` whose data is inside it."""
    return _post("/render/chart", {"spec": spec})


# -- the renderer (exuvia renderer) ---------------------------------------------------


class ViewReq(BaseModel):
    url: str = Field(pattern=r"^https?://")
    headers: dict[str, str] = {}
    width: int = Field(592, ge=200, le=1600)
    max_height: int = Field(MAX_HEIGHT, ge=200, le=MAX_HEIGHT)


class ChartReq(BaseModel):
    spec: dict[str, Any]


def _chart_script() -> str:
    return resources.files("exuvia").joinpath("static/chart/chart.js").read_text(encoding="utf-8")


HIDE = "[data-view-tools]{display:none !important}"


class Renderer:
    """One headless Chromium, a fresh context (no cookies, no storage) per picture."""

    def __init__(self) -> None:
        self._pw: Any = None
        self._browser: Any = None
        self._gate = asyncio.Semaphore(CONCURRENCY)
        self._chart_js: str | None = None

    async def start(self) -> None:
        from playwright.async_api import async_playwright

        self._pw = await async_playwright().start()
        exe = os.environ.get("EXUVIA_RENDER_CHROMIUM", "").strip()
        self._browser = await self._pw.chromium.launch(**({"executable_path": exe} if exe else {}))

    async def stop(self) -> None:
        if self._browser is not None:
            await self._browser.close()
        if self._pw is not None:
            await self._pw.stop()

    async def view(self, url: str, headers: dict[str, str], width: int, max_height: int) -> bytes:
        async with self._gate:
            ctx = await self._browser.new_context(
                viewport={"width": width, "height": 800}, device_scale_factor=2, color_scheme="light",
                extra_http_headers=headers,
            )
            try:
                page = await ctx.new_page()
                resp = await page.goto(url, wait_until="domcontentloaded", timeout=PAGE_TIMEOUT)
                if resp is not None and resp.status >= 400:
                    raise RuntimeError(f"the page answered {resp.status} (is the renderer let in? see render.py)")
                await page.add_style_tag(content=HIDE)
                done = await page.wait_for_function(
                    """() => {
                      const el = document.querySelector('[data-view-phase]');
                      const phase = el && el.getAttribute('data-view-phase');
                      return phase && phase !== 'loading' && phase !== 'compiled' ? phase : null;
                    }""",
                    timeout=PAGE_TIMEOUT,
                )
                phase = await done.json_value()
                if phase != "rendered":
                    raise RuntimeError(f"the view did not render ({phase} error)")
                await self._settle(page)
                # As tall as the view is (it scrolls inside its frame), within max_height.
                height = 800
                for frame in page.frames[1:]:
                    try:
                        h = await frame.evaluate("() => document.documentElement.scrollHeight")
                    except Exception:  # noqa: BLE001 - a frame gone, or not the view's
                        continue
                    height = max(height, int(h or 0))
                height = min(max(height, 200), max_height)
                await page.set_viewport_size({"width": width, "height": height})
                await self._settle(page)
                return await page.screenshot(type="png", full_page=False)
            finally:
                await ctx.close()

    async def _settle(self, page: Any) -> None:
        """Until the view's queries are answered, its fonts loaded and two frames drawn."""
        try:
            await page.wait_for_load_state("networkidle", timeout=PAGE_TIMEOUT)
        except Exception:  # noqa: BLE001 - a view that keeps a connection open (events) never goes idle
            pass
        for frame in page.frames:
            try:
                await frame.evaluate(
                    "() => document.fonts.ready.then(() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))))"
                )
            except Exception:  # noqa: BLE001
                pass
        await page.wait_for_timeout(250)

    async def chart(self, spec: dict[str, Any]) -> bytes:
        async with self._gate:
            if self._chart_js is None:
                self._chart_js = _chart_script()
            ctx = await self._browser.new_context()
            try:
                page = await ctx.new_page()
                await page.set_content("<!doctype html><meta charset='utf-8'><body></body>")
                await page.add_script_tag(content=self._chart_js)
                url = await page.evaluate("spec => window.exuviaChart(spec, 2)", spec)
                head, _, data = url.partition(",")
                if not head.startswith("data:image/png;base64"):
                    raise RuntimeError("the chart was not drawn")
                return base64.b64decode(data)
            finally:
                await ctx.close()


def app() -> Any:
    from contextlib import asynccontextmanager

    from fastapi import FastAPI, HTTPException
    from fastapi.responses import Response

    r = Renderer()
    token = os.environ.get("EXUVIA_RENDER_TOKEN", "").strip()

    @asynccontextmanager
    async def life(_: Any):
        await r.start()
        try:
            yield
        finally:
            await r.stop()

    api = FastAPI(title="exuvia renderer", lifespan=life)

    def check(request: Request) -> None:
        if token and not hmac.compare_digest(request.headers.get("authorization", "").encode(), f"Bearer {token}".encode()):
            raise HTTPException(401, "unauthorized")

    @api.get("/healthz")
    def healthz() -> dict[str, Any]:
        return {"ok": True}

    @api.post("/render/view")
    async def view(body: ViewReq, request: Request) -> Response:
        check(request)
        try:
            png = await r.view(body.url, body.headers, body.width, body.max_height)
        except Exception as e:  # noqa: BLE001 - said to the caller, who falls back to a link
            raise HTTPException(422, f"{type(e).__name__}: {e}") from None
        return Response(png, media_type="image/png")

    @api.post("/render/chart")
    async def chart(body: ChartReq, request: Request) -> Response:
        check(request)
        if len(json.dumps(body.spec)) > 4 * 2**20:
            raise HTTPException(413, "a chart's spec is at most 4 MB")
        try:
            png = await r.chart(body.spec)
        except Exception as e:  # noqa: BLE001
            raise HTTPException(422, f"{type(e).__name__}: {e}") from None
        return Response(png, media_type="image/png")

    return api


def serve(host: str, port: int) -> None:
    try:
        import playwright  # noqa: F401
    except ImportError:
        sys.exit(
            "exuvia renderer needs Playwright and Chromium: pip install 'exuvia[render]' && "
            "playwright install --with-deps chromium-headless-shell (or use the exuvia-renderer image)"
        )
    import uvicorn

    uvicorn.run(app(), host=host, port=port)
