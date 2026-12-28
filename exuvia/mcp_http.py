"""MCP over Streamable HTTP, served by ``exuvia serve`` and ``exuvia hub``
themselves, so a client needs only the address (README "MCP"):

* ``exuvia hub``: ``<hub>/mcp`` serves every project, with the same tools as
  ``exuvia mcp --url <hub>`` (``list_projects``, ``create_project``, the
  tools that organize groups and sharing, and each project tool with a
  ``project`` argument), and ``<hub>/p/<project>/mcp``
  serves that one project.
* ``exuvia serve``: ``<server>/mcp`` serves its project.

The tools run in this process, as ``POST /api/tools/{name}`` does: nothing is
relayed. The endpoint sits behind the same auth as the API (routes_auth.py
``require_auth``): the shared ``EXUVIA_API_TOKEN`` or a person's agent token
as ``Authorization: Bearer``, so the client works as that person. Changes and
runs are recorded with the origin ``mcp``. On a hub with sharing
(sharing.py) a client sees only the projects its person can open, and in a
project they can only view it gets the read-only tools.

``?mode=compact`` after any of these addresses gives the client the compact
tool list (guide.compact_tools), as ``exuvia mcp --compact`` does.

The session manager is stateless: every POST stands alone, so any replica can
answer it and a restart drops nothing. The tools never ask the client
anything back, which is all a session would buy: ``request_secret`` answers
with the workbench link instead of a URL elicitation (mcp_server.py).
"""

from __future__ import annotations

import contextvars
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import parse_qs

from .guide import topic_text
from .mcp_server import (
    HUB_API_TOOLS,
    HUB_PROJECT_CHANGES,
    Backend,
    Confirmed,
    HUB_GUIDE_TOOL,
    NO_PROJECT,
    ORIGIN,
    PROJECT_FREE,
    SHARING_TOOLS,
    _confirm_entry,
    build_server,
    confirm_answer,
    confirm_projects_answer,
    hub_api_call,
    hub_brief,
    hub_instructions,
    hub_tool_list,
    invalid_project_reason,
    made_project,
    needs_confirm,
    parse_confirm_projects,
    project_free,
    request_links,
    tool_result,
    unconfirmed,
)

# What the request being served is about. Set by McpEndpoint before the MCP
# server sees the request; the server's tasks start from the request's task
# and so see the request's values (and its signed-in person, auth.py).
_ctx: contextvars.ContextVar[Any] = contextvars.ContextVar("exuvia_mcp_ctx", default=None)
_base_url: contextvars.ContextVar[str] = contextvars.ContextVar("exuvia_mcp_base_url", default="")
# The workbench of the project an endpoint serves: the endpoint's address
# (_base) without the /mcp at its end (``<server>`` or ``<hub>/p/<project>``).
_workbench: contextvars.ContextVar[str] = contextvars.ContextVar("exuvia_mcp_workbench", default="")
# Whether the request asks for the compact tool list (?mode=compact).
_compact: contextvars.ContextVar[bool] = contextvars.ContextVar("exuvia_mcp_compact", default=False)
# The request's role in the project a /p/<id>/mcp request is about (sharing.py).
_role: contextvars.ContextVar[str | None] = contextvars.ContextVar("exuvia_mcp_role", default="owner")


def _may(role: str | None, tool: str) -> bool:
    """Whether ``role`` may call ``tool``: viewers only the viewer-allowed read-only ones."""
    from .agent import VIEWER_TOOLS
    from .sharing import at_least

    return tool in VIEWER_TOOLS if not at_least(role, "editor") else True


def _view_only(project: str | None) -> str:
    where = f"project {project}" if project else "this project"
    return f"PERMISSION: you can view {where} but not change it; ask its owner for edit access"


def _tool_defs() -> list[dict[str, Any]]:
    """The project tools, but those this server's settings turn off (agent.switched_off)."""
    from .agent import TOOLS, switched_off

    off = switched_off()
    return [
        {"name": t["name"], "description": t["description"], "input_schema": t["input_schema"]}
        for t in TOOLS if t["name"] not in off
    ]


def _link_policy_denial(app_access: Any, pid: str | None, name: str, args: dict[str, Any]) -> str | None:
    """Refuse anonymous share links calling raw data-reading MCP tools on policy-protected projects."""
    if app_access is None or not pid or name not in ("query_data", "search_data", "read_run", "read_timeline"):
        return None
    from . import auth

    ident = auth.current()
    if ident is None or ident.method != "link":
        return None
    protected = app_access.protected_nodes(pid)
    if not protected:
        return None
    if name == "search_data":
        raw_node = args.get("node") if isinstance(args, dict) else None
        node = raw_node.strip() if isinstance(raw_node, str) and raw_node.strip() else None
        if node is not None and node not in protected:
            return None
        if node is not None:
            return (
                f"PERMISSION: anonymous share links cannot access policy-protected output {node}; "
                "sign in with an authorized account"
            )
    return (
        "PERMISSION: anonymous share links cannot query projects with data-policy-protected outputs; "
        "sign in with an authorized account"
    )


class ProjectBackend(Backend):
    """One loaded project: ``exuvia serve``'s own, or the hub project the
    request's path names."""

    def __init__(self, app_access: Any = None):
        self.app_access = app_access

    def instructions_now(self) -> str:
        return _ctx.get().agent.brief()

    async def instructions(self) -> str:
        return self.instructions_now()

    async def guide(self, args: dict[str, Any]) -> tuple[bool, str]:
        return _ctx.get().agent.guide(args)

    async def tools(self) -> list[dict[str, Any]]:
        role = _role.get()
        agent = _ctx.get().agent
        return [t for t in agent.tools() if _may(role, t["name"])]

    async def call_tool(self, name: str, args: dict[str, Any]) -> tuple[bool, str]:
        from .agent import _SPECS

        if name not in _SPECS:
            return False, f"unknown tool: {name}"
        if not _may(_role.get(), name):
            return False, _view_only(None)
        ctx = _ctx.get()
        pid = ctx.ws.project_id or ctx.ws.project.root.name
        denied = _link_policy_denial(self.app_access, pid, name, args)
        if denied:
            return False, denied

        ok, text, extra = await ctx.agent.call_tool(name, args, ORIGIN)
        if extra.get("images"):
            return tool_result(ok, text, extra)
        if ok:
            base = _workbench.get()
            text = request_links(name, text, base, f"--url {base}")
        return ok, text


def _hub_integrations(hub: Any) -> list[dict[str, Any]]:
    """Hub-level integration catalog for authenticated non-link callers."""
    from . import auth

    ident = auth.current()
    if ident is not None and ident.method == "link":
        return []
    if hub.integrations is None:
        return []
    return hub.integrations.catalog_summary()


class HubLocalBackend(Backend):
    """Every project on this hub, as HubBackend (mcp_server.py) offers them
    from outside, but called in this process."""

    guide_tool = HUB_GUIDE_TOOL

    def __init__(self, hub: Any, role_of: Callable[[str], str | None] | None = None):
        self.hub = hub
        self.role_of = role_of or (lambda _project: "owner")
        # The projects each person's agent confirmed (confirm_project). The
        # endpoint is stateless, so it is one list per person, not per
        # client session; in this process, as presence is.
        self.confirmed = Confirmed()

    def instructions_now(self) -> str:
        return hub_brief(_base_url.get(), self.hub.visible(), _hub_integrations(self.hub))

    async def instructions(self) -> str:
        return self.instructions_now()

    async def tools(self) -> list[dict[str, Any]]:
        # A hub without sharing (nobody signs in, or EXUVIA_SHARING=off) can only refuse the sharing tools.
        return hub_tool_list(_tool_defs(), hidden=SHARING_TOOLS if self.hub.sharing is None else frozenset())

    async def _api(self, method: str, path: str, body: Any, query: dict[str, Any] | None) -> tuple[int, Any]:
        """A request to this hub's own HTTP API, served in this process as
        the person this MCP request signed in as (auth.IN_PROCESS), so the
        hub tools get the API's checks and answers (mcp_server.hub_api_call)."""
        import httpx

        from . import auth

        app, ident = self.hub.app, auth.current()

        async def as_caller(scope: dict[str, Any], receive: Any, send: Any) -> None:
            scope[auth.IN_PROCESS] = ident
            await app(scope, receive, send)

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=as_caller), base_url="http://hub", headers={"X-Exuvia-Origin": ORIGIN},
        ) as http:
            r = await http.request(method, path, json=body, params=query)
        try:
            return r.status_code, r.json()
        except ValueError:
            return r.status_code, r.text

    async def _project(self, project: Any) -> tuple[Any, str | None]:
        from .hub import PROJECT_ID

        if not isinstance(project, str) or not project:
            return None, NO_PROJECT
        if not PROJECT_ID.match(project) or not self.hub.exists(project):
            return None, f"no project {project} on this hub: list_projects shows them"
        if self.role_of(project) is None:
            return None, f"PERMISSION: you don't have access to project {project}; ask its owner to share it with you"
        return await self.hub.get(project), None

    async def guide(self, args: dict[str, Any]) -> tuple[bool, str]:
        if not args.get("project"):
            if args.get("topic") is not None:
                return True, topic_text(args["topic"], await self.tools())
            return True, hub_instructions(_base_url.get(), self.hub.visible(), _hub_integrations(self.hub))
        ctx, problem = await self._project(args["project"])
        return (False, problem) if problem else ctx.agent.guide(args)

    def _entry(self, project: str) -> dict[str, Any]:
        """The hub's listing of ``project``, as the caller sees it."""
        return next((p for p in self.hub.visible() if p["id"] == project), {"id": project})

    def _unconfirmed(self, name: str, project: str) -> str | None:
        """The refusal of ``name``'s change to ``project`` when the caller has not confirmed it."""
        from . import auth

        pid = project.strip()
        if self.confirmed.ok(auth.current_id() or "", pid):
            return None
        return unconfirmed(pid, name, f"{_base_url.get()}/p/{pid}/", self._entry(pid).get("name"))

    async def call_tool(self, name: str, args: dict[str, Any]) -> tuple[bool, str]:
        from . import auth
        from .agent import _SPECS

        who = auth.current_id() or ""
        if name == "list_projects":
            out: dict[str, Any] = {"projects": self.hub.visible(), "templates": self.hub.templates()}
            catalog = _hub_integrations(self.hub)
            if catalog:
                out["integrations"] = catalog
            return True, json.dumps(out, indent=1)
        if name == "confirm_project":
            _ctx, problem = await self._project(args.get("project"))
            if problem:
                return False, problem
            self.confirmed.confirm(who, args["project"])
            return True, confirm_answer(self._entry(args["project"]), f"{_base_url.get()}/p/{args['project']}/")
        if name == "confirm_projects":
            requested, err = parse_confirm_projects(args.get("projects"))
            if err is not None or requested is None:
                return False, err or "projects must be a non-empty list"
            visible = {p["id"]: p for p in self.hub.visible() if isinstance(p.get("id"), str)}
            base = _base_url.get()
            results: list[dict[str, Any]] = []
            for pid in requested:
                reason = invalid_project_reason(pid)
                if reason is not None:
                    results.append({"id": pid, "status": "invalid", "error": reason})
                    continue
                if not self.hub.exists(pid):
                    results.append({
                        "id": pid,
                        "status": "missing",
                        "error": f"no project {pid} on this hub: list_projects shows them",
                    })
                    continue
                if self.role_of(pid) is None:
                    results.append({
                        "id": pid,
                        "status": "forbidden",
                        "error": f"PERMISSION: you don't have access to project {pid}; ask its owner to share it with you",
                    })
                    continue
                self.confirmed.confirm(who, pid)
                results.append({"status": "confirmed", **_confirm_entry(visible.get(pid, {"id": pid}), f"{base}/p/{pid}/")})
            return confirm_projects_answer(results)
        if name in PROJECT_FREE:
            return await project_free(name, args, "hub")
        if name in HUB_API_TOOLS:
            if name in HUB_PROJECT_CHANGES and isinstance(args.get("project"), str):
                refused = self._unconfirmed(name, args["project"])
                if refused:
                    return False, refused
            ok, text = await hub_api_call(name, args, self._api, _base_url.get())
            made = made_project(name, ok, text)
            if made:  # a project the agent made is the one it means
                self.confirmed.confirm(who, made)
            return ok, text
        if name == "describe_integration" and not args.get("project"):
            ident = auth.current()
            if ident is not None and ident.method == "link":
                return False, "PERMISSION: share links cannot inspect hub integrations"
            if self.hub.integrations is None:
                return False, "No hub integrations are configured on this server."
            try:
                payload = await self.hub.integrations.describe_integration(
                    str(args.get("id") or ""), None, origin=_base_url.get()
                )
            except (KeyError, ValueError) as e:
                return False, str(e.args[0] if e.args else e)
            return True, json.dumps(payload)
        if name not in _SPECS:
            return False, f"unknown tool: {name}"
        args = dict(args)
        project = args.pop("project", None)
        ctx, problem = await self._project(project)
        if problem:
            return False, problem
        if not _may(self.role_of(project), name):
            return False, _view_only(project)
        denied = _link_policy_denial(getattr(self.hub, "app_access", None), project, name, args)
        if denied:
            return False, denied
        if needs_confirm(name):
            refused = self._unconfirmed(name, project)
            if refused:
                return False, refused
            self.confirmed.confirm(who, project)  # still working in it: it stays confirmed

        ok, text, extra = await ctx.agent.call_tool(name, args, ORIGIN)
        if extra.get("images"):
            return tool_result(ok, text, extra)
        if ok:
            base = f"{_base_url.get()}/p/{project}"
            text = request_links(name, text, base, f"--url {base}")
        return ok, text


def _route_path(scope: dict[str, Any]) -> str:
    """The request's path within the app, without the prefix it is mounted
    at: servers put ``root_path`` in front of ``path`` (uvicorn
    ``--root-path``, a Starlette ``Mount``), older ones may not."""
    path, root = scope.get("path", ""), scope.get("root_path", "")
    if root and (path == root or path.startswith(root.rstrip("/") + "/")):
        return path[len(root.rstrip("/")):]
    return path


def _base(scope: dict[str, Any]) -> str:
    """The hub's (or server's) address, for links in what the agent is told:
    ``EXUVIA_PUBLIC_URL`` when it is set, as in emails and failure reports
    (a path in it is where the app is mounted, so ``/p/<project>/`` goes
    after it). Unset, the address the client used: behind a TLS proxy
    uvicorn may see plain http, so X-Forwarded-Proto and X-Forwarded-Host
    say otherwise, and the prefix the app is mounted at (``root_path``)
    follows. A proxy that drops those headers needs EXUVIA_PUBLIC_URL. Only
    text for the agent, so an untrusted header can't do harm."""
    from .mail import public_url

    public = public_url()
    if public:
        return public
    headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
    scheme = headers.get("x-forwarded-proto", "").split(",")[0].strip() or scope.get("scheme", "http")
    host = headers.get("x-forwarded-host", "").split(",")[0].strip() or headers.get("host", "")
    if not host and scope.get("server"):
        host = "%s:%s" % scope["server"]
    return f"{scheme}://{host}{scope.get('root_path', '').rstrip('/')}"


_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1", "[::1]"})
_LOCAL_HOSTS = ("127.0.0.1", "127.0.0.1:*", "localhost", "localhost:*", "[::1]", "[::1]:*")
_LOCAL_ORIGINS = (
    "http://127.0.0.1", "http://127.0.0.1:*",
    "http://localhost", "http://localhost:*",
    "http://[::1]", "http://[::1]:*",
    "https://127.0.0.1", "https://127.0.0.1:*",
    "https://localhost", "https://localhost:*",
    "https://[::1]", "https://[::1]:*",
)


def transport_security(host: str | None = None) -> Any:
    """MCP DNS-rebinding protection (Host / Origin checks) for unauthenticated
    loopback servers (the default ``exuvia serve`` and local ``exuvia hub``).

    Authenticated servers already reject unauthenticated requests in
    ``require_auth`` (routes_auth.py) and commonly sit behind reverse proxies
    or wildcard ``EXUVIA_APPS_DOMAIN`` hosts; non-loopback binds (``0.0.0.0``)
    accept their network hostname. On unauthenticated loopback binds, only
    loopback hosts/origins (plus ``EXUVIA_PUBLIC_URL`` and ``EXUVIA_CORS_ORIGINS``
    when configured) are accepted.
    """
    import os
    from urllib.parse import urlsplit

    from . import auth
    from .mail import public_url

    if not host or host.strip().lower() not in _LOOPBACK_HOSTS:
        return None
    if auth.identifies_people() or os.environ.get("EXUVIA_API_TOKEN"):
        return None

    from mcp.server.transport_security import TransportSecuritySettings

    allowed_hosts = list(_LOCAL_HOSTS)
    allowed_origins = list(_LOCAL_ORIGINS)

    pub = public_url()
    if pub:
        parts = urlsplit(pub)
        if parts.scheme in ("http", "https") and parts.hostname:
            hostname = parts.hostname.lower()
            host_part = f"[{hostname}]" if ":" in hostname else hostname
            if parts.port is not None:
                netloc = f"{host_part}:{parts.port}"
                allowed_hosts.append(netloc)
            else:
                netloc = host_part
                allowed_hosts.extend((host_part, f"{host_part}:*"))
            allowed_origins.append(f"{parts.scheme.lower()}://{netloc}")

    for raw in os.environ.get("EXUVIA_CORS_ORIGINS", "").split(","):
        origin = raw.strip().rstrip("/")
        if origin and origin != "*":
            allowed_origins.append(origin)

    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=allowed_hosts,
        allowed_origins=allowed_origins,
    )


class McpEndpoint:
    """The ASGI app at an MCP path. ``resolve`` turns the request into the
    project it is about (a Response instead: the request ends there)."""

    def __init__(
        self, backend: Any, resolve: Callable[[dict[str, Any]], Awaitable[Any]] | None = None,
        role: Callable[[dict[str, Any]], str | None] | None = None,
        *,
        host: str | None = None,
    ):
        # Stateless: no connection to send the client a request on (elicitation).
        self.server = build_server(backend, backend.instructions_now, elicit=False, compact=_compact.get)
        self.resolve = resolve
        self.role = role
        self.host = host
        self.manager: Any = None

    @asynccontextmanager
    async def running(self, *, host: str | None = None) -> AsyncIterator[None]:
        """For the app's lifespan. A session manager runs only once, so each
        lifespan gets its own (an app can be started again, as tests do)."""
        from mcp.server.streamable_http_manager import StreamableHTTPSessionManager

        effective_host = host if host is not None else self.host
        self.manager = StreamableHTTPSessionManager(
            self.server,
            stateless=True,
            security_settings=transport_security(effective_host),
        )
        async with self.manager.run():
            try:
                yield
            finally:
                self.manager = None

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        from starlette.responses import JSONResponse

        if self.manager is None:
            await JSONResponse({"detail": "the MCP endpoint is not running"}, status_code=503)(scope, receive, send)
            return
        ctx = None
        if self.resolve is not None:
            ctx = await self.resolve(scope)
            if isinstance(ctx, JSONResponse):
                await ctx(scope, receive, send)
                return
        base = _base(scope)
        ctx_token, url_token = _ctx.set(ctx), _base_url.set(base)
        bench_token = _workbench.set(base + _route_path(scope).rstrip("/").removesuffix("/mcp"))
        asked = parse_qs(scope.get("query_string", b"").decode("latin-1")).get("mode", [])
        compact_token = _compact.set("compact" in asked)
        role_token = _role.set(self.role(scope) if self.role is not None else "owner")
        try:
            await self.manager.handle_request(scope, receive, send)
        finally:
            _ctx.reset(ctx_token)
            _base_url.reset(url_token)
            _workbench.reset(bench_token)
            _role.reset(role_token)
            _compact.reset(compact_token)


MCP_METHODS = ["GET", "POST", "DELETE"]


def add_routes(app: Any, prefix: str, endpoint: McpEndpoint) -> None:
    """``<prefix>/mcp`` (and with a trailing slash, which some clients add)."""
    from starlette.routing import Route

    for path in (f"{prefix}/mcp", f"{prefix}/mcp/"):
        app.router.routes.append(Route(path, endpoint=endpoint, methods=MCP_METHODS, include_in_schema=False))


def project_endpoint(
    get_ctx: Callable[[dict[str, Any]], Awaitable[Any]],
    role: Callable[[dict[str, Any]], str | None] | None = None,
    *,
    app_access: Any = None,
    host: str | None = None,
) -> McpEndpoint:
    """``role`` says what the request may do in the project (sharing.py);
    unset: everything (``exuvia serve``)."""
    return McpEndpoint(ProjectBackend(app_access=app_access), get_ctx, role, host=host)


def hub_endpoint(
    hub: Any,
    role_of: Callable[[str], str | None] | None = None,
    *,
    host: str | None = None,
) -> McpEndpoint:
    return McpEndpoint(HubLocalBackend(hub, role_of), host=host)
