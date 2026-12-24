"""Restricted hub resources. Only the admin sees other projects' grants."""

from __future__ import annotations

import json
from typing import Any, Callable, Collection, Literal

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from . import auth, clickhouse, credfiles, envvars


class ResourceValue(BaseModel):
    kind: Literal["secret", "postgres", "oracle", "clickhouse"]
    value: str = ""
    user: str = ""
    password: str = ""
    # Instead of the login itself: the name of a file the operator approved (credfiles.py).
    file: str = ""

    def stored(self, keys: envvars.Keyring, files: Collection[str]) -> str:
        if self.file:
            if self.kind == "secret":
                raise ValueError("Only a database connection can use a credential file.")
            if self.value or self.user or self.password:
                raise ValueError("Give a credential file or a login, not both.")
            if self.file not in files:
                raise ValueError(f"The operator has not approved a credential file with that name ({credfiles.ENV}).")
            return credfiles.PREFIX + self.file
        value = envvars.normalize(envvars.check_value(self.value))
        if not value:
            raise ValueError("Enter a value.")
        if self.kind == "postgres" and not value.startswith(("postgresql://", "postgres://")):
            raise ValueError("Enter a PostgreSQL connection URL.")
        if self.kind == "clickhouse":
            clickhouse.parse(value)
        if self.kind == "oracle":
            if not self.user.strip() or not self.password:
                raise ValueError("Enter the Oracle user and password.")
            value = json.dumps(dict(dsn=value, user=self.user.strip(), password=self.password))
        return keys.seal(envvars.check_value(value))


class Limit(BaseModel):
    # How many queries a connection runs at once, over all projects. None: any number.
    max_queries: int | None = Field(None, ge=1, le=1000)


class NewResource(ResourceValue, Limit):
    name: str


def resource_routes(app: FastAPI, hub: Any, require: Callable, require_admin: Callable) -> None:
    from .hub import PROJECT_ID

    admin = "/api/admin/resources"
    catalog = "/api/projects/{project}/resources"

    @app.get(admin)
    def resources():
        require_admin()
        return hub.resources.catalog()

    @app.get("/api/admin/connection-files")
    def connection_files():
        """The names a connection can be bound to, never where the files are."""
        require_admin()
        return sorted(hub.resources.files)

    @app.post(admin)
    def create(body: NewResource):
        require_admin()
        try:
            name = envvars.check_name(body.name)
            hub.resources.create(name, body.kind, body.stored(hub.keyring, hub.resources.files), auth.current_id(),
                                 body.max_queries)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        if body.kind != "secret":
            hub.source_pool.start()
        return hub.resources.catalog()

    @app.put(admin + "/{rid}")
    def rotate(rid: str, body: ResourceValue):
        require_admin()
        try:
            hub.resources.rotate(rid, body.kind, body.stored(hub.keyring, hub.resources.files), auth.current_id())
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        hub.env_changed()
        return hub.resources.catalog()

    @app.put(admin + "/{rid}/limit")
    def limit(rid: str, body: Limit):
        require_admin()
        try:
            hub.resources.limit(rid, body.max_queries)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return hub.resources.catalog()

    @app.delete(admin + "/{rid}")
    def delete(rid: str):
        require_admin()
        hub.resources.delete(rid)
        hub.env_changed()
        return hub.resources.catalog()

    @app.get(catalog)
    def project_resources(project: str):
        require(project, "editor")
        return hub.resources.catalog(project)

    @app.put(catalog + "/{rid}/request")
    def request(project: str, rid: str):
        require(project, "editor")
        try:
            hub.resources.access(rid, project, "pending", auth.current_id())
        except ValueError as exc:
            raise HTTPException(404, str(exc)) from exc
        return hub.resources.catalog(project)

    @app.delete(catalog + "/{rid}/request")
    def withdraw(project: str, rid: str):
        require(project, "editor")
        hub.resources.remove(rid, project, "pending")
        return hub.resources.catalog(project)

    @app.put(admin + "/{rid}/grants/{project}")
    async def grant(project: str, rid: str):
        require_admin()  # whatever their own role on the project
        # Serialize with deletion and recreation under the same project id.
        async with hub._project_lock(project):
            if not PROJECT_ID.match(project) or not hub.exists(project):
                raise HTTPException(404, f"no project {project}")
            try:
                hub.resources.access(rid, project, "granted", auth.current_id())
            except ValueError as exc:
                raise HTTPException(404, str(exc)) from exc
        hub.env_changed([project])
        return hub.resources.catalog()

    @app.delete(admin + "/{rid}/grants/{project}")
    def revoke(project: str, rid: str):
        require_admin()
        hub.resources.remove(rid, project, "granted")
        hub.env_changed([project])
        return hub.resources.catalog()

    @app.delete(admin + "/{rid}/requests/{project}")
    def dismiss(project: str, rid: str):
        require_admin()
        hub.resources.remove(rid, project, "pending")
        return hub.resources.catalog()
