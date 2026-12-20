"""Generic Iceberg REST catalog connector for DuckDB SQL nodes.

Works with Cloudflare R2 Data Catalog, Lakekeeper, Apache Polaris, Tabular,
AWS Glue Iceberg REST, or any standard Iceberg REST catalog::

    -- attach: lake = iceberg_rest
    select * from lake.analytics.daily_metrics limit 50

Environment variables:
    ICEBERG_ENDPOINT     Iceberg REST catalog URL (required)
    ICEBERG_WAREHOUSE    Catalog warehouse name (required)
    ICEBERG_TOKEN        Optional Bearer token (omit for unauthenticated / gateway-backed catalogs)
    ICEBERG_S3_ENDPOINT  Optional S3-compatible endpoint (e.g. MinIO or R2)
    ICEBERG_S3_REGION    Optional S3 region (e.g. us-east-1 or auto)
    ICEBERG_S3_KEY_ID    Optional S3 access key ID
    ICEBERG_S3_SECRET    Optional S3 secret access key
    ICEBERG_S3_URL_STYLE Optional 'path' or 'vhost'
    ICEBERG_S3_USE_SSL   Optional 'true' or 'false'
"""

from __future__ import annotations

import os
import re
from typing import Any, Mapping

from exuvia.attach import AttachError, Connector
from exuvia.catalogs import ensure_extension

_SAFE_LITERAL = re.compile(r"^[A-Za-z0-9_.:/@-]+$")


def _attach(con: Any, alias: str, *, env: Mapping[str, str] | None = None) -> None:
    src = os.environ if env is None else env
    endpoint = src.get("ICEBERG_ENDPOINT", "").strip()
    warehouse = src.get("ICEBERG_WAREHOUSE", "").strip()
    if not endpoint or not warehouse:
        raise AttachError(
            "Iceberg REST catalog requires ICEBERG_ENDPOINT and ICEBERG_WAREHOUSE: "
            "set them in Settings → Environment."
        )
    if not _SAFE_LITERAL.fullmatch(endpoint) or not _SAFE_LITERAL.fullmatch(warehouse):
        raise AttachError("ICEBERG_ENDPOINT / ICEBERG_WAREHOUSE contain unexpected characters.")

    ensure_extension(con, "httpfs")
    ensure_extension(con, "iceberg")

    safe_alias = re.sub(r"[^A-Za-z0-9_]", "_", alias)
    s3_endpoint = src.get("ICEBERG_S3_ENDPOINT", "").strip()
    s3_region = src.get("ICEBERG_S3_REGION", "").strip()
    s3_key = src.get("ICEBERG_S3_KEY_ID", "").strip()
    s3_secret = src.get("ICEBERG_S3_SECRET", "").strip()
    s3_style = src.get("ICEBERG_S3_URL_STYLE", "").strip().lower()
    s3_ssl = src.get("ICEBERG_S3_USE_SSL", "").strip().lower()

    if any((s3_endpoint, s3_region, s3_key, s3_secret)):
        parts = ["TYPE S3"]
        params: dict[str, str] = {}
        if s3_endpoint:
            if not _SAFE_LITERAL.fullmatch(s3_endpoint):
                raise AttachError("ICEBERG_S3_ENDPOINT contains unexpected characters.")
            parts.append(f"ENDPOINT '{s3_endpoint}'")
        if s3_region:
            if not _SAFE_LITERAL.fullmatch(s3_region):
                raise AttachError("ICEBERG_S3_REGION contains unexpected characters.")
            parts.append(f"REGION '{s3_region}'")
        if s3_key and s3_secret:
            parts.append("KEY_ID $key_id")
            parts.append("SECRET $secret")
            params["key_id"] = s3_key
            params["secret"] = s3_secret
        if s3_style in ("path", "vhost"):
            parts.append(f"URL_STYLE '{s3_style}'")
        if s3_ssl in ("true", "false"):
            parts.append(f"USE_SSL {s3_ssl}")
        stmt = f"CREATE OR REPLACE SECRET _exuvia_iceberg_s3_{safe_alias} ({', '.join(parts)})"
        con.execute(stmt, params) if params else con.execute(stmt)

    token = src.get("ICEBERG_TOKEN", "").strip()
    attach_opts = ["TYPE ICEBERG", f"ENDPOINT '{endpoint}'", "READ_ONLY"]
    if token:
        sec_name = f"_exuvia_iceberg_{safe_alias}"
        con.execute(f"CREATE OR REPLACE SECRET {sec_name} (TYPE ICEBERG, TOKEN $token)", {"token": token})
        attach_opts.append(f"SECRET {sec_name}")
    else:
        attach_opts.append("AUTHORIZATION_TYPE 'none'")

    con.execute(f"ATTACH '{warehouse}' AS \"{alias}\" ({', '.join(attach_opts)})")


class _IcebergRestConnector(Connector):
    """Attach a standard Iceberg REST catalog read-only (``-- attach: lake = iceberg_rest``)."""

    def attach(self, con: Any, alias: str) -> None:
        _attach(con, alias)


CONNECTOR = _IcebergRestConnector()
