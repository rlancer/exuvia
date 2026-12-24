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


class AppApprovedOutputsReq(BaseModel):
    reads: list[str] = Field(default_factory=list)
    docs: list[str] = Field(default_factory=list)


class AppReaderGrantReq(BaseModel):
    kind: str = Field("user", pattern="^(user|group)$")
    user: str | None = None
    email: str | None = None
    group: str | None = None
    role: str | None = None
    reads: list[str] | None = None
    docs: list[str] | None = None


class AppGrantRoleReq(BaseModel):
    role: str | None = None


def _app_routes(
    app: FastAPI, hub: Any, require: Callable[[str, str], str],
    cfg: AppsConfig | Callable[[], AppsConfig | None] | None, require_admin: Callable[[], None],
) -> None:
    """``/api/projects/{project}/apps``: the names that open the project's
    views at hostnames of their own (apphosts.py). Anyone who can open the
    project reads them; its owner (or an admin) sets and removes them.
    ``/api/admin/apps`` lists every one on the hub, for the admin page."""

    def _cfg() -> AppsConfig | None:
        return cfg() if callable(cfg) else cfg

    def answer(project: str, role: str) -> dict[str, Any]:
        c = _cfg()
        rows = hub.apps.of_project(project) if c is not None else []
        return {
            "project": project,
            "domain": c.domain if c is not None else None,
            "can_manage": c is not None and role == "owner",
            "apps": [{**r, "url": c.url(r["name"])} for r in rows] if c is not None else [],
        }

    def configured() -> AppsConfig:
        c = _cfg()
        if c is None:
            raise HTTPException(404, "app addresses aren't set up on this hub: see EXUVIA_APPS_DOMAIN")
        return c

    @app.get("/api/admin/apps")
    def admin_apps() -> dict[str, Any]:
        """Every app address on the hub (admins only): the project and view
        each opens, who made it, and ``missing`` when that view (or project)
        is gone, so the address shows nothing. Listed even without
        EXUVIA_APPS_DOMAIN, with ``url`` null: names kept from when it was set."""
        require_admin()
        c = _cfg()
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
                "url": c.url(r["name"]) if c is not None else None,
                "project": r["project"],
                "project_name": hub.project_name(r["project"]) if have is not None else None,
                "view": r["view"],
                "missing": have is None or r["view"] not in have,
                "created_at": r["created_at"],
                "created_by": person(r["created_by"]),
            })
        return {"domain": c.domain if c is not None else None, "apps": out}

    @app.get("/api/projects/{project}/apps")
    def apps_get(project: str) -> dict[str, Any]:
        """The project's app addresses (none, and ``domain`` null, when the
        hub has no EXUVIA_APPS_DOMAIN)."""
        return answer(project, require(project, "viewer"))

    # -- App-scoped reader access (#739) & data policies (#778) --------------
    def _broader_access_summary(
        project: str,
        grants: list[dict[str, Any]],
        has_policy: bool,
    ) -> dict[str, Any]:
        warnings: list[str] = []
        general = "private"
        active_links = 0
        group_info: dict[str, Any] | None = None
        project_members: list[dict[str, Any]] = []
        app_user_ids = {g["principal_id"] for g in grants if g["principal_kind"] == "user"}
        app_emails = {(g.get("email") or "").lower() for g in grants if g["principal_kind"] == "user" and g.get("email")}

        if hub.sharing is not None:
            desc = hub.sharing.describe(project)
            general = str(desc.get("general") or "private")
            if general != "private":
                extra = " and bypasses this app's data policy" if has_policy else ""
                warnings.append(
                    f"Project general access is '{general}': every signed-in hub user gets full project {general} access{extra}."
                )
            links = [lnk for lnk in hub.sharing.links(project) if not lnk.get("expired")]
            active_links = len(links)
            if active_links:
                if has_policy:
                    warnings.append(
                        f"{active_links} active project share link(s) exist (anonymous links are blocked from policy-protected data, "
                        "but still grant project view access to unprotected outputs)."
                    )
                else:
                    warnings.append(
                        f"{active_links} active project share link(s) grant full project viewer access without signing in."
                    )
            if hub.sharing.people:
                for m in hub.sharing.members(project):
                    u = m.get("user") or {}
                    uid = u.get("id")
                    em = (u.get("email") or "").lower()
                    also = (uid in app_user_ids) or (bool(em) and em in app_emails)
                    entry = {
                        "principal": m["principal"],
                        "name": u.get("name") or m["principal"],
                        "email": u.get("email"),
                        "role": m["role"],
                        "also_app_reader": also,
                    }
                    project_members.append(entry)
                    if also:
                        warnings.append(
                            f"{entry['name']} has a separate project '{m['role']}' role, which grants broader access than this app."
                        )
                other_members = [m for m in project_members if not m["also_app_reader"]]
                if other_members:
                    names = ", ".join(f"{m['name']} ({m['role']})" for m in other_members[:5])
                    more = f" and {len(other_members) - 5} more" if len(other_members) > 5 else ""
                    warnings.append(
                        f"Project members with full project access (broader than this app): {names}{more}."
                    )
        if hub.groups is not None:
            grp = hub.groups.group_of(project)
            if grp is not None:
                group_info = {"id": grp["id"], "name": grp["name"]}
                warnings.append(
                    f"This project belongs to group '{grp['name']}': group members get project-level access broader than this app."
                )
        return {
            "has_broader_access": bool(warnings),
            "general": general,
            "active_links": active_links,
            "group": group_info,
            "project_members": project_members,
            "warnings": warnings,
        }

    def _describe_app_access(project: str, view: str, role: str, ctx: Any) -> dict[str, Any]:
        from .app_policy import policy_private_nodes

        v = ctx.ws.graph.views.get(view)
        if v is None:
            raise HTTPException(404, f"no view {view} in project {project}")
        live_reads = [n for n in v.reads if n in ctx.ws.graph.nodes]
        live_docs = list(v.docs)
        ap = hub.app_access.approved_outputs(project, view) if hub.app_access is not None else None
        approved_reads = ap["reads"] if ap is not None else []
        approved_docs = ap["docs"] if ap is not None else []
        approved_set = set(approved_reads)
        approved_doc_set = set(approved_docs)
        unapproved_reads = [n for n in live_reads if n not in approved_set]
        unapproved_docs = [d for d in live_docs if d not in approved_doc_set]

        prec = hub.app_access.get_policy(project, view) if hub.app_access is not None else None
        pol = prec["policy"] if prec is not None else None
        priv_nodes = sorted(policy_private_nodes(pol))
        pol_roles = sorted((pol.get("roles") or {}).keys()) if pol is not None else []

        # Summarize the exact current outputs the browser would receive.
        st = ctx.ws.status()

        def _node_summary(n: str) -> dict[str, Any]:
            ns = st.get(n) or {}
            ls = ctx.ws.store.last_success(n, ns.get("params_key") or "")
            schema = ls.get("schema") if ls else None
            cols: list[str] = []
            if isinstance(schema, list):
                cols = [c["name"] for c in schema if isinstance(c, dict) and "name" in c]
            return {
                "node": n,
                "approved": n in approved_set,
                "private_policy_node": n in priv_nodes,
                "kind": ls.get("kind") if ls else None,
                "rows": ls.get("rows") if ls else None,
                "columns": cols,
                "finished_at": ls.get("finished_at") if ls else None,
            }

        browser_payload = [_node_summary(n) for n in live_reads]

        manage = role == "owner"
        grants: list[dict[str, Any]] = []
        if manage and hub.app_access is not None:
            for g in hub.app_access.grants_for(project, view, include_revoked=False):
                label = g["principal_id"]
                email = None
                if g["principal_kind"] == "user" and hub.users is not None:
                    u = hub.users.get(g["principal_id"])
                    if u is not None:
                        label = u.name or u.email or u.id
                        email = u.email
                elif g["principal_kind"] == "group" and hub.groups is not None:
                    try:
                        desc = hub.groups.describe(g["principal_id"])
                        label = desc.get("name") or g["principal_id"]
                    except KeyError:
                        pass
                grants.append({**g, "label": label, "email": email})
        available_nodes = [_node_summary(n) for n in sorted(ctx.ws.graph.nodes)] if manage else []
        broader = _broader_access_summary(project, grants, pol is not None) if manage else None
        return {
            "project": project,
            "view": view,
            "can_manage": manage,
            "live_reads": live_reads,
            "live_docs": live_docs,
            "approved_reads": approved_reads,
            "approved_docs": approved_docs,
            "unapproved_reads": unapproved_reads,
            "unapproved_docs": unapproved_docs,
            "approved_at": ap["approved_at"] if ap else None,
            "approved_by": ap["approved_by"] if ap else None,
            "browser_payload": browser_payload,
            "grants": grants,
            "policy": pol,
            "policy_version": prec["version"] if prec else 0,
            "policy_updated_at": prec["updated_at"] if prec else None,
            "policy_updated_by": prec["updated_by"] if prec else None,
            "policy_private_nodes": priv_nodes,
            "policy_roles": pol_roles,
            "available_nodes": available_nodes,
            "broader_access": broader,
        }

    def _validate_app_approvals(
        project: str, ctx: Any, view: str, reads: list[str], docs: list[str]
    ) -> tuple[list[str], list[str]]:
        from .app_policy import policy_private_nodes

        v = ctx.ws.graph.views.get(view)
        if v is None:
            raise HTTPException(404, f"no view {view}")
        valid_reads = set(v.reads) & set(ctx.ws.graph.nodes)
        clean_reads: list[str] = []
        for n in reads:
            if n not in valid_reads:
                raise HTTPException(400, f"node {n} is not in view {view}'s reads")
            if n not in clean_reads:
                clean_reads.append(n)
        prec = hub.app_access.get_policy(project, view) if hub.app_access is not None else None
        if prec is not None:
            priv = policy_private_nodes(prec["policy"])
            overlap = sorted(priv & set(clean_reads))
            if overlap:
                raise HTTPException(
                    400,
                    f"node(s) {', '.join(overlap)} are private policy entitlement/role tables and cannot be approved for readers",
                )
        from .project import doc_name, doc_path

        valid_docs = set(v.docs)
        clean_docs: list[str] = []
        for d in docs:
            try:
                short = doc_name(doc_path(d))
            except ValueError as e:
                raise HTTPException(400, str(e)) from e
            if short not in valid_docs:
                raise HTTPException(400, f"document {short} is not in view {view}'s docs")
            if short not in clean_docs:
                clean_docs.append(short)
        return clean_reads, clean_docs

    def _validate_grant_role(project: str, view: str, role_name: str | None) -> str | None:
        from .app_access import _clean_role

        try:
            clean = _clean_role(role_name)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        if clean is not None and hub.app_access is not None:
            prec = hub.app_access.get_policy(project, view)
            if prec is not None:
                valid = sorted((prec["policy"].get("roles") or {}).keys())
                if clean not in valid:
                    raise HTTPException(
                        400,
                        f"unknown app role {clean!r} for view {view}; valid policy roles: {', '.join(valid)}",
                    )
        return clean

    @app.get("/api/projects/{project}/apps/{view}/access")
    async def app_access_get(project: str, view: str) -> dict[str, Any]:
        """Inspect owner-approved outputs, data policy, and app-scoped reader grants for one view (#739, #778)."""
        role = await asyncio.to_thread(require, project, "viewer")
        ctx = await hub.get(project)
        return await asyncio.to_thread(_describe_app_access, project, view, role, ctx)

    @app.put("/api/projects/{project}/apps/{view}/access/outputs")
    async def app_access_approve_outputs(project: str, view: str, body: AppApprovedOutputsReq) -> dict[str, Any]:
        """Approve the explicit list of current outputs and docs exposed to app-scoped readers (#739)."""
        role = await asyncio.to_thread(require, project, "owner")
        if hub.app_access is None:
            raise HTTPException(404, "app-scoped access is not available on this hub")
        ctx = await hub.get(project)
        clean_reads, clean_docs = await asyncio.to_thread(_validate_app_approvals, project, ctx, view, body.reads, body.docs)
        await asyncio.to_thread(
            hub.app_access.set_approved_outputs,
            project, view, clean_reads, clean_docs,
            approved_by=auth.current_id(), approved_by_user=auth.current_uid(),
        )
        return await asyncio.to_thread(_describe_app_access, project, view, role, ctx)

    @app.put("/api/projects/{project}/apps/{view}/access/policy")
    async def app_access_set_policy(project: str, view: str, body: dict[str, Any]) -> dict[str, Any]:
        """Attach or replace the server-enforced per-reader data policy for one published app (#778)."""
        from .app_policy import PolicyError, normalize_policy

        role = await asyncio.to_thread(require, project, "owner")
        if hub.app_access is None:
            raise HTTPException(404, "app-scoped access is not available on this hub")
        ctx = await hub.get(project)
        v = ctx.ws.graph.views.get(view)
        if v is None:
            raise HTTPException(404, f"no view {view} in project {project}")
        ap = await asyncio.to_thread(hub.app_access.approved_outputs, project, view)
        if ap is None:
            raise HTTPException(
                400,
                f"approve the explicit outputs for view {view} first (PUT .../access/outputs) before attaching a data policy",
            )
        try:
            normalized = normalize_policy(
                body,
                graph=ctx.ws.graph,
                view=v,
                approved_reads=frozenset(ap["reads"]),
                approved_docs=frozenset(ap["docs"]),
            )
        except PolicyError as e:
            raise HTTPException(400, str(e)) from e
        await asyncio.to_thread(
            hub.app_access.set_policy,
            project, view, normalized,
            updated_by=auth.current_id(), updated_by_user=auth.current_uid(),
        )
        return await asyncio.to_thread(_describe_app_access, project, view, role, ctx)

    @app.delete("/api/projects/{project}/apps/{view}/access/policy")
    async def app_access_delete_policy(project: str, view: str) -> dict[str, Any]:
        """Remove the data policy from one published app, restoring policy-free approved output access (#778)."""
        role = await asyncio.to_thread(require, project, "owner")
        if hub.app_access is None:
            raise HTTPException(404, "app-scoped access is not available on this hub")
        await asyncio.to_thread(hub.app_access.delete_policy, project, view)
        ctx = await hub.get(project)
        return await asyncio.to_thread(_describe_app_access, project, view, role, ctx)

    @app.post("/api/projects/{project}/apps/{view}/access/grants", status_code=201)
    async def app_access_grant(project: str, view: str, body: AppReaderGrantReq) -> dict[str, Any]:
        """Grant a signed-in user or group read access to one published app (#739, #778)."""
        role = await asyncio.to_thread(require, project, "owner")
        if hub.app_access is None:
            raise HTTPException(404, "app-scoped access is not available on this hub")
        ctx = await hub.get(project)
        if view not in ctx.ws.graph.views:
            raise HTTPException(404, f"no view {view} in project {project}")

        if body.reads is not None or body.docs is not None:
            existing_ap = await asyncio.to_thread(hub.app_access.approved_outputs, project, view)
            target_reads = body.reads if body.reads is not None else (existing_ap["reads"] if existing_ap else [])
            target_docs = body.docs if body.docs is not None else (existing_ap["docs"] if existing_ap else [])
            clean_reads, clean_docs = await asyncio.to_thread(
                _validate_app_approvals, project, ctx, view, target_reads, target_docs
            )
        else:
            existing_ap = await asyncio.to_thread(hub.app_access.approved_outputs, project, view)
            if existing_ap is None:
                raise HTTPException(
                    400,
                    f"approve the explicit outputs for view {view} first (pass `reads` here or PUT .../access/outputs)",
                )
            clean_reads, clean_docs = existing_ap["reads"], existing_ap["docs"]

        clean_grant_role = await asyncio.to_thread(_validate_grant_role, project, view, body.role)

        principal_kind = body.kind
        if principal_kind == "user":
            if hub.users is None:
                raise HTTPException(400, "nobody signs in on this hub (see EXUVIA_AUTH)")
            u = hub.users.get(body.user) if body.user else (hub.users.by_email(body.email) if body.email else None)
            if u is None:
                raise HTTPException(404, f"no user {body.user or body.email}")
            if reason := await asyncio.to_thread(hub.check_sharing_broadening, project, add_user_id=u.id):
                raise HTTPException(409, reason)
            principal_id = u.id
        else:
            if not body.group:
                raise HTTPException(400, "group is required for kind='group'")
            if hub.groups is None:
                raise HTTPException(400, "groups are not available on this hub")
            try:
                hub.groups.describe(body.group)
            except KeyError as e:
                raise HTTPException(404, f"no group {body.group}") from e
            if reason := await asyncio.to_thread(hub.check_sharing_broadening, project, target_group=body.group):
                raise HTTPException(409, reason)
            principal_id = body.group

        if body.reads is not None or body.docs is not None:
            await asyncio.to_thread(
                hub.app_access.set_approved_outputs,
                project, view, clean_reads, clean_docs,
                approved_by=auth.current_id(), approved_by_user=auth.current_uid(),
            )
        grant = await asyncio.to_thread(
            hub.app_access.grant,
            project, view, principal_kind, principal_id,
            role=clean_grant_role,
            created_by=auth.current_id(), created_by_user=auth.current_uid(),
        )
        summary = await asyncio.to_thread(_describe_app_access, project, view, role, ctx)
        return {**summary, "grant": grant}

    @app.patch("/api/projects/{project}/apps/{view}/access/grants/{grant_id}")
    async def app_access_update_grant(project: str, view: str, grant_id: str, body: AppGrantRoleReq) -> dict[str, Any]:
        """Update the app role assigned to an active app-scoped reader grant (#778)."""
        role = await asyncio.to_thread(require, project, "owner")
        if hub.app_access is None:
            raise HTTPException(404, "app-scoped access is not available on this hub")
        clean_grant_role = await asyncio.to_thread(_validate_grant_role, project, view, body.role)
        updated = await asyncio.to_thread(hub.app_access.update_grant_role, project, view, grant_id, clean_grant_role)
        if updated is None:
            raise HTTPException(404, f"no active app access grant {grant_id}")
        ctx = await hub.get(project)
        summary = await asyncio.to_thread(_describe_app_access, project, view, role, ctx)
        return {**summary, "grant": updated}

    @app.delete("/api/projects/{project}/apps/{view}/access/grants/{grant_id}")
    async def app_access_revoke(project: str, view: str, grant_id: str) -> dict[str, Any]:
        """Revoke an app-scoped reader grant immediately (#739)."""
        role = await asyncio.to_thread(require, project, "owner")
        if hub.app_access is None:
            raise HTTPException(404, "app-scoped access is not available on this hub")
        if not await asyncio.to_thread(hub.app_access.revoke, project, view, grant_id):
            raise HTTPException(404, f"no active app access grant {grant_id}")
        ctx = await hub.get(project)
        return await asyncio.to_thread(_describe_app_access, project, view, role, ctx)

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
