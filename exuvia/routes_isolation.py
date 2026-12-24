"""Which projects must run in a worker pool of their own (isolation.py): for hub admins."""

from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from . import auth
from .admin import shown_url
from .executor import RemoteExecutor


class Requirement(BaseModel):
    pool: str


def isolation_routes(app: FastAPI, hub: Any, require_admin: Callable) -> None:
    from .hub import PROJECT_ID

    path = "/api/admin/isolation"

    def problem(pool: Any) -> str | None:
        worker = RemoteExecutor(pool.url, pool.token, pool=pool.name)
        try:
            return worker.check()
        finally:
            worker.close()

    def state() -> dict[str, Any]:
        """The pools with what is wrong with each now, and which project needs which."""
        pools = list(hub.isolation.pools.values())
        with ThreadPoolExecutor(max_workers=8) as threads:
            problems = list(threads.map(problem, pools))
        shared = bool(os.environ.get("EXUVIA_EXECUTOR_URL"))
        return {
            "pools": [{"name": p.name, "url": shown_url(p.url), "problem": why}
                      for p, why in zip(pools, problems, strict=True)],
            "projects": hub.isolation.required(),
            # Where the projects with no pool run.
            "others": "executor" if shared else "nowhere" if hub.isolation.local_off() else "server",
        }

    @app.get(path)
    def isolation():
        require_admin()
        return state()

    @app.put(path + "/{project}")
    async def require(project: str, body: Requirement):
        require_admin()
        async with hub._project_lock(project):  # not while it is deleted, or made again
            if not PROJECT_ID.match(project) or not hub.exists(project):
                raise HTTPException(404, f"no project {project}")
            try:
                hub.isolation.require(project, body.pool, auth.current_id())
            except ValueError as e:
                raise HTTPException(400, str(e)) from e
        return {"projects": hub.isolation.required()}

    @app.delete(path + "/{project}")
    def release(project: str):
        require_admin()
        hub.isolation.forget_project(project)
        return {"projects": hub.isolation.required()}
