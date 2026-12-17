"""Mock external OAuth-backed service gateway for Exuvia run identity (#577).

Demonstrates the host side of connecting an external service to Exuvia:

* Provider credentials and per-user data stay inside this gateway — never in
  Exuvia project secrets, node environments, project files, logs, or exports.
* ``GET /connect?project=<id>`` represents the host's OAuth or custom web login
  flow (linked from Exuvia's top bar via ``EXUVIA_ACTIONS``).
* ``GET /api/portfolio`` requires an Exuvia run-identity assertion
  (``Authorization: Bearer <jwt>``), verifies it against the hub's public JWKS
  (``/.well-known/jwks.json``) scoped to this gateway's ``audience``, and
  derives the user strictly from the verified ``sub`` claim — ignoring any
  parameter, query string, or environment variable the node might send.
* If the proof is missing, invalid, expired, or for another audience, or if the
  user has not connected their account, the gateway returns 401/403 and never
  falls back to a shared account.
"""

from __future__ import annotations

import html
from typing import Any, Callable

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse

from exuvia.run_identity import TokenVerificationError, verify_token


def create_mock_gateway(
    *,
    audience: str,
    get_jwks: Callable[[], dict[str, Any]],
    issuer: str | None = None,
    user_records: dict[str, list[dict[str, Any]]] | None = None,
) -> FastAPI:
    """Build a mock external service backed by per-user provider credentials."""
    app = FastAPI(title="Mock External Service Gateway")
    # Connected external provider tokens/records keyed by Exuvia stable hub user ID.
    records: dict[str, list[dict[str, Any]]] = dict(user_records or {})
    connected_tokens: dict[str, str] = {uid: f"provider_oauth_token_for_{uid}" for uid in records}

    app.state.records = records
    app.state.connected_tokens = connected_tokens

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

    @app.delete("/connect/{user_id}")
    def disconnect_user(user_id: str) -> dict[str, Any]:
        records.pop(user_id, None)
        connected_tokens.pop(user_id, None)
        return {"connected": False, "user_id": user_id}

    @app.get("/api/portfolio")
    def portfolio(request: Request, as_user: str | None = None) -> dict[str, Any]:
        """Protected API: ignores ``as_user`` query param and trusts ONLY the
        hub-signed JWT ``sub`` claim."""
        auth_header = request.headers.get("authorization", "")
        parts = auth_header.split(None, 1)
        if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
            raise HTTPException(401, "missing Bearer run-identity assertion; no shared fallback")
        token = parts[1].strip()
        try:
            claims = verify_token(token, get_jwks(), audience=audience, issuer=issuer)
        except TokenVerificationError as e:
            raise HTTPException(401, f"run-identity verification failed: {e}") from None

        uid = claims["sub"]
        if uid not in connected_tokens:
            raise HTTPException(
                403,
                f"user {uid} has not connected this external service; open /connect to sign in",
            )
        # Deliberately never return connected_tokens[uid] — provider credentials stay on the host.
        return {
            "owner_user_id": uid,
            "ignored_requested_user": as_user,
            "items": records.get(uid, []),
            "verified": {
                "sub": claims["sub"],
                "project": claims["project"],
                "node": claims["node"],
                "run_id": claims["run_id"],
                "attempt": claims["attempt"],
                "trigger": claims["trigger"],
                "delegated": claims["delegated"],
            },
        }

    return app
