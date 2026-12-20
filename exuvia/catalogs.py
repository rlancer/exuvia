"""Data catalog plugins: discoverable, attachable public and cloud data catalogs.

A catalog plugin is a portable, secret-free JSON manifest (``schema_version: 1``)
that lets SQL nodes, Python nodes, and AI agents discover and query external
datasets with one line::

    -- attach: open = public_s3
    select * from open.media.netflix_top_10 limit 10

Catalogs come in two kinds:

* ``declarative`` — maps named schemas, tables, and parameterized URI templates
  to public or authenticated object-store files (``s3://``, ``https://``,
  ``hf://``, ``gs://``, ``r2://``). Attaching creates an in-memory DuckDB
  database under the chosen alias with a ``_tables`` metadata view, lazy
  parameterized table macros, and views created on demand for only the tables
  referenced by the node's SQL (so unreferenced remote files incur zero network
  I/O).
* ``connector`` — pairs catalog metadata, auth/env-var requirements, sample
  tables, and setup guidance with a Python :class:`exuvia.attach.Connector`
  (such as ``bigquery``, ``huggingface``, or ``iceberg_rest``).

Discovery order (later entries override earlier ones of the same ``id``):

1. Bundled manifests in ``exuvia/catalog_plugins/*.json``
2. Installed Python package entry points in group ``exuvia.catalogs``
3. Host-configured JSON list in ``EXUVIA_CATALOGS``
4. Project-local manifests in ``<project>/catalogs/*.json``
"""

from __future__ import annotations

import importlib
import importlib.metadata
import importlib.resources
import json
import os
import re
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import urlsplit

import httpx

from . import attach, envvars
from .nethttp import client_options

SCHEMA_VERSION = 1
CATALOG_ENTRY_POINT_GROUP = "exuvia.catalogs"
CATALOGS_ENV = "EXUVIA_CATALOGS"
PROJECT_CATALOGS_DIR = "catalogs"

_ID_RE = re.compile(r"^[a-z][a-z0-9_]{0,47}$")
_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
_EXT_RE = re.compile(r"^[a-z][a-z0-9_]{0,47}$")
_SAFE_LITERAL_RE = re.compile(r"^[A-Za-z0-9_.:/@*?&=%+,-]{1,512}$")
_TEMPLATE_PARAM_RE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")
_PKG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-\[\],<>=!~]{0,119}$")

_ALLOWED_SCHEMES = frozenset({"s3", "https", "http", "hf", "gs", "r2", "az"})
_ALLOWED_FORMATS = frozenset({"parquet", "csv", "json", "iceberg", "duckdb"})
_TEMPLATE_FORMATS = frozenset({"parquet", "csv", "json"})
_ALLOWED_SECRET_TYPES = frozenset({"s3", "gcs", "r2", "huggingface", "http"})
_ALLOWED_EXT_REPOS = frozenset({"core", "community", "core_nightly"})
_ALLOWED_KINDS = frozenset({"declarative", "connector"})
_ALLOWED_AUTH = frozenset({"none", "oauth", "env"})
_ALLOWED_READER_OPTIONS = frozenset(
    {
        "hive_partitioning",
        "union_by_name",
        "filename",
        "binary_as_string",
        "ignore_errors",
        "header",
        "delim",
        "compression",
    }
)

MAX_NAME = 80
MAX_DESCRIPTION = 400
MAX_SETUP_NOTES = 2000
MAX_TABLES = 200
MAX_TEMPLATES = 50
MAX_SECRETS = 20
MAX_EXTENSIONS = 10
MAX_ENV_VARS = 20
MAX_SAMPLE_TABLES = 50
MAX_MANIFEST_BYTES = 192 * 1024
MAX_HOST_CATALOGS = 50
HTTP_TIMEOUT = 15.0


def _sql_str(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _sql_ident(name: str) -> str:
    if not _IDENT_RE.fullmatch(name):
        raise ValueError(f"Invalid SQL identifier {name!r}.")
    return f'"{name}"'


def _check_id(cid: str) -> str:
    val = (cid or "").strip().lower()
    if not _ID_RE.fullmatch(val):
        raise ValueError(
            "Catalog ID must be 1–48 lowercase letters, digits, or underscores starting with a letter."
        )
    return val


def _check_uri(uri: str, *, allow_placeholders: bool = False) -> str:
    val = (uri or "").strip()
    if not val or len(val) > 2048 or any(ord(c) < 33 or ord(c) == 127 for c in val):
        raise ValueError(f"Invalid catalog URI {uri!r}.")
    prefix = val.split("{", 1)[0] if allow_placeholders else val
    parts = urlsplit(prefix)
    if parts.scheme.lower() not in _ALLOWED_SCHEMES:
        allowed = ", ".join(sorted(_ALLOWED_SCHEMES))
        raise ValueError(f"Catalog URI scheme must be one of {allowed} (got {parts.scheme!r}).")
    if not parts.netloc and not allow_placeholders:
        raise ValueError(f"Catalog URI must include a bucket or host: {val!r}.")
    return val


def _check_reader_options(raw: Any) -> dict[str, bool | str | int]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError("Table reader options must be a JSON object.")
    out: dict[str, bool | str | int] = {}
    for k, v in raw.items():
        if not isinstance(k, str) or k not in _ALLOWED_READER_OPTIONS:
            raise ValueError(f"Unsupported reader option {k!r}.")
        if isinstance(v, bool):
            out[k] = v
        elif isinstance(v, int):
            out[k] = v
        elif isinstance(v, str) and len(v) <= 64 and "\n" not in v and "\r" not in v:
            out[k] = v
        else:
            raise ValueError(f"Reader option {k!r} must be a boolean, integer, or short string.")
    return out


def _check_extensions(raw: Any) -> list[dict[str, str]]:
    if raw is None:
        return []
    if not isinstance(raw, list) or len(raw) > MAX_EXTENSIONS:
        raise ValueError(f"extensions must be a list of at most {MAX_EXTENSIONS} items.")
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in raw:
        if isinstance(item, str):
            name, repo = item.strip().lower(), ""
        elif isinstance(item, dict):
            name = str(item.get("name") or "").strip().lower()
            repo = str(item.get("repo") or "").strip().lower()
        else:
            raise ValueError("Each extension must be a string or {name, repo} object.")
        if not _EXT_RE.fullmatch(name):
            raise ValueError(f"Invalid DuckDB extension name {name!r}.")
        if repo and repo not in _ALLOWED_EXT_REPOS:
            raise ValueError(f"Unsupported DuckDB extension repository {repo!r}.")
        if name not in seen:
            seen.add(name)
            entry: dict[str, str] = {"name": name}
            if repo:
                entry["repo"] = repo
            out.append(entry)
    return out


def _check_secrets(raw: Any) -> list[dict[str, Any]]:
    if raw is None:
        return []
    if not isinstance(raw, list) or len(raw) > MAX_SECRETS:
        raise ValueError(f"secrets must be a list of at most {MAX_SECRETS} items.")
    out: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError("Each secret definition must be a JSON object.")
        stype = str(item.get("type") or "").strip().lower()
        if stype not in _ALLOWED_SECRET_TYPES:
            raise ValueError(f"Unsupported secret type {stype!r}.")
        entry: dict[str, Any] = {"type": stype}
        for key in ("region", "scope", "endpoint"):
            val = str(item.get(key) or "").strip()
            if val:
                if not _SAFE_LITERAL_RE.fullmatch(val):
                    raise ValueError(f"Secret {key} contains unexpected characters: {val!r}.")
                entry[key] = val
        url_style = str(item.get("url_style") or "").strip().lower()
        if url_style:
            if url_style not in ("path", "vhost"):
                raise ValueError("Secret url_style must be 'path' or 'vhost'.")
            entry["url_style"] = url_style
        if "use_ssl" in item and item["use_ssl"] is not None:
            if not isinstance(item["use_ssl"], bool):
                raise ValueError("Secret use_ssl must be a boolean.")
            entry["use_ssl"] = item["use_ssl"]
        for env_field in ("token_env", "key_id_env", "secret_env"):
            val = str(item.get(env_field) or "").strip()
            if val:
                entry[env_field] = envvars.check_name(val)
        if item.get("optional"):
            entry["optional"] = True
        out.append(entry)
    return out


def _check_tables(raw: Any) -> list[dict[str, Any]]:
    if raw is None:
        return []
    if not isinstance(raw, list) or len(raw) > MAX_TABLES:
        raise ValueError(f"tables must be a list of at most {MAX_TABLES} items.")
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError("Each table definition must be a JSON object.")
        schema = str(item.get("schema") or "main").strip()
        name = str(item.get("name") or "").strip()
        if not _IDENT_RE.fullmatch(schema) or not _IDENT_RE.fullmatch(name):
            raise ValueError(f"Invalid table identifier {schema}.{name!r}.")
        if schema.lower() == "main" and name.lower() == "_tables":
            raise ValueError("Table name '_tables' in schema 'main' is reserved for catalog metadata.")
        key = (schema.lower(), name.lower())
        if key in seen:
            raise ValueError(f"Duplicate table {schema}.{name} in catalog manifest.")
        seen.add(key)
        uri = _check_uri(str(item.get("uri") or ""))
        fmt = str(item.get("format") or "parquet").strip().lower()
        if fmt not in _ALLOWED_FORMATS:
            raise ValueError(f"Unsupported table format {fmt!r} for {schema}.{name}.")
        desc = str(item.get("description") or "").strip()[:MAX_DESCRIPTION]
        opts = _check_reader_options(item.get("options"))
        entry: dict[str, Any] = {"schema": schema, "name": name, "uri": uri, "format": fmt}
        if desc:
            entry["description"] = desc
        if opts:
            entry["options"] = opts
        out.append(entry)
    return out


def _check_templates(raw: Any) -> list[dict[str, Any]]:
    if raw is None:
        return []
    if not isinstance(raw, list) or len(raw) > MAX_TEMPLATES:
        raise ValueError(f"templates must be a list of at most {MAX_TEMPLATES} items.")
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError("Each template definition must be a JSON object.")
        schema = str(item.get("schema") or "main").strip()
        name = str(item.get("name") or "").strip()
        if not _IDENT_RE.fullmatch(schema) or not _IDENT_RE.fullmatch(name):
            raise ValueError(f"Invalid template identifier {schema}.{name!r}.")
        key = (schema.lower(), name.lower())
        if key in seen:
            raise ValueError(f"Duplicate template {schema}.{name} in catalog manifest.")
        seen.add(key)
        uri_template = _check_uri(str(item.get("uri_template") or ""), allow_placeholders=True)
        raw_params = item.get("params")
        if not isinstance(raw_params, dict) or not raw_params:
            raise ValueError(f"Template {schema}.{name} must declare a non-empty params object.")
        params: dict[str, str] = {}
        for pk, pv in raw_params.items():
            if not isinstance(pk, str) or not _IDENT_RE.fullmatch(pk):
                raise ValueError(f"Invalid template parameter name {pk!r} in {schema}.{name}.")
            if not isinstance(pv, str) or len(pv) > 256:
                raise ValueError(f"Template parameter default for {pk!r} must be a short string.")
            params[pk] = pv
        placeholders = set(_TEMPLATE_PARAM_RE.findall(uri_template))
        if not placeholders:
            raise ValueError(f"Template {schema}.{name} uri_template must contain at least one {{param}} placeholder.")
        unknown = placeholders - set(params)
        if unknown:
            raise ValueError(f"Template {schema}.{name} references undeclared params: {sorted(unknown)}.")
        fmt = str(item.get("format") or "parquet").strip().lower()
        if fmt not in _TEMPLATE_FORMATS:
            raise ValueError(f"Unsupported template format {fmt!r} for {schema}.{name}.")
        desc = str(item.get("description") or "").strip()[:MAX_DESCRIPTION]
        opts = _check_reader_options(item.get("options"))
        entry: dict[str, Any] = {
            "schema": schema,
            "name": name,
            "uri_template": uri_template,
            "params": params,
            "format": fmt,
        }
        if desc:
            entry["description"] = desc
        if opts:
            entry["options"] = opts
        out.append(entry)
    return out


def _check_env_vars(raw: Any) -> list[dict[str, Any]]:
    if raw is None:
        return []
    if not isinstance(raw, list) or len(raw) > MAX_ENV_VARS:
        raise ValueError(f"env_vars must be a list of at most {MAX_ENV_VARS} items.")
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError("Each env_var definition must be a JSON object.")
        name = envvars.check_name(str(item.get("name") or ""))
        if name in seen:
            continue
        seen.add(name)
        entry: dict[str, Any] = {
            "name": name,
            "required": bool(item.get("required", False)),
            "secret": bool(item.get("secret", False)),
        }
        default = item.get("default")
        if default is not None:
            entry["default"] = str(default)[:256]
        desc = str(item.get("description") or "").strip()[:MAX_DESCRIPTION]
        if desc:
            entry["description"] = desc
        out.append(entry)
    return out


def _check_sample_tables(raw: Any) -> list[dict[str, str]]:
    if raw is None:
        return []
    if not isinstance(raw, list) or len(raw) > MAX_SAMPLE_TABLES:
        raise ValueError(f"sample_tables must be a list of at most {MAX_SAMPLE_TABLES} items.")
    out: list[dict[str, str]] = []
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError("Each sample_table entry must be a JSON object.")
        name = str(item.get("name") or "").strip()
        if not name or len(name) > 200:
            raise ValueError("Each sample_table must have a non-empty name.")
        desc = str(item.get("description") or "").strip()[:MAX_DESCRIPTION]
        entry = {"name": name}
        if desc:
            entry["description"] = desc
        out.append(entry)
    return out


def _check_packages(raw: Any) -> list[str]:
    if raw is None:
        return []
    if not isinstance(raw, list) or len(raw) > 20:
        raise ValueError("packages must be a list of at most 20 package specifiers.")
    out: list[str] = []
    for item in raw:
        if not isinstance(item, str) or not _PKG_RE.fullmatch(item.strip()):
            raise ValueError(f"Invalid package specifier {item!r}.")
        pkg = item.strip()
        if pkg not in out:
            out.append(pkg)
    return out


def validate_catalog(raw: Any, *, source: str | None = None) -> dict[str, Any]:
    """Validate and normalize a data catalog plugin manifest (``schema_version: 1``)."""
    if not isinstance(raw, dict):
        raise ValueError("Catalog manifest must be a JSON object.")
    version = raw.get("schema_version", SCHEMA_VERSION)
    if isinstance(version, bool) or version != SCHEMA_VERSION:
        raise ValueError(f"Unsupported catalog schema_version {version!r} (expected {SCHEMA_VERSION}).")
    cid = _check_id(str(raw.get("id") or ""))
    name = str(raw.get("name") or "").strip()
    if not name or len(name) > MAX_NAME:
        raise ValueError(f"Catalog name must be 1 to {MAX_NAME} characters.")
    desc = str(raw.get("description") or "").strip()[:MAX_DESCRIPTION]
    kind = str(raw.get("kind") or "declarative").strip().lower()
    if kind not in _ALLOWED_KINDS:
        raise ValueError(f"Catalog kind must be 'declarative' or 'connector' (got {kind!r}).")
    auth_mode = str(raw.get("auth") or "none").strip().lower()
    if auth_mode not in _ALLOWED_AUTH:
        raise ValueError(f"Catalog auth must be 'none', 'oauth', or 'env' (got {auth_mode!r}).")

    connector = str(raw.get("connector") or "").strip()
    connector_options: dict[str, str] = {}
    if kind == "connector":
        if not connector or not attach.is_connector(connector):
            raise ValueError(f"Connector catalog {cid!r} must specify a valid connector name.")
        raw_opts = raw.get("connector_options")
        if raw_opts is not None:
            if not isinstance(raw_opts, dict):
                raise ValueError("connector_options must be a JSON object of strings.")
            for k, v in raw_opts.items():
                if not isinstance(k, str) or not _IDENT_RE.fullmatch(k):
                    raise ValueError(f"Invalid connector option key {k!r}.")
                connector_options[k] = str(v)[:512]
    elif connector:
        raise ValueError("Declarative catalogs cannot specify a connector module.")

    tables = _check_tables(raw.get("tables"))
    templates = _check_templates(raw.get("templates"))
    if kind == "declarative" and not tables and not templates:
        raise ValueError(f"Declarative catalog {cid!r} must declare at least one table or template.")

    extensions = _check_extensions(raw.get("extensions"))
    secrets_cfg = _check_secrets(raw.get("secrets"))
    env_spec = _check_env_vars(raw.get("env_vars"))
    sample_tables = _check_sample_tables(raw.get("sample_tables"))
    packages = _check_packages(raw.get("packages"))
    setup_notes = str(raw.get("setup_notes") or "").strip()[:MAX_SETUP_NOTES]
    integration_id = str(raw.get("integration_id") or "").strip().lower()
    if integration_id and not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,47}", integration_id):
        raise ValueError(f"Invalid integration_id {integration_id!r}.")
    default_alias = str(raw.get("default_alias") or cid).strip().lower()
    if not _IDENT_RE.fullmatch(default_alias):
        default_alias = cid

    out: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "id": cid,
        "name": name,
        "description": desc,
        "kind": kind,
        "auth": auth_mode,
        "default_alias": default_alias,
    }
    if connector:
        out["connector"] = connector
    if connector_options:
        out["connector_options"] = connector_options
    if integration_id:
        out["integration_id"] = integration_id
    if extensions:
        out["extensions"] = extensions
    if secrets_cfg:
        out["secrets"] = secrets_cfg
    if tables:
        out["tables"] = tables
    if templates:
        out["templates"] = templates
    if sample_tables:
        out["sample_tables"] = sample_tables
    if env_spec:
        out["env_vars"] = env_spec
    if packages:
        out["packages"] = packages
    if setup_notes:
        out["setup_notes"] = setup_notes
    if source:
        out["source"] = source
    return out


def _reader_expr(uri_sql: str, fmt: str, options: dict[str, bool | str | int] | None = None) -> str:
    fn = {
        "parquet": "read_parquet",
        "csv": "read_csv_auto",
        "json": "read_json_auto",
        "iceberg": "iceberg_scan",
    }.get(fmt)
    if fn is None:
        raise ValueError(f"Unsupported reader format {fmt!r}.")
    args = [uri_sql]
    for k, v in sorted((options or {}).items()):
        if isinstance(v, bool):
            args.append(f"{k} = {'true' if v else 'false'}")
        elif isinstance(v, int):
            args.append(f"{k} = {v}")
        else:
            args.append(f"{k} = {_sql_str(v)}")
    return f"SELECT * FROM {fn}({', '.join(args)})"


def _template_uri_sql(uri_template: str) -> str:
    """Turn ``https://host/{year_month}.parquet`` into safe DuckDB concatenation."""
    parts: list[str] = []
    pos = 0
    for m in _TEMPLATE_PARAM_RE.finditer(uri_template):
        if m.start() > pos:
            parts.append(_sql_str(uri_template[pos : m.start()]))
        parts.append(f"CAST({_sql_ident(m.group(1))} AS VARCHAR)")
        pos = m.end()
    if pos < len(uri_template):
        parts.append(_sql_str(uri_template[pos:]))
    return " || ".join(parts)


def ensure_extension(con: Any, name: str, repo: str = "") -> None:
    """Load a DuckDB extension, installing it on demand if not yet cached."""
    if not _EXT_RE.fullmatch(name):
        raise attach.AttachError(f"Invalid DuckDB extension name {name!r}.")
    if repo and repo not in _ALLOWED_EXT_REPOS:
        raise attach.AttachError(f"Unsupported DuckDB extension repository {repo!r}.")
    try:
        con.execute(f"LOAD {name}")
    except Exception:  # noqa: BLE001 - extension not installed locally yet
        if repo and repo != "core":
            con.execute(f"INSTALL {name} FROM {repo}")
        else:
            con.execute(f"INSTALL {name}")
        con.execute(f"LOAD {name}")


def _sql_references_table(sql: str, schema: str, name: str) -> bool:
    """True when ``sql`` mentions the table identifier ``name``."""
    return bool(re.search(rf"\b{re.escape(name)}\b", sql, re.I))


class DeclarativeCatalogConnector(attach.Connector):
    """DuckDB connector built automatically from a declarative catalog manifest."""

    def __init__(self, manifest: dict[str, Any]) -> None:
        self.manifest = manifest

    def attach(self, con: Any, alias: str, *, sql: str | None = None) -> None:
        manifest = self.manifest
        alias_q = _sql_ident(alias)

        # Load extensions (httpfs is implied whenever remote schemes or secrets are declared).
        exts = list(manifest.get("extensions") or [])
        ext_names = {e["name"] for e in exts}
        needs_httpfs = bool(manifest.get("secrets")) or any(
            urlsplit(t["uri"]).scheme.lower() in ("s3", "https", "http", "hf", "gs", "r2", "az")
            for t in manifest.get("tables") or ()
        ) or bool(manifest.get("templates"))
        if needs_httpfs and "httpfs" not in ext_names:
            exts.insert(0, {"name": "httpfs"})
        for ext in exts:
            ensure_extension(con, ext["name"], ext.get("repo", ""))

        # Register scoped DuckDB secrets so anonymous public buckets never collide with hub creds.
        for idx, sec in enumerate(manifest.get("secrets") or ()):
            self._apply_secret(con, alias, idx, sec)

        con.execute(f"ATTACH ':memory:' AS {alias_q}")

        # Instant zero-network metadata table: `<alias>._tables`.
        con.execute(
            f"CREATE TABLE {alias_q}.main._tables ("
            "schema VARCHAR, name VARCHAR, kind VARCHAR, format VARCHAR, uri VARCHAR, description VARCHAR)"
        )
        meta_rows: list[tuple[str, str, str, str, str, str]] = []
        for t in manifest.get("tables") or ():
            meta_rows.append(
                (t["schema"], t["name"], "table", t["format"], t["uri"], t.get("description", ""))
            )
        for tmpl in manifest.get("templates") or ():
            sig = ", ".join(f"{k}:={v!r}" for k, v in tmpl["params"].items())
            meta_rows.append(
                (
                    tmpl["schema"],
                    f"{tmpl['name']}({sig})",
                    "template",
                    tmpl["format"],
                    tmpl["uri_template"],
                    tmpl.get("description", ""),
                )
            )
        if meta_rows:
            con.executemany(
                f"INSERT INTO {alias_q}.main._tables VALUES (?, ?, ?, ?, ?, ?)",
                meta_rows,
            )

        schemas_created: set[str] = {"main"}

        def ensure_schema(schema: str) -> str:
            if schema.lower() not in schemas_created:
                con.execute(f"CREATE SCHEMA IF NOT EXISTS {alias_q}.{_sql_ident(schema)}")
                schemas_created.add(schema.lower())
            return _sql_ident(schema)

        # Parameterized table macros are 100% lazy in DuckDB (zero network I/O at attach time).
        for tmpl in manifest.get("templates") or ():
            schema_q = ensure_schema(tmpl["schema"])
            name_q = _sql_ident(tmpl["name"])
            param_defs = ", ".join(f"{_sql_ident(k)} := {_sql_str(v)}" for k, v in tmpl["params"].items())
            uri_expr = _template_uri_sql(tmpl["uri_template"])
            body = _reader_expr(uri_expr, tmpl["format"], tmpl.get("options"))
            con.execute(f"CREATE MACRO {alias_q}.{schema_q}.{name_q}({param_defs}) AS TABLE {body}")

        # Views bind remote footers eagerly in DuckDB, so when SQL text is known,
        # only create views for tables actually referenced by the query.
        for t in manifest.get("tables") or ():
            if sql is not None and not _sql_references_table(sql, t["schema"], t["name"]):
                continue
            schema_q = ensure_schema(t["schema"])
            name_q = _sql_ident(t["name"])
            if t["format"] == "duckdb":
                raise attach.AttachError(
                    f"Table {t['schema']}.{t['name']} has format 'duckdb'; attach DuckDB files directly with `-- attach:`."
                )
            body = _reader_expr(_sql_str(t["uri"]), t["format"], t.get("options"))
            con.execute(f"CREATE VIEW {alias_q}.{schema_q}.{name_q} AS {body}")

    @staticmethod
    def _apply_secret(con: Any, alias: str, idx: int, sec: dict[str, Any]) -> None:
        stype = sec["type"]
        parts = [f"TYPE {stype.upper()}"]
        params: dict[str, str] = {}
        optional = bool(sec.get("optional"))

        if sec.get("token_env"):
            tok = os.environ.get(sec["token_env"], "").strip()
            if not tok:
                if optional:
                    return
                raise attach.AttachError(
                    f"Catalog secret requires environment variable {sec['token_env']}: "
                    "add it in Settings → Environment."
                )
            parts.append("TOKEN $token")
            params["token"] = tok

        if sec.get("key_id_env") or sec.get("secret_env"):
            key_var = sec.get("key_id_env", "")
            sec_var = sec.get("secret_env", "")
            key_val = os.environ.get(key_var, "").strip() if key_var else ""
            sec_val = os.environ.get(sec_var, "").strip() if sec_var else ""
            if not key_val or not sec_val:
                if optional:
                    return
                missing = ", ".join(v for v in (key_var, sec_var) if v and not os.environ.get(v, "").strip())
                raise attach.AttachError(f"Catalog secret requires environment variable(s): {missing}.")
            parts.append("KEY_ID $key_id")
            parts.append("SECRET $secret")
            params["key_id"] = key_val
            params["secret"] = sec_val

        if sec.get("region"):
            parts.append(f"REGION {_sql_str(sec['region'])}")
        if sec.get("scope"):
            parts.append(f"SCOPE {_sql_str(sec['scope'])}")
        if sec.get("endpoint"):
            parts.append(f"ENDPOINT {_sql_str(sec['endpoint'])}")
        if sec.get("url_style"):
            parts.append(f"URL_STYLE {_sql_str(sec['url_style'])}")
        if "use_ssl" in sec:
            parts.append(f"USE_SSL {'true' if sec['use_ssl'] else 'false'}")

        safe_alias = re.sub(r"[^A-Za-z0-9_]", "_", alias)
        secret_name = f"_exuvia_cat_{safe_alias}_{idx}"
        stmt = f"CREATE OR REPLACE SECRET {secret_name} ({', '.join(parts)})"
        if params:
            con.execute(stmt, params)
        else:
            con.execute(stmt)


class _ConfiguredConnector(attach.Connector):
    """Wraps a Python connector with default options from a catalog manifest."""

    def __init__(self, inner: attach.Connector, options: dict[str, str]) -> None:
        self._inner = inner
        self._options = options

    def attach(self, con: Any, alias: str, *, sql: str | None = None) -> None:
        fn = self._inner.attach
        try:
            fn(con, alias, options=self._options)  # type: ignore[call-arg]
        except TypeError:
            fn(con, alias)


def _coerce_payload(obj: Any) -> dict[str, Any]:
    if callable(obj):
        obj = obj()
    if isinstance(obj, Path):
        obj = json.loads(obj.read_text(encoding="utf-8"))
    elif isinstance(obj, str):
        obj = json.loads(obj)
    if not isinstance(obj, dict):
        raise ValueError("Catalog plugin must resolve to a JSON object.")
    return obj


def env_catalogs(environ: Mapping[str, str] | None = None) -> list[dict[str, Any]]:
    """Host-provided catalog manifests via ``EXUVIA_CATALOGS``."""
    env = os.environ if environ is None else environ
    raw = env.get(CATALOGS_ENV, "").strip()
    if not raw:
        return []
    try:
        items = json.loads(raw)
    except ValueError as e:
        raise ValueError(f"{CATALOGS_ENV} is not valid JSON: {e}") from e
    if not isinstance(items, list) or len(items) > MAX_HOST_CATALOGS:
        raise ValueError(f"{CATALOGS_ENV} must be a JSON list of at most {MAX_HOST_CATALOGS} catalogs.")
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for idx, item in enumerate(items):
        manifest = validate_catalog(item, source="host")
        if manifest["id"] in seen:
            raise ValueError(f"{CATALOGS_ENV}[{idx}]: duplicate catalog id {manifest['id']!r}")
        seen.add(manifest["id"])
        out.append(manifest)
    return out


def discover_catalogs(
    project_root: Path | None = None,
    *,
    environ: Mapping[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Discover all available data catalog plugins (bundled, packages, host env, project)."""
    found: dict[str, dict[str, Any]] = {}

    # 1. Bundled JSON manifests
    try:
        pkg_dir = importlib.resources.files("exuvia.catalog_plugins")
        for entry in sorted(pkg_dir.iterdir(), key=lambda p: p.name):
            if not entry.name.endswith(".json"):
                continue
            try:
                raw = json.loads(entry.read_text(encoding="utf-8"))
                manifest = validate_catalog(raw, source="bundled")
                found[manifest["id"]] = manifest
            except (OSError, ValueError):
                continue
    except (ModuleNotFoundError, FileNotFoundError, OSError):
        pass

    # 2. Installed Python package entry points (`exuvia.catalogs`)
    try:
        eps = importlib.metadata.entry_points(group=CATALOG_ENTRY_POINT_GROUP)
    except Exception:  # noqa: BLE001 - malformed metadata must not break catalog discovery
        eps = ()
    for ep in eps:
        try:
            raw = _coerce_payload(ep.load())
            source = f"package:{ep.dist.name}" if getattr(ep, "dist", None) else f"entrypoint:{ep.name}"
            manifest = validate_catalog(raw, source=source)
            found[manifest["id"]] = manifest
        except Exception:  # noqa: BLE001 - skip broken third-party entry point
            continue

    # 3. Host-configured catalogs (`EXUVIA_CATALOGS`)
    try:
        for manifest in env_catalogs(environ):
            found[manifest["id"]] = manifest
    except ValueError:
        pass

    # 4. Project-local manifests (`<project>/catalogs/*.json`)
    if project_root is not None:
        cat_dir = Path(project_root) / PROJECT_CATALOGS_DIR
        if cat_dir.is_dir():
            for path in sorted(cat_dir.glob("*.json")):
                try:
                    raw = json.loads(path.read_text(encoding="utf-8"))
                    manifest = validate_catalog(raw, source="project")
                    found[manifest["id"]] = manifest
                except (OSError, ValueError):
                    continue

    return sorted(found.values(), key=lambda m: (m["name"].lower(), m["id"]))


def get_catalog(
    cid: str,
    project_root: Path | None = None,
    *,
    environ: Mapping[str, str] | None = None,
) -> dict[str, Any] | None:
    clean = _check_id(cid)
    for m in discover_catalogs(project_root, environ=environ):
        if m["id"] == clean:
            return m
    return None


def catalog_status(
    manifest: dict[str, Any],
    env_names: set[str] | Mapping[str, Any] | None = None,
    *,
    connected_integrations: set[str] | None = None,
) -> dict[str, Any]:
    """Annotate a catalog manifest with auth readiness and SQL attach usage (never includes secret values)."""
    present = set(env_names.keys()) if isinstance(env_names, Mapping) else set(env_names or ())
    env_status: list[dict[str, Any]] = []
    missing_required: list[str] = []
    for spec in manifest.get("env_vars") or ():
        is_set = spec["name"] in present
        if spec.get("required") and not is_set:
            missing_required.append(spec["name"])
        env_status.append({**spec, "is_set": is_set})

    integ_id = manifest.get("integration_id")
    integration_connected = bool(integ_id and connected_integrations and integ_id in connected_integrations)
    ready = len(missing_required) == 0

    alias = manifest.get("default_alias") or manifest["id"]
    example_table = ""
    if manifest.get("tables"):
        t0 = manifest["tables"][0]
        example_table = f"{alias}.{t0['schema']}.{t0['name']}" if t0["schema"] != "main" else f"{alias}.{t0['name']}"
    elif manifest.get("templates"):
        tm0 = manifest["templates"][0]
        prefix = f"{alias}.{tm0['schema']}.{tm0['name']}" if tm0["schema"] != "main" else f"{alias}.{tm0['name']}"
        args = ", ".join(f"{v!r}" for v in tm0["params"].values())
        example_table = f"{prefix}({args})"
    elif manifest.get("sample_tables"):
        example_table = f"{alias}.{manifest['sample_tables'][0]['name']}"

    attach_line = f"-- attach: {alias} = {manifest['id']}"
    example_sql = f"{attach_line}\nselect * from {example_table} limit 20" if example_table else attach_line

    return {
        **manifest,
        "ready": ready,
        "missing_env": missing_required,
        "env_status": env_status,
        "integration_connected": integration_connected,
        "table_count": len(manifest.get("tables") or ()) + len(manifest.get("templates") or ()),
        "attach_line": attach_line,
        "example_sql": example_sql,
        "removable": manifest.get("source") == "project",
    }


def load_connector(name: str, project_root: Path | None = None) -> attach.Connector | None:
    """Resolve a catalog plugin ``name`` into a DuckDB :class:`attach.Connector`."""
    try:
        manifest = get_catalog(name, project_root)
    except ValueError:
        return None
    if manifest is None:
        return None
    if manifest["kind"] == "declarative":
        return DeclarativeCatalogConnector(manifest)
    conn_name = manifest["connector"]
    # Avoid infinite recursion if a connector catalog shares its connector's id.
    inner = _load_python_connector(conn_name)
    opts = manifest.get("connector_options") or {}
    return _ConfiguredConnector(inner, opts) if opts else inner


def _load_python_connector(name: str) -> attach.Connector:
    if "." in name:
        module = importlib.import_module(name)
    else:
        try:
            module = importlib.import_module(f"exuvia.connectors.{name}")
        except ModuleNotFoundError as exc:
            if exc.name not in (f"exuvia.connectors.{name}", "exuvia.connectors"):
                raise
            eps = [
                ep
                for ep in importlib.metadata.entry_points(group=attach.CONNECTOR_ENTRY_POINT_GROUP)
                if ep.name == name
            ]
            if not eps:
                raise attach.AttachError(f"No connector module {name!r} found for catalog plugin.") from None
            loaded = eps[0].load()
            if isinstance(loaded, type) and issubclass(loaded, attach.Connector):
                return loaded()
            if callable(getattr(loaded, "attach", None)):
                return loaded
            found = getattr(loaded, "CONNECTOR", None)
            if found is None or not callable(getattr(found, "attach", None)):
                raise attach.AttachError(f"Connector entry point {name!r} has no attach() method.") from None
            return found
    found = getattr(module, "CONNECTOR", None)
    if found is None or not callable(getattr(found, "attach", None)):
        raise attach.AttachError(f"{module.__name__} defines no CONNECTOR with an attach() method.")
    return found


async def fetch_manifest_url(url: str) -> dict[str, Any]:
    """Fetch and validate a declarative catalog manifest JSON from an http(s) URL."""
    clean = (url or "").strip()
    parts = urlsplit(clean)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("Manifest URL must start with https:// or http://.")
    try:
        async with httpx.AsyncClient(**client_options(timeout=HTTP_TIMEOUT, follow_redirects=False)) as client:
            resp = await client.get(clean, headers={"Accept": "application/json"})
    except httpx.HTTPError as e:
        raise ValueError(f"Could not fetch catalog manifest: {e}") from None
    if resp.status_code != 200:
        raise ValueError(f"Catalog manifest URL returned HTTP {resp.status_code}.")
    if len(resp.content) > MAX_MANIFEST_BYTES:
        raise ValueError(f"Catalog manifest exceeds {MAX_MANIFEST_BYTES} bytes.")
    try:
        raw = resp.json()
    except ValueError as e:
        raise ValueError(f"Catalog manifest is not valid JSON: {e}") from None
    return validate_catalog(raw, source="project")


def install_project_catalog(project_root: Path, raw: dict[str, Any]) -> dict[str, Any]:
    """Validate and save a declarative catalog manifest under ``<project>/catalogs/<id>.json``."""
    manifest = validate_catalog(raw, source="project")
    if manifest["kind"] != "declarative":
        raise ValueError("Only declarative catalog manifests can be installed into a project.")
    to_save = {k: v for k, v in manifest.items() if k != "source"}
    cat_dir = Path(project_root) / PROJECT_CATALOGS_DIR
    cat_dir.mkdir(parents=True, exist_ok=True)
    target = cat_dir / f"{manifest['id']}.json"
    target.write_text(json.dumps(to_save, indent=2) + "\n", encoding="utf-8")
    return manifest


def remove_project_catalog(project_root: Path, cid: str) -> bool:
    """Remove a project-installed catalog manifest ``<project>/catalogs/<id>.json``."""
    clean = _check_id(cid)
    target = Path(project_root) / PROJECT_CATALOGS_DIR / f"{clean}.json"
    if not target.is_file():
        return False
    target.unlink()
    return True


def _workspace_env_context(ws: Any) -> tuple[set[str], set[str]]:
    """Return ``(present_env_names, connected_integration_ids)`` for a Workspace without exposing secret values."""
    present = {v["name"] for v in ws.effective_env() if v.get("readable", True)}
    if not getattr(ws, "project_id", None):
        # Standalone `exuvia serve`: node runs also inherit the local shell environment.
        present.update(k for k, v in os.environ.items() if v.strip())
    connected: set[str] = set()
    integ_store = getattr(ws, "integrations", None)
    pid = getattr(ws, "project_id", None)
    if integ_store is not None and pid:
        for it in integ_store.project_list(pid):
            if it.get("connected") and not it.get("needs_reconnect"):
                connected.add(it["id"])
    return present, connected


def workspace_catalogs(ws: Any) -> list[dict[str, Any]]:
    """List all discovered data catalogs annotated with readiness for ``ws``."""
    present, connected = _workspace_env_context(ws)
    root = ws.project.root
    return [
        catalog_status(m, present, connected_integrations=connected)
        for m in discover_catalogs(root)
    ]


def workspace_catalog(ws: Any, cid: str) -> dict[str, Any]:
    """Return one catalog annotated with readiness for ``ws``, or raise KeyError / ValueError."""
    clean = _check_id(cid)
    m = get_catalog(clean, ws.project.root)
    if m is None:
        raise KeyError(f"No data catalog named {clean!r}.")
    present, connected = _workspace_env_context(ws)
    return catalog_status(m, present, connected_integrations=connected)
