"""The "Mirror my code" routes (mirrors.py), added by ``create_hub_app`` with
``_mirror_routes``: each person's own mirror at ``/api/mirror``, and the list
of everyone's for an admin at ``/api/admin/mirrors``. A share link gets
nothing here; an agent token can read a mirror and push it now, but not
change it (it holds the person's credential)."""

from __future__ import annotations

import asyncio
import os
from typing import Any, Callable

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel
from starlette.background import BackgroundTask

from . import auth
from .backup import BackupError
from .mirror import MirrorError
from .mirrors import OPERATOR, Mirror


class MirrorSettings(BaseModel):
    # Each left out stays as it is.
    remote: str | None = None  # "" removes it
    branch: str | None = None
    username: str | None = None  # "" goes back to the default
    token: str | None = None  # "" removes the saved one
    enabled: bool | None = None


class MirrorRun(BaseModel):
    projects: list[str] | None = None  # default: every project in the mirror
    # True: push now and answer how it went; false: due at once, in the background.
    wait: bool = False


class MirrorProject(BaseModel):
    included: bool | None = None
    folder: str | None = None  # only before the project's first push


def _mirror_routes(app: FastAPI, hub: Any, require_admin: Callable[[], None]) -> None:
    def mine(change: bool = False) -> Mirror:
        """The request's own mirror: the person signed in, or the operator."""
        if hub.mirrors is None:
            raise HTTPException(404, "this hub has no code mirrors (EXUVIA_MIRRORS=off)")
        ident = auth.current()
        if ident is None:
            return hub.mirrors.of(OPERATOR)
        if ident.method == "link" or not ident.uid:
            raise HTTPException(403, "sign in to mirror your code")
        if change and ident.method == "token":
            raise HTTPException(403, "an agent token cannot change your mirror: it holds your credential. Change it signed in")
        return hub.mirrors.of(ident.uid)

    def status(m: Mirror) -> dict[str, Any]:
        out = m.status()
        ident = auth.current()
        out["can_edit"] = ident is None or ident.method != "token"
        return out

    @app.get("/api/mirror")
    async def mirror_status() -> dict[str, Any]:
        m = mine()
        return await asyncio.to_thread(status, m)

    @app.put("/api/mirror")
    async def mirror_configure(body: MirrorSettings) -> dict[str, Any]:
        m = mine(change=True)
        try:
            await asyncio.to_thread(
                m.configure, remote=body.remote, branch=body.branch, username=body.username,
                token=body.token, enabled=body.enabled, by=auth.current_id(),
            )
        except BackupError as e:
            raise HTTPException(400, str(e)) from e
        return await asyncio.to_thread(status, m)

    @app.delete("/api/mirror")
    async def mirror_disconnect() -> dict[str, Any]:
        m = mine(change=True)
        await asyncio.to_thread(m.disconnect)
        return await asyncio.to_thread(status, m)

    @app.post("/api/mirror/run")
    async def mirror_run(body: MirrorRun) -> dict[str, Any]:
        """"Push now": every project in the mirror, even those unchanged since their last push."""
        m = mine()
        if not await asyncio.to_thread(m.enabled):
            raise HTTPException(409, "your mirror is not switched on")
        if body.wait:
            outcome = await m.run(body.projects, force=True)
            return {"ok": outcome.ok, "error": outcome.error, "projects": outcome.projects}
        await asyncio.to_thread(m.mark_pending, True)
        return {"ok": True, "started": True}

    @app.patch("/api/mirror/projects/{project}")
    async def mirror_project(project: str, body: MirrorProject) -> dict[str, Any]:
        m = mine(change=True)
        if not hub.exists(project):
            raise HTTPException(404, f"no project {project}")
        eligible = {p["id"]: p for p in await asyncio.to_thread(m.eligible)}
        if project not in eligible and (body.included or body.folder is not None):
            raise HTTPException(403, f"you can mirror only projects you can edit, and you cannot edit {project}")
        try:
            if project in eligible:
                p = eligible[project]
                await asyncio.to_thread(m.store.ensure, [(project, p["name"], p["owned"])])
            await asyncio.to_thread(m.store.set_project, project, included=body.included, folder=body.folder)
        except KeyError:
            raise HTTPException(404, f"{project} is not in your mirror") from None
        except BackupError as e:
            raise HTTPException(400, str(e)) from e
        if body.included:
            await asyncio.to_thread(m.note_saved, project)
        return await asyncio.to_thread(status, m)

    @app.get("/api/mirror/bundle")
    async def mirror_bundle() -> FileResponse:
        """The history of every project you can edit, each in its mirror folder,
        as one ``git bundle`` (``git clone -b exuvia <file>``), set up or not."""
        m = mine()
        try:
            path, failed = await asyncio.to_thread(m.bundle)
        except MirrorError as e:
            raise HTTPException(409, str(e)) from e
        headers = {"X-Bundle-Failed": ",".join(failed)} if failed else None
        return FileResponse(
            path, media_type="application/x-git-bundle", filename="exuvia-code.bundle", headers=headers,
            background=BackgroundTask(os.unlink, path),
        )

    @app.get("/api/admin/mirrors")
    async def mirrors_overview() -> dict[str, Any]:
        """Everyone's mirror, for an admin: where each person's code goes."""
        require_admin()
        if hub.mirrors is None:
            return {"available": False, "mirrors": []}
        return {"available": True, "mirrors": await asyncio.to_thread(hub.mirrors.overview)}
