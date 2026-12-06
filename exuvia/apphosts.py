"""App addresses: a hub view as an app at a hostname of its own.

With ``EXUVIA_APPS_DOMAIN`` set (``apps.example.com``), a project's owner can
give one of its views a name, and ``https://<name>.apps.example.com/`` opens
that view as an app: full screen, without the workbench, as
``/p/<project>/?app=<view>`` does on the hub's own address. The proxy in
front sends every ``*.apps.example.com`` to the hub (a wildcard DNS record
and a wildcard certificate); the hub reads the ``Host`` header and serves the
project the name belongs to.

* **Names** are DNS labels (``a-z``, ``0-9``, ``-``), unique on the hub. A
  project can have several, each opening one of its views. A name stays with
  its project until the owner removes it or the project is deleted; a view
  renamed or deleted under it leaves the address showing that the view is
  missing.
* **Access** is the project's: an app address lets in exactly who the
  project's own address does. The host is a browser origin of its own, so a
  browser signs in there afresh: through the sign-in proxy (whose cookie has
  to cover the apps domain), the API token (``?token=``) or a share link
  opened on the app's address (``https://<name>.apps.example.com/s/<token>``).
* **What the host serves**: ``/`` (the app), the project's own API under
  ``/p/<project>/api`` and ``/p/<project>/mcp``, the hub's ``/api`` (who is
  signed in, sharing), ``/assets`` and ``/s/<token>``. Every other path is a
  404: the workbench and other projects stay on the hub's address.
* ``EXUVIA_PUBLIC_URL`` (the hub's own address) is required with it: the app
  links back to the workbench there, and app addresses take its scheme and port.
  The hub's host may sit in the apps domain (``exuvia-dev.example.com`` with
  ``EXUVIA_APPS_DOMAIN=example.com``): that exact host stays the hub's, and
  its first label can't be an app's name.

The names live beside the hub's groups (``.exuvia/hub.db`` or the shared
``EXUVIA_DB``) and travel in hub exports. Each server answers a host from
memory for SEEN_EVERY, so with several replicas a new name can take that
long to reach the others.
"""

from __future__ import annotations

import os
import re
import threading
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from .db import HubRecordStore
from .users import SEEN_EVERY

NAME = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
# Names that read as the hub's own or the domain's: never an app's.
RESERVED = frozenset({"www", "api", "admin", "app", "apps", "assets", "hub", "mail", "mcp", "static", "status"})
DOMAIN = re.compile(r"^(?=.{1,240}$)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$")

TABLES = {
    "project_apps": """create table if not exists project_apps (
    scope text not null default '',
    name text not null,          -- the host's first label: <name>.<EXUVIA_APPS_DOMAIN>
    project text not null,
    view text not null,
    created_at double precision not null,
    created_by text,
    primary key (scope, name)
)""",
}
INDEXES = ("create index if not exists project_apps_project on project_apps(scope, project)",)


@dataclass(frozen=True)
class AppsConfig:
    """``EXUVIA_APPS_DOMAIN`` and the hub's own address, checked."""

    domain: str
    hub_url: str  # EXUVIA_PUBLIC_URL, without a trailing slash
    scheme: str
    port: int | None = None  # EXUVIA_PUBLIC_URL's: apps are reached through the same proxy
    # The hub's own host's first label when that host is <label>.<domain>: a
    # name that is never an app's, so the hub's address stays the hub's.
    hub_label: str | None = None

    @property
    def reserved(self) -> frozenset[str]:
        """Names no app can have on this hub."""
        return RESERVED | {self.hub_label} if self.hub_label else RESERVED

    def url(self, name: str) -> str:
        return f"{self.scheme}://{name}.{self.domain}{f':{self.port}' if self.port else ''}/"

    def name_of(self, host: str | None) -> str | None:
        """The app name a ``Host`` header asks for (None: not an app host)."""
        if not host:
            return None
        h = host.strip().lower()
        if h.startswith("["):
            return None
        h = (h.rsplit(":", 1)[0] if ":" in h else h).rstrip(".")
        suffix = "." + self.domain
        if not h.endswith(suffix):
            return None
        name = h[: -len(suffix)]
        return name if NAME.match(name) and name != self.hub_label else None


def apps_config() -> AppsConfig | None:
    """The app addresses' settings, or None when ``EXUVIA_APPS_DOMAIN`` is
    not set. SystemExit when they don't make sense."""
    raw = os.environ.get("EXUVIA_APPS_DOMAIN", "").strip().lower().rstrip(".")
    if not raw:
        return None
    domain = raw.removeprefix("*.").removeprefix(".")
    if not DOMAIN.match(domain):
        raise SystemExit(f"EXUVIA_APPS_DOMAIN must be a domain name like apps.example.com, not {raw!r}")
    hub_url = os.environ.get("EXUVIA_PUBLIC_URL", "").strip().rstrip("/")
    parts = urlsplit(hub_url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise SystemExit(
            "EXUVIA_APPS_DOMAIN needs EXUVIA_PUBLIC_URL, the hub's own address (https://exuvia.example.com): "
            "apps link back to the workbench there"
        )
    # The hub's host may be a sibling of the apps (exuvia-dev.example.com
    # beside repo-dash.example.com): its label is then the hub's, not an app's.
    host = parts.hostname.rstrip(".")
    label = host[: -len(domain) - 1] if host.endswith("." + domain) else None
    hub_label = label if label and NAME.match(label) else None
    return AppsConfig(domain=domain, hub_url=hub_url, scheme=parts.scheme, port=parts.port, hub_label=hub_label)


def check_name(name: str, reserved: frozenset[str] = RESERVED) -> str:
    """A name as stored (lower case); ValueError when it can't be one."""
    n = name.strip().lower()
    if not NAME.match(n):
        raise ValueError(
            f"{name!r} can't be an app name: use 1 to 63 of a-z, 0-9 and -, starting and ending with a letter or digit"
        )
    if n in reserved:
        raise ValueError(f"{n!r} is reserved: pick another name")
    return n


class NameTaken(ValueError):
    """The name is another project's."""


@dataclass(frozen=True)
class AppName:
    name: str
    project: str
    view: str


class AppStore(HubRecordStore):
    TABLES, INDEXES = TABLES, INDEXES
    ARCHIVE_WHAT = "app addresses"

    def __init__(self, db: Any, scope: str = "", owns_db: bool = False):
        super().__init__(db, scope, owns_db)
        self.reserved = RESERVED  # the server sets AppsConfig.reserved: the hub's own label too
        self._lock = threading.Lock()
        # name -> (the app or None, when read)
        self._seen: dict[str, tuple[AppName | None, float]] = {}

    def _replaced(self, data: dict[str, list[dict[str, Any]]]) -> None:
        self._forget_seen()

    def _forget_seen(self) -> None:
        with self._lock:
            self._seen.clear()

    def lookup(self, name: str, now: float | None = None) -> AppName | None:
        """The app a name opens, answered from memory for SEEN_EVERY."""
        now = time.time() if now is None else now
        with self._lock:
            hit = self._seen.get(name)
        if hit is not None and now - hit[1] < SEEN_EVERY:
            return hit[0]
        rows = self._q("select name, project, view from project_apps where scope=? and name=?", (self.scope, name))
        app = AppName(**rows[0]) if rows else None
        with self._lock:
            self._seen[name] = (app, now)
        return app

    def of_project(self, project: str) -> list[dict[str, Any]]:
        return self._q(
            "select name, view, created_at, created_by from project_apps where scope=? and project=? order by name",
            (self.scope, project),
        )

    def all(self) -> list[dict[str, Any]]:
        """Every name on the hub, for the admin page."""
        return self._q(
            "select name, project, view, created_at, created_by from project_apps where scope=? order by name",
            (self.scope,),
        )

    def put(self, project: str, name: str, view: str, by: str | None = None, now: float | None = None) -> dict[str, Any]:
        """Give ``view`` of ``project`` the name, or point the project's name
        at another of its views. ValueError: a bad name, or another
        project's (NameTaken)."""
        name = check_name(name, self.reserved)
        now = time.time() if now is None else now
        with self.db.transaction():
            rows = self._q("select project from project_apps where scope=? and name=?", (self.scope, name))
            if rows and rows[0]["project"] != project:
                raise NameTaken(f"{name!r} is already another project's app: pick another name")
            if rows:
                self._q("update project_apps set view=? where scope=? and name=?", (view, self.scope, name))
            else:
                self._q(
                    "insert into project_apps (scope, name, project, view, created_at, created_by) values (?,?,?,?,?,?)",
                    (self.scope, name, project, view, now, by),
                )
        self._forget_seen()
        return {"name": name, "view": view}

    def remove(self, project: str, name: str) -> bool:
        with self.db.transaction():
            found = self._q("select 1 from project_apps where scope=? and project=? and name=?", (self.scope, project, name))
            if found:
                self._q("delete from project_apps where scope=? and project=? and name=?", (self.scope, project, name))
        self._forget_seen()
        return bool(found)

    def forget_project(self, project: str) -> None:
        """A deleted project's names go with it, so a new project under its id
        does not inherit them."""
        self._q("delete from project_apps where scope=? and project=?", (self.scope, project))
        self._forget_seen()
