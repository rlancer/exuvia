"""Read Google Cloud BigQuery datasets (including ``bigquery-public-data``) from Exuvia nodes.

In a SQL node, attach BigQuery read-only with a single header line::

    -- attach: bq = bigquery_public
    select name, sum(number) as total
    from bq.usa_names.usa_1910_current
    where year >= 2020
    group by 1
    order by 2 desc
    limit 20

Or attach your own GCP project with ``-- attach: bq = bigquery``.

In a Python node, use the cost-guarded helpers::

    from exuvia.connectors import bigquery

    @exuvia.node()
    def top_names():
        return bigquery.query(
            "SELECT name, SUM(number) AS total "
            "FROM `bigquery-public-data.usa_names.usa_1910_current` "
            "WHERE year >= 2020 GROUP BY 1 ORDER BY 2 DESC LIMIT 20"
        )

Environment variables:
    BIGQUERY_BILLING_PROJECT      GCP project billed for query quota (falls back to GOOGLE_CLOUD_PROJECT).
                                  Required for public datasets (Google includes 1 TiB/month free tier).
    BIGQUERY_PROJECT              Default BigQuery project to attach (default: ``bigquery-public-data``
                                  when attached via ``bigquery_public``, or ``BIGQUERY_BILLING_PROJECT``
                                  when attached via ``bigquery``).
    BIGQUERY_DATASET              Optional single dataset to scope the attached catalog.
    BIGQUERY_LOCATION             Default BigQuery location (default: ``US``).
    BIGQUERY_ACCESS_TOKEN         OAuth 2.0 Bearer token (e.g. from Exuvia's BigQuery OAuth integration).
    BIGQUERY_SERVICE_ACCOUNT_JSON Inline Google Cloud service-account JSON string.
                                  If neither token nor service account is set, DuckDB falls back to
                                  Application Default Credentials (ADC / ``GOOGLE_APPLICATION_CREDENTIALS``).
    BIGQUERY_MAX_BYTES_BILLED     Byte cap enforced by :func:`query` before executing (default: 1 GiB).
"""

from __future__ import annotations

import os
import re
from typing import Any, Mapping

from exuvia.attach import AttachError, Connector
from exuvia.catalogs import ensure_extension

DEFAULT_PUBLIC_PROJECT = "bigquery-public-data"
DEFAULT_LOCATION = "US"
DEFAULT_MAX_BYTES_BILLED = 1024 * 1024 * 1024  # 1 GiB safety guardrail

_SAFE_ID = re.compile(r"^[A-Za-z0-9_.:-]+$")
_SAFE_LOCATION = re.compile(r"^[A-Za-z0-9_-]{2,64}$")


class BigQueryError(RuntimeError):
    """BigQuery configuration or execution error."""


class BigQueryCostError(BigQueryError):
    """Dry-run estimated scan exceeds ``BIGQUERY_MAX_BYTES_BILLED``."""


def _check_ident(value: str, label: str) -> str:
    val = value.strip()
    if not val or not _SAFE_ID.fullmatch(val):
        raise AttachError(f"{label} contains unexpected characters: {value!r}")
    return val


def _resolve_settings(
    options: dict[str, str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
) -> dict[str, str]:
    src = os.environ if env is None else env
    opts = options or {}
    billing = (
        src.get("BIGQUERY_BILLING_PROJECT", "").strip()
        or src.get("GOOGLE_CLOUD_PROJECT", "").strip()
        or opts.get("billing_project", "").strip()
    )
    project = (
        src.get("BIGQUERY_PROJECT", "").strip()
        or opts.get("project", "").strip()
        or billing
    )
    if not project:
        raise AttachError(
            "BigQuery requires BIGQUERY_BILLING_PROJECT (or BIGQUERY_PROJECT / GOOGLE_CLOUD_PROJECT): "
            "set it in Settings → Environment."
        )
    if not billing:
        billing = project
    dataset = src.get("BIGQUERY_DATASET", "").strip() or opts.get("dataset", "").strip()
    location = (
        src.get("BIGQUERY_LOCATION", "").strip()
        or opts.get("location", "").strip()
        or DEFAULT_LOCATION
    )
    if not _SAFE_LOCATION.fullmatch(location):
        raise AttachError(f"BIGQUERY_LOCATION contains unexpected characters: {location!r}")
    return {
        "project": _check_ident(project, "BIGQUERY_PROJECT"),
        "billing_project": _check_ident(billing, "BIGQUERY_BILLING_PROJECT"),
        "dataset": _check_ident(dataset, "BIGQUERY_DATASET") if dataset else "",
        "location": location,
    }


def _configure_auth(con: Any, alias: str, *, env: Mapping[str, str] | None = None) -> None:
    src = os.environ if env is None else env
    safe_alias = re.sub(r"[^A-Za-z0-9_]", "_", alias)
    token = src.get("BIGQUERY_ACCESS_TOKEN", "").strip()
    sa_json = src.get("BIGQUERY_SERVICE_ACCOUNT_JSON", "").strip()
    if token:
        con.execute(
            f"CREATE OR REPLACE SECRET _exuvia_bq_{safe_alias} (TYPE bigquery, ACCESS_TOKEN $token)",
            {"token": token},
        )
    elif sa_json:
        con.execute(
            f"CREATE OR REPLACE SECRET _exuvia_bq_{safe_alias} (TYPE bigquery, SERVICE_ACCOUNT_JSON $sa)",
            {"sa": sa_json},
        )
    # Otherwise DuckDB uses Application Default Credentials (GOOGLE_APPLICATION_CREDENTIALS or metadata server).


def _attach(
    con: Any,
    alias: str,
    options: dict[str, str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
) -> None:
    settings = _resolve_settings(options, env=env)
    ensure_extension(con, "bigquery", "community")
    _configure_auth(con, alias, env=env)
    con.execute("SET bq_default_location = ?", [settings["location"]])
    # Avoid project-wide INFORMATION_SCHEMA enumeration, which fails on projects
    # like bigquery-public-data that contain unlinked Analytics Hub datasets.
    con.execute("SET bq_experimental_use_info_schema = false")
    parts = [f"project={settings['project']}"]
    if settings["dataset"]:
        parts.append(f"dataset={settings['dataset']}")
    if settings["billing_project"] and settings["billing_project"] != settings["project"]:
        parts.append(f"billing_project={settings['billing_project']}")
    conn_str = " ".join(parts)
    escaped_conn = conn_str.replace("'", "''")
    con.execute(f'ATTACH \'{escaped_conn}\' AS "{alias}" (TYPE bigquery, READ_ONLY)')


class _BigQueryConnector(Connector):
    """Attach BigQuery read-only to a SQL node (``-- attach: bq = bigquery``)."""

    def attach(self, con: Any, alias: str, *, options: dict[str, str] | None = None) -> None:
        _attach(con, alias, options=options)


CONNECTOR = _BigQueryConnector()


def _max_bytes_default() -> int:
    raw = os.environ.get("BIGQUERY_MAX_BYTES_BILLED", "").strip()
    if not raw:
        return DEFAULT_MAX_BYTES_BILLED
    try:
        val = int(raw)
        if val <= 0:
            raise ValueError
        return val
    except ValueError as exc:
        raise BigQueryError(f"BIGQUERY_MAX_BYTES_BILLED must be a positive integer, not {raw!r}") from exc


def _connect() -> Any:  # seam for tests
    import duckdb

    return duckdb.connect()


def dry_run(
    sql: str,
    *,
    billing_project: str | None = None,
    location: str | None = None,
) -> dict[str, Any]:
    """Run a BigQuery dry-run via DuckDB and return estimated bytes processed (zero billing cost)."""
    opts = {
        **({"billing_project": billing_project} if billing_project else {}),
        **({"location": location} if location else {}),
    }
    settings = _resolve_settings(opts)
    con = _connect()
    try:
        ensure_extension(con, "bigquery", "community")
        _configure_auth(con, "dry_run")
        con.execute("SET bq_default_location = ?", [settings["location"]])
        rel = con.execute(
            "SELECT * FROM bigquery_execute(?, ?, dry_run := true)",
            [settings["billing_project"], sql],
        )
        cols = [d[0] for d in (rel.description or ())]
        row = rel.fetchone()
        info = dict(zip(cols, row, strict=False)) if row else {}
        est = 0
        for key in ("total_bytes_processed", "totalBytesProcessed", "bytes_processed", "bytes_billed"):
            if key in info and info[key] is not None:
                try:
                    est = int(info[key])
                    break
                except (TypeError, ValueError):
                    pass
        return {
            "billing_project": settings["billing_project"],
            "estimated_bytes": est,
            "details": info,
        }
    finally:
        con.close()


def query(
    sql: str,
    *,
    billing_project: str | None = None,
    location: str | None = None,
    max_bytes_billed: int | None = None,
) -> Any:
    """Run GoogleSQL against BigQuery after checking a dry-run byte cap.

    Raises :class:`BigQueryCostError` if the estimated scan exceeds
    ``max_bytes_billed`` (defaults to ``BIGQUERY_MAX_BYTES_BILLED`` or 1 GiB).
    Returns a pandas DataFrame.
    """
    cap = _max_bytes_default() if max_bytes_billed is None else int(max_bytes_billed)
    if cap > 0:
        check = dry_run(sql, billing_project=billing_project, location=location)
        est = int(check["estimated_bytes"])
        if est > cap:
            raise BigQueryCostError(
                f"Query would scan ~{est:,} bytes, exceeding max_bytes_billed ({cap:,} bytes). "
                "Filter on a partition column, select fewer columns, or raise max_bytes_billed explicitly."
            )
    opts = {
        **({"billing_project": billing_project} if billing_project else {}),
        **({"location": location} if location else {}),
    }
    settings = _resolve_settings(opts)
    con = _connect()
    try:
        ensure_extension(con, "bigquery", "community")
        _configure_auth(con, "query")
        con.execute("SET bq_default_location = ?", [settings["location"]])
        return con.execute(
            "SELECT * FROM bigquery_query(?, ?)",
            [settings["billing_project"], sql],
        ).df()
    finally:
        con.close()
