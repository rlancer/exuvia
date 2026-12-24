"""Who is making a request.

``EXUVIA_AUTH`` picks how people are identified:

* ``token`` (the default): no per-person identity. ``EXUVIA_API_TOKEN``, when
  set, is a shared secret every caller presents (see ``routes_auth.py``).
* ``headers``: a proxy in front of exuvia (an SSO gateway, oauth2-proxy, an
  ingress with auth) has already signed the person in and passes who they are
  in request headers: ``EXUVIA_AUTH_USER_HEADER`` (default
  ``X-Forwarded-User``) and ``EXUVIA_AUTH_EMAIL_HEADER`` (default
  ``X-Forwarded-Email``). exuvia trusts them as given, so it must only be
  reachable through that proxy; ``EXUVIA_AUTH_TRUSTED_PROXIES`` (IPs or
  CIDRs) ignores the headers on requests from anywhere else.
* ``oidc``: exuvia signs browsers in itself, through an OpenID Connect
  provider (Keycloak, Entra ID, Okta, ...), and keeps each sign-in as a
  session in its database (``oidc.py``).

The identity of the request being served is in a context variable, so code
deep in the workspace (a run starting, a file being saved) can record who did
it without every call passing it along. Tasks started while serving a request
inherit it; background loops start with an empty context.
"""

from __future__ import annotations

import hmac
import ipaddress
import os
import secrets
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass
from typing import Any, Callable, Iterator, Mapping

MODES = ("token", "headers", "oidc")
DEFAULT_USER_HEADER = "X-Forwarded-User"
DEFAULT_EMAIL_HEADER = "X-Forwarded-Email"
MAX_VALUE = 256


@dataclass(frozen=True)
class Identity:
    """A signed-in person. ``id`` is the name records show them by: the user
    name, or the email when the proxy sends no user name. ``uid`` and
    ``role`` come from the user list (users.py) once the sign-in is recorded:
    the stable id records link to, and ``admin`` or ``member``.

    ``link`` is the hub project a share link on this request opens
    (sharing.py): read-only access to that one project, signed in or not. A
    request let in by a link alone is an Identity with method ``link`` and no
    user, so it is never mistaken for the operator (nobody signed in).

    ``acting`` is where an admin uses their admin access on this request:
    project ids, or ``EVERYWHERE``. An admin has only their own role on every
    other project (sharing.py)."""

    user: str | None
    email: str | None
    method: str
    uid: str | None = None
    role: str | None = None
    link: str | None = None
    acting: tuple[str, ...] = ()
    publisher: dict[str, Any] | None = None

    @property
    def id(self) -> str:
        return self.user or self.email or ""

    def acts_on(self, project: str) -> bool:
        """Whether this request uses the person's admin access on ``project``."""
        return self.role == "admin" and (project in self.acting or EVERYWHERE in self.acting)

    @property
    def acts_everywhere(self) -> bool:
        return self.role == "admin" and EVERYWHERE in self.acting

    def as_dict(self) -> dict[str, Any]:
        out = {**asdict(self), "id": self.id}
        del out["acting"]
        if out.get("publisher") is None:
            out.pop("publisher", None)
        return out


# An admin's own access is what they see and can do until they ask for more:
# the admin page sends the header with every request (``*``), opening a
# project from it adds the project to the cookie (server.py, ``?admin=1``),
# and scripts and MCP clients send the header themselves.
ADMIN_HEADER = "x-exuvia-admin"
ADMIN_COOKIE = "exuvia_admin"
ADMIN_COOKIE_SECONDS = 12 * 3600
ADMIN_COOKIE_MAX = 30
EVERYWHERE = "*"


def admin_cookie_projects(value: str | None) -> tuple[str, ...]:
    """The projects in the admin cookie, never ``EVERYWHERE``: a page that
    lists projects shows an admin their own."""
    return tuple(p for p in (value or "").split(".") if p and p != EVERYWHERE)[:ADMIN_COOKIE_MAX]


def acting_on(role: str | None, header: str | None, cookie: str | None) -> tuple[str, ...]:
    """Where a request uses admin access (Identity.acting); nowhere for anyone but an admin."""
    if role != "admin":
        return ()
    asked = tuple(p.strip() for p in (header or "").split(",") if p.strip())
    return tuple(dict.fromkeys((*asked, *admin_cookie_projects(cookie))))


_Network = ipaddress.IPv4Network | ipaddress.IPv6Network


@dataclass(frozen=True)
class HeaderAuth:
    user_header: str
    email_header: str
    trusted: tuple[_Network, ...]  # empty: any peer

    @property
    def names(self) -> tuple[str, ...]:
        """The headers a person is named by, each once (see ``distinct_headers``)."""
        return distinct_headers(self.user_header, self.email_header)

    def trusts(self, peer: str | None) -> bool:
        if not self.trusted:
            return True
        try:
            addr = ipaddress.ip_address(peer or "")
        except ValueError:
            return False  # no peer address (or not an IP): not a known proxy
        return any(addr in net for net in self.trusted)

    def identify(self, headers: Mapping[str, str], peer: str | None) -> Identity | None:
        """The person the proxy says this is, or None (no headers, or a peer
        that is not a trusted proxy)."""
        if not self.trusts(peer):
            return None
        user = _clean(headers.get(self.user_header))
        email = _clean(headers.get(self.email_header))
        if not user and not email:
            return None
        return Identity(user=user, email=email, method="headers")


def distinct_headers(*names: str | None) -> tuple[str, ...]:
    """Header names as given, without the empty ones and each once: HTTP
    header names are case-insensitive, so a user and an email header that
    differ only in case are one header (behind Cloudflare Access both are
    ``Cf-Access-Authenticated-User-Email``)."""
    seen: dict[str, str] = {}
    for name in names:
        name = (name or "").strip()
        if name:
            seen.setdefault(name.lower(), name)
    return tuple(seen.values())


def _clean(value: str | None) -> str | None:
    """A header value as an identity: trimmed, printable, bounded."""
    v = (value or "").strip()
    if not v or len(v) > MAX_VALUE or any(ord(c) < 32 or ord(c) == 127 for c in v):
        return None
    return v


def mode() -> str:
    m = os.environ.get("EXUVIA_AUTH", "token").strip().lower() or "token"
    if m not in MODES:
        raise SystemExit(f"EXUVIA_AUTH must be one of {', '.join(MODES)}, not {m!r}")
    return m


def identifies_people() -> bool:
    """Whether this server signs people in (and so keeps a user list): any
    mode but ``token``."""
    return mode() != "token"


def header_auth() -> HeaderAuth | None:
    """The header settings when ``EXUVIA_AUTH=headers``, else None."""
    if mode() != "headers":
        return None
    nets: list[_Network] = []
    for part in os.environ.get("EXUVIA_AUTH_TRUSTED_PROXIES", "").split(","):
        part = part.strip()
        if not part:
            continue
        try:
            nets.append(ipaddress.ip_network(part, strict=False))
        except ValueError:
            raise SystemExit(f"EXUVIA_AUTH_TRUSTED_PROXIES: {part!r} is not an IP address or CIDR") from None
    return HeaderAuth(
        user_header=os.environ.get("EXUVIA_AUTH_USER_HEADER", "").strip() or DEFAULT_USER_HEADER,
        email_header=os.environ.get("EXUVIA_AUTH_EMAIL_HEADER", "").strip() or DEFAULT_EMAIL_HEADER,
        trusted=tuple(nets),
    )


RENDER_PASS_HEADER = "X-Exuvia-Render"
# How long a render pass lasts at most: a hub's picture link's five minutes
# (hub.RENDER_LINK_SECONDS). It is revoked as soon as the picture is taken.
RENDER_PASS_SECONDS = 300


@dataclass(frozen=True)
class RenderPass:
    """Scope and optional signed-in principal carried by a short-lived
    headless-browser render pass (``X-Exuvia-Render``)."""

    project: str | None = None
    view: str | None = None
    uid: str | None = None
    acting: tuple[str, ...] = ()


class RenderPasses:
    """Passes for the headless browser (render.py) on a single project with
    auth (a sign-in proxy it can't pass, an API token it is not given):
    what a hub's five-minute share link is to a hub project. Each is random,
    made in this process for one picture, kept here in memory only, and
    gone when it is revoked or expires. ``routes_auth.require_auth`` lets a
    request with one into the view pages' reads only."""

    def __init__(self) -> None:
        self._live: dict[str, tuple[float, RenderPass]] = {}  # pass -> (expires monotonic, scope)
        self._lock = threading.Lock()

    def issue(
        self,
        seconds: float = RENDER_PASS_SECONDS,
        *,
        project: str | None = None,
        view: str | None = None,
        uid: str | None = None,
        acting: tuple[str, ...] = (),
    ) -> tuple[dict[str, str], Callable[[], None]]:
        """The header the browser sends, and what revokes it (mail.render_access)."""
        token = "exr_" + secrets.token_urlsafe(32)
        grant = RenderPass(project=project, view=view, uid=uid, acting=tuple(acting))
        with self._lock:
            now = time.monotonic()
            self._live = {t: entry for t, entry in self._live.items() if entry[0] > now}
            self._live[token] = (now + seconds, grant)

        def revoke() -> None:
            with self._lock:
                self._live.pop(token, None)

        return {RENDER_PASS_HEADER: token}, revoke

    def lookup(self, token: str | None) -> RenderPass | None:
        """The live ``RenderPass`` for ``token``, or None when missing, expired or revoked."""
        if not token:
            return None
        now, given = time.monotonic(), token.encode()
        with self._lock:
            live = [(t, grant) for t, (until, grant) in self._live.items() if until > now]
        found: RenderPass | None = None
        for t, grant in live:  # every one compared, in constant time
            if hmac.compare_digest(t.encode(), given):
                found = grant
        return found

    def admits(self, token: str | None) -> bool:
        """Whether ``token`` is a pass that has not expired or been revoked."""
        return self.lookup(token) is not None


_IDENTITY: ContextVar[Identity | None] = ContextVar("exuvia_identity", default=None)

# The ASGI scope key of a request this process makes to its own API, as the
# Identity it holds (None: the operator), for the hub's MCP endpoint
# (mcp_http.HubLocalBackend). Only code in this process can put a key in a
# request's scope: a client can't send it.
IN_PROCESS = "exuvia.in_process_as"


def current() -> Identity | None:
    """Who the request being served is from (None: nobody signed in)."""
    return _IDENTITY.get()


def current_id() -> str | None:
    """The signed-in person's name, as records show it."""
    ident = _IDENTITY.get()
    return (ident.id or None) if ident else None


def current_uid() -> str | None:
    """The signed-in person's stable user id (users.py), for records to link to."""
    ident = _IDENTITY.get()
    return ident.uid if ident else None


@contextmanager
def signed_in(identity: Identity | None) -> Iterator[None]:
    """Attribute what happens inside this block to ``identity``."""
    token = _IDENTITY.set(identity)
    try:
        yield
    finally:
        _IDENTITY.reset(token)
