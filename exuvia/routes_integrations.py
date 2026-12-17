"""HTTP routes for admin-configured external integrations (integrations.py)."""

from __future__ import annotations

import html
import json
import os
import time
from typing import Any, Callable
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from . import auth, integrations


def _request_origin(request: Request, explicit: str | None = None) -> str:
    if explicit:
        val = explicit.strip().rstrip("/")
        parts = urlsplit(val)
        if parts.scheme not in ("http", "https") or not parts.netloc or parts.path or parts.query:
            raise HTTPException(400, "origin must be an http(s) origin like https://exuvia.example.com")
        return val
    pub = os.environ.get("EXUVIA_PUBLIC_URL", "").strip().rstrip("/")
    if pub:
        return pub
    proto = request.headers.get("x-forwarded-proto") or request.url.scheme
    host = request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc
    return f"{proto}://{host}".rstrip("/")


class IntegrationBody(BaseModel):
    id: str = ""
    name: str
    description: str = ""
    mode: str = "oauth"
    env_var: str
    config: dict[str, Any] = {}
    client_secret: str | None = None
    clear_client_secret: bool = False


class StartFlowBody(BaseModel):
    origin: str | None = None


class SaveTokenBody(BaseModel):
    access_token: str
    refresh_token: str | None = None
    expires_in: float | None = None
    expires_at: float | None = None
    account: str | None = None
    extra_env: dict[str, Any] | None = None
    meta: dict[str, Any] | None = None


def integration_routes(app: FastAPI, hub: Any, require: Callable, require_admin: Callable) -> None:
    store: integrations.IntegrationStore = hub.integrations
    admin_base = "/api/admin/integrations"
    proj_base = "/api/projects/{project}/integrations"

    # -- Admin catalog -------------------------------------------------------
    @app.get(admin_base)
    def admin_list(request: Request) -> list[dict[str, Any]]:
        require_admin()
        return store.admin_list(_request_origin(request))

    @app.post(admin_base)
    def admin_create(body: IntegrationBody, request: Request) -> list[dict[str, Any]]:
        require_admin()
        try:
            store.create(
                iid=body.id,
                name=body.name,
                description=body.description,
                mode=body.mode,
                env_var=body.env_var,
                config=body.config,
                client_secret=body.client_secret,
                keyring=hub.keyring,
                by=auth.current_id(),
            )
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        return store.admin_list(_request_origin(request))

    @app.put(admin_base + "/{iid}")
    def admin_update(iid: str, body: IntegrationBody, request: Request) -> list[dict[str, Any]]:
        require_admin()
        try:
            store.update(
                iid,
                name=body.name,
                description=body.description,
                mode=body.mode,
                env_var=body.env_var,
                config=body.config,
                client_secret=body.client_secret,
                clear_client_secret=body.clear_client_secret,
                keyring=hub.keyring,
                by=auth.current_id(),
            )
        except KeyError as e:
            raise HTTPException(404, str(e.args[0])) from e
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        hub.env_changed()
        return store.admin_list(_request_origin(request))

    @app.delete(admin_base + "/{iid}")
    def admin_delete(iid: str, request: Request) -> list[dict[str, Any]]:
        require_admin()
        store.delete(iid)
        hub.env_changed()
        return store.admin_list(_request_origin(request))

    # -- Project connect / disconnect ----------------------------------------
    @app.get(proj_base)
    def project_list(project: str, request: Request) -> list[dict[str, Any]]:
        require(project, "editor")
        return store.project_list(project, _request_origin(request))

    @app.post(proj_base + "/{iid}/start")
    def project_start(project: str, iid: str, request: Request, body: StartFlowBody | None = None) -> dict[str, Any]:
        require(project, "editor")
        origin = _request_origin(request, body.origin if body else None)
        try:
            return store.start_flow(iid, project, origin, auth.current_uid())
        except KeyError as e:
            raise HTTPException(404, str(e.args[0])) from e
        except RuntimeError as e:
            raise HTTPException(429, str(e)) from e

    @app.post(proj_base + "/{iid}/token")
    def project_save_token(project: str, iid: str, body: SaveTokenBody, request: Request) -> list[dict[str, Any]]:
        require(project, "editor")
        exp = body.expires_at
        if exp is None and body.expires_in is not None and body.expires_in > 0:
            exp = time.time() + float(body.expires_in)
        try:
            store.save_connection(
                iid,
                project,
                hub.keyring,
                access_token=body.access_token,
                refresh_token=body.refresh_token,
                expires_at=exp,
                account=body.account,
                extra_env=body.extra_env,
                meta=body.meta,
                by=auth.current_id(),
            )
        except KeyError as e:
            raise HTTPException(404, str(e.args[0])) from e
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        hub.env_changed([project])
        return store.project_list(project, _request_origin(request))

    @app.delete(proj_base + "/{iid}")
    def project_disconnect(project: str, iid: str, request: Request) -> list[dict[str, Any]]:
        require(project, "editor")
        store.disconnect(iid, project)
        hub.env_changed([project])
        return store.project_list(project, _request_origin(request))

    # -- Built-in hub callback (OAuth code exchange OR custom JS relay) ------
    @app.get(integrations.CALLBACK_PREFIX + "{iid}" + integrations.CALLBACK_SUFFIX)
    async def integration_callback(iid: str, request: Request) -> HTMLResponse:
        qp = dict(request.query_params)
        state = qp.get("state", "")
        flow = store.peek_flow(iid, state)

        if flow is not None and flow.mode == "oauth":
            err = qp.get("error_description") or qp.get("error")
            if qp.get("error") and qp.get("error_description"):
                err = f"{qp['error']}: {qp['error_description']}"
            result = await store.finish_oauth(
                iid,
                state,
                qp.get("code"),
                err,
                hub.keyring,
                auth.current_uid(),
                auth.current_id(),
            )
            if result.get("ok") and result.get("project"):
                hub.env_changed([result["project"]])
            label = html.escape(str(result.get("name") or iid))
            if result.get("ok"):
                who = f" as {html.escape(str(result['account']))}" if result.get("account") else ""
                text = f"Connected {label}{who}. You can close this window."
            else:
                text = f"Could not connect {label}: {html.escape(str(result.get('error') or 'unknown error'))}"
            payload = json.dumps({"type": "exuvia-integration-callback", "mode": "oauth", **result}).replace("<", "\\u003c")
            return HTMLResponse(
                "<!doctype html><meta charset=utf-8><title>exuvia: Integration sign-in</title>"
                '<meta name=viewport content="width=device-width">'
                f'<body style="font:15px system-ui,sans-serif;margin:2rem;max-width:36rem"><p>{text}</p>'
                f"<script>const m = {payload};"
                "try { if (window.opener) window.opener.postMessage(m, location.origin); } catch (e) {}"
                "if (window.opener && m.ok) setTimeout(() => window.close(), 300);"
                "</script>"
            )

        # Custom JS flow (or direct redirect): consume any pending custom flow state and
        # forward both query params and URL hash fragments to the opener on the same origin.
        if flow is not None:
            store.pop_flow(iid, state)
        query_json = json.dumps(qp).replace("<", "\\u003c")
        iid_json = json.dumps(iid).replace("<", "\\u003c")
        state_json = json.dumps(state).replace("<", "\\u003c")
        return HTMLResponse(
            "<!doctype html><meta charset=utf-8><title>exuvia: Integration callback</title>"
            '<meta name=viewport content="width=device-width">'
            '<body style="font:15px system-ui,sans-serif;margin:2rem;max-width:36rem">'
            "<p>Completing connection… You can close this window if it does not close automatically.</p>"
            "<script>"
            f"const query = {query_json};"
            "const hash = {};"
            "if (location.hash && location.hash.length > 1) {"
            "  for (const [k, v] of new URLSearchParams(location.hash.slice(1)).entries()) hash[k] = v;"
            "}"
            f"const m = {{ type: 'exuvia-integration-callback', mode: 'custom', integration: {iid_json}, state: {state_json}, query, hash }};"
            "try { if (window.opener) window.opener.postMessage(m, location.origin); } catch (e) {}"
            "if (window.opener) setTimeout(() => window.close(), 300);"
            "</script>"
        )
