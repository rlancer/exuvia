"""Mock external OAuth-backed service gateway for Exuvia run identity (#577, #584, #585, #587).

Demonstrates the host side of connecting an external service to Exuvia:

* Provider credentials and per-user data stay inside this gateway — never in
  Exuvia project secrets, node environments, project files, logs, or exports.
* ``GET /connect?project=<id>`` represents the host's OAuth or custom web login
  flow (linked from Exuvia's top bar via ``EXUVIA_ACTIONS``).
* ``GET /handoff/callback`` + ``POST /handoff/grant`` demonstrate a
  user-confirmed project identity handoff (#587): opening the link alone
  redeems the single-use code with the hub to establish a browser-bound
  session, and only an explicit POST creates or revokes the user's grant
  keyed by ``(iss, sub, project_instance)`` (#585).
* ``GET /api/portfolio`` requires an Exuvia run-identity assertion
  (``Authorization: Bearer <jwt>``), verifies it against the hub's public JWKS
  (``/.well-known/jwks.json``) scoped to this gateway's ``audience``, optionally
  checks live attempt status with ``POST /api/identity/verify``
  (``check_active=True``, #584), and derives the user and project instance
  strictly from verified claims — ignoring any parameter, query string, or
  environment variable the node might send.
* If the proof is missing, invalid, expired, inactive, or for another audience
  or project instance, or if the user has not connected their account, the
  gateway returns 401/403 and never falls back to a shared account.
"""

from __future__ import annotations

import html
import secrets
import time
from typing import Any, Callable

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel

from exuvia.run_identity import LIVE_VERIFY_LEEWAY, TokenVerificationError, verify_token

HANDOFF_SESSION_TTL_S = 300.0


class _HandoffGrantReq(BaseModel):
    action: str = "connect"  # connect | disconnect
    items: list[dict[str, Any]] = []


def create_mock_gateway(
    *,
    audience: str,
    get_jwks: Callable[[], dict[str, Any]],
    issuer: str | None = None,
    user_records: dict[str, list[dict[str, Any]]] | None = None,
    verify_live: Callable[[str, str], dict[str, Any]] | None = None,
    redeem_handoff: Callable[[dict[str, Any]], tuple[int, dict[str, Any]]] | None = None,
    scope_by_project_instance: bool = False,
    origin: str = "https://gateway.example",
    callback_path: str = "/handoff/callback",
) -> FastAPI:
    """Build a mock external service backed by per-user provider credentials."""
    app = FastAPI(title="Mock External Service Gateway")
    # Connected external provider tokens/records keyed by Exuvia stable hub user ID
    # (or (iss, sub, project_instance) when project-scoped grants are used).
    records: dict[str, list[dict[str, Any]]] = dict(user_records or {})
    connected_tokens: dict[str, str] = {uid: f"provider_oauth_token_for_{uid}" for uid in records}
    project_grants: dict[tuple[str, str, str], dict[str, Any]] = {}
    handoff_sessions: dict[str, dict[str, Any]] = {}

    def _prune_sessions(now: float) -> None:
        expired = [k for k, v in handoff_sessions.items() if float(v.get("_expires_at", 0.0)) <= now]
        for k in expired:
            handoff_sessions.pop(k, None)

    app.state.records = records
    app.state.connected_tokens = connected_tokens
    app.state.project_grants = project_grants
    app.state.handoff_sessions = handoff_sessions

    @app.get("/connect", response_class=HTMLResponse)
    def connect_page(project: str = "") -> str:
        """Host connection page linked from Exuvia via EXUVIA_ACTIONS."""
        safe_proj = html.escape(project)
        return (
            "<!doctype html><title>Connect External Service</title>"
            f"<h1>Connect External Service</h1><p>Project: <code>{safe_proj}</code></p>"
            "<p>Complete OAuth or custom provider sign-in here; the host stores your provider token.</p>"
        )

    @app.post("/connect/{user_id}")
    def connect_user(user_id: str, items: list[dict[str, Any]]) -> dict[str, Any]:
        """Simulate a user finishing the host's OAuth/web flow."""
        records[user_id] = list(items)
        connected_tokens[user_id] = f"provider_oauth_token_for_{user_id}"
        return {"connected": True, "user_id": user_id}

    @app.post("/connect/{user_id}/project/{project_instance}")
    def connect_user_project(
        user_id: str, project_instance: str, items: list[dict[str, Any]], iss: str | None = None
    ) -> dict[str, Any]:
        """Connect a user's external account scoped to ``(iss, sub, project_instance)`` (#585)."""
        eff_iss = iss or issuer or "exuvia"
        project_grants[(eff_iss, user_id, project_instance)] = {
            "items": list(items),
            "provider_token": f"provider_oauth_token_for_{user_id}_{project_instance[:8]}",
        }
        return {"connected": True, "iss": eff_iss, "user_id": user_id, "project_instance": project_instance}

    @app.delete("/connect/{user_id}")
    def disconnect_user(user_id: str) -> dict[str, Any]:
        records.pop(user_id, None)
        connected_tokens.pop(user_id, None)
        return {"connected": False, "user_id": user_id}

    @app.delete("/connect/{user_id}/project/{project_instance}")
    def disconnect_user_project(user_id: str, project_instance: str, iss: str | None = None) -> dict[str, Any]:
        eff_iss = iss or issuer or "exuvia"
        project_grants.pop((eff_iss, user_id, project_instance), None)
        return {"connected": False, "iss": eff_iss, "user_id": user_id, "project_instance": project_instance}

    @app.get(callback_path)
    def handoff_callback(
        request: Request,
        code: str = "",
        tx: str = "",
        project: str = "",
        project_instance: str = "",
    ) -> JSONResponse:
        """Redeem a confirmed project identity handoff (#587) server-to-server.

        Opening this link alone NEVER creates or revokes a grant; it establishes
        a short-lived gateway-origin session bound to this browser transaction
        so an explicit POST to ``/handoff/grant`` can connect or disconnect.
        """
        if redeem_handoff is None:
            raise HTTPException(404, "handoff redemption is not configured on this gateway")
        # Demonstrate that no hub session cookie arrives on this second origin.
        if "exuvia_session" in request.cookies or "exuvia_token" in request.cookies:
            raise HTTPException(400, "unexpected hub session cookie on external gateway origin")
        payload = {
            "code": code,
            "audience": audience,
            "destination_origin": origin,
            "callback_url": origin.rstrip("/") + callback_path,
            "tx": tx,
            "project": project or None,
            "project_instance": project_instance or None,
        }
        status_code, data = redeem_handoff(payload)
        if status_code != 200 or not data.get("valid"):
            return JSONResponse(
                {"ok": False, "reason": data.get("reason") or "handoff_rejected"},
                status_code=status_code if status_code >= 400 else 401,
            )
        now = time.monotonic()
        _prune_sessions(now)
        sid = "gw_" + secrets.token_urlsafe(24)
        handoff_sessions[sid] = {**data, "_expires_at": now + HANDOFF_SESSION_TTL_S}
        resp = JSONResponse(
            {
                "ok": True,
                "session_established": True,
                "grant_changed": False,
                "iss": data["iss"],
                "sub": data["sub"],
                "project": data["project"],
                "project_instance": data["project_instance"],
                "action": data["action"],
            }
        )
        resp.set_cookie("gw_handoff", sid, httponly=True, samesite="lax")
        return resp

    @app.post("/handoff/grant")
    def handoff_apply_grant(request: Request, body: _HandoffGrantReq) -> dict[str, Any]:
        """Explicit user action on the gateway to connect or disconnect their
        own grant for ``(iss, sub, project_instance)`` (#587)."""
        req_origin = (request.headers.get("origin") or "").strip().rstrip("/")
        if req_origin and req_origin != origin.rstrip("/"):
            raise HTTPException(403, "cross-origin grant request rejected")
        if (request.headers.get("sec-fetch-site") or "").strip().lower() == "cross-site":
            raise HTTPException(403, "cross-site grant request rejected")
        now = time.monotonic()
        _prune_sessions(now)
        sid = request.cookies.get("gw_handoff")
        sess = handoff_sessions.get(sid or "")
        if sess is None:
            raise HTTPException(401, "missing verified handoff session")
        key = (sess["iss"], sess["sub"], sess["project_instance"])
        if body.action == "disconnect":
            project_grants.pop(key, None)
            return {"connected": False, "sub": sess["sub"], "project_instance": sess["project_instance"]}
        project_grants[key] = {
            "items": list(body.items),
            "provider_token": f"provider_oauth_token_for_{sess['sub']}_{sess['project_instance'][:8]}",
        }
        return {"connected": True, "sub": sess["sub"], "project_instance": sess["project_instance"]}

    @app.get("/api/portfolio")
    def portfolio(request: Request, as_user: str | None = None) -> dict[str, Any]:
        """Protected API: ignores ``as_user`` query param and trusts ONLY the
        hub-signed JWT ``sub`` (and ``project_instance``) claims."""
        auth_header = request.headers.get("authorization", "")
        parts = auth_header.split(None, 1)
        if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
            raise HTTPException(401, "missing Bearer run-identity assertion; no shared fallback")
        token = parts[1].strip()
        try:
            claims = verify_token(token, get_jwks(), audience=audience, issuer=issuer, leeway=LIVE_VERIFY_LEEWAY)
        except TokenVerificationError as e:
            raise HTTPException(401, f"run-identity verification failed: {e}") from None

        if verify_live is not None:
            live = verify_live(token, audience)
            if not (live.get("valid") and live.get("active")):
                raise HTTPException(403, f"attempt_not_active:{live.get('reason') or 'state_unavailable'}")

        uid = claims["sub"]
        pi = claims.get("project_instance")
        iss_claim = claims["iss"]

        if scope_by_project_instance:
            grant = project_grants.get((iss_claim, uid, str(pi or "")))
            if grant is None:
                raise HTTPException(
                    403,
                    f"user {uid} has not connected this project instance; open /connect to sign in",
                )
            items = grant["items"]
        else:
            if uid not in connected_tokens:
                raise HTTPException(
                    403,
                    f"user {uid} has not connected this external service; open /connect to sign in",
                )
            items = records.get(uid, [])
        # Deliberately never return provider tokens — provider credentials stay on the host.
        return {
            "owner_user_id": uid,
            "ignored_requested_user": as_user,
            "items": items,
            "verified": {
                "iss": iss_claim,
                "sub": claims["sub"],
                "project": claims["project"],
                "project_instance": pi,
                "node": claims["node"],
                "run_id": claims["run_id"],
                "attempt": claims["attempt"],
                "trigger": claims["trigger"],
                "delegated": claims["delegated"],
            },
        }

    return app
