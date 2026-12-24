"""Database logins the operator mounts as files (a Docker or Swarm secret, a
Kubernetes secret volume), for the hub's database connections (resources.py).

The operator names each file where the hub is deployed, and an admin binds a
connection to a name, never to a path::

    EXUVIA_CONNECTION_FILES={"warehouse": "/run/secrets/warehouse"}

The hub stores the name alone and reads the file at each attempt, so a new
login is used from the next one on. A PostgreSQL file holds the connection
URL, a ClickHouse file its URL (clickhouse.py), an Oracle file
``{"dsn": "...", "user": "...", "password": "..."}``.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from urllib.parse import urlsplit

from . import clickhouse

ENV = "EXUVIA_CONNECTION_FILES"
PREFIX = "file:"  # how a connection's stored value says it is a name, not a sealed login
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
MAX_BYTES = 32_768


class CredentialFileError(Exception):
    """Why a connection's file gives no login. Never quotes the file."""


def from_env() -> dict[str, Path]:
    """The files the operator approved, by name. A mistake stops the hub."""
    raw = os.environ.get(ENV, "").strip()
    if not raw:
        return {}
    try:
        given = json.loads(raw)
    except ValueError:
        given = None
    if not isinstance(given, dict):
        raise SystemExit(f'{ENV} must be a JSON object: {{"<name>": "/path/to/file"}}')
    for name, path in given.items():
        if not NAME.fullmatch(name) or not isinstance(path, str) or not Path(path).is_absolute():
            raise SystemExit(f"{ENV}: {name!r} needs an absolute path, and a name of letters, digits, `.`, `_` and `-`")
    return {name: Path(path) for name, path in given.items()}


def read(files: dict[str, Path], name: str, kind: str) -> str:
    """The login in the file called ``name``, as sources.py takes it."""
    path = files.get(name)
    if path is None:
        raise CredentialFileError(f"is not defined on this hub ({ENV})")
    try:
        if not path.exists():
            raise CredentialFileError("is missing")
        if not path.is_file():
            raise CredentialFileError("is not a file")
        with open(path, "rb") as f:
            raw = f.read(MAX_BYTES + 1)
    except OSError:
        raise CredentialFileError("cannot be read by the hub") from None
    if len(raw) > MAX_BYTES:
        raise CredentialFileError("is too large")
    try:
        text = raw.decode("utf-8").strip()
    except UnicodeDecodeError:
        raise CredentialFileError("is not UTF-8 text") from None
    if not text:
        raise CredentialFileError("is empty")
    check, want = _LOGINS[kind]
    value = check(text)
    if value is None:
        raise CredentialFileError(f"is malformed: it must hold {want}")
    return value


def _postgres(text: str) -> str | None:
    try:
        ok = urlsplit(text).scheme in ("postgresql", "postgres") and "://" in text
    except ValueError:
        ok = False
    return text if ok and not re.search(r"[\s\x00-\x1f]", text) else None


def _oracle(text: str) -> str | None:
    try:
        login = json.loads(text)
    except ValueError:
        return None
    if not isinstance(login, dict) or set(login) != {"dsn", "user", "password"}:
        return None
    return text if all(isinstance(v, str) and v.strip() for v in login.values()) else None


def _clickhouse(text: str) -> str | None:
    try:
        clickhouse.parse(text)
    except ValueError:
        return None
    return text


# How each kind's file is checked, and what it must hold.
_LOGINS = {
    "postgres": (_postgres, "one PostgreSQL connection URL"),
    "oracle": (_oracle, "a JSON object with dsn, user and password"),
    "clickhouse": (_clickhouse, "one ClickHouse URL, https://user:password@host:8443/database"),
}
