"""Restricted hub secrets and database connections. A grant is to one
project and one resource id. Recreating a name never restores old grants.
A database's value is its sealed login, or the name of a file that holds it
(credfiles.py).
"""

from __future__ import annotations

import time
import uuid
from pathlib import Path
from typing import Any

from . import credfiles, envvars
from .db import HubRecordStore


class ResourceStore(HubRecordStore):
    ARCHIVE_WHAT = "hub resources"
    TABLES = {
        "hub_resources": """create table if not exists hub_resources (
            scope text not null, id text not null, name text not null,
            kind text not null, value text not null,
            updated_at double precision not null, updated_by text,
            primary key (scope, id), unique (scope, name)
        )""",
        "resource_access": """create table if not exists resource_access (
            scope text not null, resource text not null, project text not null,
            status text not null, updated_at double precision not null, updated_by text,
            primary key (scope, resource, project)
        )""",
    }
    INDEXES = ("create index if not exists resource_projects on resource_access(scope, project)",)

    # The credential files the operator approved, by name (credfiles.from_env).
    files: dict[str, Path] = {}

    def _file(self, kind: str, value: str) -> dict[str, Any]:
        """For the admin: the file a connection is bound to, and what is wrong with it now."""
        if kind == "secret" or not value.startswith(credfiles.PREFIX):
            return {"file": None, "problem": None}
        name, problem = value.removeprefix(credfiles.PREFIX), None
        try:
            credfiles.read(self.files, name, kind)
        except credfiles.CredentialFileError as e:
            problem = f"The credential file {name} {e}."
        return {"file": name, "problem": problem}

    def catalog(self, project: str | None = None) -> list[dict[str, Any]]:
        if project is not None:
            return self._q(
                "select r.id, r.name, r.kind, a.status from hub_resources r left join resource_access a "
                "on a.scope=r.scope and a.resource=r.id and a.project=? where r.scope=? order by r.name",
                (project, self.scope))
        rows = self._q("select id, name, kind, value, updated_at, updated_by from hub_resources "
                       "where scope=? order by name", (self.scope,))
        access = {r["id"]: [] for r in rows}
        for a in self._q("select resource, project, status, updated_at, updated_by from resource_access "
                         "where scope=? order by project", (self.scope,)):
            rid = a.pop("resource")
            if rid in access:
                access[rid].append(a)
        return [{**r, **self._file(r["kind"], r.pop("value")), "access": access[r["id"]]} for r in rows]

    def name(self, rid: str) -> str | None:
        rows = self._q("select name from hub_resources where scope=? and id=?", (self.scope, rid))
        return rows[0]["name"] if rows else None

    def create(self, name: str, kind: str, value: str, by: str | None) -> None:
        if not self._q(
            "insert into hub_resources (scope,id,name,kind,value,updated_at,updated_by) values (?,?,?,?,?,?,?) "
            "on conflict (scope,name) do nothing returning id",
            (self.scope, uuid.uuid4().hex, name, kind, value, time.time(), by)
        ):
            raise ValueError("That name is already in use. Replace the saved value to keep its grants.")

    def rotate(self, rid: str, kind: str, value: str, by: str | None) -> None:
        if not self._q("update hub_resources set value=?,updated_at=?,updated_by=? "
                       "where scope=? and id=? and kind=? returning id",
                       (value, time.time(), by, self.scope, rid, kind)):
            raise ValueError("No such resource of this kind.")

    def delete(self, rid: str) -> None:
        with self.db.transaction():
            self._q("delete from hub_resources where scope=? and id=?", (self.scope, rid))
            self._q("delete from resource_access where scope=? and resource=?", (self.scope, rid))

    def forget_project(self, project: str) -> None:
        self._q("delete from resource_access where scope=? and project=?", (self.scope, project))

    def access(self, rid: str, project: str, status: str, by: str | None) -> None:
        # A repeated request cannot demote an existing grant.
        conflict = ("do update set status=excluded.status, updated_at=excluded.updated_at, "
                    "updated_by=excluded.updated_by" if status == "granted" else "do nothing")
        with self.db.transaction():
            lock = " for update" if self.db.dialect == "postgres" else ""
            if not self._q("select id from hub_resources where scope=? and id=?" + lock, (self.scope, rid)):
                raise ValueError("No such hub resource.")
            self._q("insert into resource_access (scope,resource,project,status,updated_at,updated_by) "
                    "values (?,?,?,?,?,?) on conflict (scope,resource,project) " + conflict,
                    (self.scope, rid, project, status, time.time(), by))

    def remove(self, rid: str, project: str, status: str) -> None:
        # Dismissing or withdrawing a request must never revoke a grant.
        self._q("delete from resource_access where scope=? and resource=? and project=? and status=?",
                (self.scope, rid, project, status))

    def _granted(self, project: str, condition: str, *args: str) -> list[dict[str, Any]]:
        return self._q(
            "select r.name,r.kind,r.value,r.updated_at,r.updated_by from hub_resources r join resource_access a "
            "on a.scope=r.scope and a.resource=r.id where r.scope=? and a.project=? and a.status='granted' "
            "and " + condition + " order by r.name", (self.scope, project, *args))

    def secrets(self, project: str, keys: envvars.Keyring) -> list[dict[str, Any]]:
        rows = self._granted(project, "r.kind='secret'")
        for r in rows:
            r.update(secret=True, readable=True, source="hub", restricted=True)
            try:
                r["value"] = keys.open(r["value"])
            except envvars.SecretsKeyError as e:
                r.update(value=None, readable=False, problem=str(e))
        return rows

    def connection(self, project: str, name: str, keys: envvars.Keyring) -> tuple[str, str] | None:
        rows = self._granted(project, "r.kind in ('postgres','oracle') and r.name=?", name)
        if not rows:
            return None
        kind, value = rows[0]["kind"], rows[0]["value"]
        if value.startswith(credfiles.PREFIX):
            return kind, credfiles.read(self.files, value.removeprefix(credfiles.PREFIX), kind)
        return kind, keys.open(value)

    def reseal(self, keys: envvars.Keyring) -> list[str]:
        stuck = []
        for r in self._q("select id,name,value from hub_resources where scope=?", (self.scope,)):
            if keys.is_current(r["value"]) or r["value"].startswith(credfiles.PREFIX):
                continue
            try:
                value = keys.seal(keys.open(r["value"]))
            except envvars.SecretsKeyError:
                stuck.append(r["name"])
                continue
            self._q("update hub_resources set value=? where scope=? and id=? and value=?",
                    (value, self.scope, r["id"], r["value"]))
        return stuck
