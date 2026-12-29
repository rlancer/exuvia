"""A hub's own routes, beside every project's (server.py's
``create_hub_app``): the project list, creating, forking, renaming and
deleting projects and applying a template, ``/api/tools`` and ``/api/guide``
for ``exuvia mcp --url <hub>``, ticking every schedule, the hub's state,
the admin page's settings, storage and audit log, export and import, and the hub's
own variables. ``create_hub_app`` adds them with ``_hub_routes``."""

from __future__ import annotations

import asyncio
import os
import tempfile
from pathlib import Path
from typing import Any, Callable, Literal
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel
from starlette.background import BackgroundTask

from . import audit, auth, hosting, locks, transfer
from .agent_mcp import enabled as agent_mcp_enabled
from .backup import BackupRefused
from .envvars import EnvError, public as envvars_public
from .routes_auth import _auth_method
from .routes_base import EnvVarReq, _origin
from .sharing import at_least


# Kept under 300 characters with its JSON: an old client shows only that much.
HUB_GUIDE_HINT = (
    "This is an exuvia hub. MCP for a whole hub needs exuvia 0.3.11 or newer: "
    "use `uvx exuvia@latest mcp --url <hub>`, or run `uv tool upgrade exuvia` or `pipx upgrade exuvia`. "
    "For one project, use <hub>/p/<project>."
)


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
    # An export link (another hub's export_project) to make it from
    # (transfer.py): the hub downloads it. Not with `template`.
    from_export: str | None = None


class ProjectExport(BaseModel):
    tier: str = "code"  # code | full (a hub admin's)


class ProjectFork(BaseModel):
    id: str | None = None  # the copy's id; default: one made from its name
    name: str | None = None  # default: "Copy of <the original's name>"
    access: str | None = None  # as ProjectCreate's
    group: str | None = None  # as ProjectCreate's


class TemplateApply(BaseModel):
    template: str


class ProjectRename(BaseModel):
    name: str  # the display name; empty: back to the id


class ActionHandoffReq(BaseModel):
    label: str
    tx: str | None = None
    confirmed: bool = False


def _visible_projects_for(hub: Any) -> Callable[[], list[dict[str, Any]]]:
    def visible_projects() -> list[dict[str, Any]]:
        ident = auth.current()
        show_meta = ident is None or ident.method != "link"
        has_integs, conns_by_project = (
            hub.integrations.connected_by_project()
            if show_meta and hub.integrations is not None
            else (False, {})
        )
        listed = [
            {
                **p,
                "group": hub.groups.group_of(p["id"]),
                **({"project_instance": pi} if show_meta and (pi := hub.project_instance(p["id"])) is not None else {}),
                **({"integrations": conns_by_project.get(p["id"], [])} if has_integs else {}),
            }
            for p in hub.list()
        ]
        if hub.sharing is None:
            return listed
        seen = hub.sharing.overview([p["id"] for p in listed], ident)
        return [{**p, **seen[p["id"]]} for p in listed if p["id"] in seen]

    return visible_projects


def _hub_routes(
    app: FastAPI, hub: Any, require: Callable[[str, str], str], note_use: Callable[[str, str], None],
    is_admin: Callable[[], bool], require_admin: Callable[[], None], *, bind_visible: bool = True,
) -> None:
    """Add the hub's own routes to ``app``. ``require``, ``note_use``,
    ``is_admin`` and ``require_admin`` are create_hub_app's: a project's
    role check, its record of who used it, and who is a hub admin."""
    from .hub import StillInUse

    visible_projects = _visible_projects_for(hub)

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
        if given := given_tables(out["projects"]):
            out["tables"] = given
        if agent_mcp_enabled():
            # The MCP servers an admin offers everyone (agent_mcp.py): how many, and whether the caller changes them.
            ident = auth.current()
            out["agent_mcp"] = {
                "presets": len(hub.mcp.presets()),
                "can_edit": is_admin() and not (ident is not None and ident.method == "token"),
            }
        if hub.integrations is not None:
            ident = auth.current()
            if ident is None or ident.method != "link":
                catalog = hub.integrations.catalog_summary()
                if catalog:
                    out["integrations"] = catalog
        if hub.sharing is not None:
            from .sharing import new_project_general

            # What the New project dialog starts at: whoever creates it owns it.
            owned = auth.current_uid() is not None
            out["sharing"] = {"people": hub.sharing.people, "default_access": new_project_general(owned)}
        return out

    def given_tables(projects: list[dict[str, Any]]) -> list[dict[str, str]]:
        """The editable tables the caller was given to fill in (table_grants.py),
        in projects they don't edit themselves."""
        edits = {p["id"] for p in projects if p.get("access") in (None, "editor", "owner")}
        return [
            {"project": pid, "project_name": hub.project_name(pid), "table": t}
            for pid, names in hub.table_grants.all_given(auth.current()).items() if pid not in edits and hub.exists(pid)
            for t in names
        ]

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

    if bind_visible:
        hub.visible = visible_projects  # the hub's MCP lists the same projects (mcp_http.py)

    @app.get("/api/working")
    def working() -> dict[str, Any]:
        """The projects this request can open that an outside agent (MCP) is
        working in now (agentwork.py): cheap, for the home page to ask often."""
        busy = hub.working()
        if busy and hub.sharing is not None:
            seen = hub.sharing.overview(list(busy), auth.current())
            busy = {k: v for k, v in busy.items() if k in seen}
        return {"working": busy}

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

    def require_creator(owner: str | None = None) -> None:
        ident = auth.current()
        if ident is not None and not ident.uid:
            raise HTTPException(403, "sign in to create a project")
        if owner is not None and ident is not None and ident.role != "admin":
            raise HTTPException(403, "only an admin (or the hub's API token) can create a project for someone else")

    @app.post("/api/projects")
    async def project_create(body: ProjectCreate) -> dict[str, Any]:
        require_creator(body.owner)
        group = body.group or None
        check_new_group(group)
        if body.from_export:
            if body.template:
                raise HTTPException(400, "give template or from_export, not both")
            limit = max(transfer.max_bytes("full") if is_admin() else 0, transfer.max_bytes("code"))
            try:
                path = await transfer.fetch(body.from_export, allow_private=transfer.private_allowed(_auth_method()),
                                            limit=limit)
            except transfer.TransferError as e:
                raise HTTPException(e.status, str(e)) from e
            try:
                return await import_from(path, body.id, body.name, body.access, body.owner, group)
            finally:
                path.unlink(missing_ok=True)
        pid = body.id or hosting.new_project_id(body.name, set(hub.ids()))
        try:
            await hub.create(pid, body.name, body.template, access=body.access, owner=body.owner)
        except FileExistsError as e:
            raise HTTPException(409, f"project {pid} already exists") from e
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        return await started(pid, group, {"id": pid, "name": (await hub.get(pid)).ws.project.name})

    async def import_from(
        path: Any, pid: str | None, name: str | None, access: str | None, owner: str | None, group: str | None,
    ) -> dict[str, Any]:
        """A new project from the export at ``path`` (Hub.import_archive): a
        full one only for a hub admin."""
        try:
            archive = await asyncio.to_thread(transfer.read_archive, path)
        except transfer.TransferError as e:
            raise HTTPException(e.status, str(e)) from e
        if archive.tier == "full" and not is_admin():
            raise HTTPException(403, "only a hub admin can import a full export: it carries run history and outputs")
        source = archive.manifest.get("source") or {}
        default = name or f"copy of {source.get('name') or source.get('project') or 'project'}"
        pid = pid or hosting.new_project_id(default, set(hub.ids()))
        try:
            out = await hub.import_archive(archive, pid, name, access=access, owner=owner)
        except FileExistsError as e:
            raise HTTPException(409, f"project {pid} already exists") from e
        except transfer.TransferError as e:
            raise HTTPException(e.status, str(e)) from e
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        out = await started(pid, group, out)
        if group is not None:  # what the group gives it is no longer needed
            waiting = {r["name"] for r in (await hub.get(pid)).ws.env_state()["requests"]}
            out["needs"] = [n for n in out["needs"] if n in waiting]
        return out

    @app.post("/api/projects/import")
    async def project_import(
        request: Request, id: str | None = None, name: str | None = None, access: str | None = None,
        group: str | None = None,
    ) -> dict[str, Any]:
        """A new project from an export uploaded as the request's body (the
        .zip export_project's link gives, or the workbench's code download):
        as creating one, and a full export only for a hub admin. Never
        replaces a project: the new one gets an id of its own."""
        require_creator()
        group = group or None
        check_new_group(group)
        limit = max(transfer.max_bytes("full") if is_admin() else 0, transfer.max_bytes("code"))
        fd, name_ = tempfile.mkstemp(prefix="exuvia-upload-", suffix=".zip")
        os.close(fd)
        path = Path(name_)
        try:
            got = 0
            with open(path, "wb") as f:
                async for chunk in request.stream():
                    got += len(chunk)
                    if got > limit:
                        raise HTTPException(413, f"the upload is larger than this hub takes ({limit // (1 << 20)} MB)")
                    f.write(chunk)
            return await import_from(path, id or None, name or None, access or None, None, group)
        finally:
            path.unlink(missing_ok=True)

    def hub_url(request: Request) -> str:
        return (os.environ.get("EXUVIA_PUBLIC_URL") or "").strip().rstrip("/") or str(request.base_url).rstrip("/")

    @app.post("/api/projects/{project}/export")
    async def project_export(project: str, body: ProjectExport, request: Request) -> dict[str, Any]:
        """A link to download the project as an export (transfer.py) for
        another hub's create_project (from_export) or a local backup: a code
        export for anyone who can edit it, a full one for a hub admin. The
        link lasts 10 minutes, works without signing in and stops working
        once the project's code changes."""
        if body.tier not in transfer.TIERS:
            raise HTTPException(400, f"tier must be one of {', '.join(transfer.TIERS)}")
        await asyncio.to_thread(require, project, "editor")
        if body.tier == "full" and not is_admin():
            raise HTTPException(403, "only a hub admin can export a project in full: it carries run history and outputs")
        ctx = await hub.get(project)
        revision = await asyncio.to_thread(transfer.latest_revision, ctx.ws)
        key = await asyncio.to_thread(hub.keyring.current)
        token = transfer.link_token(key, project=project, tier=body.tier, revision=revision, by=auth.current_uid())
        path = f"{transfer.LINK_PREFIX}{token}"
        return {"project": project, "tier": body.tier, "revision": revision, "path": path,
                "url": f"{hub_url(request)}{path}", "expires_in": transfer.LINK_TTL_S}

    @app.get(transfer.LINK_PREFIX + "{token}")
    async def project_export_download(token: str, request: Request) -> FileResponse:
        """An export link's archive, built now. Needs no sign-in (the link is
        the credential), but whoever made it must still be allowed to."""
        try:
            link = transfer.open_link(await asyncio.to_thread(hub.keyring.keys), token)
        except transfer.TransferError as e:
            raise HTTPException(e.status, str(e)) from e
        project, tier = link["project"], link["tier"]
        if not hub.exists(project):
            raise HTTPException(404, f"no project {project}")
        ident = None
        if link["by"] is not None and hub.users is not None:
            user = hub.users.get(link["by"])
            if user is None or user.disabled:
                raise HTTPException(403, "whoever made this export link can no longer open the project")
            ident = auth.Identity(user=user.name, email=user.email, method="token", uid=user.id, role=user.role,
                                  acting=(auth.EVERYWHERE,))  # an admin's link opens what they made it for
        with auth.signed_in(ident):
            await asyncio.to_thread(require, project, "editor")
            if tier == "full" and not is_admin():
                raise HTTPException(403, "whoever made this export link is no longer a hub admin")
        ctx = await hub.get(project)
        if await asyncio.to_thread(transfer.latest_revision, ctx.ws) != link["revision"]:
            raise HTTPException(410, "the project's code has changed since this export link was made: make a new one")
        sharing = await asyncio.to_thread(sharing_of, project) if tier == "full" else None
        fetch_output = None
        from .artifacts import artifact_key, artifact_store

        store = artifact_store()
        if store is not None:
            def fetch_output(rel: str, dest: Path) -> bool:
                key = artifact_key(project, rel)
                return bool(key) and store.fetch(key, dest)
        path, filename, _ = await asyncio.to_thread(
            transfer.build, ctx.ws, tier, project_id=project, hub_url=hub_url(request), sharing=sharing,
            fetch_output=fetch_output,
        )
        return FileResponse(path, media_type="application/zip", filename=filename, background=BackgroundTask(os.unlink, path))

    def sharing_of(project: str) -> dict[str, Any] | None:
        """Who a project is shared with, by email, for a full export."""
        if hub.sharing is None:
            return None
        about = hub.sharing.describe(project)
        owner = about.get("owner") or {}
        members = [{"email": m["user"]["email"], "role": m["role"]}
                   for m in hub.sharing.members(project) if m["user"].get("email")]
        return {"owner": owner.get("email"), "general": about.get("general"), "members": members}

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
        locks.refuse(hub.locks, project)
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
        locks.refuse(hub.locks, project)
        try:
            await hub.delete(project)
        except (StillInUse, BackupRefused) as e:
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

        return {"groups": settings(_auth_method(), run_identity_issuer=hub.run_identity)}

    @app.get("/api/admin/storage")
    async def admin_storage() -> dict[str, Any]:
        """What the hub keeps on disk, for the admin page (storage.hub_report):
        every project's size by kind, the shared folders and the disk."""
        require_admin()
        from .storage import hub_report

        return await asyncio.to_thread(hub_report, hub.root, hub.list())

    @app.get("/api/admin/audit")
    def admin_audit(
        q: str = "", outcome: Literal["ok", "denied"] | None = None, since: float | None = None, until: float | None = None,
        before: str | None = None, limit: int = Query(100, ge=1, le=audit.MAX_PAGE),
    ) -> dict[str, Any]:
        """The hub's audit log (audit.py), newest first. ``q``: words an entry
        has in its person, action, project, target or detail. ``since`` and
        ``until``: Unix seconds. ``next``: pass it as ``before`` for the
        entries after these (null: there are no more)."""
        require_admin()
        rows = hub.audit.page(q=q, outcome=outcome, since=since, until=until, before=before, limit=limit)
        return {"entries": rows, "next": rows[-1]["id"] if len(rows) == limit else None, "days": hub.audit.days}

    @app.get("/api/admin/audit/export")
    def admin_audit_export(
        format: Literal["csv", "jsonl"] = "csv", q: str = "", outcome: Literal["ok", "denied"] | None = None,
        since: float | None = None, until: float | None = None,
    ) -> StreamingResponse:
        """Every entry that matches, as a file. The export is an entry of its own."""
        require_admin()
        found = hub.audit.each(q=q, outcome=outcome, since=since, until=until)
        lines, media = (audit.as_csv(found), "text/csv") if format == "csv" else (audit.as_jsonl(found), "application/jsonl")
        return StreamingResponse(lines, media_type=media, headers={
            "Content-Disposition": f'attachment; filename="exuvia-audit.{format}"', "Cache-Control": "no-store"})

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

    @app.post("/api/projects/{project}/actions/handoff", dependencies=[Depends(_origin)])
    def project_action_handoff(project: str, body: ActionHandoffReq, request: Request) -> JSONResponse:
        """Mint a short-lived, single-use project identity handoff code after
        explicit user confirmation (#587). Never mints on GET or without
        ``confirmed=True``, rejects cross-site browser requests, and requires
        signed-in editor access."""
        sfs = (request.headers.get("sec-fetch-site") or "").strip().lower()
        if sfs == "cross-site":
            raise HTTPException(403, "cross-site handoff requests are not allowed")
        req_origin = (request.headers.get("origin") or "").strip().rstrip("/")
        if req_origin:
            expected = hub_url(request).rstrip("/")
            req_host_origin = f"{request.url.scheme}://{request.headers.get('host') or request.url.netloc}".rstrip("/")
            if req_origin not in (expected, req_host_origin):
                raise HTTPException(403, "handoff confirmation must come from the hub's own origin")
        if not body.confirmed:
            raise HTTPException(400, "explicit user confirmation is required before starting a handoff")
        ident = auth.current()
        if ident is None or not ident.uid or ident.method in ("link", "token"):
            raise HTTPException(403, "sign in in a browser to confirm a project identity handoff")
        if hub.users is None:
            raise HTTPException(404, "project identity handoffs require user sign-in (EXUVIA_AUTH=headers or oidc)")
        user = hub.users.get(ident.uid)
        if user is None or user.disabled:
            raise HTTPException(403, "your account is disabled")
        require(project, "editor")
        link = hosting.handoff_action(body.label)
        if link is None or link.handoff is None:
            raise HTTPException(404, f"no handoff action {body.label!r}")
        if hub.handoffs is None:
            raise HTTPException(404, "project identity handoffs are not available on this hub")
        tx_in = body.tx
        if tx_in is not None:
            tx_in = tx_in.strip()
            if not (16 <= len(tx_in) <= 128) or any(ord(c) < 33 or ord(c) == 127 for c in tx_in):
                raise HTTPException(400, "tx must be a 16-128 character non-whitespace token")
        pi = hub.project_instance(project)
        if not pi:
            raise HTTPException(404, f"no project {project}")
        h = link.handoff
        code, tx_val, exp = hub.handoffs.create(
            audience=h.audience,
            destination_origin=h.origin,
            callback_url=h.callback,
            action=h.action,
            sub=user.id,
            user_name=user.name,
            user_email=user.email,
            project=project,
            project_instance=pi,
            tx=tx_in,
            ttl=h.ttl,
        )
        parts = urlsplit(h.callback)
        qs = [
            (k, v)
            for k, v in parse_qsl(parts.query, keep_blank_values=True)
            if k not in ("code", "tx", "project", "project_instance", "action")
        ]
        qs.extend([
            ("code", code),
            ("tx", tx_val),
            ("project", project),
            ("project_instance", pi),
            ("action", h.action),
        ])
        redirect_url = urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(qs), ""))
        return JSONResponse(
            {
                "redirect_url": redirect_url,
                "tx": tx_val,
                "expires_at": exp,
                "destination_origin": h.origin,
                "callback": h.callback,
                "audience": h.audience,
                "action": h.action,
                "project": project,
                "project_instance": pi,
            },
            headers={"Cache-Control": "no-store"},
        )
