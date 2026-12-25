"""Settings for a server that another app hosts.

An app can run exuvia for its own users: one hub per tenant behind the app's
sign-in, reached on an address of the app's (README, "Hosting exuvia in
another app"). The host then decides some things exuvia otherwise decides
itself, and these settings say so:

* ``EXUVIA_SHARING=off``: no sharing on this hub even though people sign in.
  Each project belongs to everyone who gets in, as on a hub nobody signs in
  to. For a hub that holds one person's projects, where there is nobody to
  share with.
* ``EXUVIA_TOKENS=off``: nobody makes credentials of their own here (agent
  tokens, data API keys). For a server whose sign-in proxy lets no request
  through without a sign-in, so a token would never reach exuvia.
* ``EXUVIA_HOME_URL`` (and ``EXUVIA_HOME_LABEL``): a link back to the host
  app, in the top bar of every page.
* ``EXUVIA_ACTIONS``: links the host adds to each project's top bar (JSON).
  Each opens a page of the host's about the project and the run parameters
  in view, such as "Post to the team's feed".
* ``EXUVIA_PROJECT_IDS=generated``: the server picks each new project's id
  (the New project and Make a copy dialogs ask for a name only). For a host
  that keeps its own ids, which a proxy in front fills in.

Each is read when the server starts; a malformed value stops it with the
reason.
"""

from __future__ import annotations

import json
import os
import re
import secrets
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

_OFF = {"0", "off", "false", "no"}
_ON = {"", "1", "on", "true", "yes"}

PLACEHOLDERS = ("{project}", "{params}")
MAX_ACTIONS = 4
MAX_LABEL = 40
MAX_NAV = 12
MAX_ADMIN_LINKS = 16
MAX_NOTICE = 200
HOST_CONFIG_ENV = "EXUVIA_HOST_CONFIG"
HOST_CONFIG_SCHEMA_VERSION = 1
_ITEM_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")
NAV_ICONS = frozenset({
    "home",
    "graph",
    "window",
    "activity",
    "disk",
    "layers",
    "sliders",
    "plug",
    "code",
    "doc",
    "folder",
    "lock",
    "spark",
    "link",
    "clock",
    "key",
})


def _env(name: str) -> str:
    return os.environ.get(name, "").strip()


def _switch(name: str) -> bool:
    v = _env(name).lower()
    if v in _ON:
        return True
    if v in _OFF:
        return False
    raise SystemExit(f"{name} must be on or off, not {_env(name)!r}")


def sharing_enabled() -> bool:
    """``EXUVIA_SHARING``: whether a hub where people sign in shares projects (default on)."""
    return _switch("EXUVIA_SHARING")


def tokens_enabled() -> bool:
    """``EXUVIA_TOKENS``: whether people make agent tokens and data API keys here (default on)."""
    return _switch("EXUVIA_TOKENS")


def generated_ids() -> bool:
    """``EXUVIA_PROJECT_IDS``: ``chosen`` (default: the person picks the id) or ``generated``."""
    v = _env("EXUVIA_PROJECT_IDS").lower() or "chosen"
    if v not in ("chosen", "generated"):
        raise SystemExit(f"EXUVIA_PROJECT_IDS must be chosen or generated, not {_env('EXUVIA_PROJECT_IDS')!r}")
    return v == "generated"


def _web_url(name: str, url: str) -> str:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise SystemExit(f"{name}: {url!r} is not an http(s) URL")
    return url


def _nav_url(name: str, url: str) -> str:
    """Allow an http(s) URL or a root-relative path (``/p/...``, never ``//...``)."""
    clean = url.strip()
    if not clean or any(ord(c) < 33 or ord(c) == 127 for c in clean):
        raise SystemExit(f"{name}: {url!r} must be a non-empty http(s) URL or root-relative path")
    if clean.startswith("/"):
        if clean.startswith("//"):
            raise SystemExit(f"{name}: {url!r} must not be protocol-relative")
        return clean
    return _web_url(name, clean)


def _origin_of(url: str) -> str:
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    port = parts.port
    default_port = 443 if scheme == "https" else 80
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    netloc = f"{host}:{port}" if port is not None and port != default_port else host
    return f"{scheme}://{netloc}"


@dataclass(frozen=True)
class HandoffConfig:
    origin: str
    callback: str
    audience: str
    action: str = "connect"
    ttl: float = 120.0


@dataclass(frozen=True)
class Link:
    label: str
    url: str
    description: str | None = None
    handoff: HandoffConfig | None = None


@dataclass(frozen=True)
class Brand:
    name: str | None = None
    mark_url: str | None = None
    footer_notice: str | None = None


@dataclass(frozen=True)
class NavItem:
    id: str
    label: str
    href: str
    icon: str | None = None
    description: str | None = None
    admin_only: bool = False
    match_prefix: str | None = None


@dataclass(frozen=True)
class AdminLink:
    id: str
    label: str
    href: str
    icon: str | None = None
    description: str | None = None
    group: str | None = None


def _load_host_config() -> dict[str, Any]:
    """Read ``EXUVIA_HOST_CONFIG`` (inline JSON object or path to a JSON file)."""
    raw = _env(HOST_CONFIG_ENV)
    if not raw:
        return {}
    if raw.startswith("{"):
        text = raw
    else:
        from pathlib import Path

        path = Path(raw)
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as e:
            raise SystemExit(f"{HOST_CONFIG_ENV}: could not read {raw!r}: {e}") from e
    try:
        data = json.loads(text)
    except ValueError as e:
        raise SystemExit(f"{HOST_CONFIG_ENV} is not JSON: {e}") from e
    if not isinstance(data, dict):
        raise SystemExit(f"{HOST_CONFIG_ENV} must be a JSON object")
    ver = data.get("schema_version", HOST_CONFIG_SCHEMA_VERSION)
    if isinstance(ver, bool) or ver != HOST_CONFIG_SCHEMA_VERSION:
        raise SystemExit(
            f"{HOST_CONFIG_ENV}: unsupported schema_version {ver!r} (expected {HOST_CONFIG_SCHEMA_VERSION})"
        )
    allowed_keys = {"schema_version", "brand", "nav", "admin_links", "home", "actions", "account_links"}
    unknown = sorted(set(data) - allowed_keys)
    if unknown:
        raise SystemExit(f"{HOST_CONFIG_ENV}: unknown key(s): {', '.join(unknown)}")
    return data


def brand() -> Brand | None:
    """Host branding from ``EXUVIA_HOST_CONFIG.brand``."""
    cfg = _load_host_config()
    raw = cfg.get("brand")
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise SystemExit(f"{HOST_CONFIG_ENV}.brand must be an object")
    unknown = sorted(set(raw) - {"name", "mark_url", "footer_notice"})
    if unknown:
        raise SystemExit(f"{HOST_CONFIG_ENV}.brand: unknown key(s): {', '.join(unknown)}")
    name: str | None = None
    if raw.get("name") is not None:
        if not isinstance(raw["name"], str) or not raw["name"].strip() or len(raw["name"].strip()) > MAX_LABEL:
            raise SystemExit(f"{HOST_CONFIG_ENV}.brand.name must be 1 to {MAX_LABEL} characters")
        name = raw["name"].strip()
    mark_url: str | None = None
    if raw.get("mark_url") is not None:
        if not isinstance(raw["mark_url"], str):
            raise SystemExit(f"{HOST_CONFIG_ENV}.brand.mark_url must be a string")
        mark_url = _nav_url(f"{HOST_CONFIG_ENV}.brand.mark_url", raw["mark_url"])
    footer_notice: str | None = None
    if raw.get("footer_notice") is not None:
        if (
            not isinstance(raw["footer_notice"], str)
            or not raw["footer_notice"].strip()
            or len(raw["footer_notice"].strip()) > MAX_NOTICE
        ):
            raise SystemExit(f"{HOST_CONFIG_ENV}.brand.footer_notice must be 1 to {MAX_NOTICE} characters")
        footer_notice = raw["footer_notice"].strip()
    if name is None and mark_url is None and footer_notice is None:
        return None
    return Brand(name=name, mark_url=mark_url, footer_notice=footer_notice)


def _check_icon(where: str, raw: Any) -> str | None:
    if raw is None:
        return None
    if not isinstance(raw, str) or raw.strip() not in NAV_ICONS:
        raise SystemExit(f"{where}: icon must be one of {', '.join(sorted(NAV_ICONS))}")
    return raw.strip()


def nav_items() -> list[NavItem]:
    """Pinned left-nav items from ``EXUVIA_HOST_CONFIG.nav``."""
    cfg = _load_host_config()
    raw = cfg.get("nav")
    if raw is None:
        return []
    if not isinstance(raw, list) or len(raw) > MAX_NAV:
        raise SystemExit(f"{HOST_CONFIG_ENV}.nav must be a list of at most {MAX_NAV} items")
    out: list[NavItem] = []
    seen: set[str] = set()
    for i, item in enumerate(raw):
        where = f"{HOST_CONFIG_ENV}.nav[{i}]"
        if not isinstance(item, dict):
            raise SystemExit(f"{where} must be an object")
        iid = item.get("id")
        if not isinstance(iid, str) or not _ITEM_ID.match(iid.strip()):
            raise SystemExit(f"{where}.id must be a lowercase slug (1-48 chars)")
        iid = iid.strip()
        if iid in seen:
            raise SystemExit(f"{where}: duplicate nav id {iid!r}")
        seen.add(iid)
        label = item.get("label")
        if not isinstance(label, str) or not label.strip() or len(label.strip()) > MAX_LABEL:
            raise SystemExit(f"{where}.label must be 1 to {MAX_LABEL} characters")
        href = item.get("href")
        if not isinstance(href, str):
            raise SystemExit(f"{where}.href must be a string")
        clean_href = _nav_url(f"{where}.href", href)
        icon = _check_icon(f"{where}.icon", item.get("icon"))
        desc = item.get("description")
        if desc is not None and (not isinstance(desc, str) or len(desc.strip()) > MAX_NOTICE):
            raise SystemExit(f"{where}.description must be a string of at most {MAX_NOTICE} characters")
        admin_only = item.get("admin_only", False)
        if not isinstance(admin_only, bool):
            raise SystemExit(f"{where}.admin_only must be a boolean")
        match_prefix = item.get("match_prefix")
        if match_prefix is not None:
            if not isinstance(match_prefix, str) or not match_prefix.startswith("/") or match_prefix.startswith("//"):
                raise SystemExit(f"{where}.match_prefix must be a root-relative path starting with '/'")
            match_prefix = match_prefix.strip()
        out.append(
            NavItem(
                id=iid,
                label=label.strip(),
                href=clean_href,
                icon=icon,
                description=(desc or "").strip() or None,
                admin_only=admin_only,
                match_prefix=match_prefix,
            )
        )
    return out


def admin_links() -> list[AdminLink]:
    """Host-provided links shown in the hub Admin page from ``EXUVIA_HOST_CONFIG.admin_links``."""
    cfg = _load_host_config()
    raw = cfg.get("admin_links")
    if raw is None:
        return []
    if not isinstance(raw, list) or len(raw) > MAX_ADMIN_LINKS:
        raise SystemExit(f"{HOST_CONFIG_ENV}.admin_links must be a list of at most {MAX_ADMIN_LINKS} items")
    out: list[AdminLink] = []
    seen: set[str] = set()
    for i, item in enumerate(raw):
        where = f"{HOST_CONFIG_ENV}.admin_links[{i}]"
        if not isinstance(item, dict):
            raise SystemExit(f"{where} must be an object")
        iid = item.get("id")
        if not isinstance(iid, str) or not _ITEM_ID.match(iid.strip()):
            raise SystemExit(f"{where}.id must be a lowercase slug (1-48 chars)")
        iid = iid.strip()
        if iid in seen:
            raise SystemExit(f"{where}: duplicate admin link id {iid!r}")
        seen.add(iid)
        label = item.get("label")
        if not isinstance(label, str) or not label.strip() or len(label.strip()) > MAX_LABEL:
            raise SystemExit(f"{where}.label must be 1 to {MAX_LABEL} characters")
        href = item.get("href")
        if not isinstance(href, str):
            raise SystemExit(f"{where}.href must be a string")
        clean_href = _nav_url(f"{where}.href", href)
        icon = _check_icon(f"{where}.icon", item.get("icon"))
        desc = item.get("description")
        if desc is not None and (not isinstance(desc, str) or len(desc.strip()) > MAX_NOTICE):
            raise SystemExit(f"{where}.description must be a string of at most {MAX_NOTICE} characters")
        group = item.get("group")
        if group is not None and (not isinstance(group, str) or not group.strip() or len(group.strip()) > MAX_LABEL):
            raise SystemExit(f"{where}.group must be 1 to {MAX_LABEL} characters")
        out.append(
            AdminLink(
                id=iid,
                label=label.strip(),
                href=clean_href,
                icon=icon,
                description=(desc or "").strip() or None,
                group=group.strip() if isinstance(group, str) else None,
            )
        )
    return out


def home() -> Link | None:
    """``EXUVIA_HOME_URL`` / ``EXUVIA_HOME_LABEL`` (or ``EXUVIA_HOST_CONFIG.home``): the link back to the host app."""
    url = _env("EXUVIA_HOME_URL")
    if url:
        _web_url("EXUVIA_HOME_URL", url)
        label = _env("EXUVIA_HOME_LABEL") or (urlsplit(url).hostname or url)
        return Link(label=label[:MAX_LABEL], url=url)
    raw = _load_host_config().get("home")
    if raw is None:
        return None
    if not isinstance(raw, dict) or not isinstance(raw.get("url"), str):
        raise SystemExit(f"{HOST_CONFIG_ENV}.home must be an object with a url string")
    clean_url = _web_url(f"{HOST_CONFIG_ENV}.home.url", raw["url"].strip())
    raw_label = raw.get("label")
    if raw_label is not None and not isinstance(raw_label, str):
        raise SystemExit(f"{HOST_CONFIG_ENV}.home.label must be a string")
    label = (raw_label or "").strip() or (urlsplit(clean_url).hostname or clean_url)
    return Link(label=label[:MAX_LABEL], url=clean_url)


def _parse_handoff(idx: int, action_url: str, raw: Any) -> HandoffConfig:
    if not isinstance(raw, dict):
        raise SystemExit(f"EXUVIA_ACTIONS[{idx}].handoff must be an object")
    if any(p in action_url for p in PLACEHOLDERS):
        # Ensure placeholders cannot alter the destination origin.
        raw_parts = urlsplit(action_url)
        if any(p in (raw_parts.scheme + "://" + raw_parts.netloc) for p in PLACEHOLDERS):
            raise SystemExit(f"EXUVIA_ACTIONS[{idx}]: handoff action url must have a fixed destination origin")
    callback = raw.get("callback")
    if not isinstance(callback, str) or not callback.strip():
        raise SystemExit(f"EXUVIA_ACTIONS[{idx}].handoff.callback must be a non-empty http(s) URL")
    callback = callback.strip()
    if any(ord(c) < 33 or ord(c) == 127 for c in callback) or any(p in callback for p in PLACEHOLDERS):
        raise SystemExit(f"EXUVIA_ACTIONS[{idx}].handoff.callback must be a fixed http(s) URL without placeholders")
    _web_url(f"EXUVIA_ACTIONS[{idx}].handoff.callback", callback)
    cb_parts = urlsplit(callback)
    if cb_parts.fragment:
        raise SystemExit(f"EXUVIA_ACTIONS[{idx}].handoff.callback must not contain a URL fragment")
    url_origin = _origin_of(action_url.replace("{project}", "p").replace("{params}", "%7B%7D"))
    cb_origin = _origin_of(callback)
    if raw.get("origin") is not None:
        if not isinstance(raw["origin"], str) or not raw["origin"].strip():
            raise SystemExit(f"EXUVIA_ACTIONS[{idx}].handoff.origin must be a non-empty http(s) origin")
        _web_url(f"EXUVIA_ACTIONS[{idx}].handoff.origin", raw["origin"].strip())
        declared_origin = _origin_of(raw["origin"].strip())
        if declared_origin != url_origin or declared_origin != cb_origin:
            raise SystemExit(f"EXUVIA_ACTIONS[{idx}].handoff: url, callback, and origin must share the same origin")
    if cb_origin != url_origin:
        raise SystemExit(f"EXUVIA_ACTIONS[{idx}].handoff.callback must match the action url's origin ({url_origin})")
    audience = raw.get("audience")
    if not isinstance(audience, str) or not audience.strip() or len(audience.strip()) > 256:
        raise SystemExit(f"EXUVIA_ACTIONS[{idx}].handoff.audience must be a non-empty string (at most 256 chars)")
    action_name = raw.get("action", "connect")
    if not isinstance(action_name, str) or not action_name.strip() or len(action_name.strip()) > 64:
        raise SystemExit(f"EXUVIA_ACTIONS[{idx}].handoff.action must be a non-empty string (at most 64 chars)")
    ttl_raw = raw.get("ttl", 120.0)
    if isinstance(ttl_raw, bool) or not isinstance(ttl_raw, (int, float)) or ttl_raw < 5 or ttl_raw > 300:
        raise SystemExit(f"EXUVIA_ACTIONS[{idx}].handoff.ttl must be between 5 and 300 seconds")
    return HandoffConfig(
        origin=cb_origin,
        callback=callback,
        audience=audience.strip(),
        action=action_name.strip(),
        ttl=float(ttl_raw),
    )


def _parse_actions_list(items: Any) -> list[Link]:
    if not isinstance(items, list) or len(items) > MAX_ACTIONS:
        raise SystemExit(f"EXUVIA_ACTIONS must be a list of at most {MAX_ACTIONS} actions")
    out: list[Link] = []
    seen_labels: set[str] = set()
    for i, item in enumerate(items):
        if not isinstance(item, dict) or not isinstance(item.get("label"), str) or not isinstance(item.get("url"), str):
            raise SystemExit(f"EXUVIA_ACTIONS[{i}] needs a label and a url (strings)")
        label = item["label"].strip()
        if not label or len(label) > MAX_LABEL:
            raise SystemExit(f"EXUVIA_ACTIONS[{i}]: the label must be 1 to {MAX_LABEL} characters")
        # Checked with the placeholders filled, so a template is held to what it becomes.
        _web_url(f"EXUVIA_ACTIONS[{i}]", item["url"].replace("{project}", "p").replace("{params}", "%7B%7D"))
        description = item.get("description")
        if description is not None and not isinstance(description, str):
            raise SystemExit(f"EXUVIA_ACTIONS[{i}]: the description must be a string")
        handoff: HandoffConfig | None = None
        if item.get("handoff") is not None:
            if label in seen_labels:
                raise SystemExit(f"EXUVIA_ACTIONS[{i}]: duplicate action label {label!r}")
            handoff = _parse_handoff(i, item["url"], item["handoff"])
        seen_labels.add(label)
        out.append(Link(label=label, url=item["url"], description=(description or "").strip() or None, handoff=handoff))
    return out


def actions() -> list[Link]:
    """``EXUVIA_ACTIONS`` (or ``EXUVIA_HOST_CONFIG.actions``): a JSON list of ``{"label", "url", "description"?, "handoff"?}``.
    ``url`` is an http(s) URL in which ``{project}`` stands for the project's
    id and ``{params}`` for the run parameters in view (a JSON object), each
    URL-encoded when the link is followed. An optional ``handoff`` object
    (``{"callback", "audience", "action"?, "origin"?, "ttl"?}``) registers a
    user-confirmed project identity handoff (#587) to that fixed origin."""
    raw = _env("EXUVIA_ACTIONS")
    if raw:
        try:
            items = json.loads(raw)
        except ValueError as e:
            raise SystemExit(f"EXUVIA_ACTIONS is not JSON: {e}") from e
        return _parse_actions_list(items)
    cfg_items = _load_host_config().get("actions")
    if cfg_items is None:
        return []
    return _parse_actions_list(cfg_items)


def handoff_action(label: str) -> Link | None:
    """Return the registered handoff action matching ``label``, or None."""
    for a in actions():
        if a.label == label and a.handoff is not None:
            return a
    return None


MAX_ACCOUNT_LINKS = 8


def _parse_account_links(items: Any) -> list[Link]:
    if not isinstance(items, list) or len(items) > MAX_ACCOUNT_LINKS:
        raise SystemExit(f"EXUVIA_ACCOUNT_LINKS must be a list of at most {MAX_ACCOUNT_LINKS} links")
    out: list[Link] = []
    for i, item in enumerate(items):
        if not isinstance(item, dict) or not isinstance(item.get("label"), str) or not isinstance(item.get("url"), str):
            raise SystemExit(f"EXUVIA_ACCOUNT_LINKS[{i}] needs a label and a url (strings)")
        label = item["label"].strip()
        if not label or len(label) > MAX_LABEL:
            raise SystemExit(f"EXUVIA_ACCOUNT_LINKS[{i}]: the label must be 1 to {MAX_LABEL} characters")
        url = item["url"].strip()
        _web_url(f"EXUVIA_ACCOUNT_LINKS[{i}]", url)
        description = item.get("description")
        if description is not None and not isinstance(description, str):
            raise SystemExit(f"EXUVIA_ACCOUNT_LINKS[{i}]: the description must be a string")
        out.append(Link(label=label, url=url, description=(description or "").strip() or None))
    return out


def account_links() -> list[Link]:
    """``EXUVIA_ACCOUNT_LINKS`` (or ``EXUVIA_HOST_CONFIG.account_links``): a JSON list of ``{"label", "url", "description"?}``
    links the host adds to the signed-in person's profile menu."""
    raw = _env("EXUVIA_ACCOUNT_LINKS")
    if raw:
        try:
            items = json.loads(raw)
        except ValueError as e:
            raise SystemExit(f"EXUVIA_ACCOUNT_LINKS is not JSON: {e}") from e
        return _parse_account_links(items)
    cfg_items = _load_host_config().get("account_links")
    if cfg_items is None:
        return []
    return _parse_account_links(cfg_items)


def check() -> None:
    """Read every setting once, so a bad one stops the server as it starts."""
    from . import delegation, integrations

    sharing_enabled()
    tokens_enabled()
    generated_ids()
    brand()
    nav_items()
    admin_links()
    home()
    actions()
    account_links()
    delegation.check()
    integrations.env_integrations()
    integrations.env_plugins()


def _link_dict(link: Link, *, hub_mode: bool = True) -> dict[str, Any]:
    out: dict[str, Any] = {"label": link.label, "url": link.url, "description": link.description}
    if hub_mode and link.handoff is not None:
        out["handoff"] = {
            "origin": link.handoff.origin,
            "callback": link.handoff.callback,
            "audience": link.handoff.audience,
            "action": link.handoff.action,
        }
    return out


def described(*, hub_mode: bool = True) -> dict[str, Any]:
    """What the UI needs, for ``GET /api/me``: ``home`` (or null), ``actions``,
    ``account_links``, ``project_ids`` (``chosen`` or ``generated``), and
    optional ``brand``, ``nav``, and ``admin_links`` from ``EXUVIA_HOST_CONFIG``."""
    link = home()
    b = brand()
    nav = nav_items()
    adm = admin_links()
    out: dict[str, Any] = {
        "home": _link_dict(link, hub_mode=hub_mode) if link else None,
        "actions": [_link_dict(a, hub_mode=hub_mode) for a in actions()],
        "account_links": [_link_dict(a, hub_mode=hub_mode) for a in account_links()],
        "project_ids": "generated" if generated_ids() else "chosen",
    }
    if b is not None:
        out["brand"] = {
            "name": b.name,
            "mark_url": b.mark_url,
            "footer_notice": b.footer_notice,
        }
    if nav:
        out["nav"] = [
            {
                "id": n.id,
                "label": n.label,
                "href": n.href,
                "icon": n.icon,
                "description": n.description,
                "admin_only": n.admin_only,
                "match_prefix": n.match_prefix,
            }
            for n in nav
        ]
    if adm:
        out["admin_links"] = [
            {
                "id": a.id,
                "label": a.label,
                "href": a.href,
                "icon": a.icon,
                "description": a.description,
                "group": a.group,
            }
            for a in adm
        ]
    return out


_SLUG = re.compile(r"[^a-z0-9]+")


def new_project_id(name: str | None, taken: set[str]) -> str:
    """An id for a project the person named: the name in lower case with
    dashes (at most 40 characters), then a short random part, which also
    keeps two projects of one name apart."""
    stem = _SLUG.sub("-", (name or "").lower()).strip("-")[:40].strip("-") or "project"
    while True:
        pid = f"{stem}-{secrets.token_hex(3)}"
        if pid not in taken:
            return pid
