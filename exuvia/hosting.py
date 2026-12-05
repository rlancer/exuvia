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
from dataclasses import asdict, dataclass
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


@dataclass(frozen=True)
class Link:
    label: str
    url: str
    description: str | None = None


def home() -> Link | None:
    """``EXUVIA_HOME_URL`` / ``EXUVIA_HOME_LABEL``: the link back to the host app."""
    url = _env("EXUVIA_HOME_URL")
    if not url:
        return None
    _web_url("EXUVIA_HOME_URL", url)
    label = _env("EXUVIA_HOME_LABEL") or (urlsplit(url).hostname or url)
    return Link(label=label[:MAX_LABEL], url=url)


def actions() -> list[Link]:
    """``EXUVIA_ACTIONS``: a JSON list of ``{"label", "url", "description"?}``.
    ``url`` is an http(s) URL in which ``{project}`` stands for the project's
    id and ``{params}`` for the run parameters in view (a JSON object), each
    URL-encoded when the link is followed."""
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
        out.append(Link(label=label, url=item["url"], description=(description or "").strip() or None))
    return out


def check() -> None:
    """Read every setting once, so a bad one stops the server as it starts."""
    sharing_enabled()
    tokens_enabled()
    generated_ids()
    home()
    actions()


def described() -> dict[str, Any]:
    """What the UI needs, for ``GET /api/me``: ``home`` (or null), ``actions``
    and ``project_ids`` (``chosen`` or ``generated``)."""
    link = home()
    return {
        "home": asdict(link) if link else None,
        "actions": [asdict(a) for a in actions()],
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
