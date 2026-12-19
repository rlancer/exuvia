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


def home() -> Link | None:
    """``EXUVIA_HOME_URL`` / ``EXUVIA_HOME_LABEL``: the link back to the host app."""
    url = _env("EXUVIA_HOME_URL")
    if not url:
        return None
    _web_url("EXUVIA_HOME_URL", url)
    label = _env("EXUVIA_HOME_LABEL") or (urlsplit(url).hostname or url)
    return Link(label=label[:MAX_LABEL], url=url)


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


def actions() -> list[Link]:
    """``EXUVIA_ACTIONS``: a JSON list of ``{"label", "url", "description"?, "handoff"?}``.
    ``url`` is an http(s) URL in which ``{project}`` stands for the project's
    id and ``{params}`` for the run parameters in view (a JSON object), each
    URL-encoded when the link is followed. An optional ``handoff`` object
    (``{"callback", "audience", "action"?, "origin"?, "ttl"?}``) registers a
    user-confirmed project identity handoff (#587) to that fixed origin."""
    raw = _env("EXUVIA_ACTIONS")
    if not raw:
        return []
    try:
        items = json.loads(raw)
    except ValueError as e:
        raise SystemExit(f"EXUVIA_ACTIONS is not JSON: {e}") from e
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


def handoff_action(label: str) -> Link | None:
    """Return the registered handoff action matching ``label``, or None."""
    for a in actions():
        if a.label == label and a.handoff is not None:
            return a
    return None


MAX_ACCOUNT_LINKS = 8


def account_links() -> list[Link]:
    """``EXUVIA_ACCOUNT_LINKS``: a JSON list of ``{"label", "url", "description"?}``
    links the host adds to the signed-in person's profile menu."""
    raw = _env("EXUVIA_ACCOUNT_LINKS")
    if not raw:
        return []
    try:
        items = json.loads(raw)
    except ValueError as e:
        raise SystemExit(f"EXUVIA_ACCOUNT_LINKS is not JSON: {e}") from e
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


def check() -> None:
    """Read every setting once, so a bad one stops the server as it starts."""
    from . import delegation, integrations

    sharing_enabled()
    tokens_enabled()
    generated_ids()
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
    ``account_links`` and ``project_ids`` (``chosen`` or ``generated``)."""
    link = home()
    return {
        "home": _link_dict(link, hub_mode=hub_mode) if link else None,
        "actions": [_link_dict(a, hub_mode=hub_mode) for a in actions()],
        "account_links": [_link_dict(a, hub_mode=hub_mode) for a in account_links()],
        "project_ids": "generated" if generated_ids() else "chosen",
    }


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
