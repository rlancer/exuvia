"""What a hub's admin page shows about how the server is set up.

Most of exuvia is set by environment variables when the server starts
(README, "Configuration"), so this is a report, not a form: each setting's
name, the variable that sets it, its value as the server sees it, and whether
it was set or is the default. Changing one means changing the variable and
restarting.

Nothing secret leaves here: a token, key, password or webhook URL shows only
as set or not set, and a URL loses its user name, password, query and
fragment, which is where credentials hide (``postgresql://user:pw@host/db``,
``https://hooks.example/...?token=``).
"""

from __future__ import annotations

import json
import os
from typing import Any
from urllib.parse import urlsplit, urlunsplit


def shown_url(url: str) -> str:
    """A URL without the parts credentials go in: user, password, query, fragment."""
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return "(not a URL)"
    if not parts.scheme:
        return "(not a URL)"
    host = parts.hostname or ""
    try:
        port = parts.port
    except ValueError:  # what is after the last ":" may be part of a password
        return "(not a URL)"
    if port:
        host = f"{host}:{port}"
    return urlunsplit((parts.scheme, host, parts.path, "", ""))


def _env(name: str) -> str:
    return os.environ.get(name, "").strip()


def _item(label: str, env: str | None, value: str, *, is_set: bool | None = None, note: str = "") -> dict[str, Any]:
    """One row. ``is_set``: the variable was given (default: it is non-empty)."""
    return {
        "label": label, "env": env, "value": value,
        "set": bool(_env(env)) if is_set is None and env else bool(is_set),
        **({"note": note} if note else {}),
    }


def _secret(label: str, env: str, note: str = "") -> dict[str, Any]:
    given = bool(_env(env)) or bool(_env(f"{env}_FILE"))
    return _item(label, env, "set" if given else "not set", is_set=given, note=note)


def _url(label: str, env: str, default: str, note: str = "") -> dict[str, Any]:
    v = _env(env)
    return _item(label, env, shown_url(v) if v else default, note=note)


def _smtp_relay() -> dict[str, Any]:
    """The relay's address, from EXUVIA_SMTP_URL or the file its _FILE names."""
    from .mail import check_url, setting

    note = "Sharing, access requests, failed runs and what nodes send are emailed through it."
    try:
        url = setting("EXUVIA_SMTP_URL")
        if url:
            check_url(url)  # what shown_url would keep of a bad one can be part of its password
    except ValueError as e:  # names the setting or the file, never what is in them
        return _item("Email relay", "EXUVIA_SMTP_URL", f"off: {e}", is_set=True, note=note)
    return _item("Email relay", "EXUVIA_SMTP_URL", shown_url(url) if url else "off: no email is sent",
                 is_set=bool(url), note=note)


def _smtp_login() -> dict[str, Any]:
    """Where the relay login comes from, without the user name or password."""
    from .mail import setting

    try:
        url = setting("EXUVIA_SMTP_URL") or ""
        separate = bool(setting("EXUVIA_SMTP_USERNAME"))
    except ValueError as e:
        return _item("Email login", "EXUVIA_SMTP_USERNAME", f"not used: {e}", is_set=True)
    try:
        in_url = bool(urlsplit(url).username)
    except ValueError:
        in_url = False
    value = ("EXUVIA_SMTP_USERNAME and EXUVIA_SMTP_PASSWORD" if separate
             else "the relay URL" if in_url else "none: the relay takes mail without one")
    return _item("Email login", "EXUVIA_SMTP_USERNAME", value, is_set=separate,
                 note="Set the user name and password in the URL, or in these two settings (each also as _FILE).")


def _listed(env: str, none: str) -> str:
    """A comma-separated setting, spaced."""
    return ", ".join(p.strip() for p in _env(env).split(",") if p.strip()) or none


def _sign_in(auth_method: str) -> list[dict[str, Any]]:
    from .auth import DEFAULT_EMAIL_HEADER, DEFAULT_USER_HEADER, distinct_headers
    from .sharing import new_project_general
    from .users import pinned_admins

    how = {"headers": "a sign-in proxy names each person", "oidc": "exuvia signs them in through an OIDC provider",
           "token": "the shared API token", "none": "nobody signs in"}
    admins = sorted(pinned_admins())
    oidc = [
        _url("OIDC provider", "EXUVIA_OIDC_ISSUER", "not set", "The issuer exuvia signs people in through."),
        _item("OIDC client", "EXUVIA_OIDC_CLIENT_ID", _env("EXUVIA_OIDC_CLIENT_ID") or "not set"),
        _secret("OIDC client secret", "EXUVIA_OIDC_CLIENT_SECRET", "Without one, a public client with PKCE."),
        _item("OIDC scopes", "EXUVIA_OIDC_SCOPES", " ".join(_env("EXUVIA_OIDC_SCOPES").replace(",", " ").split())
              or "openid profile email"),
        _item("User name from", "EXUVIA_OIDC_USERNAME_CLAIM", _env("EXUVIA_OIDC_USERNAME_CLAIM") or "preferred_username",
              note="The claim records and the account menu show people by."),
        _item("Verified email required", "EXUVIA_OIDC_REQUIRE_VERIFIED_EMAIL",
              "yes" if _env("EXUVIA_OIDC_REQUIRE_VERIFIED_EMAIL").lower() in ("on", "true", "1", "yes") else "no",
              note="An email the provider has not verified is never stored or mailed either way."),
        _item("Email domains let in", "EXUVIA_OIDC_ALLOWED_DOMAINS", _listed("EXUVIA_OIDC_ALLOWED_DOMAINS", "any"),
              note="Judged by the verified email, at each sign-in."),
        _item("Groups let in", "EXUVIA_OIDC_ALLOWED_GROUPS", _listed("EXUVIA_OIDC_ALLOWED_GROUPS", "any")),
        _item("Admin groups", "EXUVIA_OIDC_ADMIN_GROUPS", _listed("EXUVIA_OIDC_ADMIN_GROUPS", "none"),
              note="With any, each sign-in sets who is an admin, over what the Users section says."),
        _item("Groups from", "EXUVIA_OIDC_GROUPS_CLAIM", _env("EXUVIA_OIDC_GROUPS_CLAIM") or "groups"),
        _item("Sessions last", "EXUVIA_OIDC_SESSION_HOURS", f"{_env('EXUVIA_OIDC_SESSION_HOURS') or '12'} hours"),
    ] if auth_method == "oidc" else []
    return [
        _item("How people get in", "EXUVIA_AUTH", how.get(auth_method, auth_method), is_set=bool(_env("EXUVIA_AUTH"))),
        *oidc,
        _secret("API token", "EXUVIA_API_TOKEN", "Scripts and agents send it as a bearer token."),
        _item("Admins always", "EXUVIA_ADMINS", ", ".join(admins) if admins else "nobody named",
              note="Always admins, and nobody can demote or disable them here."),
        _item("Identity headers", "EXUVIA_AUTH_USER_HEADER",
              " / ".join(distinct_headers(_env("EXUVIA_AUTH_USER_HEADER") or DEFAULT_USER_HEADER,
                                          _env("EXUVIA_AUTH_EMAIL_HEADER") or DEFAULT_EMAIL_HEADER))),
        _item("Proxies trusted for them", "EXUVIA_AUTH_TRUSTED_PROXIES", _env("EXUVIA_AUTH_TRUSTED_PROXIES") or "any peer"),
        _item("Browsers get the token", "EXUVIA_BROWSER_AUTH",
              "on every page load" if _env("EXUVIA_BROWSER_AUTH").lower() == "open" else "after entering it once"),
        _item("New projects' general access", "EXUVIA_DEFAULT_ACCESS", new_project_general(True),
              note="What everyone signed in gets on a new project its creator leaves at the default."),
    ]


def _names(env: str) -> list[str]:
    """The names in a setting that is a JSON object (checked when the hub started)."""
    try:
        return sorted(json.loads(_env(env) or "{}"))
    except ValueError:
        return []


def _runs() -> list[dict[str, Any]]:
    from . import credfiles, isolation, limits
    from .workspace import scheduler_mode

    executor = _env("EXUVIA_EXECUTOR_URL")
    pools, files = _names(isolation.POOLS_ENV), _names(credfiles.ENV)
    render_source = _env("EXUVIA_RENDER_SOURCE_URL")
    public_url = _env("EXUVIA_PUBLIC_URL")
    return [
        _item("Schedules", "EXUVIA_SCHEDULER",
              "advance here" if scheduler_mode() == "internal" else "advance only when POST /api/schedule/tick is called"),
        _item("Where nodes run", "EXUVIA_EXECUTOR_URL", shown_url(executor) if executor else "in their pools only" if pools else "on this server"),
        _item("Isolated worker pools", isolation.POOLS_ENV, ", ".join(pools) if pools else "none",
              is_set=bool(pools), note="Workers set aside for the projects an admin assigns to them (Isolation)."),
        _item("Database credential files", credfiles.ENV, ", ".join(files) if files else "none",
              is_set=bool(files), note="The names a database connection can be bound to (Databases)."),
        _item("Node runs at once", "EXUVIA_MAX_PARALLEL", _env("EXUVIA_MAX_PARALLEL") or "4"),
        _item("Warm runners on a hub", "EXUVIA_HUB_WARM_RUNNERS",
              _env("EXUVIA_HUB_WARM_RUNNERS") or _env("EXUVIA_MAX_PARALLEL") or "4",
              note="Shared by all the hub's projects. A run with none warm starts one, which takes about a second longer."),
        _item("Run timeout", "EXUVIA_RUN_TIMEOUT", f"{_env('EXUVIA_RUN_TIMEOUT') or '1800'} s"),
        _item("Memory limit of a run", "EXUVIA_RUN_MEMORY_MB",
              f"{limits.RUN_MEMORY_MB} MB" if limits.RUN_MEMORY_MB else "none",
              note="Counts every process the run started. Past it the run is stopped and fails; a node sets its own with memory_mb."),
        _item("CPU time limit of a run", "EXUVIA_RUN_CPU_SECONDS",
              f"{limits.RUN_CPU_SECONDS:g} s" if limits.RUN_CPU_SECONDS else "none",
              note="Added up over every core and process of the run; a node sets its own with cpu_seconds."),
        _item("DuckDB memory limit", "EXUVIA_DUCKDB_MEMORY_LIMIT",
              _env("EXUVIA_DUCKDB_MEMORY_LIMIT") or "DuckDB default",
              note="Per DuckDB connection (node runs, key/partition commits, and queries); runs and commits spill to a temporary directory past this."),
        _item("Largest bundle for a remote executor", "EXUVIA_BUNDLE_MAX_MB", f"{_env('EXUVIA_BUNDLE_MAX_MB') or '50'} MB"),
        _secret("Failed runs reported to", "EXUVIA_FAILURE_WEBHOOK", "Projects with their own webhook use theirs."),
        _item("Failed runs emailed to", "EXUVIA_FAILURE_EMAIL", _env("EXUVIA_FAILURE_EMAIL") or "nobody",
              note="Projects with their own failure_email use theirs."),
        _item("Failures reported", "EXUVIA_FAILURE_TRIGGERS", _env("EXUVIA_FAILURE_TRIGGERS") or "schedule, cascade"),
        _smtp_relay(),
        _smtp_login(),
        _item("Email from", "EXUVIA_MAIL_FROM", _env("EXUVIA_MAIL_FROM") or "not set",
              note="Needed with the relay: without it no email is sent."),
        _item("Nodes may email", "EXUVIA_MAIL_DOMAINS", _env("EXUVIA_MAIL_DOMAINS") or "any address",
              note="The domains exuvia.email and a project's failure_email may send to."),
        _url("Browser for view pictures", "EXUVIA_RENDER_URL", "off: emails link to views without a picture",
             "Headless Chrome (CDP) that draws view and chart pictures for emails and screenshot_view."),
        _item("Address the browser opens", "EXUVIA_RENDER_SOURCE_URL",
              shown_url(render_source) if render_source else shown_url(public_url) if public_url else "not set",
              note="Where the browser reaches this server (defaults to EXUVIA_PUBLIC_URL)."),
        _url("This server's address", "EXUVIA_PUBLIC_URL", "not set", "For links in failure reports, emails and what MCP tells agents."),
        _item("Views as apps at", "EXUVIA_APPS_DOMAIN",
              f"<name>.{_env('EXUVIA_APPS_DOMAIN').removeprefix('*.')}" if _env("EXUVIA_APPS_DOMAIN") else "the hub's own address only",
              note="Owners name a view's address in the Share dialog."),
    ]


def _storage() -> list[dict[str, Any]]:
    from .audit import audit_days, audit_stdout
    from .db import database_url

    db = database_url()
    if not db:
        where = "a SQLite file in each project"
    elif db.startswith("sqlite"):
        where = f"SQLite at {db.split(':///', 1)[-1]}"
    else:
        parts = urlsplit(db)
        where = f"{parts.scheme.split('+')[0]} on {parts.hostname or '?'}{parts.path}"
    store = _env("EXUVIA_ARTIFACT_STORE")
    bucket: list[dict[str, Any]] = [_url("Bucket endpoint", "EXUVIA_S3_ENDPOINT", "AWS")]
    if store:
        from .artifacts import storage_uri_visibility

        bucket.append(_bucket_credentials())
        try:
            vis = storage_uri_visibility()
        except ValueError as e:
            vis = f"misconfigured: {e}"
        bucket.append(_item(
            "Storage page S3 URIs", "EXUVIA_STORAGE_SHOW_URIS", vis,
            note="Who sees copyable S3 prefixes and object URIs on a project's Storage page (project, admin or off).",
        ))
    return [
        _item("Run history, schedules and chats", "EXUVIA_DB", where),
        _item("Its scope prefix", "EXUVIA_DB_SCOPE", _env("EXUVIA_DB_SCOPE") or "none"),
        _item("Node outputs", "EXUVIA_ARTIFACT_STORE", shown_url(store) if store else "on this server's disk"),
        *bucket,
        _item("Secrets key", "EXUVIA_SECRETS_KEY",
              "the server's key" if _env("EXUVIA_SECRETS_KEY") or _env("EXUVIA_SECRETS_KEY_FILE") else "a key per project",
              is_set=bool(_env("EXUVIA_SECRETS_KEY") or _env("EXUVIA_SECRETS_KEY_FILE")),
              note="What encrypts the projects', groups' and hub's secrets."),
        _item("Audit log kept", "EXUVIA_AUDIT_DAYS", f"{audit_days():g} days" if audit_days() else "for good"),
        _item("Audit log printed too", "EXUVIA_AUDIT_STDOUT", "yes" if audit_stdout() else "no",
              note="A line of JSON per entry on standard output, for a log collector."),
    ]


# botocore's names for where it found credentials (Credentials.method).
_CREDENTIAL_SOURCES = {
    "env": "environment variables (AWS_ACCESS_KEY_ID)",
    "shared-credentials-file": "the shared credentials file",
    "config-file": "the AWS config file",
    "custom-process": "a profile's credential_process",
    "sso": "AWS IAM Identity Center (SSO)",
    "assume-role": "a profile's assumed role",
    "assume-role-with-web-identity": "web identity (AWS_ROLE_ARN, AWS_WEB_IDENTITY_TOKEN_FILE)",
    "container-role": "the ECS / EKS Pod Identity container endpoint",
    "iam-role": "EC2 instance metadata (the instance profile)",
    "static": "keys the host gave",
}


def _bucket_credentials() -> dict[str, Any]:
    """Where the bucket's credentials come from, as botocore found them:
    never the keys. Looks for them now if nothing has needed them yet."""
    from .artifacts import ArtifactStoreError, artifact_store

    try:
        store = artifact_store()
        method = store.credentials.method if store is not None else ""
    except (ArtifactStoreError, ValueError) as e:
        return _item("Bucket credentials", None, f"none: {e}", is_set=False)
    if method == "proxy":
        return _item(
            "Bucket credentials", "EXUVIA_S3_SIGNING", "none in this server: the signing proxy at EXUVIA_S3_ENDPOINT "
            "holds them and signs each request", is_set=True,
        )
    return _item(
        "Bucket credentials", None, _CREDENTIAL_SOURCES.get(method, method), is_set=True,
        note="Found by botocore's standard chain; temporary ones are refreshed before they expire. "
        "Node code never gets these variables (README, \"Storage\").",
    )


def _agent(auth_method: str) -> list[dict[str, Any]]:
    from . import agent_mcp
    from .llm import resolve_endpoint
    from .packages import agent_mode

    try:
        endpoint = resolve_endpoint()
        model = f"{endpoint.provider} · {endpoint.model}" if endpoint else "off: no provider key is set"
    except ValueError as e:
        model = f"misconfigured: {e}"
    return [
        _item("Model", "EXUVIA_PROVIDER", model, is_set=bool(_env("EXUVIA_PROVIDER") or _env("EXUVIA_MODEL"))),
        _item("Effort (Claude)", "EXUVIA_EFFORT", _env("EXUVIA_EFFORT") or "medium"),
        _url("Base URL", "EXUVIA_BASE_URL", "the provider's own"),
        _item("Outside MCP servers", "EXUVIA_AGENT_MCP", "on" if agent_mcp.enabled() else "off"),
        _item("MCP servers on private addresses", "EXUVIA_AGENT_MCP_PRIVATE",
              "allowed" if agent_mcp.private_allowed(auth_method) else "refused"),
        _item("Packages the agent asks for", "EXUVIA_AGENT_PACKAGES",
              {"ask": "wait for a person to approve", "install": "installed", "off": "refused"}.get(agent_mode(), agent_mode())),
    ]


def _packages() -> list[dict[str, Any]]:
    proxy = _env("HTTPS_PROXY") or _env("https_proxy")
    return [
        _url("Package index", "UV_INDEX", "PyPI"),
        _item("Installs at once", "EXUVIA_PACKAGES_CONCURRENCY", _env("EXUVIA_PACKAGES_CONCURRENCY") or "2"),
        _item("Install timeout", "EXUVIA_PACKAGES_TIMEOUT", f"{_env('EXUVIA_PACKAGES_TIMEOUT') or '900'} s"),
        _url("npm packages for views from", "EXUVIA_NPM_CDN", "https://esm.sh"),
        _item("Outbound proxy", "HTTPS_PROXY", shown_url(proxy) if proxy else "none: direct", is_set=bool(proxy)),
        _item("Reached without it", "NO_PROXY", _env("NO_PROXY") or _env("no_proxy") or "—"),
    ]


def _hosting() -> list[dict[str, Any]]:
    from . import hosting, integrations, transfer

    home = hosting.home()
    acts = hosting.actions()
    acct_links = hosting.account_links()
    brand = hosting.brand()
    nav = hosting.nav_items()
    adm_links = hosting.admin_links()
    host_cfg_parts = [
        *(["brand: " + brand.name] if brand and brand.name else []),
        *(["nav: " + ", ".join(n.label for n in nav)] if nav else []),
        *(["admin: " + ", ".join(a.label for a in adm_links)] if adm_links else []),
    ]
    host_integs = list(integrations.env_integrations().values())
    host_plugins = integrations.env_plugins()
    return [
        _item("Sharing", "EXUVIA_SHARING", "on" if hosting.sharing_enabled() else "off: every project is everyone's",
              note="Off for a hub of one person's projects, with nobody to share with."),
        _item("Agent tokens and data keys", "EXUVIA_TOKENS", "on" if hosting.tokens_enabled() else "off"),
        _item("New projects' ids", "EXUVIA_PROJECT_IDS", "generated" if hosting.generated_ids() else "chosen by whoever creates one"),
        _item("Largest code export to import", transfer.CODE_MAX_MB_ENV, f"{transfer.max_bytes('code') // (1 << 20)} MB"),
        _item("Largest full export to import", transfer.FULL_MAX_MB_ENV, f"{transfer.max_bytes('full') // (1 << 20)} MB",
              note="Full exports carry outputs; only an admin imports one."),
        _item("Export links on private addresses", transfer.PRIVATE_ENV,
              "allowed" if transfer.private_allowed("") else "refused when people sign in"),
        _item("Host shell config", hosting.HOST_CONFIG_ENV, "; ".join(host_cfg_parts) if host_cfg_parts else "none",
              note="Optional schema_version 1 JSON (inline or file path) configuring hub branding, pinned nav items, and admin links."),
        _item("Link back to the host app", "EXUVIA_HOME_URL", f"{home.label}: {shown_url(home.url)}" if home else "none"),
        _item("Host actions", "EXUVIA_ACTIONS", ", ".join(a.label for a in acts) if acts else "none",
              note="Links the host app adds to each project's top bar."),
        _item("Account menu links", "EXUVIA_ACCOUNT_LINKS", ", ".join(a.label for a in acct_links) if acct_links else "none",
              note="Links the host app adds to the signed-in person's profile menu."),
        _item("Host integrations", integrations.ENV, ", ".join(f"{i['name']} ({i['id']})" for i in host_integs) if host_integs else "none",
              note="OAuth 2.0 integrations provided by the host for all projects."),
        _item("Host integration plugins", integrations.PLUGINS_ENV, ", ".join(f"{p['name']} ({p['id']})" for p in host_plugins) if host_plugins else "none",
              note="Installable plugin manifests provided or overridden by the host."),
        _item("External links from views", "EXUVIA_EXTERNAL_LINK_DOMAINS",
              _env("EXUVIA_EXTERNAL_LINK_DOMAINS") or "off: closed by default",
              note="Ceiling of HTTPS domains project owners may approve for clickable view links (opened in a new tab after confirmation). Accepts hosts, *.domain, or * (projects still list specific domains). Does not grant views fetch/network access or affect node egress."),
    ]


def _backup() -> list[dict[str, Any]]:
    from .backup import DEFAULT_DELAY_S, delay_s, managed_remote

    remote = managed_remote()
    return [
        _item("Repository", "EXUVIA_BACKUP_REMOTE", shown_url(remote) if remote else "set on the Backup to git panel",
              note="Set by the host: the panel cannot change it."),
        _secret("Token", "EXUVIA_BACKUP_TOKEN", "Used when the panel has no token of its own."),
        _item("Wait after a save", "EXUVIA_BACKUP_DELAY", f"{delay_s():g} s", is_set=delay_s() != DEFAULT_DELAY_S),
        _item("Local copy", "EXUVIA_BACKUP_WORK", os.environ.get("EXUVIA_BACKUP_WORK", "").strip() or ".exuvia/backup"),
    ]


def _s3_backup() -> list[dict[str, Any]]:
    from . import s3backup

    url, days = _env(s3backup.URL_ENV), s3backup.keep_days()
    return [
        _item("Bucket", s3backup.URL_ENV, shown_url(url) if url else "off",
              note="The whole hub, exported there on a schedule. Reached with the EXUVIA_S3_* settings and the AWS credentials botocore finds."),
        _item("Every", s3backup.HOURS_ENV, f"{s3backup.hours():g} h"),
        _item("Kept", s3backup.KEEP_ENV, f"the first one of each of {days} days" if days else "for good",
              note="Every backup of the last 24 hours is kept too."),
        _item("Storage class", s3backup.CLASS_ENV, s3backup.storage_class() or "the bucket's default",
              note="Of the backups kept for days. The others, deleted after 24 hours, are in the bucket's default class."),
    ]


def _mirrors() -> list[dict[str, Any]]:
    from .mirrors import MANAGE_URL_ENV, enabled, managed_remote

    remote = managed_remote()
    manage = os.environ.get(MANAGE_URL_ENV, "").strip()
    return [
        _item("People's own mirrors", "EXUVIA_MIRRORS", "on" if enabled() else "off",
              note="Each person mirrors the projects they can edit to a repository of their own."),
        _item("Repository", "EXUVIA_MIRROR_REMOTE", shown_url(remote) if remote else "each person's own",
              note="Set by the host: every mirror goes there, on the branch exuvia."),
        _item("Where to choose it", "EXUVIA_MIRROR_MANAGE_URL", shown_url(manage) if manage else "none"),
    ]


_UNSET = object()


def _shown_issuer(value: str) -> str:
    """Strip any URL credentials/query from an issuer that looks like a URL."""
    return shown_url(value) if "://" in value else value


def _key_source_label(source: str) -> tuple[str, bool]:
    from . import run_identity

    if source == run_identity.KEY_ENV:
        return f"from {run_identity.KEY_ENV}", True
    if source == run_identity.KEY_FILE_ENV:
        return f"from {run_identity.KEY_FILE_ENV}", True
    if source == "generated":
        return f"generated on disk (.exuvia/{run_identity.KEY_FILENAME})", False
    return source, True


def _run_identity(issuer: Any = _UNSET) -> list[dict[str, Any]]:
    from . import run_identity

    key_note = (
        f"ECDSA P-256 PEM private key via {run_identity.KEY_ENV} or {run_identity.KEY_FILE_ENV} "
        f"(generated in .exuvia/{run_identity.KEY_FILENAME} when unset). Private key material is never shown."
    )
    if issuer is not _UNSET and issuer is not None:
        audiences = issuer.audiences
        enabled = True
        eff_iss = _shown_issuer(issuer.issuer)
        ttl_text = f"{issuer.ttl} s"
        key_val, key_set = _key_source_label(getattr(issuer, "key_source", "configured"))
        kids = tuple(getattr(issuer, "key_ids", ()))
    else:
        try:
            env_auds = run_identity.configured_audiences() if issuer is _UNSET else ()
            aud_err: str | None = None
        except SystemExit as e:
            env_auds, aud_err = (), str(e)
        audiences = env_auds
        enabled = bool(audiences) and aud_err is None
        eff_iss = _shown_issuer(run_identity.configured_issuer())
        try:
            ttl_text = f"{run_identity.configured_ttl()} s"
        except SystemExit as e:
            ttl_text = f"misconfigured: {e}"
        try:
            key_source, kids = run_identity.public_key_ids_from_env()
            key_val, key_set = _key_source_label(key_source)
        except SystemExit as e:
            kids = ()
            key_val, key_set = f"misconfigured: {e}", True
        if aud_err:
            audiences = ()

    aud_value = (
        ", ".join(audiences)
        if enabled
        else (f"misconfigured: {aud_err}" if issuer is _UNSET and aud_err else "off: no run-identity assertions are issued")
    )
    aud_set = enabled if issuer is not _UNSET else bool(_env(run_identity.AUDIENCES_ENV))
    rows = [
        _item(
            "Run-identity assertions", None, "enabled" if enabled else "off", is_set=enabled,
            note="Short-lived ES256 JWTs for nodes calling verified external services via exuvia.identity_token(audience).",
        ),
        _item(
            "Audiences", run_identity.AUDIENCES_ENV, aud_value, is_set=aud_set,
            note="Comma-separated external service audiences this hub signs assertions for.",
        ),
        _item(
            "Issuer (iss)", run_identity.ISSUER_ENV, eff_iss, is_set=bool(_env(run_identity.ISSUER_ENV)),
            note="The iss claim in signed assertions (defaults to EXUVIA_PUBLIC_URL, or exuvia).",
        ),
        _item(
            "Assertion lifetime", run_identity.TTL_ENV, ttl_text, is_set=bool(_env(run_identity.TTL_ENV)),
            note=f"How long each per-attempt assertion stays valid ({run_identity.MIN_TTL} to {run_identity.MAX_TTL} s; default {run_identity.DEFAULT_TTL} s).",
        ),
        _item("Signing key", run_identity.KEY_ENV, key_val, is_set=key_set, note=key_note),
        _item(
            "JWKS endpoint", None, run_identity.JWKS_WELL_KNOWN_PATH if enabled else "off", is_set=enabled,
            note=f"Public JWK Set for offline verification (also {run_identity.JWKS_API_PATH}; online check at POST {run_identity.VERIFY_PATH}).",
        ),
    ]
    if enabled:
        if kids:
            kids_val = f"{kids[0]} (signing)" + (f", {', '.join(kids[1:])}" if len(kids) > 1 else "")
        else:
            kids_val = "generated at startup"
        rows.append(_item(
            "Active signing key IDs", None, kids_val, is_set=bool(kids),
            note="Public JWK kid values published in JWKS; the first signs new assertions and any others stay published for key rotation.",
        ))
    from . import delegation

    try:
        pol = delegation.output_policy()
        pol_val = "private: delegated outputs stay private to the authorizing user (and hub admins)" if pol == "private" else "off: advisory visibility warnings only"
    except SystemExit as e:
        pol = "misconfigured"
        pol_val = f"misconfigured: {e}"
    rows.append(_item(
        "Delegated output policy", delegation.OUTPUT_POLICY_ENV, pol_val,
        is_set=bool(_env(delegation.OUTPUT_POLICY_ENV)),
        note="Set to 'private' to require private projects for delegated schedules and enforce owner/admin access on saved outputs.",
    ))
    return rows


def settings(auth_method: str, *, run_identity_issuer: Any = _UNSET) -> list[dict[str, Any]]:
    """The server's setup, in groups of rows (see the module doc)."""
    return [
        {"title": "Sign-in", "items": _sign_in(auth_method)},
        {"title": "Run identity", "items": _run_identity(run_identity_issuer)},
        {"title": "Runs", "items": _runs()},
        {"title": "Storage", "items": _storage()},
        {"title": "The agent", "items": _agent(auth_method)},
        {"title": "Packages and network", "items": _packages()},
        {"title": "Hosting app", "items": _hosting()},
        {"title": "Backup to git", "items": _backup()},
        {"title": "Backup to a bucket", "items": _s3_backup()},
        {"title": "Code mirrors", "items": _mirrors()},
    ]
