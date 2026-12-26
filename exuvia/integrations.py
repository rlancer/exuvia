"""Admin-configured external OAuth 2.0 integrations for projects.

A hub admin defines OAuth 2.0 providers in the admin panel. Project editors see
those integrations under Project Data → Connections & OAuth and click Connect to
sign in on the provider's web page; the returned token is stored encrypted per
project (using the hub's keyring) and exposed to the project's nodes as a
secret in ``os.environ`` (automatically redacted from logs and errors,
available to manual runs and schedules alike, and refreshed transparently
before node runs when a ``refresh_token`` is present).

For bespoke or non-OAuth host login flows, configure a host action
(``EXUVIA_ACTIONS``) with user-confirmed handoff and signed run-identity
assertions (``run_identity.py``) so custom auth stays on the host's own origin.
"""

from __future__ import annotations

import asyncio
import base64
import hmac
import importlib.metadata
import importlib.resources
import json
import math
import os
import re
import secrets
import threading
import time
import weakref
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping
from urllib.parse import quote, urlencode, urlsplit

import httpx

from . import envvars
from .db import SCHEMA_LOCK_KEY, HubRecordStore
from .nethttp import client_options, proxy_hint
from .oidc import pkce_challenge

ENV = "EXUVIA_INTEGRATIONS"
ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")
_SECRET_VAR = re.compile(r"^\$\{([A-Za-z_][A-Za-z0-9_]*)\}$")
_PKG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-\[\],<>=!~]{0,119}$")
MODES = frozenset({"oauth"})
MAX_NAME = 80
MAX_DESCRIPTION = 400
MAX_URL = 2048
MAX_TOKEN = 16_384
MAX_HTTP_BODY = 256 * 1024
MAX_SPEC_BYTES = 128 * 1024
MAX_MANIFEST_BYTES = 192 * 1024
MAX_ENV_ENTRIES = 20
MAX_ENV_VALUE = 2048
MAX_SETUP_NOTES = 2000
MAX_AGENT_SETUP = 4000
MAX_PACKAGES = 20
SPEC_CACHE_TTL = 300.0
MAX_SPEC_CACHE = 64
MAX_HOST_INTEGRATIONS = 50
FLOW_TTL = 600.0
MAX_PENDING = 2000
REFRESH_SKEW = 60.0
MAX_REFRESH_SKEW = 3600.0
HTTP_TIMEOUT = 15.0
MANIFEST_SCHEMA_VERSION = 1
PLUGIN_ENTRY_POINT_GROUP = "exuvia.integrations"

GOOGLE_TOKEN_HOSTS = frozenset({"oauth2.googleapis.com", "accounts.google.com", "www.googleapis.com"})

CALLBACK_PREFIX = "/api/integrations/"
CALLBACK_SUFFIX = "/callback"


def callback_url_for(origin: str, iid: str) -> str:
    return f"{origin.rstrip('/')}{CALLBACK_PREFIX}{iid}{CALLBACK_SUFFIX}"


def check_id(iid: str) -> str:
    val = (iid or "").strip().lower()
    if not ID_RE.match(val):
        raise ValueError("Integration ID must be 1–48 lowercase letters, digits, hyphens, or underscores.")
    return val


def check_name(name: str) -> str:
    val = (name or "").strip()
    if not val or len(val) > MAX_NAME:
        raise ValueError(f"Name must be 1 to {MAX_NAME} characters.")
    return val


def check_mode(mode: str) -> str:
    val = (mode or "oauth").strip().lower()
    if val not in MODES:
        raise ValueError(
            f"Only 'oauth' integrations are supported (got {mode!r}); "
            "use EXUVIA_ACTIONS with run identity for non-OAuth host flows."
        )
    return val


def check_url(url: str, label: str, *, required: bool = True) -> str:
    val = (url or "").strip()
    if not val:
        if required:
            raise ValueError(f"{label} is required.")
        return ""
    if len(val) > MAX_URL or any(ord(c) < 33 or ord(c) == 127 for c in val):
        raise ValueError(f"{label} must be a valid http(s) URL.")
    parts = urlsplit(val)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError(f"{label} must start with https:// or http://.")
    return val


def check_spec(raw: Any) -> dict[str, Any] | str | None:
    """Validate an inline API spec (OpenAPI/JSON object or markdown/YAML text)."""
    if raw is None:
        return None
    if isinstance(raw, str):
        val = raw.strip()
        if not val:
            return None
        if len(val.encode("utf-8")) > MAX_SPEC_BYTES:
            raise ValueError(f"Spec must be at most {MAX_SPEC_BYTES} bytes.")
        return val
    if isinstance(raw, dict):
        if not raw:
            return None
        try:
            encoded = json.dumps(raw, allow_nan=False).encode("utf-8")
        except (TypeError, ValueError) as e:
            raise ValueError(f"Spec must be valid JSON: {e}") from None
        if len(encoded) > MAX_SPEC_BYTES:
            raise ValueError(f"Spec must be at most {MAX_SPEC_BYTES} bytes.")
        return raw
    raise ValueError("Spec must be a JSON object (e.g. OpenAPI descriptor) or a text/markdown string.")


def check_companion_env(raw: Any, primary_env_var: str = "") -> dict[str, str]:
    """Validate non-secret companion environment variables exposed alongside an integration."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError("Companion env must be a JSON object of string values.")
    if len(raw) > MAX_ENV_ENTRIES:
        raise ValueError(f"Companion env may define at most {MAX_ENV_ENTRIES} variables.")
    out: dict[str, str] = {}
    for k, v in raw.items():
        if not isinstance(k, str) or not isinstance(v, str):
            raise ValueError("Companion env keys and values must be strings.")
        name = envvars.check_name(k)
        if primary_env_var and name == primary_env_var:
            raise ValueError(f"Companion env cannot redefine primary token variable {name!r}.")
        val = envvars.normalize(envvars.check_value(v))
        if len(val) > MAX_ENV_VALUE:
            raise ValueError(f"Companion env {name!r} exceeds {MAX_ENV_VALUE} characters.")
        out[name] = val
    return out


def check_packages(raw: Any) -> list[str]:
    """Validate optional recommended Python package specifiers."""
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ValueError("Packages must be a JSON list of package names.")
    if len(raw) > MAX_PACKAGES:
        raise ValueError(f"At most {MAX_PACKAGES} recommended packages may be listed.")
    out: list[str] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, str):
            raise ValueError("Each recommended package must be a string.")
        pkg = item.strip()
        if not pkg or not _PKG_RE.match(pkg):
            raise ValueError(f"Invalid package specifier {item!r}.")
        if pkg not in seen:
            seen.add(pkg)
            out.append(pkg)
    return out


def validate_config(
    mode: str,
    raw: dict[str, Any] | None,
    *,
    require_client_id: bool = True,
    env_var: str = "",
) -> dict[str, Any]:
    check_mode(mode)
    cfg = dict(raw or {})
    authorize_url = check_url(str(cfg.get("authorize_url") or ""), "Authorize URL", required=True)
    token_url = check_url(str(cfg.get("token_url") or ""), "Token URL", required=True)
    client_id = str(cfg.get("client_id") or "").strip()
    if require_client_id and not client_id:
        raise ValueError("Client ID is required for OAuth integrations.")
    if len(client_id) > 512:
        raise ValueError("Client ID must be at most 512 characters.")
    scopes = " ".join(str(cfg.get("scopes") or "").replace(",", " ").split())
    pkce = bool(cfg.get("pkce", True))
    token_field = str(cfg.get("token_field") or "access_token").strip() or "access_token"
    account_url = check_url(str(cfg.get("account_url") or ""), "Account info URL", required=False)
    account_field = str(cfg.get("account_field") or "email").strip() or "email"
    extra_auth_params: dict[str, str] = {}
    raw_extra = cfg.get("extra_auth_params")
    if raw_extra is not None:
        if not isinstance(raw_extra, dict):
            raise ValueError("Extra auth parameters must be a JSON object of strings.")
        for k, v in raw_extra.items():
            ks = str(k).strip()
            if ks:
                extra_auth_params[ks] = str(v)
    token_auth_method = str(cfg.get("token_auth_method") or "basic").strip().lower()
    if token_auth_method not in ("basic", "post"):
        raise ValueError("Token auth method must be 'basic' or 'post'.")
    out: dict[str, Any] = {
        "authorize_url": authorize_url,
        "token_url": token_url,
        "client_id": client_id,
        "scopes": scopes,
        "pkce": pkce,
        "token_field": token_field,
        "token_auth_method": token_auth_method,
        "account_url": account_url,
        "account_field": account_field,
        "extra_auth_params": extra_auth_params,
    }
    raw_skew = cfg.get("refresh_skew")
    if raw_skew is not None:
        if isinstance(raw_skew, bool) or not isinstance(raw_skew, (int, float)) or not math.isfinite(raw_skew):
            raise ValueError("refresh_skew must be a number of seconds.")
        if raw_skew < 0 or raw_skew > MAX_REFRESH_SKEW:
            raise ValueError(f"refresh_skew must be between 0 and {int(MAX_REFRESH_SKEW)} seconds.")
        out["refresh_skew"] = float(raw_skew)
    registration_url = check_url(str(cfg.get("registration_url") or ""), "Registration URL", required=False)
    if registration_url:
        out["registration_url"] = registration_url
    spec_url = check_url(str(cfg.get("spec_url") or ""), "Spec URL", required=False)
    if spec_url:
        out["spec_url"] = spec_url
    spec = check_spec(cfg.get("spec"))
    if spec is not None:
        out["spec"] = spec
    companion_env = check_companion_env(cfg.get("env"), env_var)
    if companion_env:
        out["env"] = companion_env
    setup_notes = str(cfg.get("setup_notes") or "").strip()[:MAX_SETUP_NOTES]
    if setup_notes:
        out["setup_notes"] = setup_notes
    agent_setup = str(cfg.get("agent_setup") or "").strip()[:MAX_AGENT_SETUP]
    if agent_setup:
        out["agent_setup"] = agent_setup
    packages = check_packages(cfg.get("packages"))
    if packages:
        out["packages"] = packages
    return out


def validate_manifest(raw: Any, *, source: str | None = None) -> dict[str, Any]:
    """Validate a portable integration plugin manifest.

    Accepts the same shape as an ``EXUVIA_INTEGRATIONS`` entry, except
    ``config.client_id`` is optional (either supplied at install time or
    obtained automatically via RFC 7591 ``config.registration_url``).
    Never accepts or returns a ``client_secret``.
    """
    if not isinstance(raw, dict):
        raise ValueError("Integration manifest must be a JSON object.")
    schema_version = raw.get("schema_version", MANIFEST_SCHEMA_VERSION)
    if isinstance(schema_version, bool) or schema_version != MANIFEST_SCHEMA_VERSION:
        raise ValueError(f"Unsupported manifest schema_version {schema_version!r} (expected {MANIFEST_SCHEMA_VERSION}).")
    iid = check_id(str(raw.get("id") or ""))
    name = check_name(str(raw.get("name") or ""))
    desc = str(raw.get("description") or "").strip()[:MAX_DESCRIPTION]
    mode = check_mode(str(raw.get("mode") or "oauth"))
    env_var = envvars.check_name(str(raw.get("env_var") or ""))
    raw_cfg = raw.get("config")
    if not isinstance(raw_cfg, dict):
        raise ValueError("Manifest config must be a JSON object.")
    merged_cfg = dict(raw_cfg)
    for alias in ("env", "setup_notes", "agent_setup", "packages", "spec", "spec_url"):
        if alias in raw and alias not in merged_cfg:
            merged_cfg[alias] = raw[alias]
    clean_cfg = validate_config(mode, merged_cfg, require_client_id=False, env_var=env_var)
    if not clean_cfg.get("client_id"):
        clean_cfg.pop("client_id", None)
    out: dict[str, Any] = {
        "schema_version": MANIFEST_SCHEMA_VERSION,
        "id": iid,
        "name": name,
        "description": desc,
        "mode": mode,
        "env_var": env_var,
        "config": clean_cfg,
        "supports_dcr": bool(clean_cfg.get("registration_url")),
        "needs_client_id": not bool(clean_cfg.get("client_id") or clean_cfg.get("registration_url")),
    }
    if source:
        out["source"] = source
    return out


def export_manifest(integ: dict[str, Any]) -> dict[str, Any]:
    """Export an integration as a shareable, secret-free plugin manifest."""
    cfg = dict(integ.get("config") or {})
    cfg.pop("client_id", None)
    return {
        "schema_version": MANIFEST_SCHEMA_VERSION,
        "id": integ["id"],
        "name": integ["name"],
        "description": integ.get("description") or "",
        "mode": integ.get("mode") or "oauth",
        "env_var": integ["env_var"],
        "config": cfg,
    }


def _coerce_plugin_payload(obj: Any) -> dict[str, Any]:
    if callable(obj):
        obj = obj()
    if isinstance(obj, Path):
        obj = json.loads(obj.read_text(encoding="utf-8"))
    elif isinstance(obj, str):
        obj = json.loads(obj)
    if not isinstance(obj, dict):
        raise ValueError("Plugin must resolve to a manifest JSON object.")
    return obj


PLUGINS_ENV = "EXUVIA_PLUGINS"


def env_plugins(environ: Mapping[str, str] | None = None) -> list[dict[str, Any]]:
    """Host-provided installable integration plugin manifests via ``EXUVIA_PLUGINS``.

    Accepts a JSON list of ``schema_version: 1`` manifest objects. Entries are
    merged into :func:`discover_plugins` (overriding bundled plugins of the same
    ``id``) so a host with egress gateways can supply gateway-routed plugin
    definitions without forcing every hub to pre-install them.
    """
    env = os.environ if environ is None else environ
    raw = env.get(PLUGINS_ENV, "").strip()
    if not raw:
        return []
    try:
        items = json.loads(raw)
    except ValueError as e:
        raise SystemExit(f"{PLUGINS_ENV} is not valid JSON: {e}") from e
    if not isinstance(items, list) or len(items) > MAX_HOST_INTEGRATIONS:
        raise SystemExit(f"{PLUGINS_ENV} must be a JSON list of at most {MAX_HOST_INTEGRATIONS} plugins")
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for idx, item in enumerate(items):
        try:
            manifest = validate_manifest(item, source="host")
        except ValueError as e:
            raise SystemExit(f"{PLUGINS_ENV}[{idx}]: {e}") from None
        if manifest["id"] in seen:
            raise SystemExit(f"{PLUGINS_ENV}[{idx}]: duplicate plugin id {manifest['id']!r}")
        seen.add(manifest["id"])
        out.append(manifest)
    return out


def discover_plugins() -> list[dict[str, Any]]:
    """Discover installable integration manifests bundled with Exuvia, exposed via
    ``exuvia.integrations`` Python package entry points, and configured via
    ``EXUVIA_PLUGINS``."""
    found: dict[str, dict[str, Any]] = {}
    try:
        pkg_dir = importlib.resources.files("exuvia.plugins")
        for entry in sorted(pkg_dir.iterdir(), key=lambda p: p.name):
            if not entry.name.endswith(".json"):
                continue
            try:
                raw = json.loads(entry.read_text(encoding="utf-8"))
                manifest = validate_manifest(raw, source="bundled")
                found[manifest["id"]] = manifest
            except (OSError, ValueError):
                continue
    except (ModuleNotFoundError, FileNotFoundError, OSError):
        pass

    try:
        eps = importlib.metadata.entry_points(group=PLUGIN_ENTRY_POINT_GROUP)
    except Exception:  # noqa: BLE001 - malformed local package metadata must not break hub startup
        eps = ()
    for ep in eps:
        try:
            raw = _coerce_plugin_payload(ep.load())
            source = f"package:{ep.dist.name}" if getattr(ep, "dist", None) else f"entrypoint:{ep.name}"
            manifest = validate_manifest(raw, source=source)
            found[manifest["id"]] = manifest
        except Exception:  # noqa: BLE001 - skip broken third-party entry point without taking down catalog
            continue

    for manifest in env_plugins():
        found[manifest["id"]] = manifest

    return sorted(found.values(), key=lambda m: (m["name"].lower(), m["id"]))


def _expand_host_secret(raw: Any, idx: int, env: Mapping[str, str]) -> str | None:
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise SystemExit(f"{ENV}[{idx}].client_secret must be a string")
    val = raw.strip()
    if not val:
        return None
    m = _SECRET_VAR.match(val)
    if m:
        var = m.group(1)
        if not var.startswith("EXUVIA_"):
            raise SystemExit(f"{ENV}[{idx}].client_secret may only reference EXUVIA_* variables (got ${{{var}}})")
        resolved = env.get(var, "").strip()
        if not resolved:
            raise SystemExit(f"{ENV}[{idx}].client_secret references ${{{var}}}, which is not set")
        val = resolved
    try:
        return envvars.normalize(envvars.check_value(val))
    except ValueError as e:
        raise SystemExit(f"{ENV}[{idx}].client_secret: {e}") from None


def env_integrations(environ: Mapping[str, str] | None = None) -> dict[str, dict[str, Any]]:
    """Host-provided OAuth 2.0 integrations configured via ``EXUVIA_INTEGRATIONS``.

    Accepts a JSON array of objects with ``id``, ``name``, ``env_var``,
    ``config``, and optional ``description``, ``mode`` (``"oauth"``), and
    ``client_secret`` (literal or ``${EXUVIA_*}`` reference).
    """
    env = os.environ if environ is None else environ
    raw = env.get(ENV, "").strip()
    if not raw:
        return {}
    try:
        items = json.loads(raw)
    except ValueError as e:
        raise SystemExit(f"{ENV} is not valid JSON: {e}") from e
    if not isinstance(items, list) or len(items) > MAX_HOST_INTEGRATIONS:
        raise SystemExit(f"{ENV} must be a JSON list of at most {MAX_HOST_INTEGRATIONS} integrations")
    out: dict[str, dict[str, Any]] = {}
    for idx, item in enumerate(items):
        if not isinstance(item, dict):
            raise SystemExit(f"{ENV}[{idx}] must be a JSON object")
        try:
            iid = check_id(str(item.get("id") or ""))
            name = check_name(str(item.get("name") or ""))
            desc = str(item.get("description") or "").strip()[:MAX_DESCRIPTION]
            mode = check_mode(str(item.get("mode") or "oauth"))
            env_var = envvars.check_name(str(item.get("env_var") or ""))
            raw_cfg = item.get("config")
            if not isinstance(raw_cfg, dict):
                raise ValueError("config must be a JSON object.")
            clean_cfg = validate_config(mode, raw_cfg, env_var=env_var)
        except ValueError as e:
            raise SystemExit(f"{ENV}[{idx}]: {e}") from None
        if iid in out:
            raise SystemExit(f"{ENV}[{idx}]: duplicate integration id {iid!r}")
        secret = _expand_host_secret(item.get("client_secret"), idx, env)
        out[iid] = {
            "id": iid,
            "name": name,
            "description": desc,
            "mode": mode,
            "env_var": env_var,
            "config": clean_cfg,
            "secret": secret,
            "created_at": None,
            "updated_at": None,
            "updated_by": None,
            "managed": True,
        }
    return out


def _extract_path(obj: Any, path: str) -> Any:
    cur = obj
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return None
    return cur


def _expires_at_from_in(raw_exp: Any, ts: float) -> float | None:
    """Parse an OAuth ``expires_in`` value; non-positive values expire immediately."""
    if raw_exp is None or isinstance(raw_exp, bool):
        return None
    if isinstance(raw_exp, str):
        s = raw_exp.strip()
        if not s:
            return None
        try:
            raw_exp = float(s)
        except ValueError:
            return None
    if isinstance(raw_exp, (int, float)) and math.isfinite(raw_exp):
        return ts + max(0.0, float(raw_exp))
    return None


@dataclass(frozen=True)
class _PendingFlow:
    state: str
    integration: str
    project: str
    project_instance: str | None
    user_id: str | None
    redirect_uri: str
    verifier: str
    expires_at: float


class IntegrationStore(HubRecordStore):
    """Hub-level catalog of admin OAuth integrations and per-project encrypted tokens."""

    ARCHIVE_WHAT = "hub integrations"
    ARCHIVE_TABLES = ("hub_integrations", "project_integrations")
    TABLES = {
        "hub_integrations": """create table if not exists hub_integrations (
            scope text not null,
            id text not null,
            name text not null,
            description text not null default '',
            mode text not null,
            env_var text not null,
            config text not null,
            secret text,
            created_at double precision not null,
            updated_at double precision not null,
            updated_by text,
            primary key (scope, id)
        )""",
        "project_integrations": """create table if not exists project_integrations (
            scope text not null,
            integration text not null,
            project text not null,
            access_token text not null,
            refresh_token text,
            extra_env text,
            expires_at double precision,
            account text,
            meta text,
            connected_at double precision not null,
            connected_by text,
            refresh_error text,
            refresh_failed_at double precision,
            primary key (scope, integration, project)
        )""",
        "hub_integration_flows": """create table if not exists hub_integration_flows (
            scope text not null,
            state text not null,
            integration text not null,
            project text not null,
            project_instance text,
            user_id text,
            redirect_uri text not null,
            verifier text not null,
            expires_at double precision not null,
            primary key (scope, state)
        )""",
    }
    INDEXES = (
        "create index if not exists project_integrations_project on project_integrations(scope, project)",
        "create index if not exists hub_integration_flows_exp on hub_integration_flows(scope, expires_at)",
    )
    _migrated_dbs: "weakref.WeakSet[Any]" = weakref.WeakSet()

    def __init__(self, db: Any, scope: str = "") -> None:
        super().__init__(db, scope=scope)
        if db not in self._migrated_dbs:
            cols = self.db.columns("project_integrations")
            if cols and ("refresh_error" not in cols or "refresh_failed_at" not in cols):
                with self.db.transaction():
                    if self.db.dialect == "postgres":
                        self.db.query(f"select pg_advisory_xact_lock({SCHEMA_LOCK_KEY})")
                    cols = self.db.columns("project_integrations")
                    if "refresh_error" not in cols:
                        self._q("alter table project_integrations add column refresh_error text")
                    if "refresh_failed_at" not in cols:
                        self._q("alter table project_integrations add column refresh_failed_at double precision")
            self._migrated_dbs.add(db)
        self._refresh_locks_guard = threading.Lock()
        self._refresh_locks: dict[tuple[str, str], threading.Lock] = {}
        self._spec_cache_guard = threading.Lock()
        self._spec_cache: dict[str, tuple[float, Any]] = {}

    def _clear_spec_cache(self) -> None:
        with self._spec_cache_guard:
            self._spec_cache.clear()

    def _refresh_lock(self, project: str, iid: str) -> threading.Lock:
        key = (project, iid)
        with self._refresh_locks_guard:
            lock = self._refresh_locks.get(key)
            if lock is None:
                lock = threading.Lock()
                self._refresh_locks[key] = lock
            return lock

    def _drop_refresh_locks(self, *, project: str | None = None, iid: str | None = None) -> None:
        with self._refresh_locks_guard:
            for k in list(self._refresh_locks):
                if (project is not None and k[0] == project) or (iid is not None and k[1] == iid):
                    self._refresh_locks.pop(k, None)

    def _replaced(self, data: dict[str, list[dict[str, Any]]]) -> Any:
        self._q("delete from hub_integration_flows where scope=?", (self.scope,))
        with self._refresh_locks_guard:
            self._refresh_locks.clear()
        self._clear_spec_cache()
        return None

    # -- Admin catalog CRUD --------------------------------------------------
    def _managed_catalog(self) -> dict[str, dict[str, Any]]:
        return env_integrations()

    def _catalog(self) -> dict[str, dict[str, Any]]:
        managed = self._managed_catalog()
        out: dict[str, dict[str, Any]] = dict(managed)
        rows = self._q(
            "select id, name, description, mode, env_var, config, secret, created_at, updated_at, updated_by "
            "from hub_integrations where scope=?",
            (self.scope,),
        )
        for row in rows:
            if row["mode"] != "oauth" or row["id"] in out:
                continue
            item = dict(row)
            item["config"] = json.loads(item["config"]) if isinstance(item["config"], str) else (item["config"] or {})
            item["managed"] = False
            out[item["id"]] = item
        return out

    @staticmethod
    def _client_secret_of(integ: dict[str, Any], keyring: envvars.Keyring) -> str | None:
        raw = integ.get("secret")
        if not raw:
            return None
        if integ.get("managed"):
            return str(raw)
        return keyring.open(raw)

    def get(self, iid: str) -> dict[str, Any] | None:
        managed = self._managed_catalog().get(iid)
        if managed is not None:
            return dict(managed)
        rows = self._q(
            "select id, name, description, mode, env_var, config, secret, created_at, updated_at, updated_by "
            "from hub_integrations where scope=? and id=?",
            (self.scope, iid),
        )
        if not rows:
            return None
        row = dict(rows[0])
        row["config"] = json.loads(row["config"]) if isinstance(row["config"], str) else (row["config"] or {})
        row["managed"] = False
        return row

    def admin_list(self, origin: str = "") -> list[dict[str, Any]]:
        catalog = sorted(self._catalog().values(), key=lambda r: (r["name"].lower(), r["id"]))
        counts: dict[str, list[dict[str, Any]]] = {}
        for c in self._q(
            "select integration, project, account, expires_at, connected_at, connected_by "
            "from project_integrations where scope=? order by project",
            (self.scope,),
        ):
            counts.setdefault(c["integration"], []).append(
                {
                    "project": c["project"],
                    "account": c["account"],
                    "expires_at": c["expires_at"],
                    "connected_at": c["connected_at"],
                    "connected_by": c["connected_by"],
                }
            )
        out: list[dict[str, Any]] = []
        for r in catalog:
            conns = counts.get(r["id"], [])
            out.append(
                {
                    "id": r["id"],
                    "name": r["name"],
                    "description": r["description"],
                    "mode": r["mode"],
                    "env_var": r["env_var"],
                    "config": r["config"],
                    "has_client_secret": bool(r["secret"]),
                    "has_spec": bool(r["config"].get("spec") or r["config"].get("spec_url")),
                    "managed": bool(r.get("managed")),
                    "callback_url": callback_url_for(origin, r["id"]) if origin else f"{CALLBACK_PREFIX}{r['id']}{CALLBACK_SUFFIX}",
                    "connected_projects": len(conns),
                    "connections": conns,
                    "created_at": r["created_at"],
                    "updated_at": r["updated_at"],
                    "updated_by": r["updated_by"],
                }
            )
        return out

    def create(
        self,
        *,
        iid: str,
        name: str,
        description: str,
        mode: str = "oauth",
        env_var: str,
        config: dict[str, Any],
        client_secret: str | None,
        keyring: envvars.Keyring,
        by: str | None,
    ) -> None:
        iid = check_id(iid)
        if iid in self._managed_catalog():
            raise PermissionError(f"Integration {iid!r} is managed by {ENV} and cannot be created or edited here.")
        name = check_name(name)
        desc = (description or "").strip()[:MAX_DESCRIPTION]
        mode = check_mode(mode)
        env_var = envvars.check_name(env_var)
        clean_cfg = validate_config(mode, config, env_var=env_var)
        sealed_secret: str | None = None
        if client_secret and client_secret.strip():
            sealed_secret = keyring.seal(envvars.normalize(envvars.check_value(client_secret.strip())))
        now = time.time()
        inserted = self._q(
            "insert into hub_integrations "
            "(scope, id, name, description, mode, env_var, config, secret, created_at, updated_at, updated_by) "
            "values (?,?,?,?,?,?,?,?,?,?,?) on conflict (scope, id) do nothing returning id",
            (self.scope, iid, name, desc, mode, env_var, json.dumps(clean_cfg), sealed_secret, now, now, by),
        )
        if not inserted:
            raise ValueError(f"Integration {iid!r} already exists.")

    def update(
        self,
        iid: str,
        *,
        name: str,
        description: str,
        mode: str = "oauth",
        env_var: str,
        config: dict[str, Any],
        client_secret: str | None,
        clear_client_secret: bool,
        keyring: envvars.Keyring,
        by: str | None,
    ) -> None:
        if iid in self._managed_catalog():
            raise PermissionError(f"Integration {iid!r} is managed by {ENV} and cannot be edited here.")
        existing = self.get(iid)
        if existing is None:
            raise KeyError(f"No integration {iid!r}.")
        name = check_name(name)
        desc = (description or "").strip()[:MAX_DESCRIPTION]
        mode = check_mode(mode)
        env_var = envvars.check_name(env_var)
        clean_cfg = validate_config(mode, config, env_var=env_var)
        if clear_client_secret:
            sealed_secret: str | None = None
        elif client_secret and client_secret.strip():
            sealed_secret = keyring.seal(envvars.normalize(envvars.check_value(client_secret.strip())))
        else:
            sealed_secret = existing["secret"]
        updated = self._q(
            "update hub_integrations set name=?, description=?, mode=?, env_var=?, config=?, secret=?, "
            "updated_at=?, updated_by=? where scope=? and id=? returning id",
            (name, desc, mode, env_var, json.dumps(clean_cfg), sealed_secret, time.time(), by, self.scope, iid),
        )
        if not updated:
            raise KeyError(f"No integration {iid!r}.")
        self._clear_spec_cache()

    def delete(self, iid: str) -> None:
        if iid in self._managed_catalog():
            raise PermissionError(f"Integration {iid!r} is managed by {ENV} and cannot be deleted here.")
        with self.db.transaction():
            self._q("delete from hub_integrations where scope=? and id=?", (self.scope, iid))
            self._q("delete from project_integrations where scope=? and integration=?", (self.scope, iid))
            self._q("delete from hub_integration_flows where scope=? and integration=?", (self.scope, iid))
        self._drop_refresh_locks(iid=iid)
        self._clear_spec_cache()

    # -- Plugin catalog & manifest install -----------------------------------
    def available_plugins(self, origin: str = "") -> list[dict[str, Any]]:
        """List discovered installable plugins annotated with hub install status."""
        existing = self._catalog()
        out: list[dict[str, Any]] = []
        for m in discover_plugins():
            iid = m["id"]
            cur = existing.get(iid)
            out.append(
                {
                    **m,
                    "installed": cur is not None,
                    "managed": bool(cur.get("managed")) if cur else False,
                    "callback_url": callback_url_for(origin, iid) if origin else f"{CALLBACK_PREFIX}{iid}{CALLBACK_SUFFIX}",
                }
            )
        return out

    def not_installed(self) -> list[dict[str, Any]]:
        """The plugins this hub could install and has not, for people who are not
        its admin: what each is, and nothing of its setup."""
        existing = self._catalog()
        return [
            {"id": m["id"], "name": m["name"], "description": m["description"]}
            for m in discover_plugins()
            if m["id"] not in existing
        ]

    async def resolve_manifest(
        self,
        *,
        plugin: str | None = None,
        url: str | None = None,
        manifest: dict[str, Any] | None = None,
        origin: str = "",
    ) -> dict[str, Any]:
        """Load and validate a plugin manifest from a discovered plugin id, remote URL, or inline JSON object."""
        sources = sum(1 for x in (plugin and plugin.strip(), url and url.strip(), manifest is not None) if x)
        if sources != 1:
            raise ValueError("Provide exactly one of plugin, url, or manifest.")
        if plugin and plugin.strip():
            pid = check_id(plugin)
            match = next((p for p in discover_plugins() if p["id"] == pid), None)
            if match is None:
                raise KeyError(f"No installable plugin {pid!r}.")
            resolved = dict(match)
            resolved["config"] = dict(match["config"])
        elif url and url.strip():
            resolved = await fetch_manifest_url(url)
        else:
            resolved = validate_manifest(manifest, source="inline")
        existing = self._catalog()
        cur = existing.get(resolved["id"])
        resolved["installed"] = cur is not None
        resolved["managed"] = bool(cur.get("managed")) if cur else False
        resolved["callback_url"] = (
            callback_url_for(origin, resolved["id"])
            if origin
            else f"{CALLBACK_PREFIX}{resolved['id']}{CALLBACK_SUFFIX}"
        )
        return resolved

    async def install_manifest(
        self,
        *,
        plugin: str | None = None,
        url: str | None = None,
        manifest: dict[str, Any] | None = None,
        origin: str,
        keyring: envvars.Keyring,
        by: str | None,
        iid: str | None = None,
        name: str | None = None,
        description: str | None = None,
        env_var: str | None = None,
        scopes: str | None = None,
        client_id: str | None = None,
        client_secret: str | None = None,
        env: dict[str, str] | None = None,
        register: bool = True,
    ) -> dict[str, Any]:
        """Install an integration from a plugin manifest, automatically registering
        an OAuth client via RFC 7591 when ``config.registration_url`` is present
        and no explicit ``client_id`` was supplied."""
        resolved = await self.resolve_manifest(plugin=plugin, url=url, manifest=manifest, origin=origin)
        target_id = check_id(iid) if (iid and iid.strip()) else resolved["id"]
        target_name = check_name(name) if (name and name.strip()) else resolved["name"]
        target_desc = (description if description is not None else resolved["description"]).strip()[:MAX_DESCRIPTION]
        target_env_var = envvars.check_name(env_var) if (env_var and env_var.strip()) else resolved["env_var"]

        if target_id in self._managed_catalog():
            raise PermissionError(f"Integration {target_id!r} is managed by {ENV} and cannot be installed here.")
        if self.get(target_id) is not None:
            raise ValueError(f"Integration {target_id!r} already exists.")

        cfg = dict(resolved["config"])
        if scopes is not None:
            cfg["scopes"] = " ".join(scopes.replace(",", " ").split())
        if env is not None:
            merged_env = dict(cfg.get("env") or {})
            merged_env.update(env)
            cfg["env"] = merged_env
        if client_id is not None and client_id.strip():
            cfg["client_id"] = client_id.strip()

        final_secret = client_secret.strip() if (client_secret and client_secret.strip()) else None
        dcr_registered = False
        if not str(cfg.get("client_id") or "").strip():
            reg_url = str(cfg.get("registration_url") or "").strip()
            if reg_url and register:
                if not origin:
                    raise ValueError("Hub origin is required for automatic OAuth client registration.")
                redirect_uri = callback_url_for(origin, target_id)
                desired_auth = "none" if (cfg.get("pkce", True) and not final_secret) else "client_secret_basic"
                reg_id, reg_secret, reg_method = await register_oauth_client(
                    reg_url,
                    redirect_uri=redirect_uri,
                    client_name=f"Exuvia ({target_name})",
                    scopes=str(cfg.get("scopes") or ""),
                    token_auth_method=desired_auth,
                )
                cfg["client_id"] = reg_id
                if reg_secret and not final_secret:
                    final_secret = reg_secret
                if reg_method in ("basic", "post"):
                    cfg["token_auth_method"] = reg_method
                dcr_registered = True
            else:
                raise ValueError("Client ID is required to install this integration.")

        await asyncio.to_thread(
            self.create,
            iid=target_id,
            name=target_name,
            description=target_desc,
            mode=resolved["mode"],
            env_var=target_env_var,
            config=cfg,
            client_secret=final_secret,
            keyring=keyring,
            by=by,
        )
        return {
            "id": target_id,
            "name": target_name,
            "registered": dcr_registered,
            "callback_url": callback_url_for(origin, target_id) if origin else f"{CALLBACK_PREFIX}{target_id}{CALLBACK_SUFFIX}",
        }

    # -- Project connections -------------------------------------------------
    def catalog_summary(self) -> list[dict[str, Any]]:
        """Public hub-level summary of configured integrations (never includes secrets)."""
        catalog = sorted(self._catalog().values(), key=lambda r: (r["name"].lower(), r["id"]))
        return [
            {
                "id": r["id"],
                "name": r["name"],
                **({"description": r["description"]} if r.get("description") else {}),
                "mode": r["mode"],
                "env_var": r["env_var"],
                **({"env": dict(r["config"]["env"])} if r["config"].get("env") else {}),
                **({"has_spec": True} if (r["config"].get("spec") or r["config"].get("spec_url")) else {}),
            }
            for r in catalog
        ]

    def connected_by_project(self) -> tuple[bool, dict[str, list[str]]]:
        """``(has_catalog, {project_id: [integration_id, ...]})`` for active
        hub integrations with a connection, in one query (sorted ids)."""
        catalog = self._catalog()
        if not catalog:
            return False, {}
        by_proj: dict[str, list[str]] = {}
        for r in self._q(
            "select project, integration from project_integrations "
            "where scope=? and connected_at is not null order by project, integration",
            (self.scope,),
        ):
            if r["integration"] in catalog:
                by_proj.setdefault(r["project"], []).append(r["integration"])
        return True, by_proj

    def project_list(self, project: str, origin: str = "", *, now: float | None = None) -> list[dict[str, Any]]:
        catalog = sorted(self._catalog().values(), key=lambda r: (r["name"].lower(), r["id"]))
        conns = {
            c["integration"]: c
            for c in self._q(
                "select integration, account, expires_at, connected_at, connected_by, refresh_token, "
                "refresh_error, refresh_failed_at "
                "from project_integrations where scope=? and project=?",
                (self.scope, project),
            )
        }
        ts = time.time() if now is None else now
        out: list[dict[str, Any]] = []
        for r in catalog:
            p = conns.get(r["id"])
            connected = p is not None and p["connected_at"] is not None
            exp = p["expires_at"] if p else None
            has_refresh = bool(p["refresh_token"]) if p else False
            refresh_error = p.get("refresh_error") if p else None
            refresh_failed_at = p.get("refresh_failed_at") if p else None
            expired = bool(connected and exp is not None and exp <= ts and (not has_refresh or refresh_error is not None))
            item: dict[str, Any] = {
                "id": r["id"],
                "name": r["name"],
                "description": r["description"],
                "mode": r["mode"],
                "env_var": r["env_var"],
                "has_spec": bool(r["config"].get("spec") or r["config"].get("spec_url")),
                "callback_url": callback_url_for(origin, r["id"]) if origin else f"{CALLBACK_PREFIX}{r['id']}{CALLBACK_SUFFIX}",
                "connected": connected,
                "account": p["account"] if p else None,
                "expires_at": exp,
                "expired": expired,
                "has_refresh_token": has_refresh,
                "refresh_error": refresh_error,
                "refresh_failed_at": refresh_failed_at,
                "needs_reconnect": bool(connected and (expired or refresh_error)),
                "connected_at": p["connected_at"] if p else None,
                "connected_by": p["connected_by"] if p else None,
            }
            if r["config"].get("env"):
                item["env"] = dict(r["config"]["env"])
            out.append(item)
        return out

    async def describe_integration(
        self,
        iid: str,
        project: str | None = None,
        *,
        origin: str = "",
        now: float | None = None,
    ) -> dict[str, Any]:
        """Return an integration's metadata, optional connection status for ``project``,
        and its API descriptor (inline ``config.spec`` or fetched ``config.spec_url``).
        Never returns tokens or secrets."""
        clean_id = check_id(iid)
        catalog = self._catalog()
        row = catalog.get(clean_id)
        if row is None:
            raise KeyError(f"No integration {clean_id!r}.")
        item: dict[str, Any] | None = None
        if project is not None:
            items = self.project_list(project, origin, now=now)
            item = next((it for it in items if it["id"] == clean_id), None)
            if item is None:
                raise KeyError(f"No integration {clean_id!r}.")

        cfg = row["config"]
        spec: Any = None
        spec_source: str | None = None
        spec_url: str | None = None
        spec_error: str | None = None

        if cfg.get("spec") is not None:
            spec = cfg["spec"]
            spec_source = "inline"
        elif cfg.get("spec_url"):
            spec_url = str(cfg["spec_url"])
            spec_source = "url"
            ts = time.monotonic()
            cached: Any = None
            hit = False
            with self._spec_cache_guard:
                entry = self._spec_cache.get(spec_url)
                if entry is not None and ts - entry[0] < SPEC_CACHE_TTL:
                    cached = entry[1]
                    hit = True
            if hit:
                spec = cached
            else:
                spec, spec_error = await _fetch_integration_spec(spec_url)
                if spec is not None and spec_error is None:
                    with self._spec_cache_guard:
                        if len(self._spec_cache) >= MAX_SPEC_CACHE:
                            self._spec_cache.clear()
                        self._spec_cache[spec_url] = (time.monotonic(), spec)

        has_spec = bool(cfg.get("spec") or cfg.get("spec_url"))
        out: dict[str, Any] = {
            "id": row["id"],
            "name": row["name"],
            "description": row["description"],
            "mode": row["mode"],
            "env_var": row["env_var"],
            "has_spec": has_spec,
            "spec": spec,
        }
        if cfg.get("env"):
            out["env"] = dict(cfg["env"])
        if cfg.get("setup_notes"):
            out["setup_notes"] = cfg["setup_notes"]
        if cfg.get("packages"):
            out["packages"] = list(cfg["packages"])
        if item is not None:
            out["connected"] = item["connected"]
            if item.get("account"):
                out["account"] = item["account"]
            if item["connected"] and item.get("has_refresh_token"):
                out["auto_refreshes"] = True
            if item.get("expired"):
                out["expired"] = True
            if item.get("refresh_error"):
                out["refresh_error"] = item["refresh_error"]
            if item.get("needs_reconnect"):
                out["needs_reconnect"] = True
        if spec_source:
            out["spec_source"] = spec_source
        if spec_url:
            out["spec_url"] = spec_url
        if spec_error:
            out["spec_error"] = spec_error
        return out

    def save_connection(
        self,
        iid: str,
        project: str,
        keyring: envvars.Keyring,
        *,
        access_token: str,
        refresh_token: str | None = None,
        expires_at: float | None = None,
        account: str | None = None,
        by: str | None = None,
        now: float | None = None,
    ) -> None:
        tok = envvars.normalize(envvars.check_value(access_token))
        if not tok:
            raise ValueError("Token value cannot be empty.")
        if len(tok) > MAX_TOKEN:
            raise ValueError(f"Token exceeds {MAX_TOKEN} characters.")
        sealed_access = keyring.seal(tok)
        sealed_refresh: str | None = None
        if refresh_token and refresh_token.strip():
            rtok = envvars.normalize(envvars.check_value(refresh_token))
            if len(rtok) > MAX_TOKEN:
                raise ValueError(f"Refresh token exceeds {MAX_TOKEN} characters.")
            sealed_refresh = keyring.seal(rtok)
        acct = (account or "").strip()[:256] or None
        ts = time.time() if now is None else now
        is_managed = iid in self._managed_catalog()
        with self.db.transaction():
            if not is_managed:
                rows = self._q("select mode from hub_integrations where scope=? and id=?", (self.scope, iid))
                if not rows or rows[0]["mode"] != "oauth":
                    raise KeyError(f"No integration {iid!r}.")
            self._q(
                "insert into project_integrations "
                "(scope, integration, project, access_token, refresh_token, extra_env, expires_at, account, meta, "
                "connected_at, connected_by, refresh_error, refresh_failed_at) "
                "values (?,?,?,?,?,null,?,?,null,?,?,null,null) "
                "on conflict (scope, integration, project) do update set "
                "access_token=excluded.access_token, refresh_token=excluded.refresh_token, "
                "extra_env=null, expires_at=excluded.expires_at, "
                "account=excluded.account, meta=null, "
                "connected_at=excluded.connected_at, connected_by=excluded.connected_by, "
                "refresh_error=null, refresh_failed_at=null",
                (self.scope, iid, project, sealed_access, sealed_refresh, expires_at, acct, ts, by),
            )

    def disconnect(self, iid: str, project: str) -> None:
        with self.db.transaction():
            self._q(
                "delete from project_integrations where scope=? and integration=? and project=?",
                (self.scope, iid, project),
            )
            self._q(
                "delete from hub_integration_flows where scope=? and integration=? and project=?",
                (self.scope, iid, project),
            )

    def forget_project(self, project: str) -> None:
        with self.db.transaction():
            self._q("delete from project_integrations where scope=? and project=?", (self.scope, project))
            self._q("delete from hub_integration_flows where scope=? and project=?", (self.scope, project))
        self._drop_refresh_locks(project=project)

    # -- Runtime env injection & OAuth token refresh -------------------------
    def secrets(self, project: str, keyring: envvars.Keyring, *, now: float | None = None) -> list[dict[str, Any]]:
        catalog = self._catalog()
        rows = self._q(
            "select integration, access_token, expires_at, refresh_token, connected_at, connected_by, refresh_error "
            "from project_integrations where scope=? and project=?",
            (self.scope, project),
        )
        matched: list[tuple[dict[str, Any], dict[str, Any]]] = []
        for p in rows:
            integ = catalog.get(p["integration"])
            if integ is not None and integ["mode"] == "oauth":
                matched.append((integ, p))
        matched.sort(key=lambda pair: (pair[0]["env_var"], pair[0]["id"]))
        ts = time.time() if now is None else now
        out: list[dict[str, Any]] = []
        companion_candidates: list[tuple[dict[str, Any], dict[str, Any]]] = []
        for integ, r in matched:
            exp = r["expires_at"]
            is_expired = exp is not None and exp <= ts
            if is_expired:
                if r.get("refresh_token") and not r.get("refresh_error"):
                    entry: dict[str, Any] = {
                        "name": integ["env_var"],
                        "value": None,
                        "secret": True,
                        "readable": True,
                        "auto_refresh": True,
                        "source": "hub",
                        "restricted": True,
                        "integration": integ["id"],
                        "updated_at": r["connected_at"],
                        "updated_by": r["connected_by"],
                        "problem": (
                            f"integration {integ['name']!r} access token has expired "
                            "and will refresh automatically on the next run"
                        ),
                    }
                    try:
                        keyring.open(r["refresh_token"])
                    except envvars.SecretsKeyError as e:
                        entry.update(readable=False, auto_refresh=False, problem=str(e))
                    out.append(entry)
                    if entry["readable"] and integ["config"].get("env"):
                        companion_candidates.append((integ, r))
                    continue
                if r.get("refresh_error"):
                    problem = (
                        f"integration {integ['name']!r} credential has expired and automatic refresh failed "
                        f"({r['refresh_error']}); reconnect it in Data → Connections & OAuth"
                    )
                else:
                    problem = (
                        f"integration {integ['name']!r} credential has expired; "
                        "reconnect it in Data → Connections & OAuth"
                    )
                out.append(
                    {
                        "name": integ["env_var"],
                        "value": None,
                        "secret": True,
                        "readable": False,
                        "expired": True,
                        "source": "hub",
                        "restricted": True,
                        "integration": integ["id"],
                        "updated_at": r["connected_at"],
                        "updated_by": r["connected_by"],
                        "problem": problem,
                    }
                )
                continue

            entry: dict[str, Any] = {
                "name": integ["env_var"],
                "secret": True,
                "readable": True,
                "source": "hub",
                "restricted": True,
                "integration": integ["id"],
                "updated_at": r["connected_at"],
                "updated_by": r["connected_by"],
            }
            try:
                entry["value"] = keyring.open(r["access_token"])
            except envvars.SecretsKeyError as e:
                entry.update(value=None, readable=False, problem=str(e))
            out.append(entry)
            if entry["readable"] and integ["config"].get("env"):
                companion_candidates.append((integ, r))

        seen_names = {row["name"] for row in out}
        for integ, r in companion_candidates:
            for k, v in sorted((integ["config"].get("env") or {}).items()):
                if k in seen_names:
                    continue
                seen_names.add(k)
                out.append(
                    {
                        "name": k,
                        "value": v,
                        "secret": False,
                        "readable": True,
                        "source": "hub",
                        "integration": integ["id"],
                        "updated_at": r["connected_at"],
                        "updated_by": r["connected_by"],
                    }
                )
        return out

    def _record_refresh_failure(self, iid: str, project: str, reason: str, when: float) -> None:
        self._q(
            "update project_integrations set refresh_error=?, refresh_failed_at=? "
            "where scope=? and integration=? and project=?",
            (reason[:240], when, self.scope, iid, project),
        )

    def refresh_expiring(self, project: str, keyring: envvars.Keyring, *, now: float | None = None) -> None:
        """Refresh any connected OAuth integration on ``project`` that expires
        within its configured ``refresh_skew`` (default ``REFRESH_SKEW``) and has a ``refresh_token``."""
        catalog = self._catalog()
        rows = self._q(
            "select integration, refresh_token, expires_at "
            "from project_integrations "
            "where scope=? and project=? and refresh_token is not null",
            (self.scope, project),
        )
        ts = time.time() if now is None else now
        for r in rows:
            iid = r["integration"]
            integ = catalog.get(iid)
            if integ is None or integ["mode"] != "oauth":
                continue
            cfg = integ["config"]
            skew = float(cfg.get("refresh_skew", REFRESH_SKEW))
            exp = r["expires_at"]
            if exp is None or exp - ts > skew:
                continue
            with self._refresh_lock(project, iid):
                check_ts = time.time() if now is None else now
                cur_rows = self._q(
                    "select refresh_token, expires_at from project_integrations "
                    "where scope=? and integration=? and project=?",
                    (self.scope, iid, project),
                )
                if not cur_rows:
                    continue
                cur = cur_rows[0]
                if cur["expires_at"] is None or cur["expires_at"] - check_ts > skew or not cur["refresh_token"]:
                    continue
                try:
                    refresh_tok = keyring.open(cur["refresh_token"])
                except envvars.SecretsKeyError:
                    self._record_refresh_failure(iid, project, "stored refresh token could not be decrypted", check_ts)
                    continue
                try:
                    client_secret = self._client_secret_of(integ, keyring)
                except envvars.SecretsKeyError:
                    self._record_refresh_failure(iid, project, "integration client secret could not be decrypted", check_ts)
                    continue
                refreshed, fail_reason = _exchange_refresh_token_with_reason(cfg, client_secret, refresh_tok, now=now)
                if refreshed is None:
                    self._record_refresh_failure(iid, project, fail_reason or "OAuth token refresh failed", check_ts)
                    continue
                new_access, new_refresh, new_expires = refreshed
                try:
                    clean_access = envvars.normalize(envvars.check_value(new_access))
                    if not clean_access or len(clean_access) > MAX_TOKEN:
                        raise ValueError("refreshed access token is invalid")
                    sealed_access = keyring.seal(clean_access)
                    if new_refresh:
                        clean_refresh = envvars.normalize(envvars.check_value(new_refresh))
                        if len(clean_refresh) > MAX_TOKEN:
                            raise ValueError("refreshed refresh token is too long")
                        sealed_refresh = keyring.seal(clean_refresh)
                    else:
                        sealed_refresh = cur["refresh_token"]
                except ValueError as e:
                    self._record_refresh_failure(iid, project, str(e), check_ts)
                    continue
                # Optimistic update keyed on the refresh_token ciphertext we read,
                # so a concurrent refresh or reconnect on another replica is not overwritten.
                self._q(
                    "update project_integrations set access_token=?, refresh_token=?, expires_at=?, "
                    "refresh_error=null, refresh_failed_at=null "
                    "where scope=? and integration=? and project=? and refresh_token=?",
                    (sealed_access, sealed_refresh, new_expires, self.scope, iid, project, cur["refresh_token"]),
                )

    def reseal(self, keyring: envvars.Keyring) -> list[str]:
        stuck: list[str] = []
        for r in self._q("select id, secret from hub_integrations where scope=? and secret is not null", (self.scope,)):
            if keyring.is_current(r["secret"]):
                continue
            try:
                val = keyring.seal(keyring.open(r["secret"]))
            except envvars.SecretsKeyError:
                stuck.append(f"integration:{r['id']}")
                continue
            self._q(
                "update hub_integrations set secret=? where scope=? and id=? and secret=?",
                (val, self.scope, r["id"], r["secret"]),
            )
        for r in self._q(
            "select integration, project, access_token, refresh_token from project_integrations where scope=?",
            (self.scope,),
        ):
            changed = False
            vals: dict[str, str | None] = {
                "access_token": r["access_token"],
                "refresh_token": r["refresh_token"],
            }
            for col in ("access_token", "refresh_token"):
                raw = vals[col]
                if not raw or keyring.is_current(raw):
                    continue
                try:
                    vals[col] = keyring.seal(keyring.open(raw))
                    changed = True
                except envvars.SecretsKeyError:
                    stuck.append(f"integration:{r['integration']}:{r['project']}:{col}")
            if changed:
                self._q(
                    "update project_integrations set access_token=?, refresh_token=? "
                    "where scope=? and integration=? and project=? and access_token=? and coalesce(refresh_token, '')=?",
                    (
                        vals["access_token"],
                        vals["refresh_token"],
                        self.scope,
                        r["integration"],
                        r["project"],
                        r["access_token"],
                        r["refresh_token"] or "",
                    ),
                )
        return stuck

    # -- Pending OAuth flows (DB-backed for multi-replica hubs) --------------
    def _prune_flows(self, now: float) -> None:
        self._q("delete from hub_integration_flows where scope=? and expires_at <= ?", (self.scope, now))

    @staticmethod
    def _row_to_flow(row: dict[str, Any]) -> _PendingFlow:
        return _PendingFlow(
            state=row["state"],
            integration=row["integration"],
            project=row["project"],
            project_instance=row.get("project_instance"),
            user_id=row.get("user_id"),
            redirect_uri=row["redirect_uri"],
            verifier=row["verifier"],
            expires_at=float(row["expires_at"]),
        )

    def start_flow(
        self,
        iid: str,
        project: str,
        origin: str,
        user_id: str | None,
        *,
        project_instance: str | None = None,
    ) -> dict[str, Any]:
        integ = self.get(iid)
        if integ is None or integ["mode"] != "oauth":
            raise KeyError(f"No integration {iid!r}.")
        state = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(48)
        redirect_uri = callback_url_for(origin, iid)
        now = time.time()
        with self.db.transaction():
            self._prune_flows(now)
            (cnt,) = self._q("select count(*) as n from hub_integration_flows where scope=?", (self.scope,))
            if int(cnt["n"]) >= MAX_PENDING:
                raise RuntimeError("Too many sign-ins in progress; try again shortly.")
            self._q(
                "insert into hub_integration_flows "
                "(scope, state, integration, project, project_instance, user_id, redirect_uri, verifier, expires_at) "
                "values (?,?,?,?,?,?,?,?,?)",
                (self.scope, state, iid, project, project_instance, user_id, redirect_uri, verifier, now + FLOW_TTL),
            )

        cfg = integ["config"]
        params: dict[str, str] = {
            "response_type": "code",
            "client_id": cfg["client_id"],
            "redirect_uri": redirect_uri,
            "state": state,
        }
        if cfg.get("scopes"):
            params["scope"] = cfg["scopes"]
        if cfg.get("pkce", True):
            params["code_challenge"] = pkce_challenge(verifier)
            params["code_challenge_method"] = "S256"
        for k, v in (cfg.get("extra_auth_params") or {}).items():
            params.setdefault(k, v)
        auth_base = cfg["authorize_url"]
        sep = "&" if urlsplit(auth_base).query else "?"
        return {
            "mode": "oauth",
            "state": state,
            "callback_url": redirect_uri,
            "url": f"{auth_base}{sep}{urlencode(params, quote_via=quote)}",
        }

    def peek_flow(self, iid: str, state: str) -> _PendingFlow | None:
        if not state:
            return None
        now = time.time()
        rows = self._q(
            "select state, integration, project, project_instance, user_id, redirect_uri, verifier, expires_at "
            "from hub_integration_flows where scope=? and state=? and integration=? and expires_at > ?",
            (self.scope, state, iid, now),
        )
        return self._row_to_flow(rows[0]) if rows else None

    def pop_flow(self, iid: str, state: str) -> _PendingFlow | None:
        if not state:
            return None
        now = time.time()
        rows = self._q(
            "delete from hub_integration_flows where scope=? and state=? and integration=? and expires_at > ? "
            "returning state, integration, project, project_instance, user_id, redirect_uri, verifier, expires_at",
            (self.scope, state, iid, now),
        )
        return self._row_to_flow(rows[0]) if rows else None

    async def finish_oauth(
        self,
        iid: str,
        state: str,
        code: str | None,
        error: str | None,
        keyring: envvars.Keyring,
        user_id: str | None,
        by: str | None,
        *,
        authorize: Callable[[str], None] | None = None,
        project_instance_of: Callable[[str], str | None] | None = None,
    ) -> dict[str, Any]:
        # Peek and validate caller + project access BEFORE consuming the flow so
        # another user cannot burn a pending sign-in state.
        flow = await asyncio.to_thread(self.peek_flow, iid, state)
        if flow is None:
            return {"ok": False, "integration": iid, "state": state, "error": "Sign-in expired or unknown state. Try connecting again."}
        if (flow.user_id is None) != (user_id is None) or (
            flow.user_id is not None and user_id is not None and not hmac.compare_digest(flow.user_id, user_id)
        ):
            return {
                "ok": False,
                "integration": iid,
                "project": flow.project,
                "state": state,
                "error": "Sign-in was started by a different user.",
            }
        if authorize is not None:
            try:
                await asyncio.to_thread(authorize, flow.project)
            except Exception as e:  # noqa: BLE001 - surface HTTPException/permission detail cleanly
                detail = getattr(e, "detail", None) or str(e) or "You no longer have edit access to this project."
                return {"ok": False, "integration": iid, "project": flow.project, "state": state, "error": str(detail)}
        if flow.project_instance and project_instance_of is not None:
            cur_instance = await asyncio.to_thread(project_instance_of, flow.project)
            if cur_instance != flow.project_instance:
                return {
                    "ok": False,
                    "integration": iid,
                    "project": flow.project,
                    "state": state,
                    "error": "Project was recreated since sign-in started. Try connecting again.",
                }

        popped = await asyncio.to_thread(self.pop_flow, iid, state)
        if popped is None:
            return {"ok": False, "integration": iid, "state": state, "error": "Sign-in expired or unknown state. Try connecting again."}
        if error:
            return {"ok": False, "integration": iid, "project": flow.project, "state": state, "error": error}
        if not code:
            return {
                "ok": False,
                "integration": iid,
                "project": flow.project,
                "state": state,
                "error": "Provider did not return an authorization code.",
            }

        integ = await asyncio.to_thread(self.get, iid)
        if integ is None or integ["mode"] != "oauth":
            return {"ok": False, "integration": iid, "project": flow.project, "state": state, "error": "Integration no longer exists."}

        cfg = integ["config"]
        try:
            client_secret = self._client_secret_of(integ, keyring)
        except envvars.SecretsKeyError as e:
            return {
                "ok": False,
                "integration": iid,
                "project": flow.project,
                "state": state,
                "error": f"Could not decrypt client secret: {e}",
            }

        try:
            tok_data = await _exchange_auth_code(cfg, client_secret, code, flow.redirect_uri, flow.verifier)
        except ValueError as e:
            return {"ok": False, "integration": iid, "project": flow.project, "state": state, "error": str(e)}

        token_field = cfg.get("token_field") or "access_token"
        access_token = _extract_path(tok_data, token_field)
        if not isinstance(access_token, str) or not access_token.strip():
            return {
                "ok": False,
                "integration": iid,
                "project": flow.project,
                "state": state,
                "error": f"Token response did not contain a string at {token_field!r}.",
            }
        refused = _refused_scopes(cfg, tok_data)
        if refused:
            return {
                "ok": False,
                "integration": iid,
                "project": flow.project,
                "state": state,
                "error": (
                    f"Google did not give {integ['name']} the permission it asked for ({', '.join(refused)}). "
                    "Connect again and leave every box ticked on Google's page."
                ),
            }
        refresh_token = tok_data.get("refresh_token") if isinstance(tok_data.get("refresh_token"), str) else None
        expires_at = _expires_at_from_in(tok_data.get("expires_in"), time.time())

        account: str | None = None
        if cfg.get("account_url"):
            account = await _fetch_account_label(cfg["account_url"], cfg.get("account_field") or "email", access_token)

        try:
            await asyncio.to_thread(
                self.save_connection,
                iid,
                flow.project,
                keyring,
                access_token=access_token,
                refresh_token=refresh_token,
                expires_at=expires_at,
                account=account,
                by=by,
            )
        except (KeyError, ValueError) as e:
            return {"ok": False, "integration": iid, "project": flow.project, "state": state, "error": str(e)}
        return {
            "ok": True,
            "integration": iid,
            "name": integ["name"],
            "project": flow.project,
            "state": state,
            "account": account,
            "expires_at": expires_at,
        }


def _refused_scopes(cfg: dict[str, Any], tok_data: dict[str, Any]) -> list[str]:
    """The permissions asked of Google that the person left unticked on its page (#837).

    Google's token response names each scope that was given as it was asked
    for. Other providers may leave some out or write them another way, so
    theirs is not compared."""
    granted = tok_data.get("scope")
    if urlsplit(cfg.get("token_url") or "").hostname not in GOOGLE_TOKEN_HOSTS or not isinstance(granted, str) or not granted:
        return []
    given = set(granted.split())
    # openid, email and profile only name the account.
    return [s.rsplit("/", 1)[-1] for s in (cfg.get("scopes") or "").split() if s.startswith("https://") and s not in given]


# -- Outbound OAuth HTTP helpers ---------------------------------------------
def _token_request_parts(
    cfg: dict[str, Any], client_secret: str | None, form: dict[str, str]
) -> tuple[dict[str, str], dict[str, str]]:
    headers = {"Accept": "application/json"}
    data = dict(form)
    if client_secret:
        if cfg.get("token_auth_method", "basic") == "basic":
            pair = f"{quote(cfg['client_id'], safe='')}:{quote(client_secret, safe='')}"
            headers["Authorization"] = "Basic " + base64.b64encode(pair.encode()).decode("ascii")
        else:
            data["client_id"] = cfg["client_id"]
            data["client_secret"] = client_secret
    else:
        data["client_id"] = cfg["client_id"]
    return headers, data


def _parse_token_response(r: httpx.Response, *, include_detail: bool) -> tuple[dict[str, Any] | None, str | None]:
    if len(r.content) > MAX_HTTP_BODY:
        return None, "token endpoint returned an oversized response"
    if r.status_code != 200:
        detail = ""
        try:
            body = r.json()
            if isinstance(body, dict):
                if include_detail:
                    detail = str(body.get("error_description") or body.get("error") or body.get("detail") or "")[:160]
                elif isinstance(body.get("error"), str):
                    err_code = body["error"].strip()[:64]
                    desc = body.get("error_description")
                    if isinstance(desc, str) and "invalid_grant" in desc and err_code != "invalid_grant":
                        detail = "invalid_grant"
                    else:
                        detail = err_code
        except ValueError:
            if include_detail:
                detail = r.text[:160]
        if include_detail:
            return None, f"Token endpoint returned {r.status_code}{': ' + detail if detail else ''}"
        return None, f"token endpoint returned HTTP {r.status_code}" + (f" ({detail})" if detail else "")
    try:
        payload = r.json()
    except ValueError:
        return None, "Token endpoint did not return JSON." if include_detail else "token endpoint did not return JSON"
    if not isinstance(payload, dict):
        return None, (
            "Token endpoint returned a non-object JSON payload."
            if include_detail
            else "token endpoint returned a non-object payload"
        )
    return payload, None


async def _exchange_auth_code(
    cfg: dict[str, Any], client_secret: str | None, code: str, redirect_uri: str, verifier: str
) -> dict[str, Any]:
    form: dict[str, str] = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri,
    }
    if cfg.get("pkce", True):
        form["code_verifier"] = verifier
    headers, data = _token_request_parts(cfg, client_secret, form)
    url = cfg["token_url"]
    try:
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT, follow_redirects=False, **client_options(url)) as client:
            r = await client.post(url, data=data, headers=headers)
    except httpx.HTTPError as e:
        raise ValueError(f"Could not reach token endpoint: {type(e).__name__}") from None
    payload, err = _parse_token_response(r, include_detail=True)
    if err or payload is None:
        raise ValueError(err or "Token exchange failed.")
    return payload


def _exchange_refresh_token_with_reason(
    cfg: dict[str, Any], client_secret: str | None, refresh_token: str, *, now: float | None = None
) -> tuple[tuple[str, str | None, float | None] | None, str | None]:
    form = {"grant_type": "refresh_token", "refresh_token": refresh_token}
    headers, data = _token_request_parts(cfg, client_secret, form)
    url = cfg["token_url"]
    try:
        with httpx.Client(timeout=HTTP_TIMEOUT, follow_redirects=False, **client_options(url)) as client:
            r = client.post(url, data=data, headers=headers)
    except httpx.HTTPError as e:
        return None, f"could not reach token endpoint ({type(e).__name__})"
    payload, err = _parse_token_response(r, include_detail=False)
    if err or payload is None:
        return None, err or "OAuth token refresh failed"
    token_field = cfg.get("token_field") or "access_token"
    access = _extract_path(payload, token_field)
    if not isinstance(access, str) or not access.strip():
        return None, f"token response missing {token_field!r}"
    new_refresh = payload.get("refresh_token") if isinstance(payload.get("refresh_token"), str) else None
    ts = time.time() if now is None else now
    new_exp = _expires_at_from_in(payload.get("expires_in"), ts)
    return (access.strip(), new_refresh, new_exp), None


async def _fetch_account_label(url: str, field: str, access_token: str) -> str | None:
    try:
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT, follow_redirects=False, **client_options(url)) as client:
            r = await client.get(url, headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"})
    except httpx.HTTPError:
        return None
    if r.status_code != 200 or len(r.content) > MAX_HTTP_BODY:
        return None
    try:
        data = r.json()
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    for candidate in (field, "email", "login", "preferred_username", "name", "sub"):
        val = _extract_path(data, candidate)
        if isinstance(val, str) and val.strip():
            return val.strip()[:256]
    return None


async def _fetch_integration_spec(url: str) -> tuple[dict[str, Any] | str | None, str | None]:
    """Fetch a bounded API descriptor (OpenAPI/JSON object or text/markdown) from ``url``.
    Never sends credentials or follows redirects."""
    headers = {"Accept": "application/json, application/yaml, text/markdown, text/plain;q=0.9"}
    chunks: list[bytes] = []
    total = 0
    try:
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT, follow_redirects=False, **client_options(url)) as client:
            async with client.stream("GET", url, headers=headers) as r:
                if r.status_code != 200:
                    return None, f"spec URL returned HTTP {r.status_code}"
                async for chunk in r.aiter_bytes():
                    total += len(chunk)
                    if total > MAX_SPEC_BYTES:
                        return None, f"spec URL returned more than {MAX_SPEC_BYTES} bytes"
                    chunks.append(chunk)
    except httpx.HTTPError as e:
        return None, f"could not reach spec URL ({type(e).__name__})"
    text = b"".join(chunks).decode("utf-8", errors="replace").strip()
    if not text:
        return None, "spec URL returned an empty response"
    try:
        parsed = json.loads(text)
    except ValueError:
        return text, None
    if isinstance(parsed, dict):
        return parsed, None
    return text, None


async def fetch_manifest_url(url: str) -> dict[str, Any]:
    """Fetch and validate an integration plugin manifest JSON from an http(s) URL.
    Never sends credentials or follows redirects."""
    clean_url = check_url(url, "Manifest URL", required=True)
    headers = {"Accept": "application/json, text/plain;q=0.5"}
    chunks: list[bytes] = []
    total = 0
    try:
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT, follow_redirects=False, **client_options(clean_url)) as client:
            async with client.stream("GET", clean_url, headers=headers) as r:
                if 300 <= r.status_code < 400:
                    raise ValueError(
                        f"Manifest URL redirected (HTTP {r.status_code}); redirects are not followed — use the direct raw JSON URL."
                    )
                if r.status_code != 200:
                    raise ValueError(f"Manifest URL returned HTTP {r.status_code}.")
                async for chunk in r.aiter_bytes():
                    total += len(chunk)
                    if total > MAX_MANIFEST_BYTES:
                        raise ValueError(f"Manifest URL returned more than {MAX_MANIFEST_BYTES} bytes.")
                    chunks.append(chunk)
    except httpx.HTTPError as e:
        raise ValueError(f"Could not reach manifest URL: {type(e).__name__}.{proxy_hint(clean_url, e)}") from None
    text = b"".join(chunks).decode("utf-8", errors="replace").strip()
    if not text:
        raise ValueError("Manifest URL returned an empty response.")
    try:
        raw = json.loads(text)
    except ValueError as e:
        raise ValueError(f"Manifest URL did not return valid JSON: {e}.") from None
    return validate_manifest(raw, source=clean_url)


async def register_oauth_client(
    registration_url: str,
    *,
    redirect_uri: str,
    client_name: str,
    scopes: str = "",
    token_auth_method: str = "none",
) -> tuple[str, str | None, str | None]:
    """Register an OAuth 2.0/2.1 client via RFC 7591 Dynamic Client Registration.

    Returns ``(client_id, client_secret, exuvia_token_auth_method)``.
    """
    clean_url = check_url(registration_url, "Registration URL", required=True)
    body: dict[str, Any] = {
        "redirect_uris": [redirect_uri],
        "token_endpoint_auth_method": token_auth_method,
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "client_name": client_name[:MAX_NAME],
    }
    if scopes.strip():
        body["scope"] = scopes.strip()
    try:
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT, follow_redirects=False, **client_options(clean_url)) as client:
            r = await client.post(
                clean_url,
                json=body,
                headers={"Accept": "application/json", "Content-Type": "application/json"},
            )
    except httpx.HTTPError as e:
        raise ValueError(f"Could not reach OAuth registration endpoint: {type(e).__name__}.") from None
    if len(r.content) > MAX_HTTP_BODY:
        raise ValueError("OAuth registration endpoint returned an oversized response.")
    if r.status_code not in (200, 201):
        detail = ""
        try:
            err_body = r.json()
            if isinstance(err_body, dict):
                detail = str(
                    err_body.get("error_description") or err_body.get("error") or err_body.get("message") or ""
                )[:160]
        except ValueError:
            detail = r.text[:160]
        raise ValueError(f"OAuth client registration failed (HTTP {r.status_code}{': ' + detail if detail else ''}).")
    try:
        payload = r.json()
    except ValueError:
        raise ValueError("OAuth registration endpoint did not return JSON.") from None
    if not isinstance(payload, dict):
        raise ValueError("OAuth registration endpoint returned a non-object JSON payload.")
    client_id = str(payload.get("client_id") or "").strip()
    if not client_id or len(client_id) > 512:
        raise ValueError("OAuth registration response did not include a valid client_id.")
    raw_secret = payload.get("client_secret")
    client_secret = raw_secret.strip() if isinstance(raw_secret, str) and raw_secret.strip() else None
    raw_method = str(payload.get("token_endpoint_auth_method") or "").strip().lower()
    mapped_method: str | None = None
    if raw_method == "client_secret_basic":
        mapped_method = "basic"
    elif raw_method in ("client_secret_post", "none"):
        mapped_method = "post"
    return client_id, client_secret, mapped_method

