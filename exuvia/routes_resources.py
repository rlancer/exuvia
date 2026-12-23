"""Restricted hub resources. Only the admin sees other projects' grants."""

from __future__ import annotations

import json
from typing import Any, Callable, Literal

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from . import auth, envvars


class ResourceValue(BaseModel):
    kind: Literal["secret", "postgres", "oracle"]
    value: str
    user: str = ""
    password: str = ""

    def sealed(self, keys: envvars.Keyring) -> str:
        value = envvars.normalize(envvars.check_value(self.value))
        if not value:
            raise ValueError("Enter a value.")
        if self.kind == "postgres" and not value.startswith(("postgresql://", "postgres://")):
            raise ValueError("Enter a PostgreSQL connection URL.")
        if self.kind == "oracle":
            if not self.user.strip() or not self.password:
                raise ValueError("Enter the Oracle user and password.")
            value = json.dumps(dict(dsn=value, user=self.user.strip(), password=self.password))
        return keys.seal(envvars.check_value(value))


class NewResource(ResourceValue):
    name: str


def resource_routes(app: FastAPI, hub: Any, require: Callable, require_admin: Callable) -> None:
    from .hub import PROJECT_ID

    store = hub.resources
    admin = "/api/admin/resources"
    catalog = "/api/projects/{project}/resources"

    @app.get(admin)
    def resources():
        require_admin()
        return store.catalog()

    @app.post(admin)
    def create(body: NewResource):
        require_admin()
        try:
            name = envvars.check_name(body.name)
            store.create(name, body.kind, body.sealed(hub.keyring), auth.current_id())
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        if body.kind != "secret":
            hub.source_pool.start()
        return store.catalog()

    @app.put(admin + "/{rid}")
    def rotate(rid: str, body: ResourceValue):
        require_admin()
        try:
            store.rotate(rid, body.kind, body.sealed(hub.keyring), auth.current_id())
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        hub.env_changed()
        return store.catalog()

    @app.delete(admin + "/{rid}")
    def delete(rid: str):
        require_admin()
        store.delete(rid)
        hub.env_changed()
        return store.catalog()

    @app.get(catalog)
    def project_resources(project: str):
        require(project, "editor")
        return store.catalog(project)

    @app.put(catalog + "/{rid}/request")
    def request(project: str, rid: str):
        require(project, "editor")
        try:
            store.access(rid, project, "pending", auth.current_id())
        except ValueError as exc:
            raise HTTPException(404, str(exc)) from exc
        return store.catalog(project)

    @app.delete(catalog + "/{rid}/request")
    def withdraw(project: str, rid: str):
        require(project, "editor")
        store.remove(rid, project, "pending")
        return store.catalog(project)

    @app.put(admin + "/{rid}/grants/{project}")
    async def grant(project: str, rid: str):
        require_admin()  # whatever their own role on the project
        # Serialize with deletion and recreation under the same project id.
        async with hub._project_lock(project):
            if not PROJECT_ID.match(project) or not hub.exists(project):
                raise HTTPException(404, f"no project {project}")
            try:
                store.access(rid, project, "granted", auth.current_id())
            except ValueError as exc:
                raise HTTPException(404, str(exc)) from exc
        hub.env_changed([project])
        return store.catalog()

    @app.delete(admin + "/{rid}/grants/{project}")
    def revoke(project: str, rid: str):
        require_admin()
        store.remove(rid, project, "granted")
        hub.env_changed([project])
        return store.catalog()

    @app.delete(admin + "/{rid}/requests/{project}")
    def dismiss(project: str, rid: str):
        require_admin()
        store.remove(rid, project, "pending")
        return store.catalog()
