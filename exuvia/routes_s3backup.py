"""The admin page's routes for the hub's backups in a bucket (s3backup.py),
added by ``create_hub_app`` with ``_s3_backup_routes``. For who may export
the hub: an admin, or the operator. Where the backups go and how often is the
server's environment, which nothing here changes."""

from __future__ import annotations

import asyncio
import os
import tempfile
from pathlib import Path
from typing import Any, Callable

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel
from starlette.background import BackgroundTask

from .artifacts import ArtifactStoreError
from .s3backup import S3Backup, S3BackupError, time_of


class S3BackupRun(BaseModel):
    # True: answer once it is made, with how it went; false: make it in the background.
    wait: bool = False


def _s3_backup_routes(app: FastAPI, hub: Any, require_admin: Callable[[], None]) -> None:
    def configured() -> S3Backup:
        if hub.s3_backup is None:
            raise HTTPException(409, "this hub has no bucket to back up to: set EXUVIA_BACKUP_S3 on the server")
        return hub.s3_backup

    @app.get("/api/admin/s3-backup")
    async def s3_backup_status() -> dict[str, Any]:
        """Where the hub's backups go, how the last one went and every one in the bucket."""
        require_admin()
        if hub.s3_backup is None:
            return {"configured": False}
        return await asyncio.to_thread(hub.s3_backup.status)

    @app.post("/api/admin/s3-backup/run")
    async def s3_backup_run(body: S3BackupRun) -> dict[str, Any]:
        """"Back up now", whenever the next one is due."""
        require_admin()
        backup = configured()
        try:
            if body.wait:
                ok = await backup.run()
                return {"ok": ok, "error": None if ok else backup.last_error}
            backup.run_soon()
        except S3BackupError as e:
            raise HTTPException(409, str(e)) from e
        return {"ok": True, "started": True}

    @app.get("/api/admin/s3-backup/{name}")
    async def s3_backup_download(name: str) -> FileResponse:
        """One backup, as ``POST /api/hub/import`` takes it."""
        require_admin()
        backup = configured()
        if time_of(name) is None:
            raise HTTPException(404, f"no backup {name}")
        fd, tmp = tempfile.mkstemp(prefix="exuvia-s3-backup-", suffix=".tar.gz")
        os.close(fd)
        path = Path(tmp)
        try:
            found = await asyncio.to_thread(backup.store.fetch, name, path)
        except (ArtifactStoreError, httpx.TransportError) as e:
            path.unlink(missing_ok=True)
            if "InvalidObjectState" in str(e):
                raise HTTPException(
                    409, f"{name} is archived (Glacier Flexible Retrieval or Deep Archive) and can't be read until it is "
                    f"restored: aws s3api restore-object --bucket {backup.store.bucket} --key {backup.store.prefix}{name} "
                    "--restore-request Days=7, then download it again once S3 has it ready (hours)",
                ) from e
            raise HTTPException(502, f"could not download {name} from {backup.store.describe()}: {e}") from e
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        if not found:
            path.unlink(missing_ok=True)
            raise HTTPException(404, f"no backup {name}")
        return FileResponse(
            path, media_type="application/gzip", filename=name, background=BackgroundTask(path.unlink, missing_ok=True),
        )
