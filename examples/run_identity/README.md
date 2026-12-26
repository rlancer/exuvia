# External service verification & delegated schedules example

This example shows how a host app connects an external service (OAuth or a
custom web sign-in flow) to Exuvia so nodes can fetch per-user private data
without storing personal API tokens in project secrets.

## Files

- [`gateway.py`](gateway.py) — A mock external service gateway that:
  - serves a `/connect?project={project}` web page linked from Exuvia via `EXUVIA_ACTIONS`,
  - stores per-user provider tokens and private data strictly on the host,
  - verifies Exuvia's short-lived ES256-signed run assertions (`exuvia.identity_token(audience)`) against the hub's public JWKS (`GET /.well-known/jwks.json`),
  - derives the caller solely from the verified `sub` claim (ignoring parameters and environment variables), and
  - fails with HTTP 401/403 whenever authorization is missing instead of falling back to a shared account.
- [`demo.py`](demo.py) — Starts a real Exuvia hub (`EXUVIA_AUTH=headers`, `EXUVIA_RUN_IDENTITY_AUDIENCES=https://mock-gateway.local`) and the mock gateway, signs in **Alice** and **Bob**, and verifies:
  1. Alice's manual run is verified as Alice even when a run parameter (`requested_user`) and environment variable (`SPOOF_USER`) ask for Bob.
  2. Bob's manual run is verified as Bob even when the parameter asks for Alice.
  3. Alice explicitly authorizes a scheduled node to run with her identity (and sees a warning because the project is shared with Bob).
  4. A scheduled run executes with `trigger="schedule"` and `authorized_by_user=<alice>` recorded separately in run history.
  5. When Bob edits the node, the change appears in `changed_files` and the next scheduled run still uses Alice's identity.
  6. Alice revokes approval. The next scheduled run fails cleanly on `exuvia.identity_token()` without falling back to another account.

## Run it

From the repository root:

```bash
uv run python examples/run_identity/demo.py
```
