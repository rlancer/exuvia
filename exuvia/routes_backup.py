"""The admin page's "Backup to git" routes (backup.py), added by
``create_hub_app`` with ``_backup_routes``. Hub admins (or the operator) only:
the backup covers every project on the hub. The settings take a credential,
so an agent's token cannot change them."""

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


class BackupSettings(BaseModel):
    # Each left out stays as it is.
    remote: str | None = None  # "" removes it
    branch: str | None = None
    username: str | None = None  # "" goes back to the default
    token: str | None = None  # "" removes the saved one
    enabled: bool | None = None


class BackupRun(BaseModel):
    projects: list[str] | None = None  # default: every project
    # True: back up now and answer how it went; false: due at once, in the background.
    wait: bool = False


class BackupProject(BaseModel):
    included: bool | None = None
    folder: str | None = None  # only before the project's first backup


def _backup_routes(app: FastAPI, hub: Any, is_admin: Callable[[], bool], require_admin: Callable[[], None]) -> None:
    def require_settings_admin() -> None:
        ident = auth.current()
        if not is_admin() or (ident is not None and ident.method == "token"):
            raise HTTPException(403, "only a hub admin, signed in, can change the backup: it holds a credential")

    def status() -> dict[str, Any]:
        out = hub.backup.status()
        out["can_edit"] = is_admin() and not ((ident := auth.current()) is not None and ident.method == "token")
        return out

    @app.get("/api/admin/backup")
    async def backup_status() -> dict[str, Any]:
        require_admin()
        return await asyncio.to_thread(status)

    @app.put("/api/admin/backup")
    async def backup_configure(body: BackupSettings) -> dict[str, Any]:
        require_settings_admin()
        try:
            await asyncio.to_thread(
                hub.backup.configure, remote=body.remote, branch=body.branch, username=body.username,
                token=body.token, enabled=body.enabled, by=auth.current_id(),
            )
        except BackupError as e:
            raise HTTPException(400, str(e)) from e
        return await asyncio.to_thread(status)

    @app.delete("/api/admin/backup")
    async def backup_disconnect() -> dict[str, Any]:
        require_settings_admin()
        await asyncio.to_thread(hub.backup.disconnect)
        return await asyncio.to_thread(status)

    @app.post("/api/admin/backup/run")
    async def backup_run(body: BackupRun) -> dict[str, Any]:
        """"Back up now": every project, even those unchanged since their last backup."""
        require_admin()
        if not await asyncio.to_thread(hub.backup.enabled):
            raise HTTPException(409, "the backup is not switched on")
        if body.wait:
            outcome = await hub.backup.run(body.projects, force=True)
            return {"ok": outcome.ok, "error": outcome.error, "projects": outcome.projects}
        await asyncio.to_thread(hub.backup.mark_pending, True)
        return {"ok": True, "started": True}

    @app.patch("/api/admin/backup/projects/{project}")
    async def backup_project(project: str, body: BackupProject) -> dict[str, Any]:
        require_settings_admin()
        if not hub.exists(project):
            raise HTTPException(404, f"no project {project}")
        try:
            await asyncio.to_thread(hub.backup.store.ensure, [(project, hub.project_name(project))])
            await asyncio.to_thread(hub.backup.store.set_project, project, included=body.included, folder=body.folder)
        except BackupError as e:
            raise HTTPException(400, str(e)) from e
        if body.included:
            await asyncio.to_thread(hub.backup.note_saved, project)
        return await asyncio.to_thread(status)

    @app.get("/api/admin/backup/bundle")
    async def backup_bundle() -> FileResponse:
        """Every project's code history as one ``git bundle`` (``git clone -b
        exuvia <file>``), whether or not the backup is set up."""
        require_admin()
        try:
            path, failed = await asyncio.to_thread(hub.backup.bundle)
        except MirrorError as e:
            raise HTTPException(409, str(e)) from e
        headers = {"X-Bundle-Failed": ",".join(failed)} if failed else None
        return FileResponse(
            path, media_type="application/x-git-bundle", filename="exuvia-code.bundle", headers=headers,
            background=BackgroundTask(os.unlink, path),
        )
