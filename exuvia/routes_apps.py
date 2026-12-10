"""Views as apps at hostnames of their own (apphosts.py), on the HTTP side:
the ASGI middleware that routes ``<name>.<EXUVIA_APPS_DOMAIN>`` to its
project's page and API (``_AppHosts``), the meta tag that tells that page
which app it is, and the routes that set a project's app names
(``_app_routes``). ``create_hub_app`` (server.py) installs both."""

from __future__ import annotations

import asyncio
import html
import json
import re
from typing import Any, Callable

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from . import auth
from .apphosts import AppsConfig, NameTaken

# A request to an app's own host (apphosts.py) carries this in its ASGI scope:
# the app's name, project and view, and the path the browser asked for.
APP_SCOPE = "exuvia.app"


def _app_meta(host_app: dict[str, Any], cfg: AppsConfig) -> str:
    """Tells the page on an app's host (ui/src/appHost.ts) which project and
    view it opens, and where the hub's workbench is."""
    data = {"name": host_app["name"], "project": host_app["project"], "view": host_app["view"], "hub": cfg.hub_url}
    return f'<meta name="exuvia-app" content="{html.escape(json.dumps(data), quote=True)}">'


# What an app's host serves besides its page at / (apphosts.py): the hub's
# own API and static files, share links, hub-wide MCP and, with OIDC, the
# page that signs the browser in there through the hub (oidc.py). The
# project's API is matched per app in _AppHosts.
_APP_HOST_PASS = ("/api/", "/assets/", "/s/")
_APP_HOST_EXACT = ("/healthz", "/mcp", "/mcp/", "/auth/accept")


class _AppHosts:
    """ASGI middleware: a request to ``<name>.<EXUVIA_APPS_DOMAIN>`` is the
    app's (apphosts.py). ``/`` is routed as ``/p/<project>/``, which serves
    the page marked with the app; the project's API passes as it is; every
    other path is a 404. The request's scope carries the app (APP_SCOPE)."""

    def __init__(self, app: Any, hub: Any, cfg: AppsConfig):
        self.app, self.hub, self.cfg = app, hub, cfg

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        host = next((v.decode("latin-1") for k, v in scope.get("headers") or () if k == b"host"), None)
        name = self.cfg.name_of(host)
        if name is None:
            return await self.app(scope, receive, send)
        path = scope.get("path") or "/"
        if path in _APP_HOST_EXACT:
            return await self.app(scope, receive, send)
        found = await asyncio.to_thread(self.hub.apps.lookup, name)
        if found is None or not self.hub.exists(found.project):
            return await _app_host_missing(f"No app is called {name} on this hub.", scope, receive, send)
        own = f"/p/{found.project}"
        if path == "/":
            routed = own + "/"
        elif path.startswith(_APP_HOST_PASS) or re.match(rf"^{re.escape(own)}/(api|mcp)(/|$)", path):
            routed = path
        else:
            return await _app_host_missing("Not found: this address serves one app.", scope, receive, send)
        app = {"name": name, "project": found.project, "view": found.view, "path": path}
        scope = {**scope, "path": routed, "raw_path": routed.encode(), APP_SCOPE: app}
        return await self.app(scope, receive, send)


async def _app_host_missing(message: str, scope: dict[str, Any], receive: Any, send: Any) -> None:
    page = HTMLResponse(f"<!doctype html><title>exuvia: not found</title><p>{html.escape(message)}</p>", status_code=404)
    await page(scope, receive, send)


class AppNameReq(BaseModel):
    view: str = Field(min_length=1, max_length=100)


def _app_routes(
    app: FastAPI, hub: Any, require: Callable[[str, str], str], cfg: AppsConfig | None, require_admin: Callable[[], None],
) -> None:
    """``/api/projects/{project}/apps``: the names that open the project's
    views at hostnames of their own (apphosts.py). Anyone who can open the
    project reads them; its owner (or an admin) sets and removes them.
    ``/api/admin/apps`` lists every one on the hub, for the admin page."""

    def answer(project: str, role: str) -> dict[str, Any]:
        rows = hub.apps.of_project(project) if cfg is not None else []
        return {
            "project": project,
            "domain": cfg.domain if cfg is not None else None,
            "can_manage": cfg is not None and role == "owner",
            "apps": [{**r, "url": cfg.url(r["name"])} for r in rows] if cfg is not None else [],
        }

    def configured() -> AppsConfig:
        if cfg is None:
            raise HTTPException(404, "app addresses aren't set up on this hub: see EXUVIA_APPS_DOMAIN")
        return cfg

    @app.get("/api/admin/apps")
    def admin_apps() -> dict[str, Any]:
        """Every app address on the hub (admins only): the project and view
        each opens, who made it, and ``missing`` when that view (or project)
        is gone, so the address shows nothing. Listed even without
        EXUVIA_APPS_DOMAIN, with ``url`` null: names kept from when it was set."""
        require_admin()
        views: dict[str, set[str] | None] = {}  # project -> its views; None: no such project

        def views_of(pid: str) -> set[str] | None:
            if pid not in views:
                views[pid] = set(hub.view_names(pid)) if hub.exists(pid) else None
            return views[pid]

        def person(uid: str | None) -> dict[str, Any] | None:
            if uid is None:
                return None
            user = hub.users.get(uid) if hub.users is not None else None
            return {"id": uid, "name": user.name if user else uid}

        out = []
        for r in hub.apps.all():
            have = views_of(r["project"])
            out.append({
                "name": r["name"],
                "url": cfg.url(r["name"]) if cfg is not None else None,
                "project": r["project"],
                "project_name": hub.project_name(r["project"]) if have is not None else None,
                "view": r["view"],
                "missing": have is None or r["view"] not in have,
                "created_at": r["created_at"],
                "created_by": person(r["created_by"]),
            })
        return {"domain": cfg.domain if cfg is not None else None, "apps": out}

    @app.get("/api/projects/{project}/apps")
    def apps_get(project: str) -> dict[str, Any]:
        """The project's app addresses (none, and ``domain`` null, when the
        hub has no EXUVIA_APPS_DOMAIN)."""
        return answer(project, require(project, "viewer"))

    @app.put("/api/projects/{project}/apps/{name}")
    async def apps_put(project: str, name: str, body: AppNameReq) -> dict[str, Any]:
        """Open one of the project's views at ``<name>.<domain>``, or point
        the project's name at another view."""
        configured()
        role = await asyncio.to_thread(require, project, "owner")
        ctx = await hub.get(project)
        if body.view not in ctx.ws.project.view_names():
            raise HTTPException(404, f"no view {body.view} in project {project}")
        try:
            await asyncio.to_thread(hub.apps.put, project, name, body.view, auth.current_uid())
        except ValueError as e:
            raise HTTPException(409 if isinstance(e, NameTaken) else 400, str(e)) from e
        return await asyncio.to_thread(answer, project, role)

    @app.delete("/api/projects/{project}/apps/{name}")
    def apps_delete(project: str, name: str) -> dict[str, Any]:
        configured()
        role = require(project, "owner")
        if not hub.apps.remove(project, name.strip().lower()):
            raise HTTPException(404, f"project {project} has no app called {name}")
        return answer(project, role)
