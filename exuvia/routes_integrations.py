"""HTTP routes for admin-configured external OAuth 2.0 integrations (integrations.py)."""

from __future__ import annotations

import html
import json
import os
from typing import Any, Callable

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from . import auth, integrations

_CALLBACK_HEADERS = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
}


def _request_origin(request: Request) -> str:
    """Resolve the hub's public origin for OAuth callback URLs.

    Always prefers ``EXUVIA_PUBLIC_URL`` over request headers and never accepts
    a client-supplied origin body parameter.
    """
    pub = os.environ.get("EXUVIA_PUBLIC_URL", "").strip().rstrip("/")
    if pub:
        return pub
    raw_proto = (request.headers.get("x-forwarded-proto") or "").split(",", 1)[0].strip().lower()
    proto = raw_proto if raw_proto in ("http", "https") else request.url.scheme
    raw_host = (request.headers.get("x-forwarded-host") or "").split(",", 1)[0].strip()
    host = raw_host or request.headers.get("host") or request.url.netloc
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


class ManifestPreviewBody(BaseModel):
    plugin: str | None = None
    url: str | None = None
    manifest: dict[str, Any] | None = None


class ManifestInstallBody(BaseModel):
    plugin: str | None = None
    url: str | None = None
    manifest: dict[str, Any] | None = None
    id: str | None = None
    name: str | None = None
    description: str | None = None
    env_var: str | None = None
    scopes: str | None = None
    client_id: str | None = None
    client_secret: str | None = None
    env: dict[str, str] | None = None
    auto_register: bool = True


def integration_routes(app: FastAPI, hub: Any, require: Callable, require_admin: Callable) -> None:
    admin_base = "/api/admin/integrations"
    proj_base = "/api/projects/{project}/integrations"

    # -- Admin catalog & plugins ---------------------------------------------
    @app.get(admin_base)
    def admin_list(request: Request) -> list[dict[str, Any]]:
        require_admin()
        return hub.integrations.admin_list(_request_origin(request))

    @app.get(admin_base + "/plugins")
    def admin_plugins(request: Request) -> list[dict[str, Any]]:
        require_admin()
        return hub.integrations.available_plugins(_request_origin(request))

    @app.post(admin_base + "/preview")
    async def admin_preview(body: ManifestPreviewBody, request: Request) -> dict[str, Any]:
        require_admin()
        try:
            return await hub.integrations.resolve_manifest(
                plugin=body.plugin,
                url=body.url,
                manifest=body.manifest,
                origin=_request_origin(request),
            )
        except KeyError as e:
            raise HTTPException(404, str(e.args[0])) from e
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

    @app.post(admin_base + "/install")
    async def admin_install(body: ManifestInstallBody, request: Request) -> dict[str, Any]:
        require_admin()
        origin = _request_origin(request)
        try:
            installed = await hub.integrations.install_manifest(
                plugin=body.plugin,
                url=body.url,
                manifest=body.manifest,
                origin=origin,
                keyring=hub.keyring,
                by=auth.current_id(),
                iid=body.id,
                name=body.name,
                description=body.description,
                env_var=body.env_var,
                scopes=body.scopes,
                client_id=body.client_id,
                client_secret=body.client_secret,
                env=body.env,
                register=body.auto_register,
            )
        except PermissionError as e:
            raise HTTPException(409, str(e)) from e
        except KeyError as e:
            raise HTTPException(404, str(e.args[0])) from e
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        return {
            "installed": installed,
            "integrations": hub.integrations.admin_list(origin),
        }

    @app.get(admin_base + "/{iid}/manifest")
    def admin_export_manifest(iid: str) -> dict[str, Any]:
        require_admin()
        try:
            clean_id = integrations.check_id(iid)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        integ = hub.integrations.get(clean_id)
        if integ is None:
            raise HTTPException(404, f"No integration {clean_id!r}.")
        return integrations.export_manifest(integ)

    @app.post(admin_base)
    def admin_create(body: IntegrationBody, request: Request) -> list[dict[str, Any]]:
        require_admin()
        try:
            hub.integrations.create(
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
        except PermissionError as e:
            raise HTTPException(409, str(e)) from e
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        return hub.integrations.admin_list(_request_origin(request))

    @app.put(admin_base + "/{iid}")
    def admin_update(iid: str, body: IntegrationBody, request: Request) -> list[dict[str, Any]]:
        require_admin()
        try:
            hub.integrations.update(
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
        except PermissionError as e:
            raise HTTPException(409, str(e)) from e
        except KeyError as e:
            raise HTTPException(404, str(e.args[0])) from e
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        hub.env_changed()
        return hub.integrations.admin_list(_request_origin(request))

    @app.delete(admin_base + "/{iid}")
    def admin_delete(iid: str, request: Request) -> list[dict[str, Any]]:
        require_admin()
        try:
            hub.integrations.delete(iid)
        except PermissionError as e:
            raise HTTPException(409, str(e)) from e
        hub.env_changed()
        return hub.integrations.admin_list(_request_origin(request))

    @app.get("/api/integrations/{iid}/spec")
    async def hub_spec(iid: str, request: Request) -> dict[str, Any]:
        ident = auth.current()
        if ident is not None and ident.method == "link":
            raise HTTPException(403, "Share links cannot inspect hub integrations.")
        try:
            return await hub.integrations.describe_integration(iid, None, origin=_request_origin(request))
        except KeyError as e:
            raise HTTPException(404, str(e.args[0])) from e
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

    # -- Project connect / disconnect ----------------------------------------
    @app.get(proj_base)
    def project_list(project: str, request: Request) -> list[dict[str, Any]]:
        require(project, "editor")
        return hub.integrations.project_list(project, _request_origin(request))

    @app.get(proj_base + "/available")
    def project_available(project: str) -> dict[str, Any]:
        """What an admin could install on this hub, and whether the caller is one."""
        require(project, "editor")
        try:
            require_admin()
            can_install = True
        except HTTPException:
            can_install = False
        return {"can_install": can_install, "plugins": hub.integrations.not_installed()}

    @app.get(proj_base + "/{iid}/spec")
    async def project_spec(project: str, iid: str, request: Request) -> dict[str, Any]:
        require(project, "viewer")
        try:
            return await hub.integrations.describe_integration(iid, project, origin=_request_origin(request))
        except KeyError as e:
            raise HTTPException(404, str(e.args[0])) from e
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

    @app.post(proj_base + "/{iid}/start")
    def project_start(project: str, iid: str, request: Request) -> dict[str, Any]:
        require(project, "editor")
        origin = _request_origin(request)
        try:
            return hub.integrations.start_flow(
                iid,
                project,
                origin,
                auth.current_uid(),
                project_instance=hub.project_instance(project),
            )
        except KeyError as e:
            raise HTTPException(404, str(e.args[0])) from e
        except RuntimeError as e:
            raise HTTPException(429, str(e)) from e

    @app.delete(proj_base + "/{iid}")
    def project_disconnect(project: str, iid: str, request: Request) -> list[dict[str, Any]]:
        require(project, "editor")
        hub.integrations.disconnect(iid, project)
        hub.env_changed([project])
        return hub.integrations.project_list(project, _request_origin(request))

    # -- Built-in hub OAuth callback -----------------------------------------
    @app.get(integrations.CALLBACK_PREFIX + "{iid}" + integrations.CALLBACK_SUFFIX)
    async def integration_callback(iid: str, request: Request) -> HTMLResponse:
        qp = dict(request.query_params)
        state = qp.get("state", "")
        err = qp.get("error_description") or qp.get("error")
        if qp.get("error") and qp.get("error_description"):
            err = f"{qp['error']}: {qp['error_description']}"

        def _authorize(project: str) -> None:
            require(project, "editor")

        result = await hub.integrations.finish_oauth(
            iid,
            state,
            qp.get("code"),
            err,
            hub.keyring,
            auth.current_uid(),
            auth.current_id(),
            authorize=_authorize,
            project_instance_of=hub.project_instance,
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
            "</script>",
            headers=_CALLBACK_HEADERS,
        )
