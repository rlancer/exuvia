"""HTTP API + static UI. Everything the UI does goes through these routes, so
another app (e.g. Lobster) can drive exuvia headlessly or embed the UI.

Two shapes, one set of project routes:

* ``create_app(root)`` — one project, routes under ``/api`` (``exuvia serve``).
* ``create_hub_app(dir)`` — many projects, each under ``/p/{project}/api``,
  plus hub routes to create/delete projects, tick every schedule at once, and
  export/import all state (``exuvia hub``). This is what a host app runs when
  each of its documents is a exuvia project.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import time as _time
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Any, Callable

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from . import _STARTED, __version__, auth, dataapi, hosting, mcp_http, presence, serving
from .activity import ActivityStore
from .apphosts import AppStore, apps_config
from .datakeys import DataKeyStore
from .agent import READ_TOOLS, Agent
from .envvars import EnvError, public as envvars_public
from .project import NODE_NAME
from .runners import Broker
from .routes_agent_mcp import _agent_mcp_routes, _open_agent_mcp
from .routes_apps import APP_SCOPE, _AppHosts, _app_meta, _app_routes
from .routes_auth import _auth_method, _browser_open, _install_common, _operator_or_admin, _token_ok
from .routes_runners import _runner_routes
from .routes_sharing import _group_routes, _sharing_routes
from .routes_base import Ctx, EnvVarReq, _origin
from .routes_data import data_routes, query_routes
from .routes_project import project_routes
from .routes_runs import history_routes, run_routes
from .routes_views import timeline_routes, view_routes
from .groups import open_groups
from .http_util import (
    static_file, NO_CACHE, UIAssets, gzip_file,
)
from .sharing import at_least, open_sharing
from .agent_mcp import enabled as agent_mcp_enabled
from .users import open_users
from .workspace import SCHEDULER, Workspace

STATIC = Path(__file__).parent / "static"
# Stored output files by extension (see runner.save_artifact), and how each is served.


class PresenceReq(BaseModel):
    session: str = Field(min_length=1, max_length=64)
    node: str | None = Field(None, max_length=128)
    editing: bool = False  # unsaved edits to ``node``


class AgentReq(BaseModel):
    message: str
    session_id: str | None = None
    selected: str | None = None


class ProjectCreate(BaseModel):
    id: str | None = None  # default: one made from the name (hosting.new_project_id)
    name: str | None = None
    template: str | None = None
    # With sharing on: what everyone else signed in gets (private | view |
    # edit; default: view for a project someone owns, edit for one nobody
    # does, or EXUVIA_DEFAULT_ACCESS), and who owns it (a user id; default:
    # whoever creates it).
    access: str | None = None
    owner: str | None = None
    # A group to put it in (groups.py): the creator needs editor on the group.
    group: str | None = None


class ProjectFork(BaseModel):
    id: str | None = None  # the copy's id; default: one made from its name
    name: str | None = None  # default: "Copy of <the original's name>"
    access: str | None = None  # as ProjectCreate's
    group: str | None = None  # as ProjectCreate's


class TemplateApply(BaseModel):
    template: str


class ProjectRename(BaseModel):
    name: str  # the display name; empty: back to the id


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


def project_router(get_ctx: Callable[..., Any]) -> APIRouter:
    """Every route that acts on one project. Mounted at ``/api`` for a single
    project and at ``/p/{project}/api`` in a hub."""
    r = APIRouter(dependencies=[Depends(_origin)])
    # Each area adds its routes (routes_*.py). Routes match in the order they
    # are added: no two areas' paths can match the same request (each starts
    # with its own words: /views, /timeline, /nodes/{name}/run, ...), and
    # within an area the order is as it always was.
    project_routes(r, get_ctx)
    run_routes(r, get_ctx)
    data = data_routes(r, get_ctx)
    view_routes(r, get_ctx, data)

    @r.get("/view-runtime/runtime.js", response_model=None)
    async def view_runtime(request: Request, ctx: Ctx = Depends(get_ctx)) -> Response:
        """The views runtime: the script a host page posts into a view's
        sandboxed frame (``ui/vite.runtime.config.ts``). Served under the API
        so a page that embeds a headless exuvia (a hub behind a proxy) gets
        the runtime that matches the server it talks to. Gzipped: 1.5 MB."""
        f = STATIC / "view-runtime" / "runtime.js"
        if not f.is_file():
            raise HTTPException(404, "the views runtime is not built: run `bun run build` in exuvia/ui")
        return await gzip_file(FileResponse(f, media_type="text/javascript", headers=NO_CACHE), request.headers)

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

        # Ends when the server shuts down: uvicorn waits for every open
        # response, and this one is open for as long as a tab is (serving.py).
        closing = serving.closing(request.app) or asyncio.Event()

        async def gen():
            stop = asyncio.ensure_future(closing.wait())
            get: asyncio.Future[dict[str, Any]] | None = None
            joined = bool(here) and ws.presence.join(here)
            own = here if joined else None
            try:
                yield _sse({"type": "hello", "presence": ws.presence.shown(ws.presence.sessions(), by_link=by_link, own=own)})
                while not closing.is_set() and not await request.is_disconnected():
                    # A tab whose connection died without closing (a laptop
                    # asleep) stops its heartbeat: any stream takes it off.
                    ws.presence.sweep()
                    get = asyncio.ensure_future(q.get())
                    await asyncio.wait({get, stop}, timeout=15, return_when=asyncio.FIRST_COMPLETED)
                    if get.done():
                        event = get.result()
                        if by_link and event.get("type") == "presence":
                            # Its own text: what a link visitor may see of the list (presence.py).
                            yield _sse({**event, "sessions": ws.presence.shown(event["sessions"], by_link=True, own=own)})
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
    @r.post("/agent")
    async def agent_chat(body: AgentReq, request: Request, ctx: Ctx = Depends(get_ctx)) -> StreamingResponse:
        agent = ctx.agent
        if not agent.enabled:
            raise HTTPException(400, "Set ANTHROPIC_API_KEY or OPENROUTER_API_KEY (or PORTKEY_API_KEY with EXUVIA_MODEL) to enable the agent.")
        try:
            # The turn runs in the background: closing this stream does not
            # stop it, and /events carries the same events for re-attaching.
            _, queue = agent.start(body.session_id, body.message, body.selected)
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
        """The saved conversation, to redraw the chat after a reload."""
        return {
            "session_id": session_id,
            "running": session_id in ctx.agent.running,
            "events": ctx.agent.transcript(session_id),
        }

    @r.post("/agent/{session_id}/cancel")
    def agent_cancel(session_id: str, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        return {"ok": ctx.agent.cancel(session_id)}

    @r.delete("/agent/{session_id}")
    def agent_reset(session_id: str, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        ctx.agent.cancel(session_id)
        ctx.agent.reset(session_id)
        return {"ok": True}

    return r


# Marks the page a hub serves at / as the hub's home (ui/src/main.tsx).
HUB_HOME_META = '<meta name="exuvia-hub" content="home">'
HUB_ADMIN_META = '<meta name="exuvia-hub" content="admin">'
# Kept under 300 characters with its JSON: an old client shows only that much.
HUB_GUIDE_HINT = (
    "This is an exuvia hub. MCP for a whole hub needs exuvia 0.3.11 or newer: "
    "use `uvx exuvia@latest mcp --url <hub>`, or run `uv tool upgrade exuvia` or `pipx upgrade exuvia`. "
    "For one project, use <hub>/p/<project>."
)

def create_app(root: str | Path) -> FastAPI:
    ws = Workspace(root)
    ctx = Ctx(ws, Agent(ws))

    async def this_project(_scope: dict[str, Any]) -> Ctx:
        return ctx

    mcp = mcp_http.project_endpoint(this_project)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        await ws.start()
        async with mcp.running():
            yield
        await ws.stop()

    app = FastAPI(title="exuvia", lifespan=lifespan)
    # One project: the user list lives in its database (or the shared one).
    users = open_users(ws.store.db) if auth.identifies_people() else None
    _install_common(app, users)
    ws.runners = Broker()
    # Whoever gets in can change this one project, and so take its runs.
    _runner_routes(app, ws.runners, lambda _project: True, _operator_or_admin)
    app.state.users = users
    ctx.agent.mcp = _open_agent_mcp(ws.store.db, users)
    _agent_mcp_routes(app, ctx.agent.mcp)
    app.state.ws = ws
    app.include_router(project_router(lambda: ctx), prefix="/api")
    mcp_http.add_routes(app, "", mcp)  # MCP over HTTP (mcp_http.py), before the UI's catch-all

    # Liveness for container platforms (no auth, like the hub's and the executor's).
    @app.get("/healthz")
    def healthz() -> dict[str, Any]:
        return {"ok": True, "version": __version__, "mode": "serve", "uptime_s": round(_time.monotonic() - _STARTED, 3)}

    # A headless install may ship only the views runtime (static/view-runtime/).
    if (STATIC / "index.html").is_file():
        app.mount("/assets", UIAssets(directory=STATIC / "assets"), name="assets")


        @app.get("/{path:path}")
        def spa(path: str) -> FileResponse:
            # Asked for again every time: the page names the build's hashed assets.
            return FileResponse(static_file(STATIC, path) or STATIC / "index.html", headers=NO_CACHE)

    return app


# A hub project's API path, after /p/<id>/api.
_PROJECT_API_REST = re.compile(r"^/p/[^/]+/api(/.*)?$")
# POSTs that read and change nothing: SQL over outputs (DuckDB, read-only),
# and the same result as a download.
_READ_POSTS = re.compile(r"^/(query|views/[^/]+/query|timeline/[^/]+/query)(/export)?$|^/presence$")
# Opening a view re-runs its live nodes (see Workspace.refresh_view): their
# author made them live so whoever looks at the view sees current data.
_VIEW_REFRESH = re.compile(r"^/views/[^/]+/refresh$")
_TOOL_POST = re.compile(r"^/tools/([^/]+)$")


def _needed_role(request: Request) -> str:
    """The role a project API request needs (sharing.py): reading is for
    viewers (GETs, SQL queries, the read-only tools), everything else, from
    saving code to running a node or talking to the agent, for editors."""
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return "viewer"
    m = _PROJECT_API_REST.match(request.url.path)
    rest = (m.group(1) or "/") if m else request.url.path
    if _READ_POSTS.match(rest) or _VIEW_REFRESH.match(rest):
        return "viewer"
    tool = _TOOL_POST.match(rest)
    if tool and tool.group(1) in READ_TOOLS:
        return "viewer"
    return "editor"


def create_hub_app(root: str | Path, templates: str | Path | None = None) -> FastAPI:
    from .hub import HUB_USERS_DB, PROJECT_ID, Hub, StillInUse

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
    hub.seal_group_env()
    hub.activity = ActivityStore(hub.groups.db, scope=hub.groups.scope)
    hub.data_keys = DataKeyStore(hub.groups.db, scope=hub.groups.scope)
    # Views as apps at hostnames of their own (apphosts.py): the names, on
    # every hub, so a hub keeps them when EXUVIA_APPS_DOMAIN is unset a while.
    apps_cfg = apps_config()
    hub.apps = AppStore(hub.groups.db, scope=hub.groups.scope)
    if apps_cfg is not None:
        hub.apps.reserved = apps_cfg.reserved  # the hub's own host's label too

    def note_use(project: str, need: str) -> None:
        """Who opened (and, needing edit access, changed) the project: the
        home page's Recently used and Recently changed."""
        hub.activity.touch(project, auth.current_uid(), edited=need != "viewer")

    def role_on(project: str) -> str | None:
        """The request's role on a project: owner for everyone on a hub
        without sharing (nobody has to get in)."""
        return hub.sharing.current_role(project) if hub.sharing is not None else "owner"

    def denial(project: str, role: str | None, need: str) -> str:
        if role is None:
            ident = auth.current()
            ask = " or request access from its page" if ident is not None and ident.uid else ""
            return f"you don't have access to project {project}: ask its owner to share it with you{ask}"
        if need == "editor":
            return f"you can view project {project} but not change it: ask its owner for edit access"
        return f"only the owner of project {project} (or a hub admin) can do that"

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
    hub_mcp = mcp_http.hub_endpoint(hub, role_on)
    project_mcp = mcp_http.project_endpoint(path_project, path_role)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        hub.start()  # the runners every project shares warm now, not at the first run
        if SCHEDULER == "internal":
            # Each workspace runs its own schedule loop, so every project
            # with a schedule is loaded, in the background; the others, and
            # all of them with an external scheduler, load on first use.
            hub.start_loading_scheduled()
        async with hub_mcp.running(), project_mcp.running():
            yield
        await hub.close()

    app = FastAPI(title="exuvia hub", lifespan=lifespan)
    _install_common(app, hub.users, "hub", hub.sharing)
    app.state.hub = hub
    hub.app = app  # the hub's MCP calls its API in process (mcp_http.HubLocalBackend)
    hub.mcp =_open_agent_mcp(hub.root / HUB_USERS_DB, hub.users)
    _agent_mcp_routes(app, hub.mcp, is_admin)
    dataapi.install(app, hub, role_on, is_admin)
    # A runner takes runs only from projects its owner can edit (runners.py).
    _runner_routes(
        app, hub.runners, lambda p: hub.exists(p) and at_least(role_on(p), "editor"), is_admin,
        lambda p: hub.exists(p) and role_on(p) is not None,
    )

    async def get_ctx(project: str, request: Request) -> Ctx:
        # The rules may need a database read: off the event loop (the thread
        # gets this request's context, so it sees who is signed in).
        need = _needed_role(request)
        await asyncio.to_thread(require, project, need)
        await asyncio.to_thread(note_use, project, need)
        return await hub.get(project)

    @app.get("/p/{project}/api/access")
    def project_access(project: str) -> dict[str, Any]:
        """What this request may do in the project, for its workbench: the
        role (null: none, and the page offers to request access), its owner
        and general access, and whether a share link let it in."""
        if not PROJECT_ID.match(project) or not hub.exists(project):
            raise HTTPException(404, f"no project {project}")
        ident = auth.current()
        role = role_on(project)
        out: dict[str, Any] = {
            "project": project, "role": role, "sharing": hub.sharing is not None,
            "people": bool(hub.sharing is not None and hub.sharing.people),
            "user": ident.as_dict() if ident and ident.method != "link" else None,
            "link": bool(ident and ident.link == project),
        }
        if hub.sharing is not None:
            out.update(hub.sharing.describe(project) if role else {})
            signed_in = bool(ident and ident.uid)
            out["can_request"] = signed_in and hub.sharing.people and role != "owner"
            out["requested"] = hub.sharing.request_of(project, ident.uid) if signed_in else None  # type: ignore[union-attr]
        group = hub.groups.group_of(project) if role else None
        out["group"] = {**group, "access": hub.groups.role(group["id"], ident)} if group else None
        return out

    app.include_router(project_router(get_ctx), prefix="/p/{project}/api")
    mcp_http.add_routes(app, "", hub_mcp)
    mcp_http.add_routes(app, "/p/{project}", project_mcp)

    @app.get("/healthz")
    def healthz() -> dict[str, Any]:
        return {"ok": True, "version": __version__, "mode": "hub", "uptime_s": round(_time.monotonic() - _STARTED, 3)}

    @app.get("/api/tools")
    def hub_tools() -> dict[str, Any]:
        """The project tools (each runs at ``POST /p/{project}/api/tools/{name}``),
        for ``exuvia mcp --url <hub>`` to offer before a project exists."""
        from .agent import TOOLS

        return {"tools": [{"name": t["name"], "description": t["description"], "input_schema": t["input_schema"]} for t in TOOLS]}

    @app.get("/api/guide", include_in_schema=False)
    def hub_guide() -> None:
        """A project's guide is at /p/<id>/api/guide. Asked here, the caller is
        an `exuvia mcp --url <hub>` from before hub-wide MCP (0.3.10 and older):
        it takes the hub for one project and stops on anything but a 200,
        showing the start of the body, so the 404 says what to do."""
        raise HTTPException(404, HUB_GUIDE_HINT)

    @app.get("/api/projects")
    def projects() -> dict[str, Any]:
        """The projects this request can open (all of them without sharing),
        each with the caller's role, owner and general access when the hub
        has sharing. `auth`: whether clients need the API token (the home
        page's MCP setup says so)."""
        out: dict[str, Any] = {
            "projects": with_activity(visible_projects()), "templates": hub.templates(),
            "auth": bool(os.environ.get("EXUVIA_API_TOKEN")), "sharing": None,
            "groups": hub.groups.visible(auth.current()),
            "hub_env": {"variables": len(hub.groups.hub_env_rows()), "can_edit": is_admin()},
        }
        if agent_mcp_enabled():
            # The MCP servers an admin offers everyone (agent_mcp.py): how many, and whether the caller changes them.
            ident = auth.current()
            out["agent_mcp"] = {
                "presets": len(hub.mcp.presets()),
                "can_edit": is_admin() and not (ident is not None and ident.method == "token"),
            }
        if hub.sharing is not None:
            from .sharing import new_project_general

            # What the New project dialog starts at: whoever creates it owns it.
            owned = auth.current_uid() is not None
            out["sharing"] = {"people": hub.sharing.people, "default_access": new_project_general(owned)}
        return out

    def visible_projects() -> list[dict[str, Any]]:
        listed = [{**p, "group": hub.groups.group_of(p["id"])} for p in hub.list()]
        if hub.sharing is None:
            return listed
        seen = hub.sharing.overview([p["id"] for p in listed], auth.current())
        return [{**p, **seen[p["id"]]} for p in listed if p["id"] in seen]

    def with_activity(projects: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Each project with when the caller last opened it (``opened_at``)
        and changed it (``edited_at``; creating it counts), and when anyone
        last changed it (``changed_at``): null when not known."""
        mine = hub.activity.of(auth.current_uid())
        changed = hub.activity.changed()
        out = []
        for p in projects:
            used = mine.get(p["id"], {})
            times = [t for t in (changed.get(p["id"]), hub.files_changed(p["id"])) if t is not None]
            out.append({**p, "opened_at": used.get("opened_at"), "edited_at": used.get("edited_at"),
                        "changed_at": max(times, default=None)})
        return out

    hub.visible = visible_projects  # the hub's MCP lists the same projects (mcp_http.py)

    def check_new_group(group: str | None) -> None:
        """A group to start a new project in. Checked before the project
        exists, as putting one in the group later would be: the creator owns
        it, and must edit the group."""
        if group is None:
            return
        role = hub.groups.role(group, auth.current())
        if role is None:
            raise HTTPException(404, f"no group {group}")
        if not at_least(role, "editor"):
            raise HTTPException(403, f"only an editor of group {hub.groups.describe(group)['name']} can add projects to it")

    async def started(project: str, group: str | None, out: dict[str, Any]) -> dict[str, Any]:
        """A project just made: noted as its creator's work (it heads their
        Recently worked on), and put in ``group``."""
        await asyncio.to_thread(note_use, project, "owner")
        if group is not None:
            hub.groups.set_project_group(project, group, by=auth.current_uid())
            hub.env_changed([project])
            out["group"] = hub.groups.group_of(project, fresh=True)
        return out

    @app.post("/api/projects")
    async def project_create(body: ProjectCreate) -> dict[str, Any]:
        ident = auth.current()
        if ident is not None and not ident.uid:
            raise HTTPException(403, "sign in to create a project")
        if body.owner is not None and ident is not None and ident.role != "admin":
            raise HTTPException(403, "only an admin (or the hub's API token) can create a project for someone else")
        group = body.group or None
        check_new_group(group)
        pid = body.id or hosting.new_project_id(body.name, set(hub.ids()))
        try:
            await hub.create(pid, body.name, body.template, access=body.access, owner=body.owner)
        except FileExistsError as e:
            raise HTTPException(409, f"project {pid} already exists") from e
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        return await started(pid, group, {"id": pid, "name": (await hub.get(pid)).ws.project.name})

    @app.post("/api/projects/{project}/fork")
    async def project_fork(project: str, body: ProjectFork) -> dict[str, Any]:
        """A copy of the project's code as a new project, owned by whoever
        asks (Hub.fork): anyone who can open the project and is signed in."""
        ident = auth.current()
        await asyncio.to_thread(require, project, "viewer")
        if ident is not None and not ident.uid:
            raise HTTPException(403, "sign in to make a copy: it is a project of your own")
        group = body.group or None
        check_new_group(group)
        pid = body.id or hosting.new_project_id(body.name or f"copy of {hub.project_name(project)}", set(hub.ids()))
        try:
            out = await hub.fork(project, pid, body.name, access=body.access)
        except FileExistsError as e:
            raise HTTPException(409, f"project {pid} already exists") from e
        except KeyError as e:
            raise HTTPException(404, f"no project {project}") from e
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        out = await started(pid, group, out)
        if group is not None:  # what the group gives it is no longer needed
            waiting = {r["name"] for r in (await hub.get(pid)).ws.env_state()["requests"]}
            out["needs"] = [n for n in out["needs"] if n in waiting]
        return out

    @app.put("/api/projects/{project}/template")
    async def project_apply_template(project: str, body: TemplateApply) -> dict[str, Any]:
        """Replace the project's code with a template's; history and outputs stay."""
        require(project, "owner")
        try:
            await hub.apply_template(project, body.template)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        except StillInUse as e:
            raise HTTPException(409, str(e)) from e
        ctx = await hub.get(project)
        return {"id": project, "name": ctx.ws.project.name, "nodes": sorted(p.stem for p in ctx.ws.project.node_files())}

    @app.patch("/api/projects/{project}", dependencies=[Depends(_origin)])
    async def project_rename(project: str, body: ProjectRename) -> dict[str, Any]:
        """Rename the project: its display name, which lists, the app bar and
        mail show. Its id (its folder and URL) stays, and so do its links,
        sharing, group and outputs. Anyone who can edit it; the change is a
        save in its code history (``exuvia.json``)."""
        await asyncio.to_thread(require, project, "editor")
        ctx = await hub.get(project)
        try:
            await asyncio.to_thread(ctx.ws.set_settings, name=body.name)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        await asyncio.to_thread(note_use, project, "editor")
        return {"id": project, "name": ctx.ws.project.name}

    @app.delete("/api/projects/{project}")
    async def project_delete(project: str) -> dict[str, Any]:
        require(project, "owner")
        try:
            await hub.delete(project)
        except StillInUse as e:
            raise HTTPException(409, str(e)) from e
        return {"ok": True}

    @app.post("/api/schedule/tick")
    async def tick_all() -> dict[str, Any]:
        """Evaluate every project's schedules. ``next`` is the earliest time
        any project has work again (null: nothing scheduled anywhere)."""
        return await hub.tick()

    @app.get("/api/hub/state")
    def hub_state() -> dict[str, Any]:
        """``version`` moves whenever anything worth persisting changed;
        ``busy`` is true while runs, backfills or agent turns are in flight."""
        return hub.state()

    @app.get("/api/admin/settings")
    def admin_settings() -> dict[str, Any]:
        """How the server is set up, for the admin page (admin.py): read-only,
        set by environment variables, with no secret in it."""
        require_admin()
        from .admin import settings

        return {"groups": settings(_auth_method())}

    @app.get("/api/admin/storage")
    async def admin_storage() -> dict[str, Any]:
        """What the hub keeps on disk, for the admin page (storage.hub_report):
        every project's size by kind, the shared folders and the disk."""
        require_admin()
        from .storage import hub_report

        return await asyncio.to_thread(hub_report, hub.root, hub.list())

    @app.get("/api/hub/export")
    async def hub_export() -> FileResponse:
        """All projects with their run history and artifacts, as one .tar.gz."""
        require_admin()
        path = await asyncio.to_thread(hub.export)
        return FileResponse(path, media_type="application/gzip", filename="exuvia-hub.tar.gz")

    @app.post("/api/hub/import")
    async def hub_import(request: Request) -> dict[str, Any]:
        """Restore projects from an export. Projects in the archive replace
        same-named ones; others are left alone."""
        require_admin()
        blob = await request.body()
        try:
            restored = await hub.restore(blob)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        except StillInUse as e:
            raise HTTPException(409, str(e)) from e
        return {"ok": True, "projects": restored}

    # The hub's own variables (groups.py, "Hub variables"): every project
    # gets them, under its group's and its own. Anyone on the hub sees their
    # names and plain values; only an admin (or the operator) changes them.
    def hub_env_answer() -> dict[str, Any]:
        return {"variables": envvars_public(hub.hub_env().rows()), "requests": [], "can_edit": is_admin()}

    def require_hub_env_admin() -> None:
        if not is_admin():
            raise HTTPException(403, "only a hub admin can change the hub's variables: every project on the hub gets them")

    @app.get("/api/hub/env")
    def hub_env_list() -> dict[str, Any]:
        return hub_env_answer()

    @app.put("/api/hub/env/{name}")
    def hub_env_put(name: str, body: EnvVarReq) -> dict[str, Any]:
        """Set one of the hub's variables: every project on the hub gets it,
        unless the project or its group sets the same name."""
        require_hub_env_admin()
        try:
            hub.hub_env().set(name, body.value, body.secret, auth.current_id())
        except EnvError as e:
            raise HTTPException(400, str(e)) from e
        hub.env_changed()
        return hub_env_answer()

    @app.delete("/api/hub/env/{name}")
    def hub_env_delete(name: str) -> dict[str, Any]:
        require_hub_env_admin()
        if hub.hub_env().delete(name):
            hub.env_changed()
        return hub_env_answer()

    _sharing_routes(app, hub, require, sharing_store)
    _group_routes(app, hub, require, role_on)
    _app_routes(app, hub, require, apps_cfg, require_admin)

    # The UI: the hub's home page at / (list, create, delete and open
    # projects, through /api/projects) and the workbench, one per project, at
    # /p/<id>/, talking to /p/<id>/api. Both are the one page `exuvia serve`
    # serves; a meta tag tells it it is the hub's home. Registered last, so
    # the API routes win.
    if (STATIC / "index.html").is_file():
        app.mount("/assets", UIAssets(directory=STATIC / "assets"), name="assets")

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

        @app.get("/", response_class=HTMLResponse)
        def hub_home() -> HTMLResponse:
            return marked(HUB_HOME_META)

        @app.get("/admin", response_class=HTMLResponse, include_in_schema=False)
        def hub_admin_page() -> HTMLResponse:
            """The admin page: the page itself says who may use it (its API is admins only)."""
            return marked(HUB_ADMIN_META)

        @app.get("/p/{project}", include_in_schema=False)
        def project_page_slash(project: str) -> RedirectResponse:
            return RedirectResponse(f"/p/{project}/")

        @app.get("/p/{project}/{path:path}", include_in_schema=False)
        def project_page(project: str, path: str, request: Request) -> Any:
            # Unknown API routes stay 404s; a missing project is only
            # reported to a caller that may see the project list.
            if path == "api" or path.startswith("api/") or not PROJECT_ID.match(project):
                raise HTTPException(404, "not found")
            if authorized(request) and not hub.exists(project):
                raise HTTPException(404, f"no project {project}")
            host_app = request.scope.get(APP_SCOPE)
            if host_app is not None and apps_cfg is not None:  # an app's own host: its page at /
                return marked(_app_meta(host_app, apps_cfg))
            return FileResponse(STATIC / "index.html", headers=NO_CACHE)

    if apps_cfg is not None:
        # Outermost, so every other middleware (sign-in included) sees the
        # path the hub routes: /p/<project>/ for an app host's /.
        app.add_middleware(_AppHosts, hub=hub, cfg=apps_cfg)
    return app
