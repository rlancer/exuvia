"""A hub's own routes, beside every project's (server.py's
``create_hub_app``): the project list, creating, forking, renaming and
deleting projects and applying a template, ``/api/tools`` and ``/api/guide``
for ``exuvia mcp --url <hub>``, ticking every schedule, the hub's state,
the admin page's settings and storage, export and import, and the hub's
own variables. ``create_hub_app`` adds them with ``_hub_routes``."""

from __future__ import annotations

import asyncio
import os
from typing import Any, Callable

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel

from . import auth, hosting, locks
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


class ProjectFork(BaseModel):
    id: str | None = None  # the copy's id; default: one made from its name
    name: str | None = None  # default: "Copy of <the original's name>"
    access: str | None = None  # as ProjectCreate's
    group: str | None = None  # as ProjectCreate's


class TemplateApply(BaseModel):
    template: str


class ProjectRename(BaseModel):
    name: str  # the display name; empty: back to the id


def _hub_routes(
    app: FastAPI, hub: Any, require: Callable[[str, str], str], note_use: Callable[[str, str], None],
    is_admin: Callable[[], bool], require_admin: Callable[[], None],
) -> None:
    """Add the hub's own routes to ``app``. ``require``, ``note_use``,
    ``is_admin`` and ``require_admin`` are create_hub_app's: a project's
    role check, its record of who used it, and who is a hub admin."""
    from .hub import StillInUse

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
