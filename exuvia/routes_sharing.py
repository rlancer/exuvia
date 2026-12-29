"""A hub's sharing and groups over HTTP: ``_sharing_routes`` (who a project
is shared with, general access, ownership, share links and ``/s/<token>``,
access requests; sharing.py) and ``_group_routes`` (groups, their people
and variables, and putting a project in one; groups.py).
``create_hub_app`` (server.py) installs both."""

from __future__ import annotations

import asyncio
import html
import time as _time
from dataclasses import replace
from typing import Any, Callable

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel, Field

from . import auth, locks, mail, tables
from .envvars import EnvError, public as envvars_public
from .project import NODE_NAME
from .routes_apps import APP_SCOPE
from .routes_base import EnvVarReq
from .sharing import GRANT_ROLES, LINK_COOKIE, MAX_LINK_DAYS, VIEWER_OPTIONS, at_least
from .table_grants import refusal


class ViewerOptions(BaseModel):
    run: bool | None = None  # viewers can run what a view offers
    chat: bool | None = None  # viewers can chat with the agent, which only reads


class SharingPatch(BaseModel):
    general: str | None = None  # private | view | edit
    viewers: ViewerOptions | None = None  # what viewers can do besides look; one left out stays as it is
    owner: str | None = None  # a user id: hand the project over


class ShareReq(BaseModel):
    user: str | None = None  # a user id, or
    email: str | None = None  # an email, for someone who may not have signed in yet
    role: str = "viewer"  # viewer | editor


class GroupCreate(BaseModel):
    name: str


class GroupPatch(BaseModel):
    name: str | None = None
    owner: str | None = None  # a user id: hand the group over


class ProjectGroupReq(BaseModel):
    group: str | None = None  # a group id; null: take the project out of its group


class LinkReq(BaseModel):
    name: str = ""
    expires_in_days: float | None = None  # unset: until revoked


class AccessReq(BaseModel):
    role: str = "viewer"
    option: str | None = None  # run | chat, asked for by a viewer, in place of a role
    message: str = ""


class ApproveReq(BaseModel):
    role: str | None = None  # default: what was asked for


class PublisherCreate(BaseModel):
    kind: str = "token"  # "token" | "user"
    name: str = ""
    user: str | None = None  # user id for kind="user"
    email: str | None = None  # email lookup for kind="user"
    nodes: list[str]


class PublisherPatch(BaseModel):
    name: str | None = None
    nodes: list[str] | None = None


class TableEditorAdd(BaseModel):
    user: str | None = None  # a user id, or
    email: str | None = None  # the email of someone who has signed in
    tables: list[str] = Field(min_length=1, max_length=200)


class TableEditorPatch(BaseModel):
    tables: list[str] = Field(min_length=1, max_length=200)


def _sharing_routes(app: FastAPI, hub: Any, require: Callable[[str, str], str], store: Callable[[], Any]) -> None:
    """The routes that share a hub project (sharing.py): who it is shared
    with, general access, ownership, share links and access requests. Only
    the owner (or an admin, or the hub's API token) changes them; anyone who
    can open the project sees who else can."""

    def by() -> str | None:
        return auth.current_uid()

    def people_on(sh: Any) -> None:
        if not sh.people:
            raise HTTPException(400, "nobody signs in on this hub (see EXUVIA_AUTH), so it is shared by link only")

    def answer(project: str) -> dict[str, Any]:
        sh = store()
        role = require(project, "viewer")
        manage = role == "owner"
        from .sharing import default_general

        out: dict[str, Any] = {
            "project": project, "you": role, "can_manage": manage, "people_enabled": sh.people,
            "default_access": default_general(), **sh.describe(project),
            "people": sh.members(project) if sh.people else [],
        }
        if manage:
            out["links"] = sh.links(project)
            out["requests"] = sh.requests(project) if sh.people else []
            out["option_requests"] = sh.option_requests(project) if sh.people else []
        return out

    @app.get("/api/projects/{project}/sharing")
    def sharing_get(project: str) -> dict[str, Any]:
        """Who the project is shared with and how. The owner also gets its
        share links and the access requests waiting for an answer."""
        return answer(project)

    @app.patch("/api/projects/{project}/sharing")
    def sharing_patch(project: str, body: SharingPatch) -> dict[str, Any]:
        """Change general access (``private``, ``view``, ``edit``), what
        viewers can do besides look (``viewers``: ``run``, ``chat``) or hand
        the project to another owner (the old owner stays on as an editor)."""
        sh = store()
        require(project, "owner")
        try:
            if body.general is not None:
                people_on(sh)
                if reason := hub.check_sharing_broadening(project, proposed_general=body.general):
                    raise HTTPException(409, reason)
                sh.set_general(project, body.general)
            if body.viewers is not None:
                people_on(sh)
                for option in VIEWER_OPTIONS:
                    on = getattr(body.viewers, option)
                    if on is None:
                        continue
                    waiting = sh.set_viewer_option(project, option, on, by=by())
                    mail.HubNotices(sh.users).option_on(
                        waiting, option, name=hub.project_name(project), link=mail.project_link(project),
                    )
            if body.owner is not None:
                people_on(sh)
                if reason := hub.check_sharing_broadening(project, new_owner=body.owner):
                    raise HTTPException(409, reason)
                before = sh.rules(project, fresh=True).owner_id
                sh.set_owner(project, body.owner, by=by())
                mail.HubNotices(sh.users).owner_changed(
                    before, body.owner, kind="project", name=hub.project_name(project), link=mail.project_link(project),
                )
        except KeyError:
            raise HTTPException(404, f"no user {body.owner}") from None
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        return answer(project)

    @app.put("/api/projects/{project}/sharing/people")
    def sharing_grant(project: str, body: ShareReq) -> dict[str, Any]:
        """Share the project with someone (or change their role): ``user`` is a
        user id, or ``email`` names someone who may not have signed in yet."""
        sh = store()
        require(project, "owner")
        people_on(sh)
        if reason := hub.check_sharing_broadening(project, add_user_id=body.user, add_email=body.email):
            raise HTTPException(409, reason)
        try:
            before = sh.rules(project, fresh=True).members
            principal = sh.grant(project, body.role, user_id=body.user, email=body.email, by=by())
        except KeyError:
            raise HTTPException(404, f"no user {body.user}") from None
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        mail.HubNotices(sh.users).granted(
            principal, before.get(principal), body.role,
            kind="project", name=hub.project_name(project), link=mail.project_link(project),
        )
        return answer(project)

    @app.delete("/api/projects/{project}/sharing/people/{principal}")
    def sharing_revoke(project: str, principal: str) -> dict[str, Any]:
        """Stop sharing with someone (``user:<id>`` or ``email:<address>``).
        Anyone can take themselves off a project they were shared on."""
        from .sharing import email_principal, user_principal

        sh = store()
        ident = auth.current()
        mine = bool(ident and ident.uid) and principal in (
            user_principal(ident.uid or ""), email_principal(ident.email or "") if ident and ident.email else "",
        )
        require(project, "viewer" if mine else "owner")
        if not sh.revoke(project, principal):
            raise HTTPException(404, f"project {project} is not shared with {principal}")
        return answer(project) if at_least(sh.current_role(project), "viewer") else {"ok": True, "left": True}

    @app.post("/api/projects/{project}/sharing/links", status_code=201)
    def sharing_link_create(project: str, body: LinkReq, request: Request) -> dict[str, Any]:
        """A read-only share link. ``token`` and ``url`` are in this answer only."""
        sh = store()
        require(project, "owner")
        if reason := hub.check_sharing_broadening(project, add_link=True):
            raise HTTPException(409, reason)
        expires = None
        if body.expires_in_days is not None:
            if not 0 < body.expires_in_days <= MAX_LINK_DAYS:
                raise HTTPException(400, f"expires_in_days must be more than 0 and at most {MAX_LINK_DAYS}")
            expires = _time.time() + body.expires_in_days * 86400
        row, token = sh.create_link(project, body.name, expires, by=by())
        return {**row, "token": token, "url": f"/s/{token}"}

    @app.delete("/api/projects/{project}/sharing/links/{lid}")
    def sharing_link_revoke(project: str, lid: str) -> dict[str, Any]:
        sh = store()
        require(project, "owner")
        if not sh.revoke_link(project, lid):
            raise HTTPException(404, f"no link {lid}")
        return answer(project)

    def ask_option(sh: Any, project: str, ident: auth.Identity, option: str, message: str) -> dict[str, Any]:
        if option not in VIEWER_OPTIONS:
            raise HTTPException(400, f"option must be one of {', '.join(VIEWER_OPTIONS)}")
        if not at_least(sh.role(project, replace(ident, link=None)), "viewer"):
            raise HTTPException(400, f"ask for view access to {project} first")
        if sh.viewer_may(project, ident, option):
            raise HTTPException(400, f"you can already {mail.OPTION_WORDS[option]} in {project}")
        if sh.request_option(project, ident.uid or "", option, message):  # asking again sends nothing new
            mail.HubNotices(sh.users).requested(
                sh.rules(project).owner_id, ident.uid or "", option, message,
                name=hub.project_name(project), link=mail.project_link(project),
                admin_link=mail.admin_project_link(project),
            )
        return {"ok": True, "requested_options": sh.options_asked(project, ident.uid or "")}

    @app.post("/api/projects/{project}/sharing/requests", status_code=201)
    def sharing_request(project: str, body: AccessReq) -> dict[str, Any]:
        """Ask the owner for ``role`` on a project you can't open (or only
        view), or, as a viewer, for an ``option``: to ``run`` what its views
        offer, or to ``chat`` with the agent."""
        from .hub import PROJECT_ID
        from .sharing import RANK

        sh = store()
        people_on(sh)
        ident = auth.current()
        if ident is None or not ident.uid:
            raise HTTPException(403, "sign in to request access")
        if not PROJECT_ID.match(project) or not hub.exists(project):
            raise HTTPException(404, f"no project {project}")
        if body.option is not None:
            return ask_option(sh, project, ident, body.option, body.message)
        if body.role not in GRANT_ROLES:
            raise HTTPException(400, f"role must be one of {', '.join(GRANT_ROLES)}")
        role = sh.current_role(project)
        if RANK[role] >= RANK[body.role]:
            raise HTTPException(400, f"you already have {role} access to {project}")
        asked = sh.request_of(project, ident.uid)
        sh.request_access(project, ident.uid, body.role, body.message)
        if asked is None or asked["role"] != body.role:  # asking again for the same role sends nothing new
            mail.HubNotices(sh.users).requested(
                sh.rules(project).owner_id, ident.uid, body.role, body.message,
                name=hub.project_name(project), link=mail.project_link(project),
                admin_link=mail.admin_project_link(project),
            )
        return {"ok": True, "requested": sh.request_of(project, ident.uid)}

    @app.post("/api/projects/{project}/sharing/requests/{uid}/approve")
    def sharing_approve(project: str, uid: str, body: ApproveReq) -> dict[str, Any]:
        sh = store()
        require(project, "owner")
        if reason := hub.check_sharing_broadening(project, add_user_id=uid):
            raise HTTPException(409, reason)
        try:
            asked = sh.request_of(project, uid)
            principal = sh.approve(project, uid, body.role, by=by())
        except KeyError:
            raise HTTPException(404, f"no request from {uid}") from None
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        mail.HubNotices(sh.users).granted(
            principal, None, body.role or (asked or {}).get("role") or "viewer",
            kind="project", name=hub.project_name(project), link=mail.project_link(project), approved=True,
        )
        return answer(project)

    @app.delete("/api/projects/{project}/sharing/requests/{uid}")
    def sharing_dismiss(project: str, uid: str, option: str | None = None) -> dict[str, Any]:
        """Dismiss a request (the owner), or withdraw your own: for access,
        or with ``option`` the one for ``run`` or ``chat``."""
        sh = store()
        ident = auth.current()
        mine = bool(ident and ident.uid == uid)
        if not mine:
            require(project, "owner")
        if not (sh.drop_request(project, uid) if option is None else sh.drop_option_request(project, uid, option)):
            raise HTTPException(404, f"no request from {uid}")
        return answer(project) if not mine else {"ok": True}

    @app.get("/s/{token}", include_in_schema=False)
    def share_link(token: str, request: Request, app: str | None = None) -> Any:
        """Open a share link: the browser keeps it in a cookie for that one
        project's pages and API, and lands on its workbench, or with
        ``?app=<view>`` on that one view as an app (full screen, no
        workbench around it)."""
        sh = hub.sharing
        project = sh.link_project(token) if sh is not None else None
        if project is None or not hub.exists(project):
            msg = "This share link doesn't work: it was revoked, it expired, or its project is gone. Ask whoever sent it for a new one."
            return HTMLResponse(f"<!doctype html><title>exuvia: link not found</title><p>{html.escape(msg)}</p>", status_code=404)
        # On an app's own host (apphosts.py) the link opens that app, and only
        # when it is a link to the app's project; the cookie covers the host.
        host_app = request.scope.get(APP_SCOPE)
        if host_app is not None and host_app["project"] != project:
            msg = "This share link is for another project than the app at this address."
            return HTMLResponse(f"<!doctype html><title>exuvia: link not found</title><p>{html.escape(msg)}</p>", status_code=404)
        to = "/" if host_app is not None else f"/p/{project}/"
        if app and NODE_NAME.match(app) and not (host_app is not None and app == host_app["view"]):
            to += f"?app={app}"  # a view name, so the address stays on this project
        resp = RedirectResponse(to, status_code=303)
        expires = sh.link_expiry(token)
        max_age = int(expires - _time.time()) if expires else 400 * 86400
        resp.set_cookie(LINK_COOKIE, token, max_age=max(max_age, 1), path="/" if host_app is not None else f"/p/{project}/",
                        httponly=True, samesite="lax", secure=request.url.scheme == "https")
        return resp

    def _validate_push_nodes(project: str, nodes: list[str]) -> list[str]:
        from .project import Project
        from .publishers import clean_nodes

        clean = clean_nodes(nodes)
        graph = Project(hub.root / project).load()
        for n in clean:
            node = graph.nodes.get(n)
            if node is None:
                raise HTTPException(400, f"no node named {n} in project {project}")
            if node.editable:
                raise HTTPException(400, f"node {n} is an editable table: people enter its rows, so nothing is pushed to it")
            if not node.push:
                raise HTTPException(400, f"node {n} is not a push node (push=True is required)")
        return clean

    def _enrich_publisher(row: dict[str, Any]) -> dict[str, Any]:
        out = dict(row)
        uid = out.get("user_id")
        if uid and hub.users is not None:
            u = hub.users.get(uid)
            if u is not None:
                out["user_name"] = u.name
                out["user_email"] = u.email
        return out

    @app.get("/api/projects/{project}/publishers")
    def publishers_list(project: str, include_revoked: bool = False) -> dict[str, Any]:
        """Scoped data publisher grants for push nodes in ``project`` (#740)."""
        from .project import Project

        role = require(project, "viewer")
        manage = role == "owner"
        graph = Project(hub.root / project).load()
        push_nodes = sorted(n.name for n in graph.nodes.values() if n.push and not n.editable)
        grants = (
            [_enrich_publisher(r) for r in hub.publishers.list_for_project(project, include_revoked=include_revoked)]
            if manage and hub.publishers is not None
            else []
        )
        return {
            "project": project,
            "can_manage": manage,
            "push_nodes": push_nodes,
            "publishers": grants,
        }

    @app.post("/api/projects/{project}/publishers", status_code=201)
    def publishers_create(project: str, body: PublisherCreate) -> dict[str, Any]:
        """Grant revocable publishing permission for named push nodes (#740)."""
        require(project, "owner")
        if hub.publishers is None:
            raise HTTPException(404, "publishers are not available on this hub")
        try:
            clean = _validate_push_nodes(project, body.nodes)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        kind = (body.kind or "token").strip().lower()
        if kind == "token":
            try:
                row, secret = hub.publishers.create_token(
                    project,
                    body.name,
                    clean,
                    created_by=auth.current_id(),
                    created_by_user=by(),
                )
            except ValueError as e:
                raise HTTPException(400, str(e)) from e
            return {**_enrich_publisher(row), "token": secret}
        if kind == "user":
            if hub.users is None:
                raise HTTPException(400, "nobody signs in on this hub (see EXUVIA_AUTH), so use kind='token'")
            u = None
            if body.user:
                u = hub.users.get(body.user)
            elif body.email:
                u = hub.users.by_email(body.email)
            else:
                raise HTTPException(400, "give user (user id) or email for kind='user'")
            if u is None:
                raise HTTPException(404, f"no user {body.user or body.email}")
            try:
                row = hub.publishers.create_user_grant(
                    project,
                    u.id,
                    clean,
                    name=body.name or u.name or u.email or "",
                    created_by=auth.current_id(),
                    created_by_user=by(),
                )
            except ValueError as e:
                raise HTTPException(400, str(e)) from e
            return _enrich_publisher(row)
        raise HTTPException(400, "kind must be 'token' or 'user'")

    @app.patch("/api/projects/{project}/publishers/{grant_id}")
    def publishers_update(project: str, grant_id: str, body: PublisherPatch) -> dict[str, Any]:
        """Update allowed push nodes or label for an active publisher grant."""
        require(project, "owner")
        if hub.publishers is None:
            raise HTTPException(404, "publishers are not available on this hub")
        clean = None
        if body.nodes is not None:
            try:
                clean = _validate_push_nodes(project, body.nodes)
            except ValueError as e:
                raise HTTPException(400, str(e)) from e
        row = hub.publishers.update(project, grant_id, nodes=clean, name=body.name)
        if row is None:
            raise HTTPException(404, f"no active publisher grant {grant_id}")
        return _enrich_publisher(row)

    @app.delete("/api/projects/{project}/publishers/{grant_id}")
    def publishers_revoke(project: str, grant_id: str) -> dict[str, Any]:
        """Revoke a publisher grant immediately."""
        require(project, "owner")
        if hub.publishers is None:
            raise HTTPException(404, "publishers are not available on this hub")
        if not hub.publishers.revoke(project, grant_id):
            raise HTTPException(404, f"no active publisher grant {grant_id}")
        return {"ok": True, "id": grant_id, "revoked": True}

    # -- who fills in an editable table without editing the project (table_grants.py) --

    def _sources(project: str, ws: Any, names: list[str]) -> dict[str, str | None]:
        """The tables to give, each with the node its rows are about. 400 for one that can't be."""
        out: dict[str, str | None] = {}
        for name in names:
            try:
                node = tables.table(ws, name)
            except KeyError as e:
                raise HTTPException(400, str(e.args[0])) from e
            except tables.TableError as e:
                raise HTTPException(400, str(e)) from e
            if reason := refusal(hub.app_access, project, ws.graph, name):
                raise HTTPException(400, reason)
            out[name] = node.editable["rows_from"]
        return out

    def _table_editors(project: str, ws: Any) -> dict[str, Any]:
        ws.graph = ws.project.load()
        editable = {n.name: n for n in ws.graph.nodes.values() if n.editable and not n.parse_error}
        people = []
        for g in hub.table_grants.list_for_project(project):
            u = hub.users.get(g["user_id"]) if hub.users is not None else None
            people.append({
                "id": g["id"], "user": {"id": g["user_id"], "name": u.name if u else g["user_id"], "email": u.email if u else None},
                "created_at": g["created_at"], "created_by": g["created_by"], "last_used": g["last_used"],
                # Why each does not do what it did when it was given, if so.
                "tables": [
                    {"name": t, "problem": "gone" if t not in editable else "source" if editable[t].editable["rows_from"] not in (None, src) else None}
                    for t, src in sorted(g["tables"].items())
                ],
            })
        return {
            "project": project, "editors": people,
            "tables": [
                {"name": n.name, "source": n.editable["rows_from"], "shows": tables.shown_columns(ws, n.editable),
                 "refused": refusal(hub.app_access, project, ws.graph, n.name)}
                for n in sorted(editable.values(), key=lambda n: n.name)
            ],
        }

    async def _table_ws(project: str) -> Any:
        await asyncio.to_thread(require, project, "owner")
        return (await hub.get(project)).ws

    @app.get("/api/projects/{project}/table-editors")
    async def table_editors(project: str) -> dict[str, Any]:
        """Who may fill in which editable tables without being an editor, and
        the tables there are, each with the columns it shows of the node it is about."""
        ws = await _table_ws(project)
        return await asyncio.to_thread(_table_editors, project, ws)

    @app.post("/api/projects/{project}/table-editors", status_code=201)
    async def table_editors_add(project: str, body: TableEditorAdd) -> dict[str, Any]:
        """Let someone who has signed in fill in ``tables``, beside any they
        have. Giving one again approves the node it is about now."""
        ws = await _table_ws(project)

        def give() -> dict[str, Any]:
            if hub.users is None:
                raise HTTPException(400, "nobody signs in on this hub (see EXUVIA_AUTH), so there is nobody to give a table to")
            if not body.user and not body.email:
                raise HTTPException(400, "give user (a user id) or email")
            u = hub.users.get(body.user) if body.user else hub.users.by_email(body.email or "")
            if u is None:
                raise HTTPException(404, f"no user {body.user or body.email}: they have to sign in once first")
            if reason := hub.check_sharing_broadening(project, add_user_id=u.id):
                raise HTTPException(409, reason)
            try:
                grant, new = hub.table_grants.give(
                    project, u.id, _sources(project, ws, body.tables), created_by=auth.current_id(), created_by_user=by())
            except ValueError as e:
                raise HTTPException(400, str(e)) from e
            if new:
                mail.HubNotices(hub.users).tables_given(u.id, new, name=hub.project_name(project), project=project)
            return {"id": grant["id"], **_table_editors(project, ws)}

        return await asyncio.to_thread(give)

    @app.patch("/api/projects/{project}/table-editors/{grant_id}")
    async def table_editors_update(project: str, grant_id: str, body: TableEditorPatch) -> dict[str, Any]:
        """Leave a person these of their tables, and take the others back."""
        ws = await _table_ws(project)

        def change() -> dict[str, Any]:
            try:
                grant = hub.table_grants.keep(project, grant_id, body.tables)
            except ValueError as e:
                raise HTTPException(409, str(e)) from e
            if grant is None:
                raise HTTPException(404, f"no table editor {grant_id}")
            return _table_editors(project, ws)

        return await asyncio.to_thread(change)

    @app.delete("/api/projects/{project}/table-editors/{grant_id}")
    async def table_editors_remove(project: str, grant_id: str) -> dict[str, Any]:
        """Take a person's tables back, at once. What they entered stays."""
        ws = await _table_ws(project)
        if not await asyncio.to_thread(hub.table_grants.revoke, project, grant_id):
            raise HTTPException(404, f"no table editor {grant_id}")
        return await asyncio.to_thread(_table_editors, project, ws)


def _group_routes(app: FastAPI, hub: Any, require: Callable[[str, str], str], role_on: Callable[[str], str | None]) -> None:
    """The routes of a hub's groups (groups.py): anyone signed in creates
    one; its owner manages its people; its editors set its variables and,
    with the project's owner, put projects in it."""

    def by() -> str | None:
        return auth.current_uid()

    def group_role(gid: str, need: str) -> str:
        """The request's role on a group, at least ``need`` (404: no such
        group, or one the request has no role on; 403: not enough)."""
        gs = hub.groups
        role = gs.role(gid, auth.current())
        if role is None:
            raise HTTPException(404, f"no group {gid}")
        if not at_least(role, need):
            what = "change its variables or projects" if need == "editor" else "do that"
            raise HTTPException(403, f"only an {'editor' if need == 'editor' else 'owner'} of group "
                                     f"{gs.describe(gid)['name']} can {what}")
        return role

    def people_on() -> None:
        if not hub.groups.people:
            raise HTTPException(400, "nobody signs in on this hub (see EXUVIA_AUTH), so a group has no people to add")

    def env_answer(gid: str) -> dict[str, Any]:
        return {"variables": envvars_public(hub.group_env(gid).rows()), "requests": []}

    def answer(gid: str) -> dict[str, Any]:
        gs = hub.groups
        role = group_role(gid, "viewer")
        projects = []
        for pid in gs.projects(gid):
            if hub.exists(pid):
                projects.append({"id": pid, "name": hub.project_name(pid), "access": role_on(pid)})
        return {
            **gs.describe(gid), "you": role, "can_edit": at_least(role, "editor"), "can_manage": role == "owner",
            "people_enabled": gs.people, "people": gs.members(gid) if gs.people else [],
            "projects": projects, **env_answer(gid),
        }

    def env_error(e: Exception) -> HTTPException:
        return HTTPException(400, str(e))

    @app.get("/api/groups")
    def groups_list() -> dict[str, Any]:
        """The groups this request has a role on."""
        gs = hub.groups
        ident = auth.current()
        return {"groups": gs.visible(ident), "can_create": ident is None or bool(ident.uid), "people": gs.people}

    @app.post("/api/groups", status_code=201)
    def group_create(body: GroupCreate) -> dict[str, Any]:
        """A new group, owned by whoever creates it."""
        ident = auth.current()
        if ident is not None and not ident.uid:
            raise HTTPException(403, "sign in to create a group")
        try:
            gid = hub.groups.create(body.name, by())
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        return answer(gid)

    @app.get("/api/groups/{gid}")
    def group_get(gid: str) -> dict[str, Any]:
        """The group: its owner and people, its projects and its variables
        (names, and plain values: a secret's value is never sent back)."""
        return answer(gid)

    @app.patch("/api/groups/{gid}")
    def group_patch(gid: str, body: GroupPatch) -> dict[str, Any]:
        """Rename the group, or hand it to another owner (the old owner stays
        on as an editor)."""
        gs = hub.groups
        group_role(gid, "owner")
        try:
            if body.name is not None:
                gs.rename(gid, body.name)
            if body.owner is not None:
                people_on()
                if reason := hub.check_group_broadening(gid, new_owner=body.owner):
                    raise HTTPException(409, reason)
                before = (gs.describe(gid)["owner"] or {}).get("id")
                gs.set_owner(gid, body.owner, by=by())
                mail.HubNotices(gs.users).owner_changed(
                    before, body.owner, kind="group", name=gs.describe(gid)["name"], link=mail.group_link(gid),
                )
        except KeyError:
            raise HTTPException(404, f"no user {body.owner}") from None
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        hub.env_changed(gs.projects(gid))
        return answer(gid)

    @app.delete("/api/groups/{gid}")
    def group_delete(gid: str) -> dict[str, Any]:
        """Delete the group and its variables. Its projects stay, outside any group."""
        group_role(gid, "owner")
        projects = hub.groups.delete(gid)
        if hub.app_access is not None:
            hub.app_access.forget_group(gid)
        hub.env_changed(projects)
        return {"ok": True, "projects": projects}

    @app.put("/api/groups/{gid}/people")
    def group_grant(gid: str, body: ShareReq) -> dict[str, Any]:
        """Add someone to the group (or change their role): a ``viewer`` can
        open its projects, an ``editor`` can change and run them and set the
        group's variables."""
        gs = hub.groups
        group_role(gid, "owner")
        people_on()
        if reason := hub.check_group_broadening(gid, add_user_id=body.user, add_email=body.email):
            raise HTTPException(409, reason)
        try:
            before = {m["principal"]: m["role"] for m in gs.members(gid)}
            principal = gs.grant(gid, body.role, user_id=body.user, email=body.email, by=by())
        except KeyError:
            raise HTTPException(404, f"no user {body.user}") from None
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        mail.HubNotices(gs.users).granted(
            principal, before.get(principal), body.role, kind="group", name=gs.describe(gid)["name"],
            link=mail.group_link(gid),
        )
        return answer(gid)

    @app.delete("/api/groups/{gid}/people/{principal}")
    def group_revoke(gid: str, principal: str) -> dict[str, Any]:
        """Take someone off the group. Anyone can leave a group they are in."""
        from .sharing import email_principal, user_principal

        gs = hub.groups
        ident = auth.current()
        mine = bool(ident and ident.uid) and principal in (
            user_principal(ident.uid or ""), email_principal(ident.email or "") if ident and ident.email else "",
        )
        group_role(gid, "viewer" if mine else "owner")
        if not gs.revoke(gid, principal):
            raise HTTPException(404, f"group {gid} has no {principal}")
        return answer(gid) if gs.role(gid, auth.current()) else {"ok": True, "left": True}

    @app.get("/api/groups/{gid}/env")
    def group_env_list(gid: str) -> dict[str, Any]:
        group_role(gid, "viewer")
        return env_answer(gid)

    @app.put("/api/groups/{gid}/env/{name}")
    def group_env_put(gid: str, name: str, body: EnvVarReq) -> dict[str, Any]:
        """Set one of the group's variables: every project in it gets it,
        unless the project sets the same name itself."""
        group_role(gid, "editor")
        try:
            hub.group_env(gid).set(name, body.value, body.secret, auth.current_id())
        except EnvError as e:
            raise env_error(e) from e
        hub.env_changed(hub.groups.projects(gid))
        return env_answer(gid)

    @app.delete("/api/groups/{gid}/env/{name}")
    def group_env_delete(gid: str, name: str) -> dict[str, Any]:
        group_role(gid, "editor")
        if hub.group_env(gid).delete(name):
            hub.env_changed(hub.groups.projects(gid))
        return env_answer(gid)

    @app.put("/api/projects/{project}/group")
    def project_group(project: str, body: ProjectGroupReq) -> dict[str, Any]:
        """Put a project in a group, move it to another, or (``group``: null)
        take it out. Adding needs editor on the group and ownership of the
        project: the group's people get their role on the project, and
        everyone who can edit the project can read the group's secrets.
        Taking it out needs either."""
        gs = hub.groups
        require(project, "viewer")
        locks.refuse(hub.locks, project)
        ident = auth.current()
        mine = role_on(project) == "owner"
        current = gs.group_of(project, fresh=True)
        target = body.group or None
        if current is not None and current["id"] == target:
            return {"project": project, "group": current}
        if current is not None and not mine and not at_least(gs.role(current["id"], ident), "editor"):
            raise HTTPException(
                403, f"only the owner of project {project} or an editor of group {current['name']} can take it out of the group")
        if target is not None:
            role = gs.role(target, ident)
            if role is None:
                raise HTTPException(404, f"no group {target}")
            if not at_least(role, "editor"):
                raise HTTPException(403, f"only an editor of group {gs.describe(target)['name']} can add projects to it")
            if not mine:
                raise HTTPException(
                    403, f"only the owner of project {project} can put it in a group: the group's people get access "
                         "to it, and its editors can read the group's secrets")
            if reason := hub.check_sharing_broadening(project, target_group=target):
                raise HTTPException(409, reason)
        gs.set_project_group(project, target, by=by())
        hub.env_changed([project])
        return {"project": project, "group": gs.group_of(project, fresh=True)}
