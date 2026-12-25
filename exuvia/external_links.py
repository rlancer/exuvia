"""Approved external HTTPS citations from views (#738).

Views render inside a sandboxed iframe with no network access and no
``allow-popups``. To let a reader open a cited external HTTPS source in a new
tab (with ``noopener,noreferrer`` and zero credentials) after a deliberate
click and trusted host confirmation:

1. Hub policy (``EXUVIA_EXTERNAL_LINK_DOMAINS``) defaults to closed (empty).
   Operators can allow specific domains (``example.org,*.nih.gov``) or ``*``
   to let project owners choose public HTTPS domains.
2. Project policy (``external_links`` in ``exuvia.json``) ALSO defaults to
   closed (``{"domains": [], "allow_direct_urls": false}``). Only the project
   owner can edit it, and every configured domain must be permitted by the hub
   policy.
3. Citations prefer an output reference (``{node, column, url}`` or
   ``{node, url}``) verified server-side against a current output the view is
   allowed to read, so the iframe cannot synthesize arbitrary outbound URLs
   or append exfiltrated query parameters.
"""

from __future__ import annotations

import ipaddress
import os
import re
from typing import Any
from urllib.parse import urlsplit

ENV_EXTERNAL_LINK_DOMAINS = "EXUVIA_EXTERNAL_LINK_DOMAINS"

_DOMAIN_LABEL = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_CONTROL_OR_SPACE = re.compile(r"[\x00-\x20\x7f]")


def _valid_hostname(host: str) -> bool:
    if not host or len(host) > 253 or "." not in host:
        return False
    if host == "localhost" or host.endswith(".localhost") or host.endswith(".local"):
        return False
    try:
        ipaddress.ip_address(host.strip("[]"))
        return False  # Never allow raw IP literals as external citations
    except ValueError:
        pass
    labels = host.split(".")
    return all(bool(_DOMAIN_LABEL.match(lbl)) for lbl in labels)


def normalize_domain_pattern(raw: str, *, allow_wildcard_all: bool = False) -> str:
    """Validate and normalize one domain pattern: ``example.org``, ``*.nih.gov``,
    or (only for hub policy when ``allow_wildcard_all=True``) ``*``."""
    s = raw.strip().lower().rstrip(".")
    if not s:
        raise ValueError("domain pattern cannot be empty")
    if s == "*":
        if allow_wildcard_all:
            return "*"
        raise ValueError("project external_links.domains must name specific domains (e.g. 'example.org' or '*.nih.gov'), not '*'")
    if "://" in s or "/" in s or "?" in s or "#" in s or "@" in s or ":" in s:
        raise ValueError(f"domain pattern {raw!r} must be a hostname (e.g. 'example.org' or '*.nih.gov'), not a full URL")
    if s.startswith("*."):
        base = s[2:]
        if not _valid_hostname(base):
            raise ValueError(f"invalid wildcard domain {raw!r}")
        return f"*.{base}"
    if "*" in s:
        raise ValueError(f"invalid wildcard position in domain {raw!r}; only a leading '*.' is supported")
    if not _valid_hostname(s):
        raise ValueError(f"invalid domain {raw!r}")
    return s


def hub_allowed_domains() -> list[str]:
    """Parsed hub-level ``EXUVIA_EXTERNAL_LINK_DOMAINS`` patterns (empty = closed)."""
    raw = os.environ.get(ENV_EXTERNAL_LINK_DOMAINS, "").strip()
    if not raw:
        return []
    out: list[str] = []
    for part in re.split(r"[\s,]+", raw):
        if not part:
            continue
        try:
            norm = normalize_domain_pattern(part, allow_wildcard_all=True)
        except ValueError:
            continue
        if norm not in out:
            out.append(norm)
    return out


def host_matches(host: str, patterns: list[str]) -> bool:
    h = host.strip().lower().rstrip(".")
    if not _valid_hostname(h):
        return False
    for pat in patterns:
        if pat == "*":
            return True
        if pat.startswith("*."):
            suffix = pat[1:]  # '.example.org'
            if h.endswith(suffix) and len(h) > len(suffix):
                return True
        elif h == pat:
            return True
    return False


def pattern_allowed_by_hub(pattern: str, hub_patterns: list[str]) -> bool:
    """Whether a project domain pattern is completely within ``hub_patterns``."""
    if not hub_patterns:
        return False
    if "*" in hub_patterns:
        return True
    if pattern.startswith("*."):
        base = pattern[2:]
        for hp in hub_patterns:
            if hp == pattern:
                return True
            if hp.startswith("*.") and (base == hp[2:] or base.endswith(hp[1:])):
                return True
        return False
    return host_matches(pattern, hub_patterns)


def normalize_project_policy(raw: Any, *, check_hub: bool = False) -> dict[str, Any]:
    """Validate and normalize a project's ``external_links`` config."""
    if raw is None:
        return {"domains": [], "allow_direct_urls": False}
    if not isinstance(raw, dict):
        raise ValueError("external_links must be an object with 'domains'")
    raw_domains = raw.get("domains", [])
    if not isinstance(raw_domains, list) or not all(isinstance(d, str) for d in raw_domains):
        raise ValueError("external_links.domains must be a list of domain patterns")
    domains: list[str] = []
    for d in raw_domains:
        if not d.strip():
            continue
        norm = normalize_domain_pattern(d, allow_wildcard_all=False)
        if norm not in domains:
            domains.append(norm)
    allow_direct = bool(raw.get("allow_direct_urls", False))
    if check_hub and domains:
        hp = hub_allowed_domains()
        if not hp:
            raise ValueError(
                f"external links are disabled by hub policy ({ENV_EXTERNAL_LINK_DOMAINS} is not set)"
            )
        disallowed = [d for d in domains if not pattern_allowed_by_hub(d, hp)]
        if disallowed:
            raise ValueError(
                f"domain(s) {', '.join(disallowed)} are not permitted by hub policy ({', '.join(hp)})"
            )
    return {"domains": domains, "allow_direct_urls": allow_direct}


def project_policy(project: Any) -> dict[str, Any]:
    """Read a project's normalized ``external_links`` config (default closed)."""
    raw = project.config.get("external_links") if hasattr(project, "config") else None
    try:
        return normalize_project_policy(raw, check_hub=False)
    except ValueError:
        return {"domains": [], "allow_direct_urls": False}


def validate_https_url(raw_url: str) -> tuple[str, str, str]:
    """Strictly validate an external HTTPS URL.

    Returns ``(clean_url, origin, host)``. Raises ``ValueError`` on non-HTTPS,
    malformed URLs, control characters, embedded credentials, localhost, or IP
    literals."""
    if not isinstance(raw_url, str):
        raise ValueError("url must be a string")
    url = raw_url.strip()
    if not url or len(url) > 4096 or _CONTROL_OR_SPACE.search(url):
        raise ValueError("invalid external URL")
    parts = urlsplit(url)
    if parts.scheme.lower() != "https":
        raise ValueError("only https:// URLs are allowed for external citations")
    if parts.username is not None or parts.password is not None:
        raise ValueError("external citation URLs must not contain credentials")
    host = (parts.hostname or "").lower().rstrip(".")
    if not _valid_hostname(host):
        raise ValueError(f"invalid or disallowed host {host!r} in external URL")
    try:
        port = parts.port
    except ValueError as e:
        raise ValueError("invalid port in external URL") from e
    if port is not None and port != 443:
        raise ValueError("only standard HTTPS port 443 is allowed for external citations")
    origin = f"https://{host}"
    return url, origin, host


def _json_contains_url(obj: Any, target: str) -> bool:
    """Recursively check whether a JSON value contains the exact string ``target``."""
    if isinstance(obj, str):
        return obj == target
    if isinstance(obj, list):
        return any(_json_contains_url(v, target) for v in obj)
    if isinstance(obj, dict):
        return any(_json_contains_url(v, target) for v in obj.values())
    return False


def verify_output_contains_url(
    ws: Any,
    node: str,
    url: str,
    *,
    column: str | None = None,
    params: dict[str, Any] | None = None,
) -> bool:
    """Verify that exact ``url`` appears in ``node``'s current output."""
    resolved = ws.resolve_params(params)
    ls = ws._output_run(node, resolved, None)
    if ls is None:
        return False
    kind = ls.get("kind")
    if kind == "table" or ws.is_partitioned(ls):
        from . import outputs

        con = outputs.outputs_db(ws, resolved, only=[node], include_history=False)
        try:
            rel = con.sql(f'select * from "{node}" limit 0')
            cols = list(rel.columns)
            if column is not None:
                if column not in cols:
                    return False
                check_cols = [column]
            else:
                check_cols = cols
            for col in check_cols:
                qcol = col.replace('"', '""')
                row = con.execute(
                    f'select 1 from "{node}" where cast("{qcol}" as varchar) = ? limit 1',
                    [url],
                ).fetchone()
                if row is not None:
                    return True
            return False
        finally:
            con.close()
    if kind == "json":
        path = ws.artifact_path(ls)
        if not path:
            return False
        import json
        from pathlib import Path

        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        return _json_contains_url(data, url)
    return False


def check_external_link(
    ws: Any,
    view: str,
    raw_url: str,
    *,
    node: str | None = None,
    column: str | None = None,
    params: dict[str, Any] | None = None,
    approved_reads: frozenset[str] | None = None,
    resolved_policy: Any = None,
) -> dict[str, Any]:
    """Validate and authorize an external HTTPS citation from ``view``."""
    try:
        url, origin, host = validate_https_url(raw_url)
    except ValueError:
        return {
            "allowed": False,
            "url": raw_url,
            "origin": None,
            "host": None,
            "reason": "external citations must be valid https:// URLs on port 443 without credentials, localhost, or IP literals",
            "verified_from_output": False,
        }

    hub_domains = hub_allowed_domains()
    if not hub_domains:
        return {
            "allowed": False, "url": url, "origin": origin, "host": host,
            "reason": f"external links from views are disabled by hub policy ({ENV_EXTERNAL_LINK_DOMAINS} is not set on the server)",
            "verified_from_output": False,
        }
    if not host_matches(host, hub_domains):
        return {
            "allowed": False, "url": url, "origin": origin, "host": host,
            "reason": f"destination {host} is not allowed by hub external link policy",
            "verified_from_output": False,
        }

    proj_pol = project_policy(ws.project)
    proj_domains = proj_pol["domains"]
    if not proj_domains:
        return {
            "allowed": False, "url": url, "origin": origin, "host": host,
            "reason": "this project has not approved any external link domains in Settings -> External links",
            "verified_from_output": False,
        }
    if not host_matches(host, proj_domains):
        return {
            "allowed": False, "url": url, "origin": origin, "host": host,
            "reason": f"destination {host} is not in this project's approved external link domains",
            "verified_from_output": False,
        }

    verified = False
    if node is not None:
        try:
            ws.view_node(view, node)
        except KeyError:
            return {
                "allowed": False, "url": url, "origin": origin, "host": host,
                "reason": f"no view {view}", "verified_from_output": False,
            }
        except PermissionError:
            return {
                "allowed": False, "url": url, "origin": origin, "host": host,
                "reason": f"view {view} does not read node {node}", "verified_from_output": False,
            }
        if approved_reads is not None and node not in approved_reads:
            return {
                "allowed": False, "url": url, "origin": origin, "host": host,
                "reason": f"output {node} is not approved for app-scoped readers",
                "verified_from_output": False,
            }
        if resolved_policy is not None:
            from .app_policy import policy_output_contains_value

            if resolved_policy.rule_for(node) is None:
                return {
                    "allowed": False, "url": url, "origin": origin, "host": host,
                    "reason": f"output {node} is not accessible under this app's data policy",
                    "verified_from_output": False,
                }
            if not policy_output_contains_value(ws, resolved_policy, node, url, column=column, params=params):
                return {
                    "allowed": False, "url": url, "origin": origin, "host": host,
                    "reason": f"citation URL was not found in authorized rows of output {node}" + (f".{column}" if column else ""),
                    "verified_from_output": False,
                }
        elif not verify_output_contains_url(ws, node, url, column=column, params=params):
            return {
                "allowed": False, "url": url, "origin": origin, "host": host,
                "reason": f"citation URL was not found in output {node}" + (f".{column}" if column else ""),
                "verified_from_output": False,
            }
        verified = True
    elif not proj_pol.get("allow_direct_urls", False):
        return {
            "allowed": False, "url": url, "origin": origin, "host": host,
            "reason": "external links must match a URL field in a declared read output (or enable allow_direct_urls in Settings -> External links)",
            "verified_from_output": False,
        }

    return {
        "allowed": True,
        "url": url,
        "origin": origin,
        "host": host,
        "reason": None,
        "verified_from_output": verified,
        "node": node,
        "column": column,
    }
