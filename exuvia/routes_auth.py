"""Who gets in, for both app shapes (``exuvia serve`` and ``exuvia hub``):
``_install_common`` adds CORS, the routes about the signed-in person and the
user list (``/api/me``, agent tokens, ``/api/people``, ``/api/about``,
``/api/users``) and the middleware that signs each request in (EXUVIA_AUTH:
a sign-in proxy's headers, an agent token, a hub's share link or the API
token). With the helpers the hub's pages use too (``_token_ok``,
``_browser_open``, ``_auth_method``, ``_operator_or_admin``)."""

from __future__ import annotations

import asyncio
import dataclasses
import hmac
import html
import os
import re
from typing import Any, Awaitable, Callable

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel

from . import about as about_mod, auth, dataapi, hosting
from .mirrors import enabled as mirrors_enabled
from .routes_apps import APP_SCOPE
from .sharing import LINK_COOKIE, looks_like_link
from .users import UserStore, looks_like_token


class UserPatch(BaseModel):
    role: str | None = None  # admin | member
    disabled: bool | None = None


class TokenReq(BaseModel):
    name: str = ""  # what the token is for: "laptop", "Claude Code", ...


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
    r"|^/api/(project|events|view-runtime/runtime\.js|views/[^/]+(/packages|/data/[^/]+)?|docs/.+)$"
)
_RENDER_POSTS = re.compile(r"^/api/views/[^/]+/(query|refresh)$")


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


def _browser_open() -> bool:
    """EXUVIA_BROWSER_AUTH: `token` (default: a browser enters the token once) or `open`."""
    mode = os.environ.get("EXUVIA_BROWSER_AUTH", "token").strip().lower() or "token"
    if mode not in ("token", "open"):
        raise SystemExit(f"EXUVIA_BROWSER_AUTH must be token or open, not {mode!r}")
    return mode == "open"


def _auth_method() -> str:
    """How this server lets people in: ``headers`` (a sign-in proxy),
    ``token`` (the shared API token) or ``none``."""
    return "headers" if auth.header_auth() else ("token" if os.environ.get("EXUVIA_API_TOKEN") else "none")


def _operator_or_admin() -> bool:
    """An admin, or the operator (the API token, or a server nobody signs in to)."""
    ident = auth.current()
    return ident is None or ident.role == "admin"


def _render_scope(request: Request) -> bool:
    """Whether a request is one a render pass lets in (_RENDER_GETS, _RENDER_POSTS)."""
    path = request.url.path
    if "/." in path:  # no way out of /assets
        return False
    if request.method in ("GET", "HEAD"):
        return bool(_RENDER_GETS.match(path))
    return request.method == "POST" and bool(_RENDER_POSTS.match(path))


def _install_common(app: FastAPI, users: UserStore | None, command: str = "serve", sharing: Any = None,
                    render_passes: auth.RenderPasses | None = None) -> None:
    """CORS, who is signed in (EXUVIA_AUTH) and the optional shared-secret
    auth, for both app shapes. ``users`` is the user list each sign-in is
    recorded in (None when nobody signs in: EXUVIA_AUTH=token). ``command``
    is the CLI command this app is (``serve`` or ``hub``). ``sharing`` is a
    hub's sharing rules (sharing.py), whose share links let a request into
    one project without signing in. ``render_passes``: a single project's
    passes for the headless browser (auth.RenderPasses), which let it read
    a view's page without signing in."""
    origins = [o for o in os.environ.get("EXUVIA_CORS_ORIGINS", "").split(",") if o]
    if origins:  # e.g. https://lobster.mp when embedded in another app
        app.add_middleware(CORSMiddleware, allow_origins=origins, allow_methods=["*"], allow_headers=["*"])

    headers = auth.header_auth()
    api_token = os.environ.get("EXUVIA_API_TOKEN")
    method = _auth_method()
    hosting.check()  # a malformed hosting setting stops the server here, not on a request
    # People's own credentials (agent tokens; data keys in dataapi.py), unless EXUVIA_TOKENS=off.
    tokens = users is not None and hosting.tokens_enabled()
    # Each person's own code mirror (mirrors.py), on a hub where people sign in.
    mirrors = command == "hub" and users is not None and mirrors_enabled()

    @app.get("/api/me")
    def me() -> dict[str, Any]:
        """Who this request is from: ``user`` is null for a caller with only
        the API token (or on a server with no auth). ``auth`` is how this
        server identifies people: ``headers``, ``token`` or ``none``.
        ``tokens``: whether people can make agent tokens and data keys here
        (/api/me/tokens, /api/data-keys); ``mirrors``: whether each person
        can mirror their code (/api/mirror). ``host``: what an app hosting
        this server adds (hosting.py): a ``home`` link, project ``actions``
        and whether ``project_ids`` are ``chosen`` or ``generated``."""
        ident = auth.current()
        return {"auth": method, "user": ident.as_dict() if ident else None, "tokens": tokens, "mirrors": mirrors,
                "host": hosting.described()}

    def token_owner() -> tuple[UserStore, str]:
        """The user list and the signed-in person's id, for managing their own
        agent tokens. A request made with an agent token can't: a leaked token
        must not be able to mint more."""
        if users is None:
            raise HTTPException(404, "no agent tokens: nobody signs in on this server (see EXUVIA_AUTH)")
        if not tokens:
            raise HTTPException(404, "agent tokens are off on this server (EXUVIA_TOKENS=off)")
        ident = auth.current()
        if ident is None or not ident.uid:
            raise HTTPException(403, "agent tokens belong to a signed-in person: sign in through the proxy")
        if ident.method == "token":
            raise HTTPException(403, "an agent token can't manage tokens: sign in through the proxy")
        return users, ident.uid

    @app.get("/api/me/tokens")
    def tokens_list() -> dict[str, Any]:
        """The signed-in person's agent tokens (names and hints, never the tokens)."""
        store, uid = token_owner()
        return {"tokens": store.tokens(uid)}

    @app.post("/api/me/tokens", status_code=201)
    def tokens_create(body: TokenReq) -> dict[str, Any]:
        """A new agent token for the signed-in person. ``token`` is in this
        answer only: it is not kept, so it can't be shown again."""
        store, uid = token_owner()
        row, token = store.create_token(uid, body.name)
        return {**row, "token": token}

    @app.delete("/api/me/tokens/{tid}")
    def tokens_revoke(tid: str) -> dict[str, Any]:
        """Revoke one of the signed-in person's agent tokens."""
        store, uid = token_owner()
        if not store.revoke_token(uid, tid):
            raise HTTPException(404, f"no token {tid}")
        return {"ok": True}

    @app.get("/api/people")
    def people(q: str = "", limit: int = 20) -> dict[str, Any]:
        """Enabled users whose name or email contains ``q``: id, name and
        email, for choosing who to share a project with. For anyone signed in
        (and the operator); not for a request let in by a share link alone."""
        if users is None:
            raise HTTPException(404, "no user list: nobody signs in on this server (see EXUVIA_AUTH)")
        ident = auth.current()
        if ident is not None and not ident.uid:
            raise HTTPException(403, "sign in to look people up")
        return {"people": users.search(q, max(1, min(limit, 100)))}

    @app.get("/api/about")
    async def about(refresh: bool = False) -> dict[str, Any]:
        """The running version, how it was installed (``deployed`` or a local
        install) and whether a newer release is out, for the help menu. The
        check against PyPI is cached; ``refresh`` asks again (at most once a
        minute). ``EXUVIA_UPDATE_CHECK=off`` turns it off."""
        return await about_mod.about(refresh, command)

    def admin_users() -> UserStore:
        """The user list, for an admin: a signed-in admin, or a caller with
        the API token (the operator)."""
        if users is None:
            raise HTTPException(404, "no user list: nobody signs in on this server (see EXUVIA_AUTH)")
        ident = auth.current()
        if ident is not None and ident.role != "admin":
            raise HTTPException(403, "admins only")
        return users

    @app.get("/api/users")
    def users_list() -> dict[str, Any]:
        """Everyone who has signed in, most recently seen first."""
        return {"users": admin_users().list()}

    @app.patch("/api/users/{uid}")
    def users_update(uid: str, body: UserPatch) -> dict[str, Any]:
        """Make someone an admin or a member, or disable / re-enable them."""
        store = admin_users()
        ident = auth.current()
        if ident is not None and ident.uid == uid and (body.role == "member" or body.disabled):
            raise HTTPException(400, "you cannot demote or disable yourself; ask another admin")
        try:
            return store.update(uid, role=body.role, disabled=body.disabled).as_dict()
        except KeyError:
            raise HTTPException(404, f"no user {uid}") from None
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

    if not headers and not api_token:
        return
    browser_open = _browser_open() if api_token and not headers else False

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

    def unidentified(path: str) -> Any:
        assert headers is not None
        detail = (
            f"not signed in: exuvia expects the {headers.user_header} or {headers.email_header} "
            "header from the sign-in proxy in front of it"
            + ("; agents and scripts send an agent token (Authorization: Bearer exv_...) from the hub's account menu (Connect an agent)"
               if tokens and is_api(path) else "")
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

    @app.middleware("http")
    async def require_auth(request: Request, call_next: Callable[[Request], Awaitable[Any]]):
        path = request.url.path
        if path == "/healthz":  # liveness: no auth
            return await call_next(request)
        if path.startswith(dataapi.PREFIX):  # a data key, which the data API checks itself (dataapi.py)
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
                ident = dataclasses.replace(ident, uid=user.id, role=user.role)
            with auth.signed_in(dataclasses.replace(ident, link=link)):
                return await call_next(request)
        # An agent token (users.py): signed in as the person who made it,
        # from anywhere, since MCP clients and scripts can't pass the proxy.
        bearer = request.headers.get("authorization", "")
        if tokens and bearer[:7].lower() == "bearer " and looks_like_token(bearer[7:].strip()):
            owner = await asyncio.to_thread(users.by_token, bearer[7:].strip())
            if owner is not None:
                if owner.disabled:
                    return disabled(path)
                ident = auth.Identity(user=owner.name, email=owner.email, method="token", uid=owner.id, role=owner.role,
                                      link=link)
                with auth.signed_in(ident):
                    return await call_next(request)
        # A share link alone: read-only access to its one project, as nobody
        # in particular. The hub's API token, when the request has it too, wins.
        if link is not None and not (api_token and _token_ok(request, api_token)):
            with auth.signed_in(auth.Identity(user=None, email=None, method="link", link=link)):
                return await call_next(request)
        # A render pass (a single project's headless browser, drawing a view):
        # the view's page and what it reads, as nobody in particular, like a
        # share link alone. Anything else it asks for is refused, as a hub
        # refuses a viewer (403: the page carries on without it, where a 401
        # would have it ask the person to sign in again). With an API token
        # the browser gets a pass, not the token; a request that has the
        # token too is the token's, as with a share link.
        given = request.headers.get(auth.RENDER_PASS_HEADER)
        if render_passes is not None and given and render_passes.admits(given) and \
                not (api_token and _token_ok(request, api_token)):
            if not _render_scope(request):
                return JSONResponse({"detail": "a render pass only reads a view's page"}, status_code=403)
            with auth.signed_in(auth.Identity(user=None, email=None, method="link")):
                return await call_next(request)
        if not api_token:  # header auth alone: nobody gets in without the headers
            return unidentified(path)
        qs_token = request.query_params.get("token")
        if qs_token is not None and not is_api(path):
            if not hmac.compare_digest(qs_token.encode(), api_token.encode()):
                return JSONResponse({"detail": "bad token"}, status_code=401)
            return give_cookie(request, RedirectResponse(_shown_path(request)))
        if is_api(path):
            if not _token_ok(request, api_token):
                if headers:
                    return unidentified(path)
                return JSONResponse({"detail": "unauthorized"}, status_code=401)
            return await call_next(request)
        resp = await call_next(request)
        if browser_open and request.cookies.get("exuvia_token") != api_token:
            give_cookie(request, resp)
        return resp
