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

A project manifest that is not valid is left out of the list, and says why when
its id is used: it never gives way to an earlier catalog of the same ``id``.
"""

from __future__ import annotations

import contextlib
import importlib
import importlib.metadata
import importlib.resources
import json
import os
import re
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import urlsplit

from . import attach, envvars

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
_ALLOWED_FORMATS = frozenset({"parquet", "csv", "json", "geojson", "iceberg", "duckdb"})
_TEMPLATE_FORMATS = frozenset({"parquet", "csv", "json", "geojson"})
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
        "compression",
        "header",
        "delim",
        "skip",
        "comment",
        "names",
        "quote",
        "nullstr",
        "all_varchar",
        "types",
    }
)
# Of those, the ones only DuckDB's CSV reader takes.
_CSV_READER_OPTIONS = frozenset(
    {"header", "delim", "skip", "comment", "names", "quote", "nullstr", "all_varchar", "types"}
)
# What a CSV column may be read as (``types``): DuckDB's scalar types and their usual aliases.
_ALLOWED_COLUMN_TYPES = frozenset(
    {
        "BOOLEAN", "BOOL", "TINYINT", "SMALLINT", "INTEGER", "INT", "BIGINT", "HUGEINT",
        "UTINYINT", "USMALLINT", "UINTEGER", "UBIGINT", "UHUGEINT",
        "FLOAT", "REAL", "DOUBLE", "DECIMAL", "NUMERIC",
        "VARCHAR", "TEXT", "STRING", "CHAR", "BLOB", "BIT", "UUID", "JSON",
        "DATE", "TIME", "INTERVAL", "DATETIME", "TIMESTAMP", "TIMESTAMPTZ",
        "TIMESTAMP WITH TIME ZONE", "TIMESTAMP_S", "TIMESTAMP_MS", "TIMESTAMP_NS",
    }
)
_DECIMAL_RE = re.compile(r"(DECIMAL|NUMERIC) ?\( ?([0-9]{1,2}) ?(?:, ?([0-9]{1,2}) ?)?\)")

MAX_NAME = 80
MAX_DESCRIPTION = 400
MAX_TOPIC = 40
MAX_SETUP_NOTES = 2000
MAX_TABLES = 200
MAX_TEMPLATES = 50
MAX_SECRETS = 20
MAX_EXTENSIONS = 10
MAX_ENV_VARS = 20
MAX_SAMPLE_TABLES = 50
MAX_MANIFEST_BYTES = 192 * 1024
MAX_HOST_CATALOGS = 50
MAX_CSV_COLUMNS = 1000
MAX_COLUMN_NAME = 128
MAX_NULL_STRINGS = 20
MAX_CSV_SKIP = 1_000_000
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


def _check_option_text(key: str, value: Any) -> str:
    if not isinstance(value, str) or len(value) > 64 or any(c in value for c in "\n\r\0"):
        raise ValueError(f"Reader option {key!r} must be a string of at most 64 characters, on one line.")
    return value


def _check_column_name(key: str, value: Any) -> str:
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > MAX_COLUMN_NAME
        or any(ord(c) < 32 or ord(c) == 127 for c in value)
    ):
        raise ValueError(
            f"Reader option {key!r}: a column name is 1 to {MAX_COLUMN_NAME} characters on one line, not {value!r}."
        )
    return value


def _check_column_type(column: str, value: Any) -> str:
    """A column's DuckDB type, one of a fixed list: never free SQL."""
    name = " ".join(value.upper().split()) if isinstance(value, str) else ""
    if name in _ALLOWED_COLUMN_TYPES:
        return name
    m = _DECIMAL_RE.fullmatch(name)
    if m:
        width, scale = int(m.group(2)), int(m.group(3) or 0)
        if 1 <= width <= 38 and scale <= width:
            return f"DECIMAL({width},{scale})"
    raise ValueError(
        f"Reader option 'types': {value!r} is not a type column {column!r} can have. "
        "Use a DuckDB scalar type, such as VARCHAR, BIGINT, DOUBLE, DECIMAL(18,3), DATE or TIMESTAMP."
    )


def _check_distinct(key: str, columns: list[str]) -> None:
    seen: set[str] = set()
    for column in columns:
        if column.lower() in seen:
            raise ValueError(f"Reader option {key!r} has column {column!r} twice (upper and lower case are the same).")
        seen.add(column.lower())


def _check_reader_option(key: str, value: Any) -> Any:
    if key == "skip":
        if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= MAX_CSV_SKIP:
            raise ValueError(f"Reader option 'skip' must be a number of lines, 0 to {MAX_CSV_SKIP}.")
        return value
    if key == "all_varchar":
        if not isinstance(value, bool):
            raise ValueError("Reader option 'all_varchar' must be true or false.")
        return value
    if key in ("comment", "quote"):
        if not isinstance(value, str) or len(value) > 1 or not value.isascii() or value in ("\n", "\r", "\0"):
            raise ValueError(f"Reader option {key!r} must be one ASCII character, or an empty string for none.")
        return value
    if key == "nullstr":
        if not isinstance(value, list):
            return _check_option_text(key, value)
        if not 1 <= len(value) <= MAX_NULL_STRINGS:
            raise ValueError(f"Reader option 'nullstr' must be a string or a list of 1 to {MAX_NULL_STRINGS} strings.")
        return [_check_option_text(key, v) for v in value]
    if key == "names":
        if not isinstance(value, list) or not 1 <= len(value) <= MAX_CSV_COLUMNS:
            raise ValueError(f"Reader option 'names' must be a list of 1 to {MAX_CSV_COLUMNS} column names.")
        names = [_check_column_name(key, v) for v in value]
        _check_distinct(key, names)
        return names
    if key == "types":
        if not isinstance(value, dict) or not 1 <= len(value) <= MAX_CSV_COLUMNS:
            raise ValueError(
                f"Reader option 'types' must be a JSON object of 1 to {MAX_CSV_COLUMNS} column names and their types."
            )
        types = {_check_column_name(key, k): _check_column_type(k, v) for k, v in value.items()}
        _check_distinct(key, list(types))
        return types
    if isinstance(value, (bool, int)):
        return value
    if isinstance(value, str):
        return _check_option_text(key, value)
    raise ValueError(f"Reader option {key!r} must be a boolean, integer, or short string.")


def _check_reader_options(raw: Any, fmt: str, where: str) -> dict[str, Any]:
    """The reader ``options`` of the table or template ``where``, checked for its format."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError(f"{where}: reader options must be a JSON object.")
    out: dict[str, Any] = {}
    for k, v in raw.items():
        if k not in _ALLOWED_READER_OPTIONS:
            raise ValueError(
                f"{where}: unsupported reader option {k!r}. The options are {', '.join(sorted(_ALLOWED_READER_OPTIONS))}."
            )
        if k in _CSV_READER_OPTIONS and fmt != "csv":
            raise ValueError(f"{where}: reader option {k!r} is for csv files, and this one's format is {fmt}.")
        try:
            out[k] = _check_reader_option(k, v)
        except ValueError as e:
            raise ValueError(f"{where}: {e}") from None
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


def _check_topic(item: dict[str, Any], where: str) -> str:
    """What a dataset is about ("Climate"): the data sources page filters by it."""
    raw = item.get("topic")
    if raw is None:
        return ""
    if not isinstance(raw, str) or len(raw.strip()) > MAX_TOPIC or not raw.isprintable():
        raise ValueError(f"{where}: topic must be a word or two, at most {MAX_TOPIC} characters on one line.")
    return raw.strip()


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
        opts = _check_reader_options(item.get("options"), fmt, f"Table {schema}.{name}")
        entry: dict[str, Any] = {"schema": schema, "name": name, "uri": uri, "format": fmt}
        if desc:
            entry["description"] = desc
        if topic := _check_topic(item, f"Table {schema}.{name}"):
            entry["topic"] = topic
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
        opts = _check_reader_options(item.get("options"), fmt, f"Template {schema}.{name}")
        entry: dict[str, Any] = {
            "schema": schema,
            "name": name,
            "uri_template": uri_template,
            "params": params,
            "format": fmt,
        }
        if desc:
            entry["description"] = desc
        if topic := _check_topic(item, f"Template {schema}.{name}"):
            entry["topic"] = topic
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
        if topic := _check_topic(item, f"Example table {name}"):
            entry["topic"] = topic
        # Where browsing finds it, when its name does not say (`parquet('org/repo', 'file.parquet')`).
        at = [str(item.get(k) or "").strip() for k in ("schema", "table")]
        if any(at):
            if not all(at) or any(len(v) > 200 for v in at):
                raise ValueError(f"Example table {name}: give both schema and table, each at most 200 characters, or neither.")
            entry["schema"], entry["table"] = at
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


def _sql_value(value: Any) -> str:
    """A reader option's value as a SQL literal, every string in it quoted."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, list):
        return "[" + ", ".join(_sql_value(v) for v in value) + "]"
    if isinstance(value, dict):
        return "{" + ", ".join(f"{_sql_str(k)}: {_sql_value(v)}" for k, v in value.items()) + "}"
    return _sql_str(value)


def _reader_expr(uri_sql: str, fmt: str, options: dict[str, Any] | None = None) -> str:
    fn = {
        "parquet": "read_parquet",
        "csv": "read_csv_auto",
        "json": "read_json_auto",
        "geojson": "ST_Read",
        "iceberg": "iceberg_scan",
    }.get(fmt)
    if fn is None:
        raise ValueError(f"Unsupported reader format {fmt!r}.")
    args = [uri_sql]
    # `:=`, not `=`: in a template's macro, `skip = 1` would read a parameter
    # of the template named `skip`.
    args += [f"{k} := {_sql_value(v)}" for k, v in sorted((options or {}).items())]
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


_EXT_LOCKS_GUARD = threading.Lock()
_EXT_LOCKS: dict[tuple[str, str], threading.Lock] = {}


def _extension_lock_path(name: str, repo: str) -> Path:
    """Path to the cross-process lock file for installing a DuckDB extension."""
    key = f"{name}-{repo or 'core'}.lock"
    override = os.environ.get("EXUVIA_DUCKDB_EXT_LOCK_DIR")
    if override:
        base = Path(override)
        base.mkdir(parents=True, exist_ok=True)
        return base / key
    try:
        base = Path(os.environ.get("XDG_CACHE_HOME") or (Path.home() / ".cache")) / "exuvia" / "duckdb-ext-locks"
        base.mkdir(parents=True, exist_ok=True)
        return base / key
    except OSError:
        fallback = Path(tempfile.gettempdir()) / "exuvia-duckdb-ext-locks"
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback / key


@contextlib.contextmanager
def _extension_lock(name: str, repo: str):
    """Serialize installing ``(name, repo)`` across threads and processes.

    Yields ``True`` when the caller had to wait for another thread or process
    (so the extension may now already be installed and loadable).
    """
    key = (name, repo or "core")
    with _EXT_LOCKS_GUARD:
        tlock = _EXT_LOCKS.setdefault(key, threading.Lock())
    waited = False
    if not tlock.acquire(blocking=False):
        waited = True
        tlock.acquire()
    try:
        fh = None
        try:
            lock_path = _extension_lock_path(name, repo)
            lock_path.parent.mkdir(parents=True, exist_ok=True)
            fh = open(lock_path, "a+b")
        except OSError:
            fh = None
        if fh is None:
            yield waited
            return
        with fh:
            if os.name == "nt":
                import errno
                import msvcrt

                # msvcrt.LK_LOCK gives up after ~10s with EDEADLK under multi-process
                # contention (#946). Poll LK_NBLCK at byte 0 like POSIX blocking flock.
                while True:
                    fh.seek(0)
                    try:
                        msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                        break
                    except OSError as exc:
                        if exc.errno not in (errno.EACCES, errno.EDEADLK):
                            raise
                        waited = True
                        time.sleep(0.05)
                try:
                    yield waited
                finally:
                    fh.seek(0)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                try:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    waited = True
                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
                try:
                    yield waited
                finally:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
    finally:
        tlock.release()


def ensure_extension(con: Any, name: str, repo: str = "") -> None:
    """Load a DuckDB extension, installing it on demand if not yet cached.

    Concurrent installers are serialized per extension across threads and
    processes, and if ``INSTALL`` still fails (for instance on Windows when
    another process already installed and loaded the extension file, making
    DuckDB's rename fail with ``Access is denied``), a final ``LOAD`` is tried
    before surfacing the ``INSTALL`` error (#956).
    """
    if not _EXT_RE.fullmatch(name):
        raise attach.AttachError(f"Invalid DuckDB extension name {name!r}.")
    if repo and repo not in _ALLOWED_EXT_REPOS:
        raise attach.AttachError(f"Unsupported DuckDB extension repository {repo!r}.")
    try:
        con.execute(f"LOAD {name}")
        return
    except Exception:  # noqa: BLE001 - extension not installed locally yet
        pass
    install_sql = f"INSTALL {name} FROM {repo}" if (repo and repo != "core") else f"INSTALL {name}"
    with _extension_lock(name, repo) as waited:
        if waited:
            try:
                con.execute(f"LOAD {name}")
                return
            except Exception:  # noqa: BLE001 - winner did not finish installing it
                pass
        try:
            con.execute(install_sql)
        except Exception:  # another process may have installed it concurrently
            try:
                con.execute(f"LOAD {name}")
                return
            except Exception:  # noqa: BLE001 - still not loadable; surface original INSTALL error
                pass
            raise
        con.execute(f"LOAD {name}")


# With these a statement may read a table whose name is not written out after
# the catalog's: a query in a string, or names looked up in the catalog.
_INDIRECT = frozenset({"query", "query_table", "use", "search_path", "schema"})


def _sql_references_table(sql: str, alias: str, schema: str, name: str) -> bool:
    """Whether ``sql`` may read the table ``schema.name`` of the catalog
    attached as ``alias``: it is written after its schema or the catalog
    (``alias.schema.name``, ``alias.name``), not just a word in a comment, a
    string, or the name of a column. Errs on the side of yes: a table that is
    not there fails the query, one too many only costs a request."""
    import duckdb

    from .sqltokens import tokenize

    def anywhere() -> bool:
        return bool(re.search(rf"\b{re.escape(name)}\b", sql, re.I))

    try:
        tokens = [t for t in tokenize(sql) if t.kind != duckdb.token_type.comment]
    except duckdb.Error:
        return anywhere()
    names = [(t.name or "").lower() for t in tokens]
    if not _INDIRECT.isdisjoint(names):
        return anywhere()
    before = {alias.lower(), schema.lower()}
    return any(
        n == name.lower() and i >= 2 and tokens[i - 1].text == "." and names[i - 2] in before for i, n in enumerate(names)
    )


_VIEW_RETRY_DELAYS: tuple[float, ...] = (1.0, 2.0, 4.0)
_TRANSIENT_HTTP_RE = re.compile(r"\bHTTP\s+(?:202|408|429|500|502|503|504)\b", re.I)
_TRANSIENT_NET_TOKENS = (
    "timed out",
    "timeout",
    "connection reset",
    "connection refused",
    "temporarily unavailable",
    "could not connect",
    "unable to connect",
)


def _is_transient_http_error(exc: BaseException) -> bool:
    """Whether a DuckDB httpfs error during view binding looks like a transient
    remote throttle/challenge (such as CloudFront HTTP 202 Accepted or 429/5xx)
    rather than a permanent missing-file or permission error."""
    msg = str(exc)
    if _TRANSIENT_HTTP_RE.search(msg):
        return True
    low = msg.lower()
    return any(tok in low for tok in _TRANSIENT_NET_TOKENS)


def _execute_view_with_retry(con: Any, stmt: str) -> None:
    """Run ``CREATE VIEW`` with short retries on transient HTTP errors (#732)."""
    for attempt in range(len(_VIEW_RETRY_DELAYS) + 1):
        try:
            con.execute(stmt)
            return
        except Exception as exc:
            if attempt >= len(_VIEW_RETRY_DELAYS) or not _is_transient_http_error(exc):
                raise
            delay = _VIEW_RETRY_DELAYS[attempt]
            if delay > 0:
                time.sleep(delay)


class DeclarativeCatalogConnector(attach.Connector):
    """DuckDB connector built automatically from a declarative catalog manifest."""

    def __init__(self, manifest: dict[str, Any]) -> None:
        self.manifest = manifest

    def attach(
        self,
        con: Any,
        alias: str,
        *,
        sql: str | None = None,
        env: Mapping[str, str] | None = None,
    ) -> None:
        manifest = self.manifest
        alias_q = _sql_ident(alias)

        # Load extensions (httpfs is implied whenever remote schemes or secrets are declared;
        # spatial is loaded lazily when a referenced geojson table or ST_* call needs it).
        exts = list(manifest.get("extensions") or [])
        ext_names = {e["name"] for e in exts}
        needs_httpfs = bool(manifest.get("secrets")) or any(
            urlsplit(t["uri"]).scheme.lower() in ("s3", "https", "http", "hf", "gs", "r2", "az")
            for t in manifest.get("tables") or ()
        ) or bool(manifest.get("templates"))
        if needs_httpfs and "httpfs" not in ext_names:
            exts.insert(0, {"name": "httpfs"})
            ext_names.add("httpfs")
        referenced_tables = [
            t
            for t in manifest.get("tables") or ()
            if sql is None or _sql_references_table(sql, alias, t["schema"], t["name"])
        ]
        from .outputs import sql_needs_spatial

        needs_spatial = any(t["format"] == "geojson" for t in referenced_tables) or any(
            tmpl["format"] == "geojson" for tmpl in manifest.get("templates") or ()
        ) or bool(sql and sql_needs_spatial(sql))
        if needs_spatial and "spatial" not in ext_names:
            exts.append({"name": "spatial"})
        for ext in exts:
            ensure_extension(con, ext["name"], ext.get("repo", ""))
        if "httpfs" in ext_names:
            # DuckDB's default 4.0x backoff can stall for >500s on throttled hosts;
            # 2.0x rides out transient bursts without burning a deploy budget (#732).
            con.execute("SET http_retry_backoff = 2.0")

        # Register scoped DuckDB secrets so anonymous public buckets never collide with hub creds.
        for idx, sec in enumerate(manifest.get("secrets") or ()):
            self._apply_secret(con, alias, idx, sec, env=env, anonymous=manifest.get("auth") == "none")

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
        for t in referenced_tables:
            schema_q = ensure_schema(t["schema"])
            name_q = _sql_ident(t["name"])
            if t["format"] == "duckdb":
                raise attach.AttachError(
                    f"Table {t['schema']}.{t['name']} has format 'duckdb'; attach DuckDB files directly with `-- attach:`."
                )
            body = _reader_expr(_sql_str(t["uri"]), t["format"], t.get("options"))
            _execute_view_with_retry(con, f"CREATE OR REPLACE VIEW {alias_q}.{schema_q}.{name_q} AS {body}")

    @staticmethod
    def _apply_secret(
        con: Any,
        alias: str,
        idx: int,
        sec: dict[str, Any],
        *,
        env: Mapping[str, str] | None = None,
        anonymous: bool = False,
    ) -> None:
        src_env = os.environ if env is None else env
        stype = sec["type"]
        parts = [f"TYPE {stype.upper()}"]
        params: dict[str, str] = {}
        optional = bool(sec.get("optional"))

        if sec.get("token_env"):
            tok = src_env.get(sec["token_env"], "").strip()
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
            key_val = src_env.get(key_var, "").strip() if key_var else ""
            sec_val = src_env.get(sec_var, "").strip() if sec_var else ""
            if not key_val or not sec_val:
                if optional:
                    return
                missing = ", ".join(v for v in (key_var, sec_var) if v and not src_env.get(v, "").strip())
                raise attach.AttachError(f"Catalog secret requires environment variable(s): {missing}.")
            parts.append("KEY_ID $key_id")
            parts.append("SECRET $secret")
            params["key_id"] = key_val
            params["secret"] = sec_val
        elif anonymous and stype in ("s3", "gcs", "r2"):
            # A secret that names no key still signs with the AWS_* variables of
            # the process, and a public bucket answers 403 to a key it does not
            # know (#657). An empty key sends the request unsigned.
            parts.append("KEY_ID ''")
            parts.append("SECRET ''")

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


class InvalidCatalog(ValueError):
    """A project's manifest is not a valid catalog: names the file, and says why."""


def _project_catalogs(project_root: Path | None) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """The manifests in ``<project>/catalogs/*.json``: the valid ones, and
    ``{file, id, error}`` for each that is not."""
    valid: list[dict[str, Any]] = []
    invalid: list[dict[str, str]] = []
    if project_root is None:
        return valid, invalid
    for path in sorted((Path(project_root) / PROJECT_CATALOGS_DIR).glob("*.json")):
        cid = path.stem.strip().lower()
        try:
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
            except (ValueError, RecursionError) as e:
                raise ValueError(f"It is not JSON that can be read: {e}") from e
            if isinstance(raw, dict) and _ID_RE.fullmatch(str(raw.get("id") or "").strip().lower()):
                cid = _check_id(str(raw["id"]))
            valid.append(validate_catalog(raw, source="project"))
        except (OSError, ValueError) as e:
            invalid.append({"file": f"{PROJECT_CATALOGS_DIR}/{path.name}", "id": cid, "error": str(e)})
    return valid, invalid


def invalid_project_catalogs(project_root: Path | None) -> list[dict[str, str]]:
    """``{file, id, error}`` for each of the project's manifests that is not a
    valid catalog. ``id`` is the file's name when the manifest's own cannot be read."""
    return _project_catalogs(project_root)[1]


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
    for manifest in _project_catalogs(project_root)[0]:
        found[manifest["id"]] = manifest

    return sorted(found.values(), key=lambda m: (m["name"].lower(), m["id"]))


def get_catalog(
    cid: str,
    project_root: Path | None = None,
    *,
    environ: Mapping[str, str] | None = None,
) -> dict[str, Any] | None:
    """The catalog with this id, or None. Raises :class:`InvalidCatalog` when
    the project means to define it and its manifest is not valid, rather than
    quietly reading a bundled or host catalog of the same id instead."""
    clean = _check_id(cid)
    found = next((m for m in discover_catalogs(project_root, environ=environ) if m["id"] == clean), None)
    if found is None or found["source"] != "project":
        for bad in invalid_project_catalogs(project_root):
            if bad["id"] == clean:
                raise InvalidCatalog(f"{bad['file']} is not a valid data catalog. {bad['error']}")
    return found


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
    except InvalidCatalog as e:
        raise attach.AttachError(str(e)) from e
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


def _catalog_file(project_root: Path, cid: str) -> tuple[str, str]:
    """Return normalized ``(catalogs_dir, target_file)`` after validating ``cid`` and containment."""
    clean = _check_id(cid)
    base = os.path.realpath(os.path.join(str(project_root), PROJECT_CATALOGS_DIR))
    fullpath = os.path.normpath(os.path.join(base, f"{clean}.json"))
    if not fullpath.startswith(base + os.sep) or os.path.dirname(fullpath) != base:
        raise ValueError(f"Invalid catalog path for {cid!r}.")
    return base, fullpath


def install_project_catalog(project_root: Path, raw: dict[str, Any]) -> dict[str, Any]:
    """Validate and save a declarative catalog manifest under ``<project>/catalogs/<id>.json``."""
    manifest = validate_catalog(raw, source="project")
    if manifest["kind"] != "declarative":
        raise ValueError("Only declarative catalog manifests can be installed into a project.")
    to_save = {k: v for k, v in manifest.items() if k != "source"}
    base, fullpath = _catalog_file(project_root, manifest["id"])
    os.makedirs(base, exist_ok=True)
    if not fullpath.startswith(base + os.sep):
        raise ValueError("Invalid catalog path.")
    with open(fullpath, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(to_save, indent=2) + "\n")
    return manifest


def remove_project_catalog(project_root: Path, cid: str) -> bool:
    """Remove a project-installed catalog manifest ``<project>/catalogs/<id>.json``."""
    clean = _check_id(cid)
    cat_dir = Path(project_root) / PROJECT_CATALOGS_DIR
    if not cat_dir.is_dir():
        return False
    target = next((p for p in cat_dir.glob("*.json") if p.stem == clean), None)
    if target is None or not target.is_file():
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


def _json_cell(val: Any) -> Any:
    """Convert any DuckDB Python cell value into a compact JSON-serializable scalar."""
    if val is None or isinstance(val, (bool, int, float, str)):
        return val
    if isinstance(val, bytes):
        return f"<{len(val)} bytes>"
    if isinstance(val, (list, tuple)):
        return [_json_cell(v) for v in val[:20]]
    if isinstance(val, dict):
        return {str(k): _json_cell(v) for k, v in list(val.items())[:20]}
    return str(val)


def _workspace_env_values(ws: Any) -> dict[str, str]:
    """Resolve effective project env vars (plus local shell env in standalone mode) for read-only browsing."""
    env: dict[str, str] = {}
    if not getattr(ws, "project_id", None):
        env.update(os.environ)
    env_rows, secret_rows = ws._run_rows()
    for row in (*env_rows, *secret_rows):
        if row.get("readable", True) and row.get("value") is not None:
            env[row["name"]] = str(row["value"])
    return env


def _preview_query(con: Any, select_sql: str, limit: int) -> tuple[list[dict[str, str]], list[list[Any]]]:
    from .geojson import is_geometry_type, wkb_to_geojson

    desc = con.execute(f"DESCRIBE {select_sql}").fetchall()
    columns = [{"name": str(r[0]), "type": str(r[1])} for r in desc]
    raw_rows = con.execute(f"SELECT * FROM ({select_sql}) AS _q LIMIT {int(limit)}").fetchall()
    geom_cols = {i for i, col in enumerate(columns) if is_geometry_type(col["type"])}
    rows: list[list[Any]] = []
    for row in raw_rows:
        out_row: list[Any] = []
        for idx, c in enumerate(row):
            if idx in geom_cols and isinstance(c, (bytes, bytearray, memoryview)):
                try:
                    g = wkb_to_geojson(c)
                    out_row.append(f"<{g['type']}>" if isinstance(g, dict) and g.get("type") else _json_cell(c))
                except ValueError:
                    out_row.append(_json_cell(c))
            else:
                out_row.append(_json_cell(c))
        rows.append(out_row)
    return columns, rows


def _make_node_sql(alias: str, cid: str, target_expr: str, *, view: bool = True) -> str:
    if view:
        return f"-- attach: {alias} = {cid}\n-- store: view\nselect * from {target_expr}\n"
    return f"-- attach: {alias} = {cid}\nselect * from {target_expr} limit 100\n"


def browse_catalog(
    ws: Any,
    cid: str,
    *,
    schema: str | None = None,
    table: str | None = None,
    limit: int = 20,
) -> dict[str, Any]:
    """Browse schemas, tables, or a bounded live preview of a data catalog plugin.

    Strictly read-only; never mutates ``os.environ`` or returns secrets.
    """
    import duckdb

    clean = _check_id(cid)
    manifest = get_catalog(clean, ws.project.root)
    if manifest is None:
        raise KeyError(f"No data catalog named {clean!r}.")
    bounded = max(1, min(int(limit), 100))
    alias = manifest.get("default_alias") or clean
    schema_clean = (schema or "").strip() or None
    table_clean = (table or "").strip() or None

    # 1. Declarative catalogs (public S3/HTTPS/project JSON manifests)
    if manifest["kind"] == "declarative":
        tables = list(manifest.get("tables") or ())
        templates = list(manifest.get("templates") or ())
        if not schema_clean:
            counts: dict[str, int] = {}
            for item in (*tables, *templates):
                counts[item["schema"]] = counts.get(item["schema"], 0) + 1
            return {
                "catalog": clean,
                "name": manifest["name"],
                "level": "schemas",
                "schemas": [{"name": s, "table_count": counts[s]} for s in sorted(counts)],
            }

        schema_tables = [t for t in tables if t["schema"] == schema_clean]
        schema_templates = [tm for tm in templates if tm["schema"] == schema_clean]
        if not schema_tables and not schema_templates:
            raise KeyError(f"No schema {schema_clean!r} in catalog {clean!r}.")

        if not table_clean:
            entries: list[dict[str, Any]] = []
            for t in schema_tables:
                q = f"{alias}.{t['name']}" if t["schema"] == "main" else f"{alias}.{t['schema']}.{t['name']}"
                entries.append(
                    {
                        "schema": t["schema"],
                        "name": t["name"],
                        "kind": "table",
                        "format": t["format"],
                        "description": t.get("description", ""),
                        "qualified": q,
                    }
                )
            for tm in schema_templates:
                args = ", ".join(f"{v!r}" for v in tm["params"].values())
                q = (
                    f"{alias}.{tm['name']}({args})"
                    if tm["schema"] == "main"
                    else f"{alias}.{tm['schema']}.{tm['name']}({args})"
                )
                entries.append(
                    {
                        "schema": tm["schema"],
                        "name": tm["name"],
                        "kind": "template",
                        "format": tm["format"],
                        "params": tm["params"],
                        "description": tm.get("description", ""),
                        "qualified": q,
                    }
                )
            return {
                "catalog": clean,
                "name": manifest["name"],
                "level": "tables",
                "schema": schema_clean,
                "tables": entries,
            }

        # Live preview of a single declared table or template (default args)
        match_table = next((t for t in schema_tables if t["name"] == table_clean), None)
        match_tmpl = next((tm for tm in schema_templates if tm["name"] == table_clean), None)
        if match_table is None and match_tmpl is None:
            raise KeyError(f"No table {schema_clean}.{table_clean} in catalog {clean!r}.")

        if match_table is not None:
            q = (
                f"{alias}.{match_table['name']}"
                if match_table["schema"] == "main"
                else f"{alias}.{match_table['schema']}.{match_table['name']}"
            )
            select_sql = f"SELECT * FROM {q}"
            description = match_table.get("description", "")
        else:
            assert match_tmpl is not None
            args = ", ".join(_sql_str(v) for v in match_tmpl["params"].values())
            q = (
                f"{alias}.{match_tmpl['name']}({args})"
                if match_tmpl["schema"] == "main"
                else f"{alias}.{match_tmpl['schema']}.{match_tmpl['name']}({args})"
            )
            select_sql = f"SELECT * FROM {q}"
            description = match_tmpl.get("description", "")

        env = _workspace_env_values(ws)
        con = duckdb.connect()
        try:
            DeclarativeCatalogConnector(manifest).attach(con, alias, sql=select_sql, env=env)
            columns, rows = _preview_query(con, select_sql, bounded)
        finally:
            con.close()
        return {
            "catalog": clean,
            "name": manifest["name"],
            "level": "preview",
            "schema": schema_clean,
            "table": table_clean,
            "description": description,
            "qualified": q,
            "columns": columns,
            "rows": rows,
            "limit": bounded,
            "sql": _make_node_sql(alias, clean, q, view=True),
            "materialized_sql": _make_node_sql(alias, clean, q, view=False),
        }

    # 2. Hugging Face Hub datasets catalog
    if manifest.get("connector") == "huggingface":
        from .connectors import huggingface as hf_conn

        samples = hf_conn._SAMPLE_DATASETS
        if not schema_clean:
            return {
                "catalog": clean,
                "name": manifest["name"],
                "level": "schemas",
                "schemas": [
                    {"name": repo, "table_count": 1, "description": desc}
                    for repo, _path, _fmt, desc in samples
                ],
                "note": "Select a sample Hugging Face repo or pass any repo id as `schema` and file path/glob as `table`.",
            }
        if not table_clean:
            matched = [
                {
                    "schema": repo,
                    "name": fpath,
                    "kind": "template",
                    "format": fmt,
                    "description": desc,
                    "qualified": f"{alias}.{fmt}({repo!r}, {fpath!r})",
                }
                for repo, fpath, fmt, desc in samples
                if repo == schema_clean
            ]
            if not matched:
                matched = [
                    {
                        "schema": schema_clean,
                        "name": "**/*.parquet",
                        "kind": "template",
                        "format": "parquet",
                        "description": f"Parquet files in Hugging Face dataset {schema_clean}.",
                        "qualified": f"{alias}.parquet({schema_clean!r}, '**/*.parquet')",
                    }
                ]
            return {
                "catalog": clean,
                "name": manifest["name"],
                "level": "tables",
                "schema": schema_clean,
                "tables": matched,
            }

        # Validate Hugging Face repo + path before previewing
        if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", schema_clean):
            raise ValueError(f"Invalid Hugging Face dataset repo {schema_clean!r} (expected 'org/dataset').")
        if not _SAFE_LITERAL_RE.fullmatch(table_clean) or ".." in table_clean:
            raise ValueError(f"Invalid Hugging Face dataset path {table_clean!r}.")
        lower_path = table_clean.lower()
        fmt = "csv" if lower_path.endswith(".csv") else "json" if lower_path.endswith((".json", ".jsonl")) else "parquet"
        q = f"{alias}.{fmt}({_sql_str(schema_clean)}, {_sql_str(table_clean)})"
        select_sql = f"SELECT * FROM {q}"
        env = _workspace_env_values(ws)
        con = duckdb.connect()
        try:
            hf_conn._attach(con, alias, env=env)
            columns, rows = _preview_query(con, select_sql, bounded)
        finally:
            con.close()
        return {
            "catalog": clean,
            "name": manifest["name"],
            "level": "preview",
            "schema": schema_clean,
            "table": table_clean,
            "qualified": q,
            "columns": columns,
            "rows": rows,
            "limit": bounded,
            "sql": _make_node_sql(alias, clean, q, view=True),
            "materialized_sql": _make_node_sql(alias, clean, q, view=False),
        }

    # 3. BigQuery / Iceberg REST / ClickHouse / other connector catalogs
    env = _workspace_env_values(ws)
    status = catalog_status(manifest, env)
    if status["ready"]:
        # A connector whose source is not a database that lists its tables browses it itself.
        browse = getattr(_load_python_connector(manifest["connector"]), "browse", None)
        if callable(browse):
            try:
                return browse(manifest, schema=schema_clean, table=table_clean, limit=bounded, env=env)
            except attach.AttachError as e:
                raise ValueError(str(e)) from e
    if not status["ready"]:
        # Still let users browse curated sample tables cleanly even before setting env vars!
        samples = list(manifest.get("sample_tables") or ())
        missing = ", ".join(status["missing_env"])
        to_set = f"Set {missing} in Settings → Environment"
        if manifest.get("integration_id") and all(v["secret"] for v in status["env_status"] if v["name"] in status["missing_env"]):
            # What is missing is the token that connecting an account sets.
            to_set = f"Connect an account in Data → Connections & OAuth, or set {missing} in Settings → Environment,"
        if not schema_clean:
            grouped: dict[str, int] = {}
            for st in samples:
                ds = st["name"].split(".", 1)[0] if "." in st["name"] else "default"
                grouped[ds] = grouped.get(ds, 0) + 1
            return {
                "catalog": clean,
                "name": manifest["name"],
                "level": "schemas",
                "schemas": [{"name": ds, "table_count": c} for ds, c in sorted(grouped.items())],
                "needs_config": True,
                "missing_env": status["missing_env"],
                "note": ("Showing example datasets. " if samples else "")
                + f"{to_set} to browse and preview live.",
            }
        if not table_clean:
            ds_tables = []
            for st in samples:
                if "." in st["name"]:
                    ds, tbl = st["name"].split(".", 1)
                else:
                    ds, tbl = "default", st["name"]
                if ds == schema_clean:
                    ds_tables.append(
                        {
                            "schema": ds,
                            "name": tbl,
                            "kind": "table",
                            "format": manifest.get("connector", "table"),
                            "description": st.get("description", ""),
                            "qualified": f"{alias}.{st['name']}",
                        }
                    )
            return {
                "catalog": clean,
                "name": manifest["name"],
                "level": "tables",
                "schema": schema_clean,
                "tables": ds_tables,
                "needs_config": True,
                "missing_env": status["missing_env"],
                "note": f"{to_set} to preview live rows.",
            }
        raise ValueError(
            f"Catalog {manifest['name']} is not set up. {to_set} to preview live."
        )

    # Live connector browse (BigQuery, Iceberg REST or ClickHouse)
    conn_name = manifest.get("connector", "")
    opts = dict(manifest.get("connector_options") or {})
    if schema_clean:
        if not _IDENT_RE.fullmatch(schema_clean):
            raise ValueError(f"Invalid schema name {schema_clean!r}.")
        if conn_name == "bigquery":
            opts["dataset"] = schema_clean
    if table_clean and not _IDENT_RE.fullmatch(table_clean):
        raise ValueError(f"Invalid table name {table_clean!r}.")

    con = duckdb.connect()
    try:
        if conn_name == "bigquery":
            from .connectors import bigquery as bq_conn

            bq_conn._attach(con, alias, options=opts, env=env)
        elif conn_name == "iceberg_rest":
            from .connectors import iceberg_rest as ic_conn

            ic_conn._attach(con, alias, env=env)
        elif conn_name == "clickhouse":
            from .connectors import clickhouse as ch_conn

            ch_conn._attach(con, alias, env=env)
        else:
            load_connector(clean, ws.project.root).attach(con, alias)  # type: ignore[union-attr]

        if not schema_clean:
            rows_s = con.execute(
                "SELECT schema_name FROM information_schema.schemata "
                "WHERE catalog_name = ? AND schema_name NOT IN ('information_schema', 'pg_catalog') "
                "ORDER BY 1 LIMIT 100",
                [alias],
            ).fetchall()
            return {
                "catalog": clean,
                "name": manifest["name"],
                "level": "schemas",
                "schemas": [{"name": str(r[0])} for r in rows_s],
            }
        if not table_clean:
            rows_t = con.execute(
                "SELECT table_name, table_type FROM information_schema.tables "
                "WHERE table_catalog = ? AND table_schema = ? ORDER BY 1 LIMIT 200",
                [alias, schema_clean],
            ).fetchall()
            return {
                "catalog": clean,
                "name": manifest["name"],
                "level": "tables",
                "schema": schema_clean,
                "tables": [
                    {
                        "schema": schema_clean,
                        "name": str(r[0]),
                        "kind": "table",
                        "format": str(r[1]).lower(),
                        "qualified": f"{alias}.{schema_clean}.{r[0]}",
                    }
                    for r in rows_t
                ],
            }
        q = f"{alias}.{schema_clean}.{table_clean}"
        select_sql = f"SELECT * FROM {_sql_ident(alias)}.{_sql_ident(schema_clean)}.{_sql_ident(table_clean)}"
        columns, rows = _preview_query(con, select_sql, bounded)
        return {
            "catalog": clean,
            "name": manifest["name"],
            "level": "preview",
            "schema": schema_clean,
            "table": table_clean,
            "qualified": q,
            "columns": columns,
            "rows": rows,
            "limit": bounded,
            "sql": _make_node_sql(alias, clean, q, view=True),
            "materialized_sql": _make_node_sql(alias, clean, q, view=False),
        }
    finally:
        con.close()
