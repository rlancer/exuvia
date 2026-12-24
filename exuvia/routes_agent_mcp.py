"""The HTTP side of the built-in agent's outside MCP servers (agent_mcp.py):
``_agent_mcp_routes`` adds ``/api/me/mcp`` (each person's servers, their
OAuth sign-in and its callback) and ``/api/mcp/presets`` (the servers an
admin offers everyone); ``_open_agent_mcp`` opens the lists beside the
user list. Both app shapes (server.py) install them. Kept apart from
agent_mcp.py, which the agent imports, so that it does not load FastAPI."""

from __future__ import annotations

import asyncio
import html
import json
from typing import Any, Callable
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel

from . import auth
from .agent_mcp import (
    CALLBACK_PATH,
    CLIENT_METADATA_PATH,
    McpServers,
    client_metadata_document,
    discover_catalog,
    finish_sign_in,
    open_mcp_servers,
    private_allowed,
    probe,
    sign_in,
)
from .agent_mcp import enabled as agent_mcp_enabled
from .routes_auth import _auth_method, _operator_or_admin
from .routes_integrations import _request_origin
from .users import UserStore


class McpServerReq(BaseModel):
    url: str | None = None  # required for a new server
    # Merged into the server's headers: a value sets one, null removes it,
    # and headers left out keep their values (secrets need not be retyped).
    headers: dict[str, str | None] | None = None
    enabled: bool | None = None


class McpPresetReq(BaseModel):
    url: str
    description: str = ""
    # The header names each person fills in when they connect: no values.
    headers: list[str] = []


class McpConnectReq(BaseModel):
    # A value for each header the preset asks for.
    headers: dict[str, str] | None = None


class McpSignInReq(BaseModel):
    # The page's origin (https://exuvia.example.com): the OAuth callback is
    # sent there, so it is where the person's browser reaches this server.
    origin: str | None = None
    # The page to come back to after the sign-in, when it runs in that page's
    # tab (a browser that blocks the popup). Only a page on ``origin``.
    back: str | None = None


def _open_agent_mcp(local: Any, users: UserStore | None) -> McpServers:
    """The people's MCP server lists (agent_mcp.py), beside the user list."""
    return open_mcp_servers(local, people=users is not None, allow_private=private_allowed(_auth_method()))


def _agent_mcp_routes(app: FastAPI, store: McpServers, is_admin: Callable[[], bool] = _operator_or_admin) -> None:
    """``/api/me/mcp``: the MCP servers the built-in agent connects to when
    this person talks to it (agent_mcp.py). Header values go in and never
    come back out: a listing shows each header's name and last 4 characters.
    ``/api/mcp/presets``: the servers an admin offers everyone, which each
    person connects to from their own list (``is_admin``: who may change them)."""

    def owner(write: bool = False) -> str:
        if not agent_mcp_enabled():
            raise HTTPException(404, "MCP servers for the agent are off on this server (EXUVIA_AGENT_MCP=off)")
        ident = auth.current()
        who = store.owner()
        if who is None:
            raise HTTPException(403, "MCP servers belong to a signed-in person: sign in through the proxy")
        if write and ident is not None and ident.method == "token":
            raise HTTPException(403, "an agent token can't change MCP servers: sign in through the proxy")
        return who

    @app.get("/api/me/mcp")
    def mcp_list() -> dict[str, Any]:
        """This person's MCP servers. ``shared``: true on a server nobody
        signs in to, where everyone who can open it shares one list.
        ``private``: whether servers may point at private addresses."""
        who = owner()
        return {
            "servers": store.list(who), "shared": not store.people, "private": store.allow_private,
            "presets": store.presets(), "can_edit_presets": can_edit_presets(),
        }

    def can_edit_presets() -> bool:
        """An admin (or the operator), but not through an agent token."""
        ident = auth.current()
        return is_admin() and not (ident is not None and ident.method == "token")

    def require_preset_admin() -> None:
        if not agent_mcp_enabled():
            raise HTTPException(404, "MCP servers for the agent are off on this server (EXUVIA_AGENT_MCP=off)")
        if not can_edit_presets():
            raise HTTPException(403, "only an admin can change the MCP servers on offer: everyone sees them")

    @app.get("/api/mcp/presets")
    def mcp_presets() -> dict[str, Any]:
        """The MCP servers on offer to everyone, the bundled catalog, and whether the caller may change them."""
        if not agent_mcp_enabled():
            raise HTTPException(404, "MCP servers for the agent are off on this server (EXUVIA_AGENT_MCP=off)")
        return {"presets": store.presets(), "catalog": discover_catalog(), "can_edit": can_edit_presets()}

    @app.put("/api/mcp/presets/{name}")
    def mcp_preset_put(name: str, body: McpPresetReq) -> dict[str, Any]:
        """Offer an MCP server to everyone, or change one on offer (admins)."""
        require_preset_admin()
        try:
            return store.put_preset(name, url=body.url, description=body.description, headers=body.headers)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

    @app.delete("/api/mcp/presets/{name}")
    def mcp_preset_delete(name: str) -> dict[str, Any]:
        """Stop offering a server (admins). Whoever connected to it keeps their copy."""
        require_preset_admin()
        if not store.delete_preset(name):
            raise HTTPException(404, f"no MCP server {name} on offer")
        return {"ok": True}

    @app.post("/api/me/mcp/presets/{name}/connect")
    def mcp_connect(name: str, body: McpConnectReq | None = None) -> dict[str, Any]:
        """Put a server on offer on this person's list, with the header
        values it asks for: the agent uses it from their next message on."""
        who = owner(write=True)
        try:
            return store.connect(who, name, body.headers if body else None)
        except LookupError as e:
            raise HTTPException(404, str(e)) from e
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

    @app.put("/api/me/mcp/{name}")
    def mcp_put(name: str, body: McpServerReq) -> dict[str, Any]:
        """Add an MCP server (``url`` required) or change one."""
        who = owner(write=True)
        try:
            return store.put(who, name, url=body.url, headers=body.headers, enabled=body.enabled)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

    @app.delete("/api/me/mcp/{name}")
    def mcp_delete(name: str) -> dict[str, Any]:
        who = owner(write=True)
        if not store.delete(who, name):
            raise HTTPException(404, f"no MCP server {name}")
        return {"ok": True}

    @app.post("/api/me/mcp/{name}/test")
    async def mcp_test(name: str) -> dict[str, Any]:
        """Connect to a saved server and list its tools: ``{ok, tools}`` or
        ``{ok: false, error}``."""
        who = owner()
        server = await asyncio.to_thread(store.get, who, name)
        if server is None:
            raise HTTPException(404, f"no MCP server {name}")
        return await probe(server, allow_private=store.allow_private)

    @app.post("/api/me/mcp/{name}/oauth")
    async def mcp_sign_in(name: str, request: Request, body: McpSignInReq | None = None) -> dict[str, Any]:
        """Start an OAuth sign-in to a saved server (agent_mcp.py): ``{url}``,
        the page to open in a popup, which comes back to
        ``/api/me/mcp/oauth/callback``; or ``{ok, ...}`` when none was needed."""
        who = owner(write=True)
        server = await asyncio.to_thread(store.get, who, name)
        if server is None:
            raise HTTPException(404, f"no MCP server {name}")
        origin = (body.origin if body and body.origin else _request_origin(request)).rstrip("/")
        parts = urlsplit(origin)
        if parts.scheme not in ("http", "https") or not parts.netloc or parts.path or parts.query:
            raise HTTPException(400, "origin must be the page's origin, such as https://exuvia.example.com")
        back = body.back if body and body.back and body.back.startswith(origin + "/") else None
        return await sign_in(store, who, server, origin + CALLBACK_PATH, back)

    @app.delete("/api/me/mcp/{name}/oauth")
    def mcp_sign_out(name: str) -> dict[str, Any]:
        """Forget a server's OAuth sign-in (its tokens stay valid at the server until they run out)."""
        who = owner(write=True)
        if store.get(who, name) is None:
            raise HTTPException(404, f"no MCP server {name}")
        store.set_oauth(who, name, None)
        return {"ok": True}

    @app.get(CLIENT_METADATA_PATH, include_in_schema=False)
    def mcp_oauth_client_metadata(request: Request) -> JSONResponse:
        """Public OAuth Client ID Metadata Document (CIMD) for agent MCP sign-in."""
        if not agent_mcp_enabled():
            raise HTTPException(404, "MCP servers for the agent are off on this server (EXUVIA_AGENT_MCP=off)")
        return JSONResponse(
            client_metadata_document(_request_origin(request)),
            headers={"Cache-Control": "public, max-age=3600"},
        )

    @app.get(CALLBACK_PATH)
    async def mcp_oauth_callback(
        state: str = "", code: str | None = None, iss: str | None = None, error: str | None = None,
        error_description: str | None = None,
    ) -> HTMLResponse:
        """Where the authorization server sends the browser back: finishes the
        sign-in, says how it went and tells the page that opened it."""
        who = owner()
        why = f"{error}: {error_description}" if error and error_description else error
        result = await finish_sign_in(who, state, code, iss, why)
        name = html.escape(str(result.get("name", "the server")))
        if result.get("ok"):
            n = len(result.get("tools", []))
            text = f"Signed in to {name}: {n} tool{'' if n == 1 else 's'}."
        else:
            text = f"Not signed in to {name}: {html.escape(str(result.get('error')))}"
        if result.get("back"):
            text += f' <a href="{html.escape(result["back"])}">Back to exuvia</a>'
        message = json.dumps({"type": "exuvia-mcp-oauth", **result}).replace("<", "\\u003c")
        return HTMLResponse(
            "<!doctype html><meta charset=utf-8><title>exuvia: MCP sign-in</title>"
            '<meta name=viewport content="width=device-width">'
            f'<body style="font:15px system-ui,sans-serif;margin:2rem;max-width:36rem"><p>{text}</p>'
            f"<script>const m = {message};"
            "try { if (window.opener) window.opener.postMessage(m, location.origin); } catch (e) {}"
            "if (window.opener) { if (m.ok) setTimeout(() => window.close(), 1200); }"
            "else if (m.back) setTimeout(() => location.replace(m.back), m.ok ? 1200 : 6000);</script>"
        )
