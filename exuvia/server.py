"""HTTP API + static UI. Everything the UI does goes through these routes, so
another app (e.g. Lobster) can drive exuvia headlessly or embed the UI.

Two shapes, one set of project routes:

* ``create_app(root)`` — one project, routes under ``/api`` (``exuvia serve``).
* ``create_hub_app(dir)`` — many projects, each under ``/p/{project}/api``,
  plus hub routes to create/delete projects, tick every schedule at once, and
  export/import all state (``exuvia hub``). This is what a host app runs when
  each of its documents is a exuvia project.

The routes live by area in the ``routes_*`` modules: a project's settings
and code (routes_project.py), runs and their history (routes_runs.py),
outputs and SQL (routes_data.py), views and the timeline (routes_views.py),
sign-in (routes_auth.py), the agent's MCP servers (routes_agent_mcp.py),
runners (routes_runners.py), and a hub's own routes (routes_hub.py),
sharing and groups (routes_sharing.py) and app hosts (routes_apps.py).
This module puts them together, with the live updates (``/events``),
presence, the agent's chat and the UI.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import os
import re
import time as _time
from contextlib import asynccontextmanager, closing, suppress
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from . import (
    _STARTED, __version__, asked, auth, credfiles, dataapi, delegation, hosting, locks, mail, mcp_http, presence, run_identity,
    s3backup, serving, shown,
)
from .activity import ActivityStore
from .audit import AuditMiddleware, AuditStore
from .apphosts import AppStore, apps_config
from .app_access import AppAccessStore, RenderPassStore
from .publishers import PublisherStore
from .table_grants import Given, TableGrantStore
from .backup import Backup, BackupStore
from .mirrors import Mirrors, enabled as mirrors_enabled
from .datakeys import DataKeyStore
from .agent import VIEWER_TOOLS, Agent
from .arrowstream import wants_arrow
from .project import NODE_NAME
from .runners import Broker
from .routes_agent_mcp import _agent_mcp_routes, _open_agent_mcp
from .routes_apps import APP_SCOPE, _AppHosts, _app_meta, _app_routes
from .routes_backup import _backup_routes
from .routes_s3backup import _s3_backup_routes
from .routes_mirrors import _mirror_routes
from .routes_auth import _browser_open, _install_common, _operator_or_admin, _token_ok
from .routes_base import Ctx, _AppContextMiddleware, _StateProxy, _origin, current_state, state_call
from .routes_data import QueryReq, _deny_link_if_policy_protected, data_routes, query_routes
from .routes_folders import folder_routes
from .routes_hub import _hub_routes, _visible_projects_for
from .integrations import IntegrationStore
from .isolation import Isolation
from .resources import ResourceStore
from .turns import Turns
from .routes_integrations import integration_routes
from .routes_isolation import isolation_routes
from .routes_resources import resource_routes
from .routes_project import project_routes
from .routes_runners import _runner_routes
from .routes_runs import history_routes, run_routes
from .routes_sharing import _group_routes, _sharing_routes
from .routes_tables import table_routes
from .routes_views import timeline_routes, view_routes
from .groups import open_groups
from .http_util import (
    NO_CACHE, PRIVATE_IMMUTABLE, VIEW_CACHE_MB, ResponseCache, UIAssets, arrow_response, gzip_file, static_file,
)
from .outputs import json_limit, say_truncated
from .sharing import VIEWER_OPTIONS, at_least, open_sharing
from .users import open_users
from .workspace import Workspace, scheduler_mode

STATIC = Path(__file__).parent / "static"
_RUNTIME_BUILD = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


class PresenceReq(BaseModel):
    session: str = Field(min_length=1, max_length=64)
    node: str | None = Field(None, max_length=128)
    editing: bool = False  # unsaved edits to ``node``


class ViewOnScreen(BaseModel):
    """The view someone is looking at as they write to the agent."""

    name: str = Field(max_length=200)
    params: dict[str, Any] = {}  # the run parameters set, beside the defaults
    context: dict[str, Any] | None = None  # what the view says of itself (useAgentContext)


class AgentReq(BaseModel):
    message: str
    session_id: str | None = None
    selected: str | None = None
    view: ViewOnScreen | None = None
    in_view: bool = False  # asked in ``view`` itself, in a chat of its own (`useAgent`): the turn only reads, whoever asks


class ActionReq(BaseModel):
    args: dict[str, Any] = {}


def _sse(event: dict[str, Any]) -> str:
    return f"data: {json.dumps(event, default=str)}\n\n"


def _sse_shared(event: dict[str, Any]) -> str:
    """``_sse`` for an event of the bus, which hands the same dict to every
    open stream: the last events' text is kept, so each is serialized once,
    not once per tab (a presence list to 300 tabs was 300 dumps of it)."""
    kept = _SSE_KEPT.get(id(event))
    if kept is not None and kept[0] is event:
        return kept[1]
    text = _sse(event)
    _SSE_KEPT[id(event)] = (event, text)  # holding the event keeps its id from being reused
    if len(_SSE_KEPT) > 256:
        with suppress(KeyError, RuntimeError):  # another app's loop trimmed it first (tests run several)
            del _SSE_KEPT[next(iter(_SSE_KEPT))]
    return text


# _sse_shared's last events and their text, oldest first.
_SSE_KEPT: dict[int, tuple[dict[str, Any], str]] = {}


class _ClosingStream(StreamingResponse):
    """A StreamingResponse that closes its generator when the response ends.
    Starlette cancels the sending task when the client goes; if that lands
    while a chunk is being sent rather than inside the generator, the
    generator is left suspended at its ``yield`` and its ``finally`` (leaving
    presence, unsubscribing from the bus) waits for the garbage collector."""

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            await self.body_iterator.aclose()  # type: ignore[attr-defined]


def project_router(
    get_ctx: Callable[..., Any],
    view_cache: ResponseCache | Callable[[], ResponseCache] | None = None,
    *,
    prefix: str = "",
) -> APIRouter:
    """Every route that acts on one project. Mounted at ``/api`` for a single
    project and at ``/p/{project}/api`` in a hub."""
    async def locked(request: Request, ctx: Ctx = Depends(get_ctx)) -> None:
        """A project whose code is managed elsewhere (locks.py) takes reads,
        runs and publishing, and nothing that changes its code or settings."""
        lock = ctx.ws.lock
        if lock is None:
            return
        m = _PROJECT_API.match(request.url.path)
        rest = (m.group(1) or "/") if m else request.url.path
        if not locks.allows(request.method, rest):
            raise HTTPException(403, {"message": lock.refusal(), "locked": lock.as_dict()})

    r = APIRouter(prefix=prefix, dependencies=[Depends(_origin), Depends(locked)])
    # Each area adds its routes (routes_*.py). Routes match in the order they
    # are added: no two areas' paths can match the same request (each starts
    # with its own words: /views, /timeline, /nodes/{name}/run, ...), and
    # within an area the order is as it always was.
    project_routes(r, get_ctx)
    run_routes(r, get_ctx)
    folder_routes(r, get_ctx)
    table_routes(r, get_ctx)
    data = data_routes(r, get_ctx)
    view_routes(r, get_ctx, data, cache=view_cache)

    @r.get("/view-runtime/runtime.js", response_model=None)
    async def view_runtime(request: Request, b: str | None = None, ctx: Ctx = Depends(get_ctx)) -> Response:
        """The views runtime: the script a host page posts into a view's
        sandboxed frame (``ui/vite.runtime.config.ts``). Served under the API
        so a page that embeds a headless exuvia (a hub behind a proxy) gets
        the runtime that matches the server it talks to. Gzipped: 1.5 MB.

        When the page passes its build stamp (``?b=<build>``, other than
        ``dev``), the browser may keep it for a year without revalidating;
        unversioned requests revalidate with ``ETag`` / ``304``."""
        f = STATIC / "view-runtime" / "runtime.js"
        if not f.is_file():
            raise HTTPException(404, "the views runtime is not built: run `bun run build` in exuvia/ui")
        headers = {"Cache-Control": PRIVATE_IMMUTABLE} if (b and b != "dev" and _RUNTIME_BUILD.match(b)) else NO_CACHE
        return await gzip_file(FileResponse(f, media_type="text/javascript", headers=headers), request.headers)

    timeline_routes(r, get_ctx, data)
    history_routes(r, get_ctx)
    query_routes(r, get_ctx)

    @r.get("/events")
    async def events(request: Request, session: str | None = None, ctx: Ctx = Depends(get_ctx)) -> StreamingResponse:
        """The project's live updates. ``session``, the tab's own id, also
        makes the tab here for as long as the stream is open (presence.py)."""
        ws = ctx.ws
        q = ws.bus.subscribe()
        here = session if presence.valid_session(session) else None
        by_link = ws.presence.by_link()  # what this tab may see of the others (presence.py)
        ident = auth.current()  # whose conversations it follows

        # Ends when the server shuts down: uvicorn waits for every open
        # response, and this one is open for as long as a tab is (serving.py).
        closing = serving.closing(request.app) or asyncio.Event()

        async def gen():
            stop = asyncio.ensure_future(closing.wait())
            get: asyncio.Future[dict[str, Any]] | None = None
            joined = bool(here) and ws.presence.join(here)
            own = here if joined else None
            try:
                yield _sse({
                    "type": "hello", "presence": ws.presence.shown(ws.presence.sessions(), by_link=by_link, own=own),
                    "agent_work": ws.agent_work.shown(ws.agent_work.state(), by_link=by_link),
                })
                while not closing.is_set() and not await request.is_disconnected():
                    # A tab whose connection died without closing (a laptop
                    # asleep) stops its heartbeat: any stream takes it off.
                    ws.presence.sweep()
                    get = asyncio.ensure_future(q.get())
                    await asyncio.wait({get, stop}, timeout=15, return_when=asyncio.FIRST_COMPLETED)
                    if get.done():
                        event = get.result()
                        starter = event.get("starter")
                        if starter is not None:  # a conversation's (agent.py): for whoever started it
                            if starter.is_for(ident):
                                yield _sse({k: v for k, v in event.items() if k != "starter"})
                        elif by_link and event.get("type") == "presence":
                            # Its own text: what a link visitor may see of the list (presence.py).
                            yield _sse({**event, "sessions": ws.presence.shown(event["sessions"], by_link=True, own=own)})
                        elif by_link and event.get("type") == "agent_work":
                            yield _sse({**event, "work": ws.agent_work.shown(event["work"], by_link=True)})
                        else:
                            yield _sse_shared(event)
                    else:
                        get.cancel()
                        if not closing.is_set():
                            yield ": ping\n\n"
            finally:
                stop.cancel()
                if get is not None:  # the tab went away while waiting: else "Task was destroyed but it is pending!"
                    get.cancel()
                ws.bus.unsubscribe(q)
                if here and joined:
                    ws.presence.leave(here)

        return _ClosingStream(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})

    @r.get("/presence")
    def presence_list(ctx: Ctx = Depends(get_ctx)) -> list[dict[str, Any]]:
        """Who has the workbench open, on which node (presence.py)."""
        return ctx.ws.presence.shown(ctx.ws.presence.sessions(), by_link=ctx.ws.presence.by_link())

    @r.post("/presence")
    def presence_update(body: PresenceReq, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """Say what this tab is on: the node it has selected and whether it
        has unsaved edits to it. Open for viewers: looking is not changing."""
        if not presence.valid_session(body.session):
            raise HTTPException(400, "session: the tab's own id, as it opened /events with")
        if body.node and not NODE_NAME.match(body.node):
            # Everyone here is shown it: a node's name, not text of a viewer's choosing.
            raise HTTPException(400, "node: a node's name")
        if not ctx.ws.presence.update(body.session, body.node, body.editing):
            raise HTTPException(409, "no event stream is open with that session: open /events?session=<id> first")
        return {"ok": True}

    # -- agent -----------------------------------------------------------------
    def _others_chat(ctx: Ctx, session_id: str) -> bool:
        """Whether someone else started this conversation. One that does not exist (yet) is anyone's to start."""
        starter = ctx.agent.starter(session_id)
        return starter is not None and not starter.is_for(auth.current())

    def _own_chat(ctx: Ctx, session_id: str) -> None:
        if _others_chat(ctx, session_id):
            raise HTTPException(404, "no such conversation")

    @r.post("/agent")
    async def agent_chat(body: AgentReq, request: Request, ctx: Ctx = Depends(get_ctx)) -> StreamingResponse:
        agent = ctx.agent
        if not agent.enabled:
            raise HTTPException(400, "Set ANTHROPIC_API_KEY or OPENROUTER_API_KEY (or PORTKEY_API_KEY with EXUVIA_MODEL) to enable the agent.")
        if body.session_id:
            _own_chat(ctx, body.session_id)
        in_view = None
        if body.in_view:
            in_view = body.view.name if body.view else ""
            view = ctx.ws.graph.views.get(in_view)
            if view is None:
                raise HTTPException(404, f"no view {in_view}")
            if "ask" not in view.actions:
                raise HTTPException(403, f'view {in_view} does not offer the agent: add "ask" to "actions" in its view.json')
            if body.session_id and not agent.only_in_view(body.session_id, in_view):
                raise HTTPException(409, "this conversation went on outside the view: start a new one")
        try:
            # The turn runs in the background: closing this stream does not
            # stop it, and /events carries the same events for re-attaching.
            _, queue = agent.start(
                body.session_id, body.message, body.selected, body.view.model_dump() if body.view else None, in_view
            )
        except RuntimeError as e:
            raise HTTPException(409, str(e)) from e

        closing = serving.closing(request.app) or asyncio.Event()

        async def gen():
            # Like /events, it ends when the server shuts down.
            stop = asyncio.ensure_future(closing.wait())
            try:
                while True:
                    get = asyncio.ensure_future(queue.get())
                    await asyncio.wait({get, stop}, return_when=asyncio.FIRST_COMPLETED)
                    if not get.done():
                        get.cancel()
                        break
                    ev = get.result()
                    if ev is None:
                        break
                    yield _sse(ev)
            finally:
                stop.cancel()

        return _ClosingStream(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})

    @r.get("/agent")
    def agent_sessions(limit: int = 50, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """The saved conversations, the latest first, for the chat's list of
        past conversations. A signed-in person sees the ones they started;
        with nobody signed in (a local server, the API token) every one is
        listed, and a share link alone lists none."""
        ident = auth.current()
        limit = max(1, min(limit, 200))
        if ident is None:
            return {"sessions": ctx.agent.conversations(limit=limit)}
        if ident.uid:
            return {"sessions": ctx.agent.conversations(user=ident.uid, limit=limit)}
        if ident.method != "link" and ident.id:
            return {"sessions": ctx.agent.conversations(name=ident.id, limit=limit)}
        return {"sessions": []}

    @r.get("/agent/{session_id}")
    def agent_transcript(session_id: str, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """The saved conversation, to redraw the chat after a reload: for
        whoever started it, as the list of conversations is. To anyone else
        it is empty, as one that was never saved is (the chat starts afresh)."""
        if _others_chat(ctx, session_id):
            return {"session_id": session_id, "running": False, "events": []}
        return {
            "session_id": session_id,
            "running": session_id in ctx.agent.running,
            "events": ctx.agent.transcript(session_id),
        }

    @r.get("/agent/{session_id}/asked")
    def agent_asked(session_id: str, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """Where each request made in a conversation of the caller's own (a
        ``tool_result`` event's ``asked``) stands, by its ``id``: whether it
        still waits for a person, or what they answered. Answered through
        /env and /packages."""
        _own_chat(ctx, session_id)
        return asked.states(ctx.ws, ctx.agent.transcript(session_id))

    def _shown(ctx: Ctx, session_id: str, block_id: str) -> dict[str, Any]:
        """What was shown in a conversation of the caller's own."""
        _own_chat(ctx, session_id)
        block = shown.find(ctx.agent.transcript(session_id), block_id)
        if block is None:
            raise HTTPException(404, "nothing by that id was shown in this conversation")
        return block

    @r.get("/agent/{session_id}/shown/{block_id}")
    def agent_shown(session_id: str, block_id: str, current: bool = False, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """The rows of a chart or table the agent showed in a conversation
        (a ``tool_result`` event's ``shown``), for whoever started it: from
        the runs it was shown from, or with ``current`` from the outputs
        there are now. ``changed`` names the nodes whose output is another
        one since, ``gone`` those whose output then is not kept any more. A
        view has ``view`` instead of rows: what to render it with, as
        ``GET /timeline/{post_id}/view`` answers."""
        block = _shown(ctx, session_id, block_id)
        try:
            return shown.read(ctx.ws, block, current)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        except Exception as e:
            raise HTTPException(400, f"{type(e).__name__}: {e}") from e

    @r.get("/agent/{session_id}/shown/{block_id}/data/{node}", response_model=None)
    def agent_shown_data(
        request: Request, session_id: str, block_id: str, node: str, part: str | None = None,
        limit: int | None = Query(None, ge=0), offset: int = Query(0, ge=0), ctx: Ctx = Depends(get_ctx),
    ) -> Any:
        """``GET /nodes/{node}/data`` for a view shown in a conversation, at
        the run it was shown from: 403 unless the view reads ``node``."""
        block = _shown(ctx, session_id, block_id)
        if node not in (block.get("view") or {}).get("reads", []):
            raise HTTPException(403, f"what was shown does not read {node}")
        run_id = block["runs"].get(node)
        if not run_id:
            raise HTTPException(404, f"{node} had no output when this was shown")
        return data(
            request, node, limit=limit, offset=offset, params=None, run_id=run_id, part=part, partitions=None, ctx=ctx,
        )

    @r.post("/agent/{session_id}/shown/{block_id}/query", response_model=None)
    def agent_shown_query(
        session_id: str, block_id: str, body: QueryReq, request: Request, ctx: Ctx = Depends(get_ctx)
    ) -> Any:
        """``POST /views/{name}/query`` for a view shown in a conversation:
        the nodes it reads, at the runs it was shown from."""
        _deny_link_if_policy_protected(request, ctx)
        block = _shown(ctx, session_id, block_id)
        if not block.get("view"):
            raise HTTPException(400, "only a view asks for its own data")
        runs = shown.pinned_runs(ctx.ws, block)
        pins: dict[str, Any] = {"params": block["params"], "key": block["id"]}
        try:
            if wants_arrow(request.headers.get("accept")):
                return arrow_response(ctx.ws.pinned_query_arrow(body.sql, runs, block["at"], limit=body.limit, **pins))
            rows = json_limit(body.limit, 500)
            res = ctx.ws.pinned_query(body.sql, runs, block["at"], limit=rows, **pins)
            return say_truncated(res, body.limit, rows, 0, None)
        except Exception as e:
            raise HTTPException(400, f"{type(e).__name__}: {e}") from e

    @r.post("/agent/{session_id}/cancel")
    def agent_cancel(session_id: str, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        _own_chat(ctx, session_id)
        return {"ok": ctx.agent.cancel(session_id)}

    @r.delete("/agent/{session_id}")
    def agent_reset(session_id: str, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        _own_chat(ctx, session_id)
        ctx.agent.cancel(session_id)
        ctx.agent.reset(session_id)
        return {"ok": True}

    @r.post("/actions/{name}")
    async def run_project_action(
        name: str,
        body: ActionReq,
        request: Request,
        ctx: Ctx = Depends(get_ctx),
    ) -> dict[str, Any]:
        """Run a declared ``@exuvia.action`` under ``actions/<name>.py``.
        When ``human_only=True`` (the default), refuses agent tokens, API keys,
        share links, and non-interactive callers (requires a browser session)."""
        if not NODE_NAME.match(name):
            raise HTTPException(400, "Invalid action name.")
        ws = ctx.ws
        ws.graph = ws.project.load()
        act = ws.graph.actions.get(name)
        if act is None:
            raise HTTPException(404, f"Unknown action: {name}")
        if act.human_only:
            ident = auth.current()
            if ident is not None:
                if ident.method not in ("headers", "oidc"):
                    raise HTTPException(
                        403,
                        f"Action '{name}' requires an interactive browser session (human_only=True).",
                    )
            elif request.headers.get("authorization"):
                raise HTTPException(
                    403,
                    f"Action '{name}' requires an interactive browser session (human_only=True).",
                )
        try:
            return await ws.run_action(name, body.args)
        except KeyError:
            raise HTTPException(404, f"Unknown action: {name}") from None
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        except TimeoutError as e:
            raise HTTPException(504, str(e)) from e
        except RuntimeError as e:
            raise HTTPException(500, str(e)) from e

    return r


# Marks the page a hub serves at / as the hub's home (ui/src/main.tsx).
HUB_HOME_META = '<meta name="exuvia-hub" content="home">'
HUB_ADMIN_META = '<meta name="exuvia-hub" content="admin">'

# Compiled route lists shared across app instances (each route reads per-app
# state via request.app.state / _AppContextMiddleware instead of recompiling
# ~290 FastAPI/Pydantic routes on every create_app / create_hub_app call).
_PROJECT_ROUTES: dict[str, list[Any]] = {}
_RUNNER_ROUTES_CACHE: list[Any] | None = None
_AGENT_MCP_ROUTES_CACHE: list[Any] | None = None
_SERVE_HEALTH_ROUTES: list[Any] | None = None
_SERVE_SPA_ROUTES: list[Any] | None = None
_HUB_ACCESS_ROUTES: list[Any] | None = None
_HUB_ROUTES_CACHE: list[Any] | None = None
_HUB_STATIC_ROUTES: list[Any] | None = None


def _serve_ctx(request: Request) -> Ctx:
    return request.app.state._ctx


async def _hub_ctx(project: str, request: Request) -> Ctx:
    return await request.app.state._get_ctx(project, request)


def _cached_project_routes(prefix: str) -> list[Any]:
    routes = _PROJECT_ROUTES.get(prefix)
    if routes is None:
        get_ctx: Callable[..., Any] = _serve_ctx if prefix == "/api" else _hub_ctx
        routes = list(project_router(get_ctx, view_cache=lambda: current_state("view_cache"), prefix=prefix).routes)
        _PROJECT_ROUTES[prefix] = routes
    return routes


def _cached_runner_routes() -> list[Any]:
    global _RUNNER_ROUTES_CACHE
    if _RUNNER_ROUTES_CACHE is None:
        r = APIRouter()
        _runner_routes(
            r,  # type: ignore[arg-type]
            _StateProxy("_runners_broker"),  # type: ignore[arg-type]
            state_call("_runners_can_take"),
            state_call("_runners_is_admin"),
            state_call("_runners_can_see"),
        )
        _RUNNER_ROUTES_CACHE = list(r.routes)
    return _RUNNER_ROUTES_CACHE


def _cached_agent_mcp_routes() -> list[Any]:
    global _AGENT_MCP_ROUTES_CACHE
    if _AGENT_MCP_ROUTES_CACHE is None:
        r = APIRouter()
        _agent_mcp_routes(
            r,  # type: ignore[arg-type]
            _StateProxy("_agent_mcp_store"),  # type: ignore[arg-type]
            state_call("_agent_mcp_is_admin"),
        )
        _AGENT_MCP_ROUTES_CACHE = list(r.routes)
    return _AGENT_MCP_ROUTES_CACHE


def _cached_serve_health_routes() -> list[Any]:
    global _SERVE_HEALTH_ROUTES
    if _SERVE_HEALTH_ROUTES is None:
        r = APIRouter()

        @r.get("/healthz")
        def healthz() -> dict[str, Any]:
            return {"ok": True, "version": __version__, "mode": "serve", "uptime_s": round(_time.monotonic() - _STARTED, 3)}

        _SERVE_HEALTH_ROUTES = list(r.routes)
    return _SERVE_HEALTH_ROUTES


def _cached_serve_spa_routes() -> list[Any]:
    global _SERVE_SPA_ROUTES
    if _SERVE_SPA_ROUTES is None:
        r = APIRouter()

        @r.get("/{path:path}")
        def spa(path: str) -> FileResponse:
            # Unknown API routes stay 404s, as on a hub: a client (exuvia mirror,
            # a script) asking for one gets no page in place of JSON.
            if path == "api" or path.startswith("api/"):
                raise HTTPException(404, "not found")
            # Asked for again every time: the page names the build's hashed assets.
            return FileResponse(static_file(STATIC, path) or STATIC / "index.html", headers=NO_CACHE)

        _SERVE_SPA_ROUTES = list(r.routes)
    return _SERVE_SPA_ROUTES


def create_app(root: str | Path, *, host: str | None = None) -> FastAPI:
    ws = Workspace(root)
    ctx = Ctx(ws, Agent(ws))

    async def this_project(_scope: dict[str, Any]) -> Ctx:
        return ctx

    mcp = mcp_http.project_endpoint(this_project, host=host)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        with closing(ws.store):
            ws.store.reopen()
            try:
                await ws.start()
                async with mcp.running(host=host or getattr(app.state, "bind_host", None)):
                    yield
            finally:
                await ws.stop()

    app = FastAPI(title="exuvia", lifespan=lifespan)
    # One project: the user list lives in its database (or the shared one).
    users = open_users(ws.store.db) if auth.identifies_people() else None
    issuer = run_identity.from_env(ws.project.state_dir)
    if users is not None:
        ws.user_lookup = users.get
    ws.visibility_info = lambda _uid=None: delegation.default_visibility(identifies_people=users is not None)
    ws.run_identity = issuer
    ws.active_attempts = run_identity.ActiveAttemptStore(ws.store.db, scope=ws.store.scope)
    # With any auth on (a sign-in proxy, OIDC, an API token), the headless
    # browser drawing a view (render.py) gets a pass of its own per picture
    # (auth.RenderPasses, mail.render_access): the view's page and its reads,
    # never the API token, which would give the view's own code, running in
    # that browser, the operator's rights. A server without auth needs none.
    passes = auth.RenderPasses() if auth.identifies_people() or os.environ.get("EXUVIA_API_TOKEN") else None
    if passes is not None:
        ws.render_access = passes.issue
    _install_common(
        app, users, render_passes=passes, run_identity_issuer=issuer,
        live_attempt_check=ws.verify_live_attempt,
    )
    ws.runners = Broker()
    # Whoever gets in can change this one project, and so take its runs.
    app.state._runners_broker = ws.runners
    app.state._runners_can_take = lambda _project: True
    app.state._runners_is_admin = _operator_or_admin
    app.state._runners_can_see = lambda _project: True
    app.router.routes.extend(_cached_runner_routes())
    app.state.users = users
    ctx.agent.mcp = _open_agent_mcp(ws.store.db, users)
    app.state._agent_mcp_store = ctx.agent.mcp
    app.state._agent_mcp_is_admin = _operator_or_admin
    app.router.routes.extend(_cached_agent_mcp_routes())
    app.state.ws = ws
    app.state._ctx = ctx
    view_cache = ResponseCache(int(VIEW_CACHE_MB * 2**20))
    app.state.view_cache = view_cache
    app.router.routes.extend(_cached_project_routes("/api"))
    mcp_http.add_routes(app, "", mcp)  # MCP over HTTP (mcp_http.py), before the UI's catch-all

    # Liveness for container platforms (no auth, like the hub's and the executor's).
    app.router.routes.extend(_cached_serve_health_routes())

    # A headless install may ship only the views runtime (static/view-runtime/).
    if (STATIC / "index.html").is_file():
        app.mount("/assets", UIAssets(directory=STATIC / "assets"), name="assets")
        app.router.routes.extend(_cached_serve_spa_routes())

    app.add_middleware(_AppContextMiddleware, fastapi_app=app)
    return app


# A hub project's API path, after /p/<id>/api.
_PROJECT_API_REST = re.compile(r"^/p/[^/]+/api(/.*)?$")
# The same for a hub's project or the one project of ``exuvia serve`` (/api/...).
_PROJECT_API = re.compile(r"^(?:/p/[^/]+)?/api(/.*)?$")
# POSTs that read and change nothing: SQL over outputs (DuckDB, read-only),
# and the same result as a download.
_READ_POSTS = re.compile(
    r"^/(query(/export)?|nodes/[^/]+/search|views/[^/]+/(query(/export)?|search/[^/]+|external-link)"
    r"|agent/[^/]+/shown/[^/]+/query|timeline/[^/]+/query(/export)?)$|^/presence$"
)
# Opening a view re-runs its live nodes (see Workspace.refresh_view): their
# author made them live so whoever looks at the view sees current data.
_VIEW_REFRESH = re.compile(r"^/views/[^/]+/refresh$")
_TOOL_POST = re.compile(r"^/tools/([^/]+)$")
_PUSH_POSTS = re.compile(r"^/(nodes/[^/]+/(push|retract|files)|cascade|push-batches(/[^/]+/(nodes/[^/]+|commit))?)$")
_PUSH_DELETES = re.compile(r"^/push-batches/[^/]+$")
# What somebody given a table may ask of it (table_grants.py): its editor's
# routes (routes_tables.py), by itself or in a view that names it, and nothing else of the project.
_TABLE_GETS = re.compile(r"^(?:/views/[^/]+)?/tables/([^/]+)(?:/changes)?$")
_TABLE_POSTS = re.compile(r"^(?:/views/[^/]+)?/tables/([^/]+)/(?:rows|check|revert|publish)$")
_APP_READER_GETS = re.compile(
    r"^(/project|/view-runtime/runtime\.js"
    r"|/views/[^/]+/(bundle|data/[^/]+(/export)?|query|docs/.+|source-files/[^/]+(/(preview|download|attachments/[^/]+(/(preview|download))?))?))$"
)
_APP_READER_POSTS = re.compile(r"^/views/[^/]+/(query(/export)?|search/[^/]+|refresh|external-link)$")


def _is_push_request(request: Request) -> bool:
    m = _PROJECT_API_REST.match(request.url.path)
    rest = (m.group(1) or "/") if m else request.url.path
    if request.method == "POST":
        return bool(_PUSH_POSTS.match(rest))
    if request.method == "DELETE":
        return bool(_PUSH_DELETES.match(rest))
    return False


def _table_asked(request: Request) -> str | None:
    """The table whose editor a request is from."""
    m = _PROJECT_API_REST.match(request.url.path)
    rest = (m.group(1) or "/") if m else request.url.path
    tests = _TABLE_GETS if request.method == "GET" else _TABLE_POSTS if request.method == "POST" else None
    found = tests.match(rest) if tests else None
    return found.group(1) if found else None


def _is_app_reader_request(request: Request) -> bool:
    m = _PROJECT_API_REST.match(request.url.path)
    rest = (m.group(1) or "/") if m else request.url.path
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return bool(_APP_READER_GETS.match(rest))
    if request.method == "POST":
        return bool(_APP_READER_POSTS.match(rest))
    return False


# What the owner can let viewers do (sharing.VIEWER_OPTIONS): run what a view
# offers, and talk to the agent (which checks its own tools, Agent.refused).
_VIEWER_OPTION = {
    "run": re.compile(r"^POST /views/[^/]+/run$"),
    "chat": re.compile(r"^(POST /agent(/[^/]+/cancel)?|DELETE /agent/[^/]+)$"),
}


def _viewer_option(request: Request) -> str | None:
    """The option that opens this request, for editors otherwise, to viewers."""
    m = _PROJECT_API_REST.match(request.url.path)
    rest = (m.group(1) or "/") if m else request.url.path
    return next((o for o, what in _VIEWER_OPTION.items() if what.match(f"{request.method} {rest}")), None)


def _needed_role(request: Request) -> str:
    """The role a project API request needs (sharing.py): reading is for
    viewers (GETs, SQL queries, the read-only tools), everything else, from
    saving code to running a node or talking to the agent, for editors (but
    see ``_viewer_option``)."""
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return "viewer"
    m = _PROJECT_API_REST.match(request.url.path)
    rest = (m.group(1) or "/") if m else request.url.path
    if _READ_POSTS.match(rest) or _VIEW_REFRESH.match(rest):
        return "viewer"
    tool = _TOOL_POST.match(rest)
    if tool and tool.group(1) in VIEWER_TOOLS:
        return "viewer"
    return "editor"


def _audit_names(hub: Any) -> dict[str, Callable[[str], str | None]]:
    """What the audit log calls an id, by what it is the id of (audit.Rule.kind)."""

    def user(uid: str) -> str | None:
        found = hub.users.get(uid) if hub.users is not None else None
        return found.name if found is not None else None

    def group(gid: str) -> str | None:
        with suppress(KeyError):
            return hub.groups.describe(gid)["name"]
        return None

    def resource(rid: str) -> str | None:
        return hub.resources.name(rid)

    return {"user": user, "group": group, "resource": resource}


def create_hub_app(
    root: str | Path, templates: str | Path | None = None, *, host: str | None = None
) -> FastAPI:
    from .hub import HUB_USERS_DB, PROJECT_ID, Hub

    hub = Hub(root, templates)
    # One user list for every project on the hub (see users.py), and the
    # projects' sharing beside it (sharing.py) whenever anyone has to get in:
    # people sign in, or there is an API token for share links to stand in for.
    if auth.identifies_people():
        hub.users = open_users(hub.root / HUB_USERS_DB)
    # EXUVIA_SHARING=off: none even so (hosting.py), for a hub of one person's projects.
    if (hub.users is not None or os.environ.get("EXUVIA_API_TOKEN")) and hosting.sharing_enabled():
        hub.sharing = open_sharing(hub.root / HUB_USERS_DB, hub.users)
    # Groups of projects (groups.py), on every hub: their variables are worth
    # sharing even where nobody signs in.
    hub.groups = open_groups(hub.root / HUB_USERS_DB, hub.users, hub.sharing)
    if hub.sharing is not None:
        hub.sharing.groups = hub.groups
    hub.resources = ResourceStore(hub.groups.db, scope=hub.groups.scope)
    hub.turns = Turns(hub.resources)
    hub.resources.files = credfiles.from_env()
    hub.isolation = Isolation(hub.groups.db, scope=hub.groups.scope, pools=hub.executor_pools)
    hub.integrations = IntegrationStore(hub.groups.db, scope=hub.groups.scope)
    hub.project_instances = run_identity.ProjectInstanceStore(hub.groups.db, scope=hub.groups.scope)
    hub.handoffs = run_identity.HandoffStore(hub.groups.db, scope=hub.groups.scope)
    hub.active_attempts = run_identity.ActiveAttemptStore(hub.groups.db, scope=hub.groups.scope)
    for pid in hub.ids():
        hub.project_instances.ensure(pid)
    hub.seal_group_env()
    hub.activity = ActivityStore(hub.groups.db, scope=hub.groups.scope)
    hub.data_keys = DataKeyStore(hub.groups.db, scope=hub.groups.scope)
    hub.publishers = PublisherStore(hub.groups.db, scope=hub.groups.scope)
    hub.table_grants = TableGrantStore(hub.groups.db, scope=hub.groups.scope)
    hub.app_access = AppAccessStore(hub.groups.db, scope=hub.groups.scope)
    hub.render_passes = RenderPassStore(hub.groups.db, scope=hub.groups.scope)
    # Views as apps at hostnames of their own (apphosts.py): the names, on
    # every hub, so a hub keeps them when EXUVIA_APPS_DOMAIN is unset a while.
    apps_cfg = apps_config()
    hub.apps = AppStore(hub.groups.db, scope=hub.groups.scope)
    if apps_cfg is not None:
        hub.apps.reserved = apps_cfg.reserved  # the hub's own host's label too
    # Every project's code backed up to a git repository (backup.py).
    hub.backup = Backup(hub, BackupStore(hub.groups.db, scope=hub.groups.scope))
    # The whole hub exported to a bucket on a schedule (s3backup.py).
    hub.s3_backup = s3backup.from_env(hub)
    # Each person's own mirror of the projects they pick (mirrors.py).
    if mirrors_enabled():
        hub.mirrors = Mirrors(hub, hub.groups.db, scope=hub.groups.scope)

    def note_use(project: str, need: str) -> None:
        """Who opened (and, needing edit access, changed) the project: the
        home page's Recently used and Recently changed."""
        hub.activity.touch(project, auth.current_uid(), edited=need != "viewer")

    def role_on(project: str) -> str | None:
        """The request's role on a project: owner for everyone on a hub
        without sharing (nobody has to get in)."""
        return hub.sharing.current_role(project) if hub.sharing is not None else "owner"

    def runner_role(project: str) -> str | None:
        """The role a runner's owner takes a project's runs with: an admin's
        runner serves every project."""
        ident = auth.current()
        if hub.sharing is None or ident is None:
            return "owner"
        return hub.sharing.role(project, dataclasses.replace(ident, acting=(auth.EVERYWHERE,)))

    def denial(project: str, role: str | None, need: str) -> str:
        if role is None:
            ident = auth.current()
            ask = " or request access from its page" if ident is not None and ident.uid else ""
            return f"you don't have access to project {project}: ask its owner to share it with you{ask}"
        if need == "editor":
            return f"you can view project {project} but not change it: ask its owner for edit access"
        return f"only the owner of project {project} (or a hub admin, from the admin page) can do that"

    def require(project: str, need: str) -> str:
        """The request's role on an existing project, at least ``need``
        (404: no such project; 403: not allowed)."""
        if not PROJECT_ID.match(project) or not hub.exists(project):
            raise HTTPException(404, f"no project {project}")
        role = role_on(project)
        if not at_least(role, need):
            raise HTTPException(403, denial(project, role, need))
        return role  # type: ignore[return-value]

    def is_admin() -> bool:
        """An admin, or the operator (the API token, or a hub nobody signs in to)."""
        ident = auth.current()
        return ident is None or ident.role == "admin"

    def require_admin() -> None:
        """Hub-wide operations (export, import): an admin, or the operator."""
        if not is_admin():
            raise HTTPException(403, "admins only: this covers every project on the hub")

    def sharing_store() -> Any:
        if hub.sharing is None:
            if hub.users is not None or os.environ.get("EXUVIA_API_TOKEN"):  # EXUVIA_SHARING=off (hosting.py)
                raise HTTPException(404, "no sharing on this hub (EXUVIA_SHARING=off): every project is everyone's who gets in")
            raise HTTPException(404, "no sharing on this hub: nobody has to sign in or send a token to get in")
        return hub.sharing

    async def path_project(scope: dict[str, Any]) -> Any:
        project = scope.get("path_params", {}).get("project", "")
        if not PROJECT_ID.match(project) or not hub.exists(project):
            return JSONResponse({"detail": f"no project {project}"}, status_code=404)
        role = await asyncio.to_thread(role_on, project)
        if role is None:
            return JSONResponse({"detail": denial(project, role, "viewer")}, status_code=403)
        await asyncio.to_thread(note_use, project, "viewer")
        return await hub.get(project)

    def path_role(scope: dict[str, Any]) -> str | None:
        return role_on(scope.get("path_params", {}).get("project", ""))

    # MCP over HTTP (mcp_http.py): /mcp for every project, /p/<id>/mcp for one.
    hub_mcp = mcp_http.hub_endpoint(hub, role_on, host=host)
    project_mcp = mcp_http.project_endpoint(path_project, path_role, app_access=hub.app_access, host=host)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        hub.start()  # the runners every project shares warm now, not at the first run
        hub.backup.start()
        if hub.s3_backup is not None:
            hub.s3_backup.start()
        if hub.mirrors is not None:
            hub.mirrors.start()
        if scheduler_mode() == "internal":
            # Each workspace runs its own schedule loop, so every project
            # with a schedule is loaded, in the background; the others, and
            # all of them with an external scheduler, load on first use.
            hub.start_loading_scheduled()
        bind_host = host or getattr(app.state, "bind_host", None)
        async with hub_mcp.running(host=bind_host), project_mcp.running(host=bind_host):
            yield
        await hub.close()

    hub.run_identity = run_identity.from_env(hub.root / ".exuvia")
    hub.visible = _visible_projects_for(hub)  # the hub's MCP lists the same projects (mcp_http.py)
    app = FastAPI(title="exuvia hub", lifespan=lifespan)
    # The audit log (audit.py), added before the sign-in so that it runs inside it and sees who asks.
    hub.audit = AuditStore(hub.groups.db, scope=hub.groups.scope)
    app.state.audit = hub.audit
    app.add_middleware(AuditMiddleware, store=hub.audit, names=_audit_names(hub))
    _install_common(
        app, hub.users, "hub", hub.sharing, render_passes=hub.render_passes,
        run_identity_issuer=hub.run_identity,
        live_attempt_check=hub.verify_live_attempt,
        handoff_redeemer=hub.redeem_handoff,
        publishers=hub.publishers,
    )
    app.state.hub = hub
    hub.app = app  # the hub's MCP calls its API in process (mcp_http.HubLocalBackend)
    hub.mcp = _open_agent_mcp(hub.root / HUB_USERS_DB, hub.users)
    app.state._agent_mcp_store = hub.mcp
    app.state._agent_mcp_is_admin = is_admin
    app.router.routes.extend(_cached_agent_mcp_routes())
    dataapi.install(app, hub, role_on, is_admin)
    # A runner takes runs only from projects its owner can edit (runners.py).
    app.state._runners_broker = hub.runners
    app.state._runners_can_take = lambda p: hub.exists(p) and at_least(runner_role(p), "editor")
    app.state._runners_is_admin = is_admin
    app.state._runners_can_see = lambda p: hub.exists(p) and role_on(p) is not None
    app.router.routes.extend(_cached_runner_routes())

    def _check_ctx_access(
        project: str, request: Request, need: str
    ) -> tuple[set[str] | None, dict[str, dict[str, Any]] | None, Given | None]:
        """What lets the request in: ``(push nodes, app scope, table)``, all
        None for a role on the project. 403 when nothing does."""
        if not PROJECT_ID.match(project) or not hub.exists(project):
            raise HTTPException(404, f"no project {project}")
        ident = auth.current()
        # A scoped publisher token (method == "publisher") NEVER gets full project role.
        if ident is not None and ident.method == "publisher":
            if not _is_push_request(request):
                raise HTTPException(403, f"this publisher token can only publish to approved push nodes of {project}")
            allowed = hub.publishers.allowed_nodes(project, ident)
            if not allowed:
                raise HTTPException(403, f"this publisher token has no approved push nodes on project {project}")
            return allowed, None, None
        role = role_on(project)
        if at_least(role, need):
            return None, None, None
        option = _viewer_option(request)
        if option is not None and role is not None:
            if hub.sharing.viewer_may(project, ident, option):
                return None, None, None
            raise HTTPException(
                403,
                f"you can view project {project} but not change it, and its owner has not let its viewers "
                f"{mail.OPTION_WORDS[option]}: ask them for it from the project's page",
            )
        if _is_push_request(request) and hub.publishers is not None:
            allowed = hub.publishers.allowed_nodes(project, ident)
            if allowed:
                if ident is not None and ident.uid:
                    hub.publishers.touch_user_grant(project, ident.uid)
                return allowed, None, None
        if role is None and _is_app_reader_request(request) and hub.app_access is not None:
            scope = hub.app_access.reader_scope(project, ident, hub.groups)
            if scope:
                return None, scope, None
        table = _table_asked(request)
        if table is not None:
            given = hub.table_grants.given(project, ident)
            if table in given:
                return None, None, Given(table, given[table], reads_project=role is not None)
        raise HTTPException(403, denial(project, role, need))

    async def get_ctx(project: str, request: Request) -> Ctx:
        # The rules may need a database read: off the event loop (the thread
        # gets this request's context, so it sees who is signed in).
        need = _needed_role(request)
        allowed_push, app_scope, given = await asyncio.to_thread(_check_ctx_access, project, request, need)
        request.state.publisher_nodes = allowed_push
        request.state.app_reader_scope = app_scope
        request.state.table_given = given
        if app_scope is None and given is None:
            # A viewer who runs or chats (_viewer_option) has not changed the project.
            changes = need != "viewer" and at_least(await asyncio.to_thread(role_on, project), "editor")
            await asyncio.to_thread(note_use, project, "editor" if changes or allowed_push is not None else "viewer")
        return await hub.get(project)

    app.state._get_ctx = get_ctx
    app.state._apps_cfg = apps_cfg
    app.state._hub_require = require
    app.state._hub_note_use = note_use
    app.state._hub_is_admin = is_admin
    app.state._hub_require_admin = require_admin
    app.state._hub_role_on = role_on
    app.state._hub_sharing_store = sharing_store

    app.router.routes.extend(_cached_hub_access_routes())

    view_cache = ResponseCache(int(VIEW_CACHE_MB * 2**20))
    app.state.view_cache = view_cache
    app.router.routes.extend(_cached_project_routes("/p/{project}/api"))
    mcp_http.add_routes(app, "", hub_mcp)
    mcp_http.add_routes(app, "/p/{project}", project_mcp)

    app.router.routes.extend(_cached_hub_routes())

    # The UI: the hub's home page at / (list, create, delete and open
    # projects, through /api/projects) and the workbench, one per project, at
    # /p/<id>/, talking to /p/<id>/api. Both are the one page `exuvia serve`
    # serves; a meta tag tells it it is the hub's home. Registered last, so
    # the API routes win.
    if (STATIC / "index.html").is_file():
        app.mount("/assets", UIAssets(directory=STATIC / "assets"), name="assets")
        app.router.routes.extend(_cached_hub_static_routes())

    if apps_cfg is not None:
        # Outermost of the app's own middlewares, so every other middleware
        # (sign-in included) sees the path the hub routes: /p/<project>/ for an app host's /.
        app.add_middleware(_AppHosts, hub=hub, cfg=apps_cfg)
    app.add_middleware(_AppContextMiddleware, fastapi_app=app)
    return app


def _cached_hub_access_routes() -> list[Any]:
    global _HUB_ACCESS_ROUTES
    if _HUB_ACCESS_ROUTES is not None:
        return _HUB_ACCESS_ROUTES
    from .hub import PROJECT_ID

    r = APIRouter()

    @r.get("/p/{project}/api/access")
    def project_access(project: str) -> dict[str, Any]:
        """What this request may do in the project, for its workbench: the
        role (null: none, and the page offers to request access), its owner
        and general access, and whether a share link let it in."""
        hub = current_state("hub")
        role_on = current_state("_hub_role_on")
        if not PROJECT_ID.match(project) or not hub.exists(project):
            raise HTTPException(404, f"no project {project}")
        ident = auth.current()
        role = role_on(project)
        app_scope = (
            hub.app_access.reader_scope(project, ident, hub.groups)
            if role is None and hub.app_access is not None
            else {}
        )
        out: dict[str, Any] = {
            "project": project, "role": role or ("app_reader" if app_scope else None), "sharing": hub.sharing is not None,
            "people": bool(hub.sharing is not None and hub.sharing.people),
            "user": ident.as_dict() if ident and ident.method != "link" else None,
            "link": bool(ident and ident.link == project),
        }
        given = hub.table_grants.given(project, ident)
        if given:  # editable tables they may fill in, whatever else they may do (table_grants.py)
            out["tables"] = sorted(given)
        if given or role:
            out["name"] = hub.project_name(project)
        if app_scope:
            out["app_access"] = {
                "views": sorted(app_scope),
                "approved_outputs": {v: sorted(s["approved_reads"]) for v, s in app_scope.items()},
                "approved_docs": {v: sorted(s["approved_docs"]) for v, s in app_scope.items()},
                "has_policy": {v: bool(s.get("policy")) for v, s in app_scope.items()},
                "grant_roles": {v: sorted(s.get("grant_roles") or ()) for v, s in app_scope.items()},
            }
        if hub.sharing is not None:
            out.update(hub.sharing.describe(project) if role else {})
            signed_in = bool(ident and ident.uid)
            out["can_request"] = signed_in and hub.sharing.people and role != "owner"
            out["requested"] = hub.sharing.request_of(project, ident.uid) if signed_in else None
            out["requested_options"] = hub.sharing.options_asked(project, ident.uid) if signed_in else []
            # What this person may do without being an editor (sharing.VIEWER_OPTIONS).
            out["may"] = {o: bool(role) and hub.sharing.viewer_may(project, ident, o) for o in VIEWER_OPTIONS}
            if ident is not None and ident.role == "admin":
                # An admin who is not its owner: whether they are in it with their
                # admin access ("on"), or only with the role they'd have anyway.
                if hub.sharing.own_role(project, ident) != "owner":
                    out["admin"] = "on" if ident.acts_on(project) else "off"
        group = hub.groups.group_of(project) if role else None
        out["group"] = {**group, "access": hub.groups.role(group["id"], ident)} if group else None
        if role and (ident is None or ident.method != "link"):
            pi = hub.project_instance(project)
            if pi is not None:
                out["project_instance"] = pi
        # Code managed elsewhere (locks.py): the page shows it and offers no edits.
        lock = hub.locks.get(project) if role else None
        out["locked"] = lock.as_dict() if lock else None
        if given and not role and (lock := hub.locks.get(project)) and lock.run_confirm:
            out["run_confirm"] = lock.run_confirm  # what they enter runs what reads it
        return out

    _HUB_ACCESS_ROUTES = list(r.routes)
    return _HUB_ACCESS_ROUTES


def _cached_hub_routes() -> list[Any]:
    global _HUB_ROUTES_CACHE
    if _HUB_ROUTES_CACHE is not None:
        return _HUB_ROUTES_CACHE
    r = APIRouter()
    hub_proxy: Any = _StateProxy("hub")
    require = state_call("_hub_require")
    note_use = state_call("_hub_note_use")
    is_admin = state_call("_hub_is_admin")
    require_admin = state_call("_hub_require_admin")
    role_on = state_call("_hub_role_on")
    sharing_store = state_call("_hub_sharing_store")

    @r.get("/healthz")
    def healthz() -> dict[str, Any]:
        return {"ok": True, "version": __version__, "mode": "hub", "uptime_s": round(_time.monotonic() - _STARTED, 3)}

    _hub_routes(r, hub_proxy, require, note_use, is_admin, require_admin, bind_visible=False)  # type: ignore[arg-type]
    resource_routes(r, hub_proxy, require, require_admin)  # type: ignore[arg-type]
    isolation_routes(r, hub_proxy, require_admin)  # type: ignore[arg-type]
    integration_routes(r, hub_proxy, require, require_admin)  # type: ignore[arg-type]
    _sharing_routes(r, hub_proxy, require, sharing_store)  # type: ignore[arg-type]
    _group_routes(r, hub_proxy, require, role_on)  # type: ignore[arg-type]
    _app_routes(r, hub_proxy, require, lambda: current_state("_apps_cfg"), require_admin)  # type: ignore[arg-type]
    _backup_routes(r, hub_proxy, is_admin, require_admin)  # type: ignore[arg-type]
    _s3_backup_routes(r, hub_proxy, require_admin)  # type: ignore[arg-type]
    _mirror_routes(r, hub_proxy, require_admin)  # type: ignore[arg-type]
    _HUB_ROUTES_CACHE = list(r.routes)
    return _HUB_ROUTES_CACHE


def _cached_hub_static_routes() -> list[Any]:
    global _HUB_STATIC_ROUTES
    if _HUB_STATIC_ROUTES is not None:
        return _HUB_STATIC_ROUTES
    from .hub import PROJECT_ID

    r = APIRouter()

    def authorized(request: Request) -> bool:
        if auth.current() is not None:  # signed in through the proxy
            return True
        token = os.environ.get("EXUVIA_API_TOKEN")
        if auth.header_auth() is not None:
            return bool(token) and _token_ok(request, token)
        return not token or _browser_open() or _token_ok(request, token)

    def marked(meta: str) -> HTMLResponse:
        """The UI's page with a meta tag saying which of the hub's own pages it is."""
        page = (STATIC / "index.html").read_text(encoding="utf-8")
        # Into <head>, or right after the doctype (before it would mean quirks mode).
        out, n = re.subn(r"<head\b[^>]*>", lambda m: m.group(0) + meta, page, count=1, flags=re.I)
        if not n:
            out = re.sub(r"^(\s*<!doctype[^>]*>)?", lambda m: (m.group(0) or "") + meta, page, count=1, flags=re.I)
        return HTMLResponse(out, headers=NO_CACHE)

    @r.get("/", response_class=HTMLResponse)
    def hub_home() -> HTMLResponse:
        return marked(HUB_HOME_META)

    @r.get("/admin", response_class=HTMLResponse, include_in_schema=False)
    def hub_admin_page() -> HTMLResponse:
        """The admin page: the page itself says who may use it (its API is admins only)."""
        return marked(HUB_ADMIN_META)

    def admin_access(project: str, request: Request) -> RedirectResponse:
        """``?admin=1`` (a project's link on the admin page): an admin
        opens the project with their admin access, kept in a cookie of
        this browser for ADMIN_COOKIE_SECONDS; ``?admin=0`` leaves it.
        Then on to the same address without it, or back to the admin page
        where they have no access of their own."""
        hub = current_state("hub")
        rest = urlencode([(k, v) for k, v in request.query_params.multi_items() if k != "admin"])
        to = request.url.path + (f"?{rest}" if rest else "")
        ident = auth.current()
        if hub.sharing is None or ident is None or ident.role != "admin":
            return RedirectResponse(to, 303)
        on = request.query_params["admin"] == "1"
        own = hub.sharing.own_role(project, ident)
        if not on and own is None:
            to = "/admin?section=projects"
        # Only projects the hub has, named as it names them: nothing else in the request reaches the cookie.
        known = {p: p for p in hub.ids()}
        before = auth.admin_cookie_projects(request.cookies.get(auth.ADMIN_COOKIE))
        kept = [known[p] for p in before if p in known and p != project]
        if on and own != "owner" and project in known:
            kept.append(known[project])
        resp = RedirectResponse(to, 303)
        resp.set_cookie(
            auth.ADMIN_COOKIE, ".".join(kept[-auth.ADMIN_COOKIE_MAX:]), path="/",
            max_age=auth.ADMIN_COOKIE_SECONDS if kept else 0,
            httponly=True, samesite="lax", secure=request.url.scheme == "https",
        )
        return resp

    @r.get("/p/{project}", include_in_schema=False)
    def project_page_slash(project: str) -> RedirectResponse:
        return RedirectResponse(f"/p/{project}/")

    @r.get("/p/{project}/{path:path}", include_in_schema=False)
    def project_page(project: str, path: str, request: Request) -> Any:
        hub = current_state("hub")
        apps_cfg = current_state("_apps_cfg")
        # Unknown API routes stay 404s; a missing project is only
        # reported to a caller that may see the project list.
        if path == "api" or path.startswith("api/") or not PROJECT_ID.match(project):
            raise HTTPException(404, "not found")
        if authorized(request) and not hub.exists(project):
            raise HTTPException(404, f"no project {project}")
        host_app = request.scope.get(APP_SCOPE)
        if host_app is None and "admin" in request.query_params:
            return admin_access(project, request)
        if host_app is not None and apps_cfg is not None:  # an app's own host: its page at /
            return marked(_app_meta(host_app, apps_cfg))
        return FileResponse(STATIC / "index.html", headers=NO_CACHE)

    _HUB_STATIC_ROUTES = list(r.routes)
    return _HUB_STATIC_ROUTES
