"""Who gets in, for both app shapes (``exuvia serve`` and ``exuvia hub``):
``_install_common`` adds CORS, the routes about the signed-in person and the
user list (``/api/me``, agent tokens, ``/api/people``, ``/api/about``,
``/api/users`` and the OIDC links on it), the OIDC sign-in's own pages
(``/auth/...``, oidc.py) and the middleware that signs each request in
(EXUVIA_AUTH: a sign-in proxy's headers, an OIDC session, an agent token, a
hub's share link or the API token). With the helpers the hub's pages use
too (``_token_ok``, ``_browser_open``, ``_auth_method``,
``_operator_or_admin``)."""

from __future__ import annotations

import asyncio
import dataclasses
import hmac
import html
import os
import re
import secrets
from typing import Any, Awaitable, Callable
from urllib.parse import urlencode, urlsplit

from fastapi import APIRouter, FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel

from . import about as about_mod, agent_mcp, auth, dataapi, hosting, oidc, run_identity, transfer
from .apphosts import NAME as APP_NAME, apps_config
from .mirrors import enabled as mirrors_enabled
from .routes_apps import APP_SCOPE
from .routes_base import current_state
from .sharing import LINK_COOKIE, looks_like_link
from .users import TOKEN_PREFIX, LinkConflict, LinkTaken, UserStore, looks_like_token


class UserPatch(BaseModel):
    role: str | None = None  # admin | member
    disabled: bool | None = None


class TokenReq(BaseModel):
    name: str = ""  # what the token is for: "laptop", "Claude Code", ...


class LinkReq(BaseModel):
    claim: str  # an OIDC claim: preferred_username, windows_username, ...
    value: str  # the value it will have on the person's first OIDC sign-in


class VerifyIdentityReq(BaseModel):
    token: str
    audience: str
    check_active: bool = False


class RedeemHandoffReq(BaseModel):
    code: str
    audience: str
    callback_url: str | None = None
    destination_origin: str | None = None
    tx: str | None = None
    project: str | None = None
    project_instance: str | None = None


# A hub project's API; its workbench page (/p/<id>/) is not API.
_HUB_API = re.compile(r"^/p/[^/]+/api(/|$)")
_MCP_PATH = re.compile(r"^(/p/[^/]+)?/mcp/?$")  # mcp_http.py: auth as the API
# Anything under a hub project: its workbench page and its API.
_HUB_PROJECT_PATH = re.compile(r"^/p/([^/]+)(/|$)")
# What a render pass (auth.RenderPasses) lets the headless browser do on a
# single project: what the page of a view as an app (``/?app=<view>``) loads
# to draw it, and no more. GETs: the page and the UI's files, the project
# (the graph the page draws the view from), the live updates, the views
# runtime, a document (``useDoc``: the README and Markdown under ``docs/``,
# all ``/docs/{path}`` reads), and a view with its npm modules and the outputs it reads
# (``/views/{name}/data`` answers only for the nodes in its ``reads``).
# POSTs: a view's SQL (read-only, over its ``reads``) and its refresh (its
# live nodes re-run, as anyone's opening it does): what a hub's share link
# lets a viewer do there too (server._needed_role). Nothing that changes the
# project, reports for a view, the agent, settings or another view's files.
_RENDER_GETS = re.compile(
    r"^/(assets/[^/].*)?$"
    r"|^/api/(project|events|view-runtime/runtime\.js"
    r"|views/[^/]+(/bundle|/packages|/data/[^/]+|/query|/docs/.+|/source-files/[^/]+(/(preview|download|attachments/[^/]+(/(preview|download))?))?)?|docs/.+)$"
)
_RENDER_POSTS = re.compile(r"^/api/views/[^/]+/(query|search/[^/]+|refresh)$")
_RENDER_VIEW_PATH = re.compile(r"^/api/views/([^/]+)(?:/|$)")
_HUB_RENDER_VIEW_GET = re.compile(
    r"^/views/([^/]+)/(?:bundle|packages|data/[^/]+|query|docs/.+"
    r"|source-files/[^/]+(?:/(?:preview|download|attachments/[^/]+(?:/(?:preview|download))?))?)$"
)
_HUB_RENDER_VIEW_POST = re.compile(r"^/views/([^/]+)/(?:query|search/[^/]+|refresh)$")
# What a scoped publisher token (exp_..., publishers.py) may reach on its one
# project: push, retract, atomic push batches, and cascade from its approved nodes.
_PUBLISHER_POSTS = re.compile(
    r"^/p/([^/]+)/api/(nodes/[^/]+/(push|retract|files)|cascade|push-batches(/[^/]+/(nodes/[^/]+|commit))?)$"
)
_PUBLISHER_DELETES = re.compile(r"^/p/([^/]+)/api/push-batches/[^/]+$")


def _publisher_scope(request: Request, project: str) -> bool:
    path = request.url.path
    if request.method == "POST":
        m = _PUBLISHER_POSTS.match(path)
        return bool(m and m.group(1) == project)
    if request.method == "DELETE":
        m = _PUBLISHER_DELETES.match(path)
        return bool(m and m.group(1) == project)
    return False


def _shown_path(request: Request) -> str:
    """The path in the browser's address bar: on an app's host the hub
    routes ``/`` as ``/p/<project>/``, and a redirect has to go back to ``/``.
    Always one leading slash: ``//host/`` in a Location is another site."""
    app = request.scope.get(APP_SCOPE)
    return "/" + (app["path"] if app else request.url.path).lstrip("/\\")


def _token_ok(request: Request, api_token: str) -> bool:
    """Whether the request carries the API token (header, or the browser cookie)."""
    header = request.headers.get("authorization", "")
    cookie = request.cookies.get("exuvia_token", "")
    return hmac.compare_digest(header.encode(), f"Bearer {api_token}".encode()) or \
        hmac.compare_digest(cookie.encode(), api_token.encode())


def _bearer_token(request: Request) -> str | None:
    """The token carried in ``Authorization: Bearer ...``, or None when the
    request did not send a Bearer header."""
    raw = request.headers.get("authorization", "")
    parts = raw.split(None, 1)
    if parts and parts[0].lower() == "bearer":
        return parts[1].strip() if len(parts) > 1 else ""
    return None


_UNEXPANDED = re.compile(r"^\$(?:\{([A-Za-z_]\w*)?[^}]*\}?|([A-Za-z_]\w*))$", re.ASCII)


def _unset_variable(sent: str) -> str | None:
    """When a Bearer value is empty or a literal, unexpanded ``${VAR...}`` or ``$VAR``
    (an MCP client that did not fill in an environment variable), the
    variable's name ("" when there is none to name); otherwise None."""
    if not sent:
        return ""
    m = _UNEXPANDED.match(sent)
    if m is None:
        return None
    return m.group(1) or m.group(2) or ""


def _request_host(request: Request, oidc_public_url: str | None = None) -> str:
    """This hub's host for auth diagnostics: ``EXUVIA_PUBLIC_URL`` or OIDC's
    public URL when set, otherwise ``X-Forwarded-Host`` or ``Host``."""
    from .mail import public_url

    for url in (public_url(), oidc_public_url):
        if url:
            host = urlsplit(url).netloc
            if host:
                return host
    return (
        request.headers.get("x-forwarded-host", "").split(",")[0].strip()
        or request.headers.get("host", "").strip()
        or request.url.netloc
    )


def _browser_open() -> bool:
    """EXUVIA_BROWSER_AUTH: `token` (default: a browser enters the token once) or `open`."""
    mode = os.environ.get("EXUVIA_BROWSER_AUTH", "token").strip().lower() or "token"
    if mode not in ("token", "open"):
        raise SystemExit(f"EXUVIA_BROWSER_AUTH must be token or open, not {mode!r}")
    return mode == "open"


def _auth_method() -> str:
    """How this server lets people in: ``headers`` (a sign-in proxy),
    ``oidc`` (its own sign-in through an OIDC provider), ``token`` (the
    shared API token) or ``none``."""
    if auth.mode() == "oidc":
        return "oidc"
    return "headers" if auth.header_auth() else ("token" if os.environ.get("EXUVIA_API_TOKEN") else "none")


def _wants_page(request: Request) -> bool:
    """A browser opening a page (not a script, an asset or an API call)."""
    if request.method not in ("GET", "HEAD"):
        return False
    return request.headers.get("sec-fetch-mode") == "navigate" or "text/html" in request.headers.get("accept", "")


def _page(title: str, body: str, status: int = 200) -> HTMLResponse:
    """A plain page of the sign-in's own (``body`` is HTML: escape what goes in it)."""
    return HTMLResponse(
        "<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content='width=device-width'>"
        f"<title>exuvia: {html.escape(title)}</title>"
        "<body style='font-family:system-ui,sans-serif;max-width:32rem;margin:15vh auto;padding:0 1rem;line-height:1.5'>"
        f"<h1 style='font-size:1.4rem'>{html.escape(title)}</h1>{body}</body></html>",
        status_code=status, headers={"Cache-Control": "no-store"},
    )


def _sign_in_again(next_path: str = "/") -> str:
    href = html.escape(oidc.LOGIN_PATH + "?" + urlencode({"next": oidc.safe_next(next_path)}), quote=True)
    return f"<p><a href='{href}' style='font-weight:600'>Sign in again</a></p>"


def _operator_or_admin() -> bool:
    """An admin, or the operator (the API token, or a server nobody signs in to)."""
    ident = auth.current()
    return ident is None or ident.role == "admin"


def _render_scope(
    request: Request,
    *,
    project: str | None = None,
    view: str | None = None,
) -> bool:
    """Whether a request is one a render pass lets in."""
    path = request.url.path
    if "/." in path or "\\" in path or any(seg in (".", "..") for seg in path.split("/")):
        return False
    if project is None:
        if request.method in ("GET", "HEAD"):
            if not _RENDER_GETS.match(path):
                return False
        elif request.method == "POST":
            if not _RENDER_POSTS.match(path):
                return False
        else:
            return False
        if view is not None:
            m = _RENDER_VIEW_PATH.match(path)
            if m is not None and m.group(1) != view:
                return False
        return True
    if request.method in ("GET", "HEAD"):
        if path.startswith("/assets/") and len(path) > len("/assets/"):
            return True
        prefix = f"/p/{project}"
        if path == prefix or path == prefix + "/":
            return True
        api_prefix = prefix + "/api"
        if not path.startswith(api_prefix + "/"):
            return False
        rest = path[len(api_prefix):]
        if rest in ("/access", "/events", "/view-runtime/runtime.js"):
            return True
        if rest == "/project":
            req_app = request.query_params.get("app")
            return req_app is None or view is None or req_app == view
        m = _HUB_RENDER_VIEW_GET.match(rest)
        return m is not None and (view is None or m.group(1) == view)
    if request.method == "POST":
        api_prefix = f"/p/{project}/api"
        if not path.startswith(api_prefix + "/"):
            return False
        rest = path[len(api_prefix):]
        m = _HUB_RENDER_VIEW_POST.match(rest)
        return m is not None and (view is None or m.group(1) == view)
    return False


@dataclasses.dataclass
class _AuthRt:
    users: UserStore | None
    command: str
    method: str
    tokens: bool
    mirrors: bool
    run_identity_issuer: Any
    live_attempt_check: Callable[[dict[str, Any]], tuple[bool, str]] | None
    handoff_redeemer: Callable[..., tuple[dict[str, Any] | None, str]] | None
    sessions: oidc.SessionStore | None
    oidc_cfg: oidc.OidcConfig | None
    provider: oidc.Provider | None
    apps_cfg: Any
    oidc_origin: str


_COMMON_AUTH_ROUTES: list[Any] | None = None
_OIDC_ROUTES: list[Any] | None = None


def _common_auth_routes() -> list[Any]:
    global _COMMON_AUTH_ROUTES
    if _COMMON_AUTH_ROUTES is not None:
        return _COMMON_AUTH_ROUTES
    r = APIRouter()

    def _rt() -> _AuthRt:
        return current_state("_auth_rt")

    @r.get("/api/me")
    def me() -> dict[str, Any]:
        """Who this request is from: ``user`` is null for a caller with only
        the API token (or on a server with no auth). ``auth`` is how this
        server identifies people: ``headers``, ``oidc``, ``token`` or ``none``.
        ``tokens``: whether people can make agent tokens and data keys here
        (/api/me/tokens, /api/data-keys); ``mirrors``: whether each person
        can mirror their code (/api/mirror); ``agent_mcp``: whether the
        built-in agent takes people's own MCP servers (/api/me/mcp).
        ``host``: what an app hosting this server adds (hosting.py): a
        ``home`` link, project ``actions`` and whether ``project_ids`` are
        ``chosen`` or ``generated``."""
        rt = _rt()
        ident = auth.current()
        return {
            "auth": rt.method,
            "user": ident.as_dict() if ident else None,
            "tokens": rt.tokens,
            "mirrors": rt.mirrors,
            "agent_mcp": agent_mcp.enabled(),
            "host": hosting.described(hub_mode=rt.command == "hub"),
            "run_identity": rt.run_identity_issuer.describe() if rt.run_identity_issuer is not None else {"enabled": False},
        }

    @r.get(run_identity.JWKS_WELL_KNOWN_PATH)
    @r.get(run_identity.JWKS_API_PATH)
    def identity_jwks() -> dict[str, Any]:
        """Public JWK Set for external services verifying signed run-identity
        assertions (run_identity.py). Never exposes private keys."""
        issuer = _rt().run_identity_issuer
        if issuer is None:
            raise HTTPException(404, "run identity assertions are not enabled on this server")
        return issuer.jwks()

    @r.post(run_identity.VERIFY_PATH)
    def identity_verify(body: VerifyIdentityReq) -> JSONResponse:
        """Verify a signed run-identity assertion for ``audience`` and check
        that the named user is still enabled. When ``check_active=True`` (#584),
        also verify live that the same attempt is currently running and its
        subject and (for schedules) original approval remain valid."""
        rt = _rt()
        no_store = {"Cache-Control": "no-store"}
        if rt.run_identity_issuer is None:
            raise HTTPException(404, "run identity assertions are not enabled on this server")
        try:
            claims = rt.run_identity_issuer.verify(
                body.token, audience=body.audience, leeway=run_identity.LIVE_VERIFY_LEEWAY
            )
        except run_identity.TokenVerificationError as e:
            raise HTTPException(401, str(e)) from None
        if not body.check_active:
            if rt.users is not None:
                u = rt.users.get(claims["sub"])
                if u is None or u.disabled:
                    raise HTTPException(401, "user is disabled or no longer exists")
            return JSONResponse({"valid": True, "claims": claims}, headers=no_store)
        if rt.live_attempt_check is None:
            return JSONResponse({"valid": False, "active": False, "reason": "state_unavailable"}, headers=no_store)
        try:
            ok, reason = rt.live_attempt_check(claims)
        except Exception:  # noqa: BLE001 - fail closed without leaking assertions or internal state
            return JSONResponse({"valid": False, "active": False, "reason": "state_unavailable"}, headers=no_store)
        if not ok:
            return JSONResponse({"valid": False, "active": False, "reason": reason}, headers=no_store)
        return JSONResponse({"valid": True, "active": True, "reason": "active", "claims": claims}, headers=no_store)

    @r.post(run_identity.HANDOFF_REDEEM_PATH)
    def identity_handoff_redeem(body: RedeemHandoffReq) -> JSONResponse:
        """Atomically redeem a short-lived, single-use user-confirmed project
        identity handoff code (#587). Never echoes codes or credentials."""
        redeemer = _rt().handoff_redeemer
        if redeemer is None:
            return JSONResponse(
                {"valid": False, "reason": "handoff_unavailable"},
                status_code=404,
                headers={"Cache-Control": "no-store"},
            )
        try:
            res, reason = redeemer(
                code=body.code,
                audience=body.audience,
                callback_url=body.callback_url,
                destination_origin=body.destination_origin,
                tx=body.tx,
                project=body.project,
                project_instance=body.project_instance,
            )
        except Exception:  # noqa: BLE001 - fail closed without leaking handoff codes
            return JSONResponse(
                {"valid": False, "reason": "state_unavailable"},
                status_code=503,
                headers={"Cache-Control": "no-store"},
            )
        if res is None:
            status = 403 if reason in ("access_lost", "user_disabled") else 401
            return JSONResponse(
                {"valid": False, "reason": reason},
                status_code=status,
                headers={"Cache-Control": "no-store"},
            )
        return JSONResponse(res, headers={"Cache-Control": "no-store"})

    def token_owner() -> tuple[UserStore, str]:
        """The user list and the signed-in person's id, for managing their own
        agent tokens. A request made with an agent token can't: a leaked token
        must not be able to mint more."""
        rt = _rt()
        if rt.users is None:
            raise HTTPException(404, "no agent tokens: nobody signs in on this server (see EXUVIA_AUTH)")
        if not rt.tokens:
            raise HTTPException(404, "agent tokens are off on this server (EXUVIA_TOKENS=off)")
        ident = auth.current()
        if ident is None or not ident.uid:
            raise HTTPException(403, "agent tokens belong to a signed-in person: sign in first")
        if ident.method == "token":
            raise HTTPException(403, "an agent token can't manage tokens: sign in in a browser")
        return rt.users, ident.uid

    @r.get("/api/me/tokens")
    def tokens_list() -> dict[str, Any]:
        """The signed-in person's agent tokens (names and hints, never the tokens)."""
        store, uid = token_owner()
        return {"tokens": store.tokens(uid)}

    @r.post("/api/me/tokens", status_code=201)
    def tokens_create(body: TokenReq) -> dict[str, Any]:
        """A new agent token for the signed-in person. ``token`` is in this
        answer only: it is not kept, so it can't be shown again."""
        store, uid = token_owner()
        row, token = store.create_token(uid, body.name)
        return {**row, "token": token}

    @r.delete("/api/me/tokens/{tid}")
    def tokens_revoke(tid: str) -> dict[str, Any]:
        """Revoke one of the signed-in person's agent tokens."""
        store, uid = token_owner()
        if not store.revoke_token(uid, tid):
            raise HTTPException(404, f"no token {tid}")
        return {"ok": True}

    @r.get("/api/people")
    def people(q: str = "", limit: int = 20) -> dict[str, Any]:
        """Enabled users whose name or email contains ``q``: id, name and
        email, for choosing who to share a project with. For anyone signed in
        (and the operator); not for a request let in by a share link alone."""
        users = _rt().users
        if users is None:
            raise HTTPException(404, "no user list: nobody signs in on this server (see EXUVIA_AUTH)")
        ident = auth.current()
        if ident is not None and not ident.uid:
            raise HTTPException(403, "sign in to look people up")
        return {"people": users.search(q, max(1, min(limit, 100)))}

    @r.get("/api/about")
    async def about(refresh: bool = False) -> dict[str, Any]:
        """The running version, how it was installed (``deployed`` or a local
        install) and whether a newer release is out, for the help menu. The
        check against PyPI is cached; ``refresh`` asks again (at most once a
        minute). ``EXUVIA_UPDATE_CHECK=off`` turns it off."""
        return await about_mod.about(refresh, _rt().command)

    def admin_users() -> UserStore:
        """The user list, for an admin: a signed-in admin, or a caller with
        the API token (the operator)."""
        users = _rt().users
        if users is None:
            raise HTTPException(404, "no user list: nobody signs in on this server (see EXUVIA_AUTH)")
        ident = auth.current()
        if ident is not None and ident.role != "admin":
            raise HTTPException(403, "admins only")
        return users

    @r.get("/api/users")
    def users_list() -> dict[str, Any]:
        """Everyone who has signed in, most recently seen first."""
        return {"users": admin_users().list()}

    @r.patch("/api/users/{uid}")
    def users_update(uid: str, body: UserPatch) -> dict[str, Any]:
        """Make someone an admin or a member, or disable / re-enable them."""
        store = admin_users()
        ident = auth.current()
        if ident is not None and ident.uid == uid and (body.role == "member" or body.disabled):
            raise HTTPException(400, "you cannot demote or disable yourself; ask another admin")
        try:
            user = store.update(uid, role=body.role, disabled=body.disabled)
        except KeyError:
            raise HTTPException(404, f"no user {uid}") from None
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        sessions = _rt().sessions
        if body.disabled and sessions is not None:
            sessions.end_user(uid)  # signed out everywhere, not only turned away
        return user.as_dict()

    @r.get("/api/users/links")
    def users_links() -> dict[str, Any]:
        """The OIDC links waiting for a first sign-in (README "Sign-in with
        OIDC"): each joins the user it names to the first OIDC sign-in whose
        ``claim`` has ``value``."""
        return {"links": admin_users().links()}

    @r.post("/api/users/{uid}/links", status_code=201)
    def users_link(uid: str, body: LinkReq) -> dict[str, Any]:
        """Link a user (one who signed in through the proxy, say) to the
        OIDC claim value their first OIDC sign-in will have, so that sign-in
        is theirs: their projects, runs and tokens stay with them. 409: the
        value is already another user's link."""
        store = admin_users()
        try:
            return store.add_link(uid, body.claim, body.value, auth.current_uid())
        except KeyError:
            raise HTTPException(404, f"no user {uid}") from None
        except LinkTaken as e:
            raise HTTPException(409, str(e)) from e
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

    @r.delete("/api/users/{uid}/links")
    def users_unlink(uid: str, claim: str, value: str) -> dict[str, Any]:
        """Remove a link that no sign-in has used yet."""
        if not admin_users().remove_link(uid, claim, value):
            raise HTTPException(404, f"user {uid} has no link {claim}={value}")
        return {"ok": True}

    _COMMON_AUTH_ROUTES = list(r.routes)
    return _COMMON_AUTH_ROUTES


def _install_common(app: FastAPI, users: UserStore | None, command: str = "serve", sharing: Any = None,
                    render_passes: Any = None,
                    run_identity_issuer: Any = None,
                    live_attempt_check: Callable[[dict[str, Any]], tuple[bool, str]] | None = None,
                    handoff_redeemer: Callable[..., tuple[dict[str, Any] | None, str]] | None = None,
                    publishers: Any = None) -> None:
    """CORS, who is signed in (EXUVIA_AUTH) and the optional shared-secret
    auth, for both app shapes. ``users`` is the user list each sign-in is
    recorded in (None when nobody signs in: EXUVIA_AUTH=token). ``command``
    is the CLI command this app is (``serve`` or ``hub``). ``sharing`` is a
    hub's sharing rules (sharing.py), whose share links let a request into
    one project without signing in. ``render_passes``: short-lived passes for
    the headless browser (auth.RenderPasses or app_access.RenderPassStore),
    which let it read one view's page without leaking credentials."""
    origins = [o for o in os.environ.get("EXUVIA_CORS_ORIGINS", "").split(",") if o]
    if origins:  # e.g. https://lobster.mp when embedded in another app
        app.add_middleware(CORSMiddleware, allow_origins=origins, allow_methods=["*"], allow_headers=["*"])

    headers = auth.header_auth()
    oidc_cfg = oidc.oidc_config()  # a bad OIDC setting stops the server here
    api_token = os.environ.get("EXUVIA_API_TOKEN")
    method = _auth_method()
    # OIDC: browser sessions beside the user list, the provider, and (on a
    # hub) the app hosts a browser is signed in on through the hub.
    sessions = oidc.SessionStore(users) if oidc_cfg is not None and users is not None else None
    provider = oidc.Provider(oidc_cfg) if oidc_cfg is not None else None
    apps_cfg = apps_config() if oidc_cfg is not None and command == "hub" else None
    hosting.check()  # a malformed hosting setting stops the server here, not on a request
    # People's own credentials (agent tokens; data keys in dataapi.py), unless EXUVIA_TOKENS=off.
    tokens = users is not None and hosting.tokens_enabled()
    # Each person's own code mirror (mirrors.py), on a hub where people sign in.
    mirrors = command == "hub" and users is not None and mirrors_enabled()

    app.state._auth_rt = _AuthRt(
        users=users,
        command=command,
        method=method,
        tokens=tokens,
        mirrors=mirrors,
        run_identity_issuer=run_identity_issuer,
        live_attempt_check=live_attempt_check,
        handoff_redeemer=handoff_redeemer,
        sessions=sessions,
        oidc_cfg=oidc_cfg,
        provider=provider,
        apps_cfg=apps_cfg,
        oidc_origin="{0.scheme}://{0.netloc}".format(urlsplit(oidc_cfg.public_url)) if oidc_cfg is not None else "",
    )
    app.router.routes.extend(_common_auth_routes())

    if oidc_cfg is not None and sessions is not None and provider is not None:
        app.router.routes.extend(_oidc_routes_cached())

    if not headers and not api_token and oidc_cfg is None:
        return
    browser_open = _browser_open() if api_token and not headers and oidc_cfg is None else False

    # API clients send `Authorization: Bearer <token>`; browsers open
    # `/?token=<token>` once and get an HttpOnly cookie (EventSource can't
    # send headers). With EXUVIA_BROWSER_AUTH=open (a hub on a private
    # network), every page load hands out the cookie, so people never type
    # the token; the API still turns away callers that have neither cookie
    # nor token, and SameSite=Lax keeps other sites from riding the cookie.
    #
    # With EXUVIA_AUTH=headers a proxy in front has signed the person in and
    # says who they are on every request, the page and the API alike. The API
    # token, when set, still lets agents and MCP clients in without them.
    def give_cookie(request: Request, resp: Any) -> Any:
        assert api_token
        resp.set_cookie("exuvia_token", api_token, httponly=True, samesite="lax",
                        secure=request.url.scheme == "https")
        return resp

    def is_api(path: str) -> bool:
        return path.startswith("/api/") or bool(_HUB_API.match(path)) or bool(_MCP_PATH.match(path))

    def rejected_bearer(request: Request, sent: str) -> JSONResponse:
        """Distinct 401 when an API/MCP caller presented ``Authorization: Bearer ...``
        that matched neither a valid ``exv_...`` agent token nor ``api_token``.
        Never echoes ``sent``."""
        unset = _unset_variable(sent)
        if unset is not None:
            wanted = (
                "an agent token (exv_...) from the account menu (Connect an agent)"
                + (" or the server API token" if api_token else "")
                if tokens else "the server's API token"
            )
            what = "empty" if not sent else f"an unexpanded ${unset}" if unset else "an unexpanded ${...}"
            detail = (
                f"No token was sent (Authorization: Bearer was {what}). "
                f"Is {unset or 'EXUVIA_API_TOKEN'} set in this environment? An MCP config such as a project "
                ".mcp.json fills the token in from an environment variable when the session starts; it must hold "
                f"{wanted}. For Claude Code on the web, set it in the cloud environment's settings and start a "
                "new session."
            )
            return JSONResponse({"detail": detail}, status_code=401)
        if sent.startswith(TOKEN_PREFIX):
            if tokens:
                detail = (
                    "Authorization: Bearer token was rejected: this exv_... agent token is not valid on this hub "
                    "(it may be revoked or from another hub; make a new one in the account menu under Connect an agent)"
                )
            elif api_token:
                detail = "Authorization: Bearer token was rejected: it does not match this server's API token"
            else:
                detail = "Authorization: Bearer token was rejected: personal tokens are disabled on this server"
        else:
            host = _request_host(request, oidc_cfg.public_url if oidc_cfg else None)
            target = f" to {host}" if host else " to this hub's host"
            if tokens:
                expected = "an agent token (exv_...) or the server API token" if api_token else "an agent token (exv_...)"
                detail = (
                    f"Authorization: Bearer token was rejected: expected {expected}, not a non-exv_ value. "
                    f"If using a proxy-injected secret (such as an Antigravity Network secret), set its Allowed host{target}."
                )
            else:
                detail = (
                    "Authorization: Bearer token was rejected: it does not match this server's API token. "
                    f"If using a proxy-injected secret (such as an Antigravity Network secret), set its Allowed host{target}."
                )
        return JSONResponse({"detail": detail}, status_code=401)

    def unidentified(path: str, request: Request | None = None) -> Any:
        if request is not None and is_api(path):
            sent = _bearer_token(request)
            if sent is not None:
                return rejected_bearer(request, sent)
        if headers is not None:
            why = (f"not signed in: exuvia expects the {' or '.join(headers.names)} "
                   "header from the sign-in proxy in front of it")
        else:
            assert oidc_cfg is not None
            why = f"not signed in: open {oidc_cfg.public_url} in a browser to sign in"
        detail = why + (
            "; agents and scripts send an agent token (Authorization: Bearer exv_...) from the hub's account menu (Connect an agent)"
            if tokens and is_api(path) else ""
        )
        if is_api(path):
            return JSONResponse({"detail": detail}, status_code=401)
        return HTMLResponse(f"<!doctype html><title>exuvia: not signed in</title><p>{html.escape(detail)}.</p>",
                            status_code=401)

    def disabled(path: str) -> Any:
        detail = "your exuvia account is disabled: ask an admin to enable it"
        if is_api(path):
            return JSONResponse({"detail": detail}, status_code=403)
        return HTMLResponse(f"<!doctype html><title>exuvia: disabled</title><p>{html.escape(detail)}.</p>",
                            status_code=403)

    async def link_for(request: Request, path: str) -> str | None:
        """The hub project a share link on this request opens, when the
        request is for that project's page or API (sharing.py). Browsers
        carry it in a cookie scoped to the project's path (set by /s/<token>);
        scripts can send it as ``X-Exuvia-Link``. Never for MCP."""
        if sharing is None or _MCP_PATH.match(path):
            return None
        m = _HUB_PROJECT_PATH.match(path)
        token = request.cookies.get(LINK_COOKIE) or request.headers.get("x-exuvia-link")
        if not m or not looks_like_link(token):
            return None
        pid = await asyncio.to_thread(sharing.link_project, token)
        return pid if pid == m.group(1) else None

    def acting(request: Request, role: str | None) -> tuple[str, ...]:
        """Where an admin's request uses their admin access (auth.acting_on)."""
        return auth.acting_on(role, request.headers.get(auth.ADMIN_HEADER), request.cookies.get(auth.ADMIN_COOKIE))

    def challenge(request: Request, path: str) -> Any:
        """No credentials, with OIDC: a browser opening a page is sent to sign
        in and back to it (on an app's host, through the hub); an API or MCP
        call, or anything else, gets a 401, never a redirect."""
        if is_api(path) or not _wants_page(request):
            return unidentified(path, request)
        shown = _shown_path(request) + (f"?{request.url.query}" if request.url.query else "")
        host_app = request.scope.get(APP_SCOPE)
        if host_app is not None and apps_cfg is not None:
            assert oidc_cfg is not None
            # The code the hub sends back works only in the browser holding
            # this cookie (set here, on the app's own host), so a code someone
            # passes on can't sign another person in as them.
            browser = oidc.cookie_value(request.cookies.get(oidc_cfg.app_cookie)) or secrets.token_urlsafe(32)
            ask = {"app": host_app["name"], "next": shown, "bind": oidc.bind_of(browser)}
            resp = RedirectResponse(apps_cfg.hub_url + oidc.APP_PATH + "?" + urlencode(ask), 302)
            resp.set_cookie(oidc_cfg.app_cookie, browser, max_age=oidc.LOGIN_SECONDS, **oidc_cfg.cookie_attrs)
            return resp
        return RedirectResponse(oidc.LOGIN_PATH + "?" + urlencode({"next": oidc.safe_next(shown)}), 302)

    @app.middleware("http")
    async def require_auth(request: Request, call_next: Callable[[Request], Awaitable[Any]]):
        path = request.url.path
        if path == "/healthz":  # liveness: no auth
            return await call_next(request)
        if path in run_identity.PUBLIC_PATHS:  # public JWKS and signed-assertion verify (run_identity.py)
            return await call_next(request)
        if path == agent_mcp.CLIENT_METADATA_PATH:  # public OAuth client metadata (CIMD, agent_mcp.py)
            return await call_next(request)
        if oidc_cfg is not None and path in oidc.PATHS:  # the sign-in itself (_oidc_routes)
            return await call_next(request)
        if path.startswith(dataapi.PREFIX):  # a data key, which the data API checks itself (dataapi.py)
            return await call_next(request)
        if path.startswith(transfer.LINK_PREFIX):  # an export link, which is its own credential (transfer.py)
            return await call_next(request)
        if auth.IN_PROCESS in request.scope:  # this process calling its own API, signed in already
            with auth.signed_in(request.scope[auth.IN_PROCESS]):
                return await call_next(request)
        # A hub with share links: the UI's static bundle (the same files the
        # package ships) and /s/<token>, which checks the link itself, are
        # open, so someone with a link and no sign-in can load the page.
        if sharing is not None and (path.startswith("/assets/") or path.startswith("/s/")):
            return await call_next(request)
        link = await link_for(request, path)
        ident = headers.identify(request.headers, request.client.host if request.client else None) if headers else None
        if ident is not None:
            if users is not None:  # recorded in the user list (see users.py)
                user = users.recent(ident) or await asyncio.to_thread(users.sign_in, ident)
                if user.disabled:
                    return disabled(path)
                ident = dataclasses.replace(ident, uid=user.id, role=user.role, acting=acting(request, user.role))
            with auth.signed_in(dataclasses.replace(ident, link=link)):
                return await call_next(request)
        # A browser signed in through the OIDC provider (oidc.py): its session cookie.
        raw = request.cookies.get(oidc_cfg.session_cookie) if oidc_cfg is not None and sessions is not None else None
        if raw and sessions is not None:
            user = await asyncio.to_thread(sessions.lookup, raw)
            if user is not None:
                if user.disabled:
                    return disabled(path)
                ident = auth.Identity(user=user.name, email=user.email, method="oidc", uid=user.id, role=user.role,
                                      link=link, acting=acting(request, user.role))
                with auth.signed_in(ident):
                    return await call_next(request)
        # A scoped data publisher token (publishers.py, exp_...): permits only
        # push/retract/batch/cascade on its approved project & push nodes.
        from . import publishers as pub_mod

        bearer = _bearer_token(request)
        if bearer and pub_mod.looks_like_token(bearer):
            grant = await asyncio.to_thread(publishers.by_token, bearer) if publishers is not None else None
            if grant is None:
                return JSONResponse(
                    {
                        "detail": (
                            "Authorization: Bearer token was rejected: this exp_... publisher token "
                            "is invalid or has been revoked"
                        )
                    },
                    status_code=401,
                )
            if not _publisher_scope(request, grant.project):
                return JSONResponse(
                    {
                        "detail": (
                            f"this publisher token is scoped to pushing approved nodes of project "
                            f"{grant.project} and cannot access {request.method} {path}"
                        )
                    },
                    status_code=403,
                )
            ident = auth.Identity(
                user=f"publisher:{grant.name}",
                email=None,
                method="publisher",
                uid=None,
                role="member",
                publisher=grant.as_identity_dict(),
            )
            with auth.signed_in(ident):
                return await call_next(request)
        # An agent token (users.py): signed in as the person who made it,
        # from anywhere, since MCP clients and scripts can't pass the proxy.
        if tokens and bearer and looks_like_token(bearer):
            owner = await asyncio.to_thread(users.by_token, bearer)
            if owner is not None:
                if owner.disabled:
                    return disabled(path)
                ident = auth.Identity(user=owner.name, email=owner.email, method="token", uid=owner.id, role=owner.role,
                                      link=link, acting=acting(request, owner.role))
                with auth.signed_in(ident):
                    return await call_next(request)
        # A share link alone: read-only access to its one project, as nobody
        # in particular. The hub's API token, when the request has it too, wins.
        if link is not None and not (api_token and _token_ok(request, api_token)):
            with auth.signed_in(auth.Identity(user=None, email=None, method="link", link=link)):
                return await call_next(request)
        # A render pass (the headless browser drawing one view): strictly
        # scoped to the target view's page and reads (never mutations, exports,
        # raw nodes, tools, MCP, or other views/projects). On a hub, carries
        # the requesting signed-in user's uid so policy-protected views enforce
        # that principal's exact access (and re-checks user existence/disabled
        # status on every request). Anything outside its scope is refused (403).
        given = request.headers.get(auth.RENDER_PASS_HEADER)
        if render_passes is not None and given and not (api_token and _token_ok(request, api_token)):
            rpass = await asyncio.to_thread(render_passes.lookup, given)
            if rpass is not None:
                if not _render_scope(request, project=rpass.project, view=rpass.view):
                    return JSONResponse({"detail": "a render pass only reads a view's page"}, status_code=403)
                if rpass.uid is not None:
                    if users is None:
                        return JSONResponse({"detail": "a render pass requires a valid signed-in user"}, status_code=403)
                    owner = await asyncio.to_thread(users.get, rpass.uid)
                    if owner is None or owner.disabled:
                        return disabled(path) if owner is not None else JSONResponse(
                            {"detail": "render pass user no longer exists"}, status_code=403
                        )
                    r_ident = auth.Identity(
                        user=owner.name,
                        email=owner.email,
                        method="render",
                        uid=owner.id,
                        role=owner.role,
                        link=None,
                        acting=rpass.acting,
                    )
                else:
                    r_ident = auth.Identity(user=None, email=None, method="link")
                with auth.signed_in(r_ident):
                    return await call_next(request)
        if oidc_cfg is not None and not (api_token and (_token_ok(request, api_token) or (
                "token" in request.query_params and not is_api(path)))):
            return challenge(request, path)  # nor with the API token, which still lets scripts in
        if not api_token:  # header auth alone: nobody gets in without the headers
            return unidentified(path, request)
        qs_token = request.query_params.get("token")
        if qs_token is not None and not is_api(path):
            if not hmac.compare_digest(qs_token.encode(), api_token.encode()):
                return JSONResponse({"detail": "bad token"}, status_code=401)
            return give_cookie(request, RedirectResponse(_shown_path(request)))
        if is_api(path):
            if not _token_ok(request, api_token):
                if bearer is not None:
                    return rejected_bearer(request, bearer)
                if headers or oidc_cfg is not None:
                    return unidentified(path, request)
                return JSONResponse({"detail": "unauthorized"}, status_code=401)
            return await call_next(request)
        resp = await call_next(request)
        if browser_open and request.cookies.get("exuvia_token") != api_token:
            give_cookie(request, resp)
        return resp


def _oidc_routes_cached() -> list[Any]:
    """The OIDC sign-in's own pages (oidc.py), which need no session:

    * ``GET /auth/login?next=<path>``: off to the provider, and back to
      ``next`` (a path on this host) once signed in.
    * ``GET /auth/callback``: where the provider sends the browser back.
    * ``POST /auth/logout``: ends the session, and the provider's (its
      end_session_endpoint), then ``/auth/signed-out``. A GET asks first.
    * ``GET /auth/signed-out``: says so, with a way to sign in again, and
      does not sign in by itself.
    * ``GET /auth/app?app=<name>&next=<path>&bind=<hash>`` (the hub's host)
      and ``GET /auth/accept?code=`` (an app's host): a browser on an app's
      own host signed in there through its session on the hub. ``bind`` is
      the hash of the app host's cookie in that browser (``challenge``), so
      only that browser can use the code."""
    global _OIDC_ROUTES
    if _OIDC_ROUTES is not None:
        return _OIDC_ROUTES
    r = APIRouter()

    def _rt() -> _AuthRt:
        return current_state("_auth_rt")

    async def signed_in_user(request: Request, rt: _AuthRt) -> Any:
        assert rt.sessions is not None and rt.oidc_cfg is not None
        user = await asyncio.to_thread(rt.sessions.lookup, request.cookies.get(rt.oidc_cfg.session_cookie))
        return user if user is not None and not user.disabled else None

    def refused(title: str, why: str, status: int, next_path: str = "/") -> HTMLResponse:
        return _page(title, f"<p>{html.escape(why)}</p>" + _sign_in_again(next_path), status)

    @r.get(oidc.LOGIN_PATH, include_in_schema=False)
    async def oidc_login(request: Request, next: str = "/") -> Any:
        rt = _rt()
        cfg, provider, sessions = rt.oidc_cfg, rt.provider, rt.sessions
        assert cfg is not None and provider is not None and sessions is not None
        kw = cfg.cookie_attrs
        target = oidc.safe_next(next)
        if await signed_in_user(request, rt) is not None:
            return RedirectResponse(target, 303)
        # Ties the provider's answer to this browser: a sign-in started
        # elsewhere (someone else's link to the callback) is not finished here.
        browser = oidc.cookie_value(request.cookies.get(cfg.browser_cookie)) or secrets.token_urlsafe(32)
        try:
            state, login = await asyncio.to_thread(sessions.start_login, browser, target)
        except RuntimeError as e:
            return _page("Try again soon", f"<p>{html.escape(str(e))}</p>", 503)
        try:
            url = await provider.authorize_url(state, login.nonce, login.verifier)
        except oidc.ProviderError as e:
            return _page("Can't sign in right now", f"<p>{html.escape(str(e))}</p>" + _sign_in_again(target), 502)
        resp = RedirectResponse(url, 302)
        resp.set_cookie(cfg.browser_cookie, browser, max_age=oidc.LOGIN_SECONDS, **kw)
        return resp

    @r.get(oidc.CALLBACK_PATH, include_in_schema=False)
    async def oidc_callback(request: Request) -> Any:
        rt = _rt()
        cfg, provider, sessions, users = rt.oidc_cfg, rt.provider, rt.sessions, rt.users
        assert cfg is not None and provider is not None and sessions is not None and users is not None
        kw = cfg.cookie_attrs
        q = request.query_params
        if q.get("error"):  # the provider's own: access_denied, login_required, ...
            # Only the code, never error_description: anyone can make a link
            # to this page, and it would show their words as exuvia's.
            said = q["error"] if re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", q["error"]) else "an error"
            return refused("Sign-in didn't finish", f"The sign-in provider answered {said}.", 401)
        state, code = q.get("state"), q.get("code")
        if not state or not code:
            return refused("Sign-in didn't finish", "The sign-in provider sent no code back.", 400)
        if q.get("iss") not in (None, cfg.issuer):  # RFC 9207: an answer from another provider
            return refused("Sign-in refused", "The answer came from another sign-in provider.", 400)
        login = await asyncio.to_thread(
            sessions.finish_login, state, oidc.cookie_value(request.cookies.get(cfg.browser_cookie))
        )
        if login is None:
            return refused("Sign-in expired", "This sign-in has expired, was already used, or was started in "
                           "another browser.", 400)
        try:
            tokens = await provider.exchange(code, login.verifier)
            claims = await provider.verify(tokens["id_token"], login.nonce)
            if cfg.username_claim not in claims or "email" not in claims or (
                cfg.needs_groups and cfg.groups_claim not in claims
            ):  # a claim only userinfo has
                info = await provider.userinfo(str(tokens.get("access_token") or ""), claims["sub"])
                claims = {**info, **claims}
        except oidc.ProviderError as e:
            return refused("Can't sign in right now", str(e), 502, login.next)
        except oidc.TokenError as e:
            return refused("Sign-in refused", f"The sign-in provider's ID token did not check out: {e}.", 401, login.next)
        email = oidc.verified_email(claims)
        name = oidc.username(claims, cfg.username_claim)
        log = getattr(request.app.state, "audit", None)  # the hub's (audit.py); serve has none

        async def note(outcome: str, uid: str | None = None, **detail: Any) -> None:
            if log is not None:
                await asyncio.to_thread(log.signed_in, name, uid, outcome, {"email": email, **detail})

        why = oidc.refusal(cfg, claims)
        if why is not None:
            await note("denied", reason=why)
            return refused("Sign-in refused", why, 403, login.next)
        try:
            user = await asyncio.to_thread(
                users.oidc_sign_in, cfg.issuer, claims["sub"], name, email, oidc.link_claims(claims),
                admin=oidc.admin_by_group(cfg, claims),
            )
        except LinkConflict as e:
            await note("denied", reason=str(e))
            return refused("Sign-in refused", str(e), 403, login.next)
        await note("denied" if user.disabled else "ok", user.id,
                   **({"reason": "the account is disabled"} if user.disabled else {"role": user.role}))
        if user.disabled:
            return _page("Account disabled", "<p>Your exuvia account is disabled: ask an admin to enable it.</p>", 403)
        old = request.cookies.get(cfg.session_cookie)
        if old:
            await asyncio.to_thread(sessions.end, old)
        raw = await asyncio.to_thread(sessions.create, user.id, cfg.session_hours, tokens["id_token"])
        resp = RedirectResponse(login.next, 303)
        resp.set_cookie(cfg.session_cookie, raw, max_age=int(cfg.session_hours * 3600), **kw)
        return resp

    @r.get(oidc.LOGOUT_PATH, include_in_schema=False)
    def oidc_logout_page() -> HTMLResponse:
        return _page("Sign out", f"<form method=post action='{oidc.LOGOUT_PATH}'>"
                     "<button type=submit style='font:inherit;padding:.4rem 1rem'>Sign out of exuvia</button></form>")

    @r.post(oidc.LOGOUT_PATH, include_in_schema=False)
    async def oidc_logout(request: Request) -> Any:
        rt = _rt()
        cfg, provider, sessions = rt.oidc_cfg, rt.provider, rt.sessions
        assert cfg is not None and provider is not None and sessions is not None
        kw = cfg.cookie_attrs
        # Only from exuvia's own pages: another site (an app's host included)
        # can't sign someone out.
        sent_from = request.headers.get("origin")
        if sent_from and sent_from != rt.oidc_origin:
            return _page("Not signed out", "<p>A sign-out has to come from exuvia's own page.</p>", 403)
        raw = request.cookies.get(cfg.session_cookie)
        id_token = await asyncio.to_thread(sessions.id_token, raw)
        await asyncio.to_thread(sessions.end, raw)
        where = await provider.end_session_url(id_token) if raw else None
        resp = RedirectResponse(where or oidc.SIGNED_OUT_PATH, 303)
        resp.delete_cookie(cfg.session_cookie, **kw)
        return resp

    @r.get(oidc.SIGNED_OUT_PATH, include_in_schema=False)
    def oidc_signed_out() -> HTMLResponse:
        return _page("Signed out", "<p>You have signed out of exuvia.</p>" + _sign_in_again("/"))

    @r.get(oidc.APP_PATH, include_in_schema=False)
    async def oidc_app(request: Request, app_name: str = Query("", alias="app"), next: str = "/",
                       bind: str = "") -> Any:
        rt = _rt()
        cfg, sessions, apps_cfg = rt.oidc_cfg, rt.sessions, rt.apps_cfg
        assert cfg is not None and sessions is not None
        name = app_name.strip().lower()
        if apps_cfg is None or not APP_NAME.match(name) or name == apps_cfg.hub_label:
            raise HTTPException(404, "not found")
        target = oidc.safe_next(next)
        if oidc.bind_value(bind) is None:  # not sent by the app's host: start there, where its cookie is set
            return RedirectResponse(apps_cfg.url(name) + target.lstrip("/"), 302)
        raw = request.cookies.get(cfg.session_cookie)
        code = await asyncio.to_thread(sessions.issue_code, raw, name, bind, target) if raw else None
        if code is None:  # not signed in on the hub yet: that first, then back here
            back = oidc.APP_PATH + "?" + urlencode({"app": name, "next": target, "bind": bind})
            return RedirectResponse(oidc.LOGIN_PATH + "?" + urlencode({"next": back}), 302)
        return RedirectResponse(apps_cfg.url(name) + oidc.ACCEPT_PATH.lstrip("/") + "?" + urlencode({"code": code}), 302)

    @r.get(oidc.ACCEPT_PATH, include_in_schema=False)
    async def oidc_accept(request: Request, code: str = "") -> Any:
        rt = _rt()
        cfg, sessions, apps_cfg = rt.oidc_cfg, rt.sessions, rt.apps_cfg
        assert cfg is not None and sessions is not None
        kw = cfg.cookie_attrs
        name = apps_cfg.name_of(request.headers.get("host")) if apps_cfg is not None else None
        if name is None:
            raise HTTPException(404, "not found")
        got = await asyncio.to_thread(sessions.redeem_code, code, name, request.cookies.get(cfg.app_cookie))
        if got is None:
            return _page("Sign-in expired", "<p>This sign-in link has expired or was already used.</p>"
                         "<p><a href='/' style='font-weight:600'>Open the app again</a></p>", 400)
        raw, next_path = got
        resp = RedirectResponse(oidc.safe_next(next_path), 303)
        resp.set_cookie(cfg.session_cookie, raw, max_age=int(cfg.session_hours * 3600), **kw)
        resp.delete_cookie(cfg.app_cookie, **kw)
        return resp

    _OIDC_ROUTES = list(r.routes)
    return _OIDC_ROUTES
