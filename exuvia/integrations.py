"""Admin-configured external integrations for projects.

A hub admin defines integrations (OAuth 2.0 providers or custom JS login
flows) in the admin panel. Project editors see those integrations under
Project Settings → Integrations and click Connect to sign in on the provider's
web page; the returned token is stored encrypted per project (using the hub's
keyring) and exposed to the project's nodes as a secret in ``os.environ``
(automatically redacted from logs and errors, available to manual runs and
schedules alike).

Two modes are supported:

* ``oauth``: standard OAuth 2.0 Authorization Code flow with PKCE (S256),
  optional confidential ``client_secret`` (sealed at rest), server-side code
  exchange at ``/api/integrations/{id}/callback``, optional account-info lookup,
  and transparent server-side ``refresh_token`` renewal before node runs.
* ``custom``: an admin-provided async JavaScript snippet triggered in the
  browser when a user clicks Connect. The hub supplies a small SDK
  (``openPopup``, ``awaitCallback``, ``saveToken``, ``status``) and forwards
  query/hash parameters from ``/api/integrations/{id}/callback`` back to the
  opener window via same-origin ``postMessage``, so non-OAuth or bespoke web
  login flows work without hardcoding provider logic into exuvia.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
import threading
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote, urlencode, urlsplit

import httpx

from . import envvars
from .db import SCHEMA_LOCK_KEY, HubRecordStore

ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")
MODES = frozenset({"oauth", "custom"})
MAX_NAME = 80
MAX_DESCRIPTION = 400
MAX_SCRIPT = 64_000
MAX_URL = 2048
MAX_TOKEN = 16_384
MAX_EXTRA_ENV = 20
FLOW_TTL = 600.0
MAX_PENDING = 2000
REFRESH_SKEW = 60.0
HTTP_TIMEOUT = 15.0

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
    val = (mode or "").strip().lower()
    if val not in MODES:
        raise ValueError(f"Mode must be one of {', '.join(sorted(MODES))}, not {mode!r}.")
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


def validate_config(mode: str, raw: dict[str, Any] | None) -> dict[str, Any]:
    cfg = dict(raw or {})
    if mode == "oauth":
        authorize_url = check_url(str(cfg.get("authorize_url") or ""), "Authorize URL", required=True)
        token_url = check_url(str(cfg.get("token_url") or ""), "Token URL", required=True)
        client_id = str(cfg.get("client_id") or "").strip()
        if not client_id or len(client_id) > 512:
            raise ValueError("Client ID is required for OAuth integrations.")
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
        return {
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
    # custom mode
    script = str(cfg.get("script") or "").strip()
    if not script:
        raise ValueError("Custom integration JavaScript code is required.")
    if len(script) > MAX_SCRIPT:
        raise ValueError(f"Custom integration script exceeds {MAX_SCRIPT} characters.")
    return {"script": script}


def check_extra_env(extra: dict[str, Any] | None) -> dict[str, str]:
    if not extra:
        return {}
    if not isinstance(extra, dict):
        raise ValueError("extra_env must be an object mapping env var names to values.")
    if len(extra) > MAX_EXTRA_ENV:
        raise ValueError(f"At most {MAX_EXTRA_ENV} extra environment variables are allowed.")
    out: dict[str, str] = {}
    for k, v in extra.items():
        name = envvars.check_name(str(k))
        val = envvars.normalize(envvars.check_value(str(v)))
        out[name] = val
    return out


def _b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _pkce_challenge(verifier: str) -> str:
    return _b64u(hashlib.sha256(verifier.encode("ascii")).digest())


def _extract_path(obj: Any, path: str) -> Any:
    cur = obj
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return None
    return cur


@dataclass
class _PendingFlow:
    state: str
    integration: str
    project: str
    mode: str
    user_id: str | None
    origin: str
    redirect_uri: str
    verifier: str
    expires_at: float


class IntegrationStore(HubRecordStore):
    """Hub-level catalog of admin integrations and per-project encrypted tokens."""

    ARCHIVE_WHAT = "hub integrations"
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
    }
    INDEXES = (
        "create index if not exists project_integrations_project on project_integrations(scope, project)",
    )

    def __init__(self, db: Any, scope: str = "") -> None:
        super().__init__(db, scope=scope)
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
        self._flows_lock = threading.Lock()
        self._flows: dict[str, _PendingFlow] = {}
        self._refresh_locks_guard = threading.Lock()
        self._refresh_locks: dict[tuple[str, str], threading.Lock] = {}

    def _refresh_lock(self, project: str, iid: str) -> threading.Lock:
        key = (project, iid)
        with self._refresh_locks_guard:
            lock = self._refresh_locks.get(key)
            if lock is None:
                lock = threading.Lock()
                self._refresh_locks[key] = lock
            return lock

    # -- Admin catalog CRUD --------------------------------------------------
    def get(self, iid: str) -> dict[str, Any] | None:
        rows = self._q(
            "select id, name, description, mode, env_var, config, secret, created_at, updated_at, updated_by "
            "from hub_integrations where scope=? and id=?",
            (self.scope, iid),
        )
        if not rows:
            return None
        row = rows[0]
        row["config"] = json.loads(row["config"]) if isinstance(row["config"], str) else (row["config"] or {})
        return row

    def admin_list(self, origin: str = "") -> list[dict[str, Any]]:
        rows = self._q(
            "select id, name, description, mode, env_var, config, secret, created_at, updated_at, updated_by "
            "from hub_integrations where scope=? order by name, id",
            (self.scope,),
        )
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
        for r in rows:
            cfg = json.loads(r["config"]) if isinstance(r["config"], str) else (r["config"] or {})
            conns = counts.get(r["id"], [])
            out.append(
                {
                    "id": r["id"],
                    "name": r["name"],
                    "description": r["description"],
                    "mode": r["mode"],
                    "env_var": r["env_var"],
                    "config": cfg,
                    "has_client_secret": bool(r["secret"]),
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
        mode: str,
        env_var: str,
        config: dict[str, Any],
        client_secret: str | None,
        keyring: envvars.Keyring,
        by: str | None,
    ) -> None:
        iid = check_id(iid)
        name = check_name(name)
        desc = (description or "").strip()[:MAX_DESCRIPTION]
        mode = check_mode(mode)
        env_var = envvars.check_name(env_var)
        clean_cfg = validate_config(mode, config)
        sealed_secret: str | None = None
        if mode == "oauth" and client_secret and client_secret.strip():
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
        mode: str,
        env_var: str,
        config: dict[str, Any],
        client_secret: str | None,
        clear_client_secret: bool,
        keyring: envvars.Keyring,
        by: str | None,
    ) -> None:
        existing = self.get(iid)
        if existing is None:
            raise KeyError(f"No integration {iid!r}.")
        name = check_name(name)
        desc = (description or "").strip()[:MAX_DESCRIPTION]
        mode = check_mode(mode)
        env_var = envvars.check_name(env_var)
        clean_cfg = validate_config(mode, config)
        if mode != "oauth" or clear_client_secret:
            sealed_secret: str | None = None
        elif client_secret and client_secret.strip():
            sealed_secret = keyring.seal(envvars.normalize(envvars.check_value(client_secret.strip())))
        else:
            sealed_secret = existing["secret"]
        self._q(
            "update hub_integrations set name=?, description=?, mode=?, env_var=?, config=?, secret=?, "
            "updated_at=?, updated_by=? where scope=? and id=?",
            (name, desc, mode, env_var, json.dumps(clean_cfg), sealed_secret, time.time(), by, self.scope, iid),
        )

    def delete(self, iid: str) -> None:
        with self.db.transaction():
            self._q("delete from hub_integrations where scope=? and id=?", (self.scope, iid))
            self._q("delete from project_integrations where scope=? and integration=?", (self.scope, iid))

    # -- Project connections -------------------------------------------------
    def project_list(self, project: str, origin: str = "", *, now: float | None = None) -> list[dict[str, Any]]:
        rows = self._q(
            "select i.id, i.name, i.description, i.mode, i.env_var, i.config, "
            "p.account, p.expires_at, p.connected_at, p.connected_by, p.refresh_token, "
            "p.extra_env, p.refresh_error, p.refresh_failed_at "
            "from hub_integrations i "
            "left join project_integrations p on p.scope=i.scope and p.integration=i.id and p.project=? "
            "where i.scope=? order by i.name, i.id",
            (project, self.scope),
        )
        ts = time.time() if now is None else now
        out: list[dict[str, Any]] = []
        for r in rows:
            cfg = json.loads(r["config"]) if isinstance(r["config"], str) else (r["config"] or {})
            connected = r["connected_at"] is not None
            exp = r["expires_at"]
            has_refresh = bool(r["refresh_token"])
            refresh_error = r.get("refresh_error")
            refresh_failed_at = r.get("refresh_failed_at")
            expired = bool(connected and exp is not None and exp <= ts and (not has_refresh or refresh_error is not None))
            item: dict[str, Any] = {
                "id": r["id"],
                "name": r["name"],
                "description": r["description"],
                "mode": r["mode"],
                "env_var": r["env_var"],
                "callback_url": callback_url_for(origin, r["id"]) if origin else f"{CALLBACK_PREFIX}{r['id']}{CALLBACK_SUFFIX}",
                "connected": connected,
                "account": r["account"],
                "expires_at": exp,
                "expired": expired,
                "has_refresh_token": has_refresh,
                "refresh_error": refresh_error,
                "refresh_failed_at": refresh_failed_at,
                "needs_reconnect": bool(connected and (expired or refresh_error)),
                "connected_at": r["connected_at"],
                "connected_by": r["connected_by"],
            }
            if r["mode"] == "custom":
                item["script"] = cfg.get("script", "")
            out.append(item)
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
        extra_env: dict[str, Any] | None = None,
        meta: dict[str, Any] | None = None,
        by: str | None = None,
        now: float | None = None,
    ) -> None:
        tok = envvars.normalize(envvars.check_value(access_token))
        if not tok:
            raise ValueError("Token value cannot be empty.")
        if len(tok) > MAX_TOKEN:
            raise ValueError(f"Token exceeds {MAX_TOKEN} characters.")
        clean_extra = check_extra_env(extra_env)
        sealed_access = keyring.seal(tok)
        sealed_refresh = (
            keyring.seal(envvars.normalize(envvars.check_value(refresh_token)))
            if refresh_token and refresh_token.strip()
            else None
        )
        sealed_extra = keyring.seal(json.dumps(clean_extra)) if clean_extra else None
        acct = (account or "").strip()[:256] or None
        meta_json = json.dumps(meta) if meta else None
        ts = time.time() if now is None else now
        with self.db.transaction():
            if not self._q("select id from hub_integrations where scope=? and id=?", (self.scope, iid)):
                raise KeyError(f"No integration {iid!r}.")
            self._q(
                "insert into project_integrations "
                "(scope, integration, project, access_token, refresh_token, extra_env, expires_at, account, meta, "
                "connected_at, connected_by, refresh_error, refresh_failed_at) "
                "values (?,?,?,?,?,?,?,?,?,?,?,null,null) "
                "on conflict (scope, integration, project) do update set "
                "access_token=excluded.access_token, refresh_token=excluded.refresh_token, "
                "extra_env=excluded.extra_env, expires_at=excluded.expires_at, "
                "account=excluded.account, meta=excluded.meta, "
                "connected_at=excluded.connected_at, connected_by=excluded.connected_by, "
                "refresh_error=null, refresh_failed_at=null",
                (self.scope, iid, project, sealed_access, sealed_refresh, sealed_extra, expires_at, acct, meta_json, ts, by),
            )

    def disconnect(self, iid: str, project: str) -> None:
        self._q(
            "delete from project_integrations where scope=? and integration=? and project=?",
            (self.scope, iid, project),
        )

    def forget_project(self, project: str) -> None:
        self._q("delete from project_integrations where scope=? and project=?", (self.scope, project))

    # -- Runtime env injection & OAuth token refresh -------------------------
    def secrets(self, project: str, keyring: envvars.Keyring, *, now: float | None = None) -> list[dict[str, Any]]:
        rows = self._q(
            "select i.id, i.name as integration_name, i.env_var, p.access_token, p.extra_env, "
            "p.expires_at, p.refresh_token, p.connected_at, p.connected_by, p.refresh_error "
            "from project_integrations p "
            "join hub_integrations i on i.scope=p.scope and i.id=p.integration "
            "where p.scope=? and p.project=? order by i.env_var",
            (self.scope, project),
        )
        ts = time.time() if now is None else now
        out: list[dict[str, Any]] = []
        for r in rows:
            exp = r["expires_at"]
            is_expired = exp is not None and exp <= ts
            if is_expired:
                if r.get("refresh_error"):
                    problem = (
                        f"integration {r['integration_name']!r} credential has expired and automatic refresh failed "
                        f"({r['refresh_error']}); reconnect it in Settings → Integrations"
                    )
                else:
                    problem = (
                        f"integration {r['integration_name']!r} credential has expired; "
                        "reconnect it in Settings → Integrations"
                    )
                out.append(
                    {
                        "name": r["env_var"],
                        "value": None,
                        "secret": True,
                        "readable": False,
                        "expired": True,
                        "source": "hub",
                        "restricted": True,
                        "integration": r["id"],
                        "updated_at": r["connected_at"],
                        "updated_by": r["connected_by"],
                        "problem": problem,
                    }
                )
                # Reserve every associated extra_env variable name without injecting expired values
                # so lower-priority group or hub variables cannot silently substitute another account.
                if r["extra_env"]:
                    try:
                        extra = json.loads(keyring.open(r["extra_env"]))
                    except (envvars.SecretsKeyError, ValueError):
                        extra = {}
                    if isinstance(extra, dict):
                        for k in extra:
                            out.append(
                                {
                                    "name": str(k),
                                    "value": None,
                                    "secret": True,
                                    "readable": False,
                                    "expired": True,
                                    "source": "hub",
                                    "restricted": True,
                                    "integration": r["id"],
                                    "updated_at": r["connected_at"],
                                    "updated_by": r["connected_by"],
                                    "problem": problem,
                                }
                            )
                continue

            entry: dict[str, Any] = {
                "name": r["env_var"],
                "secret": True,
                "readable": True,
                "source": "hub",
                "restricted": True,
                "integration": r["id"],
                "updated_at": r["connected_at"],
                "updated_by": r["connected_by"],
            }
            try:
                entry["value"] = keyring.open(r["access_token"])
            except envvars.SecretsKeyError as e:
                entry.update(value=None, readable=False, problem=str(e))
            out.append(entry)
            if r["extra_env"]:
                try:
                    extra = json.loads(keyring.open(r["extra_env"]))
                except (envvars.SecretsKeyError, ValueError):
                    extra = {}
                if isinstance(extra, dict):
                    for k, v in extra.items():
                        out.append(
                            {
                                "name": str(k),
                                "value": str(v),
                                "secret": True,
                                "readable": True,
                                "source": "hub",
                                "restricted": True,
                                "integration": r["id"],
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
        within ``REFRESH_SKEW`` seconds and has a ``refresh_token``."""
        rows = self._q(
            "select i.id, i.mode, i.config, i.secret, p.refresh_token, p.expires_at, p.account, p.extra_env, p.connected_by "
            "from project_integrations p "
            "join hub_integrations i on i.scope=p.scope and i.id=p.integration "
            "where p.scope=? and p.project=? and i.mode='oauth' and p.refresh_token is not null",
            (self.scope, project),
        )
        ts = time.time() if now is None else now
        for r in rows:
            exp = r["expires_at"]
            if exp is None or exp - ts > REFRESH_SKEW:
                continue
            iid = r["id"]
            with self._refresh_lock(project, iid):
                check_ts = time.time() if now is None else now
                # Re-check inside lock in case another concurrent run already refreshed it.
                cur_rows = self._q(
                    "select refresh_token, expires_at from project_integrations "
                    "where scope=? and integration=? and project=?",
                    (self.scope, iid, project),
                )
                if not cur_rows:
                    continue
                cur = cur_rows[0]
                if cur["expires_at"] is None or cur["expires_at"] - check_ts > REFRESH_SKEW or not cur["refresh_token"]:
                    continue
                try:
                    refresh_tok = keyring.open(cur["refresh_token"])
                except envvars.SecretsKeyError:
                    self._record_refresh_failure(iid, project, "stored refresh token could not be decrypted", check_ts)
                    continue
                cfg = json.loads(r["config"]) if isinstance(r["config"], str) else (r["config"] or {})
                client_secret: str | None = None
                if r["secret"]:
                    try:
                        client_secret = keyring.open(r["secret"])
                    except envvars.SecretsKeyError:
                        self._record_refresh_failure(iid, project, "integration client secret could not be decrypted", check_ts)
                        continue
                refreshed, fail_reason = _exchange_refresh_token_with_reason(cfg, client_secret, refresh_tok, now=now)
                if refreshed is None:
                    self._record_refresh_failure(iid, project, fail_reason or "OAuth token refresh failed", check_ts)
                    continue
                new_access, new_refresh, new_expires = refreshed
                sealed_access = keyring.seal(new_access)
                sealed_refresh = keyring.seal(new_refresh) if new_refresh else cur["refresh_token"]
                self._q(
                    "update project_integrations set access_token=?, refresh_token=?, expires_at=?, "
                    "connected_at=?, refresh_error=null, refresh_failed_at=null "
                    "where scope=? and integration=? and project=?",
                    (sealed_access, sealed_refresh, new_expires, check_ts, self.scope, iid, project),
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
            "select integration, project, access_token, refresh_token, extra_env from project_integrations where scope=?",
            (self.scope,),
        ):
            changed = False
            vals: dict[str, str | None] = {
                "access_token": r["access_token"],
                "refresh_token": r["refresh_token"],
                "extra_env": r["extra_env"],
            }
            for col in ("access_token", "refresh_token", "extra_env"):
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
                    "update project_integrations set access_token=?, refresh_token=?, extra_env=? "
                    "where scope=? and integration=? and project=?",
                    (vals["access_token"], vals["refresh_token"], vals["extra_env"], self.scope, r["integration"], r["project"]),
                )
        return stuck

    # -- Pending OAuth / custom flows ----------------------------------------
    def _prune_flows_locked(self) -> None:
        now = time.time()
        expired = [k for k, v in self._flows.items() if v.expires_at <= now]
        for k in expired:
            self._flows.pop(k, None)

    def start_flow(self, iid: str, project: str, origin: str, user_id: str | None) -> dict[str, Any]:
        integ = self.get(iid)
        if integ is None:
            raise KeyError(f"No integration {iid!r}.")
        state = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(48)
        redirect_uri = callback_url_for(origin, iid)
        flow = _PendingFlow(
            state=state,
            integration=iid,
            project=project,
            mode=integ["mode"],
            user_id=user_id,
            origin=origin.rstrip("/"),
            redirect_uri=redirect_uri,
            verifier=verifier,
            expires_at=time.time() + FLOW_TTL,
        )
        with self._flows_lock:
            self._prune_flows_locked()
            if len(self._flows) >= MAX_PENDING:
                raise RuntimeError("Too many sign-ins in progress; try again shortly.")
            self._flows[state] = flow

        cfg = integ["config"]
        if integ["mode"] == "oauth":
            params: dict[str, str] = {
                "response_type": "code",
                "client_id": cfg["client_id"],
                "redirect_uri": redirect_uri,
                "state": state,
            }
            if cfg.get("scopes"):
                params["scope"] = cfg["scopes"]
            if cfg.get("pkce", True):
                params["code_challenge"] = _pkce_challenge(verifier)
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

        return {
            "mode": "custom",
            "state": state,
            "callback_url": redirect_uri,
            "script": cfg.get("script", ""),
        }

    def peek_flow(self, iid: str, state: str) -> _PendingFlow | None:
        if not state:
            return None
        with self._flows_lock:
            self._prune_flows_locked()
            flow = self._flows.get(state)
            if flow is None or flow.integration != iid:
                return None
            return flow

    def pop_flow(self, iid: str, state: str) -> _PendingFlow | None:
        if not state:
            return None
        with self._flows_lock:
            self._prune_flows_locked()
            flow = self._flows.get(state)
            if flow is None or flow.integration != iid:
                return None
            return self._flows.pop(state, None)

    async def finish_oauth(
        self,
        iid: str,
        state: str,
        code: str | None,
        error: str | None,
        keyring: envvars.Keyring,
        user_id: str | None,
        by: str | None,
    ) -> dict[str, Any]:
        flow = self.pop_flow(iid, state)
        if flow is None or flow.mode != "oauth":
            return {"ok": False, "integration": iid, "error": "Sign-in expired or unknown state. Try connecting again."}
        if flow.user_id and user_id and not hmac.compare_digest(flow.user_id, user_id):
            return {"ok": False, "integration": iid, "project": flow.project, "error": "Sign-in was started by a different user."}
        if error:
            return {"ok": False, "integration": iid, "project": flow.project, "error": error}
        if not code:
            return {"ok": False, "integration": iid, "project": flow.project, "error": "Provider did not return an authorization code."}

        integ = self.get(iid)
        if integ is None or integ["mode"] != "oauth":
            return {"ok": False, "integration": iid, "project": flow.project, "error": "Integration no longer exists."}

        cfg = integ["config"]
        client_secret: str | None = None
        if integ["secret"]:
            try:
                client_secret = keyring.open(integ["secret"])
            except envvars.SecretsKeyError as e:
                return {"ok": False, "integration": iid, "project": flow.project, "error": f"Could not decrypt client secret: {e}"}

        try:
            tok_data = await _exchange_auth_code(cfg, client_secret, code, flow.redirect_uri, flow.verifier)
        except ValueError as e:
            return {"ok": False, "integration": iid, "project": flow.project, "error": str(e)}

        token_field = cfg.get("token_field") or "access_token"
        access_token = _extract_path(tok_data, token_field)
        if not isinstance(access_token, str) or not access_token.strip():
            return {
                "ok": False,
                "integration": iid,
                "project": flow.project,
                "error": f"Token response did not contain a string at {token_field!r}.",
            }
        refresh_token = tok_data.get("refresh_token") if isinstance(tok_data.get("refresh_token"), str) else None
        expires_at: float | None = None
        raw_exp = tok_data.get("expires_in")
        if isinstance(raw_exp, (int, float)) and raw_exp > 0:
            expires_at = time.time() + float(raw_exp)

        account: str | None = None
        if cfg.get("account_url"):
            account = await _fetch_account_label(cfg["account_url"], cfg.get("account_field") or "email", access_token)

        self.save_connection(
            iid,
            flow.project,
            keyring,
            access_token=access_token,
            refresh_token=refresh_token,
            expires_at=expires_at,
            account=account,
            meta={"scope": tok_data.get("scope")} if tok_data.get("scope") else None,
            by=by,
        )
        return {
            "ok": True,
            "integration": iid,
            "name": integ["name"],
            "project": flow.project,
            "account": account,
            "expires_at": expires_at,
        }


# -- Outbound OAuth HTTP helpers ---------------------------------------------
def _token_request_parts(
    cfg: dict[str, Any], client_secret: str | None, form: dict[str, str]
) -> tuple[dict[str, str], dict[str, str]]:
    headers = {"Accept": "application/json"}
    data = dict(form)
    data["client_id"] = cfg["client_id"]
    if client_secret:
        if cfg.get("token_auth_method", "basic") == "basic":
            pair = f"{quote(cfg['client_id'], safe='')}:{quote(client_secret, safe='')}"
            headers["Authorization"] = "Basic " + base64.b64encode(pair.encode()).decode("ascii")
        else:
            data["client_secret"] = client_secret
    return headers, data


def _client_opts(url: str) -> dict[str, Any]:
    from .nethttp import client_options

    return client_options(url)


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
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT, follow_redirects=False, **_client_opts(url)) as client:
            r = await client.post(url, data=data, headers=headers)
    except httpx.HTTPError as e:
        raise ValueError(f"Could not reach token endpoint: {type(e).__name__}") from None
    if r.status_code != 200:
        detail = ""
        try:
            body = r.json()
            if isinstance(body, dict):
                detail = str(body.get("error_description") or body.get("error") or body.get("detail") or "")[:160]
        except ValueError:
            detail = r.text[:160]
        raise ValueError(f"Token endpoint returned {r.status_code}{': ' + detail if detail else ''}")
    try:
        payload = r.json()
    except ValueError:
        raise ValueError("Token endpoint did not return JSON.") from None
    if not isinstance(payload, dict):
        raise ValueError("Token endpoint returned a non-object JSON payload.")
    return payload


def _exchange_refresh_token_with_reason(
    cfg: dict[str, Any], client_secret: str | None, refresh_token: str, *, now: float | None = None
) -> tuple[tuple[str, str | None, float | None] | None, str | None]:
    form = {"grant_type": "refresh_token", "refresh_token": refresh_token}
    headers, data = _token_request_parts(cfg, client_secret, form)
    url = cfg["token_url"]
    try:
        with httpx.Client(timeout=HTTP_TIMEOUT, follow_redirects=False, **_client_opts(url)) as client:
            r = client.post(url, data=data, headers=headers)
    except httpx.HTTPError as e:
        return None, f"could not reach token endpoint ({type(e).__name__})"
    if r.status_code != 200:
        err_code = ""
        try:
            body = r.json()
            if isinstance(body, dict) and isinstance(body.get("error"), str):
                err_code = body["error"].strip()[:64]
        except ValueError:
            pass
        return None, f"token endpoint returned HTTP {r.status_code}" + (f" ({err_code})" if err_code else "")
    try:
        payload = r.json()
    except ValueError:
        return None, "token endpoint did not return JSON"
    if not isinstance(payload, dict):
        return None, "token endpoint returned a non-object payload"
    token_field = cfg.get("token_field") or "access_token"
    access = _extract_path(payload, token_field)
    if not isinstance(access, str) or not access.strip():
        return None, f"token response missing {token_field!r}"
    new_refresh = payload.get("refresh_token") if isinstance(payload.get("refresh_token"), str) else None
    raw_exp = payload.get("expires_in")
    ts = time.time() if now is None else now
    new_exp = ts + float(raw_exp) if isinstance(raw_exp, (int, float)) and raw_exp > 0 else None
    return (access.strip(), new_refresh, new_exp), None


def _exchange_refresh_token(
    cfg: dict[str, Any], client_secret: str | None, refresh_token: str, *, now: float | None = None
) -> tuple[str, str | None, float | None] | None:
    res, _ = _exchange_refresh_token_with_reason(cfg, client_secret, refresh_token, now=now)
    return res


async def _fetch_account_label(url: str, field: str, access_token: str) -> str | None:
    try:
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT, follow_redirects=True, **_client_opts(url)) as client:
            r = await client.get(url, headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"})
    except httpx.HTTPError:
        return None
    if r.status_code != 200:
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
