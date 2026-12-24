"""Read a ClickHouse server's tables in SQL nodes, through DuckDB's
``clickhouse_scanner`` community extension::

    -- attach: ch = clickhouse
    -- store: view
    select event, count(*) as n from ch.analytics.events where day >= '2026-01-01' group by 1

It speaks ClickHouse's native protocol, on another port than the URL of a
hub connection (``-- connection:``) or a ``publish`` destination, which
keep the login away from node code: this one is in the node's environment.

Environment variables:
    CLICKHOUSE_HOST      The server's host name (required)
    CLICKHOUSE_USER      User (default: ``default``)
    CLICKHOUSE_PASSWORD  Password
    CLICKHOUSE_DATABASE  Database that names without one are in (default: the user's own)
    CLICKHOUSE_SECURE    ``false`` to connect without TLS (default: ``true``)
    CLICKHOUSE_PORT      Native protocol port (default: 9440, or 9000 without TLS)
"""

from __future__ import annotations

import os
import re
from typing import Any, Mapping

from exuvia.attach import AttachError, Connector
from exuvia.catalogs import ensure_extension


def _attach(con: Any, alias: str, *, env: Mapping[str, str] | None = None) -> None:
    src = os.environ if env is None else env

    def var(name: str, default: str = "") -> str:
        return src.get(f"CLICKHOUSE_{name}", "").strip() or default

    host = var("HOST")
    if not host:
        raise AttachError("ClickHouse requires CLICKHOUSE_HOST: set it in Settings → Environment.")
    secure = var("SECURE", "true").lower()
    if secure not in ("true", "false"):
        raise AttachError("CLICKHOUSE_SECURE must be true or false.")
    port = var("PORT", "9440" if secure == "true" else "9000")
    if not port.isdecimal():
        raise AttachError("CLICKHOUSE_PORT must be a number: the native protocol's port, not the HTTP one.")
    params = {"host": host, "user": var("USER", "default"), "password": src.get("CLICKHOUSE_PASSWORD", "")}
    if var("DATABASE"):
        params["database"] = var("DATABASE")

    ensure_extension(con, "clickhouse_scanner", "community")
    secret = "_exuvia_clickhouse_" + re.sub(r"[^A-Za-z0-9_]", "_", alias)
    given = ", ".join(f"{name.upper()} ${name}" for name in params)
    con.execute(f"CREATE OR REPLACE SECRET {secret} (TYPE clickhouse, PORT {port}, SECURE {secure}, {given})", params)
    con.execute(f"ATTACH '' AS \"{alias}\" (TYPE clickhouse, SECRET {secret}, READ_ONLY)")


class _ClickHouseConnector(Connector):
    """Attach a ClickHouse server read-only (``-- attach: ch = clickhouse``)."""

    def attach(self, con: Any, alias: str) -> None:
        _attach(con, alias)


CONNECTOR = _ClickHouseConnector()
