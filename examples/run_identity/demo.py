"""End-to-end demo of delegated schedules (#576) and external run-identity
verification (#577) with two users (Alice and Bob) and a mock external gateway.

Run from the repository root::

    uv run python examples/run_identity/demo.py
"""

from __future__ import annotations

import json
import os
import socket
import tempfile
import threading
import time
from pathlib import Path

import httpx
import uvicorn

from exuvia.server import create_hub_app
from gateway import create_mock_gateway

AUDIENCE = "https://mock-gateway.local"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _start_server(app, port: int) -> tuple[uvicorn.Server, threading.Thread]:
    cfg = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(cfg)
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    deadline = time.time() + 10
    while not server.started and time.time() < deadline:
        time.sleep(0.05)
    return server, t


def _wait_run(client: httpx.Client, project: str, node: str, headers: dict[str, str], prev_count: int) -> dict:
    deadline = time.time() + 20
    while time.time() < deadline:
        runs = client.get(f"/p/{project}/api/nodes/{node}/runs", headers=headers).json()
        if len(runs) > prev_count and runs[0]["status"] in ("success", "failed", "cached", "skipped"):
            return runs[0]
        time.sleep(0.1)
    raise TimeoutError(f"timed out waiting for {node}")


def main() -> None:
    hub_port = _free_port()
    gw_port = _free_port()
    hub_url = f"http://127.0.0.1:{hub_port}"
    gw_url = f"http://127.0.0.1:{gw_port}"

    with tempfile.TemporaryDirectory(prefix="exuvia-identity-demo-") as tmp:
        os.environ["EXUVIA_AUTH"] = "headers"
        os.environ["EXUVIA_SCHEDULER"] = "external"
        os.environ["EXUVIA_RUN_IDENTITY_AUDIENCES"] = AUDIENCE
        os.environ["EXUVIA_RUN_IDENTITY_ISSUER"] = hub_url
        os.environ["EXUVIA_ACTIONS"] = json.dumps([
            {
                "label": "Connect External Service",
                "url": f"{gw_url}/connect?project={{project}}",
                "description": "Sign in to connect your personal account",
            }
        ])

        hub_app = create_hub_app(Path(tmp) / "hub")
        hub_srv, _ = _start_server(hub_app, hub_port)

        gw_app = create_mock_gateway(
            audience=AUDIENCE,
            get_jwks=lambda: httpx.get(f"{hub_url}/.well-known/jwks.json", timeout=5.0).json(),
            issuer=hub_url,
        )
        gw_srv, _ = _start_server(gw_app, gw_port)

        alice_h = {"X-Forwarded-User": "alice", "X-Forwarded-Email": "alice@example.com"}
        bob_h = {"X-Forwarded-User": "bob", "X-Forwarded-Email": "bob@example.com"}

        try:
            with httpx.Client(base_url=hub_url, timeout=15.0) as client:
                alice_uid = client.get("/api/me", headers=alice_h).json()["user"]["uid"]
                bob_uid = client.get("/api/me", headers=bob_h).json()["user"]["uid"]
                print(f"Signed in Alice ({alice_uid}) and Bob ({bob_uid})")

                # Connect Alice and Bob in the external gateway (provider credentials stay on the gateway).
                httpx.post(f"{gw_url}/connect/{alice_uid}", json=[{"account": "alice-private", "balance": 1000}]).raise_for_status()
                httpx.post(f"{gw_url}/connect/{bob_uid}", json=[{"account": "bob-private", "balance": 9999}]).raise_for_status()

                # Create a shared project with both Alice (owner) and Bob (editor).
                client.post("/api/projects", json={"id": "demo", "name": "Demo", "access": "private"}, headers=alice_h).raise_for_status()
                client.put(
                    "/api/projects/demo/sharing/people",
                    json={"user": bob_uid, "role": "editor"},
                    headers=alice_h,
                ).raise_for_status()

                # Configure a parameter and an env var that attempt to spoof another user.
                client.put("/p/demo/api/env/GATEWAY_URL", json={"value": gw_url, "secret": False}, headers=alice_h).raise_for_status()
                client.put("/p/demo/api/env/SPOOF_USER", json={"value": bob_uid, "secret": False}, headers=alice_h).raise_for_status()
                cfg_path = Path(tmp) / "hub" / "demo" / "exuvia.json"
                cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
                cfg["params"] = {"requested_user": {"type": "string", "default": bob_uid}}
                cfg_path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")

                node_code = f'''"""Fetch private portfolio from the external gateway."""
import os
import httpx
import exuvia

@exuvia.node(schedule="* * * * *", params=["requested_user"])
def sync_portfolio():
    # Even if parameters or env vars ask for another user, the hub-signed token
    # only ever proves the real caller or authorizing user.
    spoof_param = exuvia.param("requested_user")
    spoof_env = os.environ.get("SPOOF_USER", "")
    token = exuvia.identity_token({AUDIENCE!r})
    r = httpx.get(
        os.environ["GATEWAY_URL"] + "/api/portfolio",
        params={{"as_user": spoof_param or spoof_env}},
        headers={{"Authorization": f"Bearer {{token}}"}},
        timeout=10.0,
    )
    r.raise_for_status()
    return r.json()
'''
                client.put("/p/demo/api/nodes/sync_portfolio", json={"source": node_code}, headers=alice_h).raise_for_status()

                # 1. Alice runs manually with requested_user=bob and SPOOF_USER=bob -> gateway still sees Alice.
                r1 = client.post("/p/demo/api/nodes/sync_portfolio/run", json={"wait": 15, "params": {"requested_user": bob_uid}}, headers=alice_h).json()
                assert r1["ok"], r1
                data1 = client.get("/p/demo/api/nodes/sync_portfolio/data", params={"params": json.dumps({"requested_user": bob_uid})}, headers=alice_h).json()["value"]
                assert data1["owner_user_id"] == alice_uid
                assert data1["items"][0]["account"] == "alice-private"
                print("1. Manual run by Alice (spoofing Bob via param & env) -> verified as Alice!")

                # 2. Bob runs manually with requested_user=alice -> gateway sees Bob.
                r2 = client.post("/p/demo/api/nodes/sync_portfolio/run", json={"wait": 15, "params": {"requested_user": alice_uid}}, headers=bob_h).json()
                assert r2["ok"], r2
                data2 = client.get("/p/demo/api/nodes/sync_portfolio/data", params={"params": json.dumps({"requested_user": alice_uid})}, headers=bob_h).json()["value"]
                assert data2["owner_user_id"] == bob_uid
                assert data2["items"][0]["account"] == "bob-private"
                print("2. Manual run by Bob (spoofing Alice via param) -> verified as Bob!")

                # 3. Alice explicitly authorizes the schedule -> inspect shared-output warning!
                auth_res = client.post("/p/demo/api/nodes/sync_portfolio/schedule/authorization", json={}, headers=alice_h).json()
                assert auth_res["status"] == "active"
                assert auth_res["visibility"]["shared"] is True
                print(f"3. Alice authorized schedule (warning shown: {auth_res['visibility']['warning']})")

                # 4. Trigger a scheduled run -> executes with trigger='schedule' and authorized_by_user=alice_uid!
                ws = hub_app.state.hub._ctxs["demo"].ws

                def fire_schedule():
                    ws.store.set_schedule_state("sync_portfolio", "* * * * *", time.time() - 120)
                    prev = len(client.get("/p/demo/api/nodes/sync_portfolio/runs", headers=alice_h).json())
                    client.post("/api/schedule/tick", headers=alice_h).raise_for_status()
                    return _wait_run(client, "demo", "sync_portfolio", alice_h, prev)

                sched_run = fire_schedule()
                assert sched_run["status"] == "success", sched_run
                assert sched_run["trigger"] == "schedule"
                assert sched_run["authorized_by_user"] == alice_uid
                assert sched_run["started_by_user"] is None
                print("4. Delegated scheduled run succeeded with trigger='schedule' and authorized_by_user=Alice!")

                # 5. Edits are visible without interrupting Alice's delegated schedule.
                client.put("/p/demo/api/nodes/sync_portfolio", json={"source": node_code + "\n# bob edit\n"}, headers=bob_h).raise_for_status()
                auth_after = client.get("/p/demo/api/nodes/sync_portfolio/schedule/authorization", headers=alice_h).json()
                assert auth_after["status"] == "active"
                assert auth_after["changed_files"] == ["nodes/sync_portfolio.py"]
                edited_run = fire_schedule()
                assert edited_run["status"] == "success" and edited_run["authorized_by_user"] == alice_uid
                print("5. After Bob edited the code, the schedule still ran as Alice.")

                # 6. Revocation takes effect on the next scheduled run.
                client.delete("/p/demo/api/nodes/sync_portfolio/schedule/authorization", headers=alice_h).raise_for_status()
                paused_run = fire_schedule()
                assert paused_run["status"] == "failed"
                assert paused_run["authorized_by_user"] is None
                print(f"6. After revocation, scheduled run failed cleanly without identity: {paused_run['error']}")
        finally:
            gw_srv.should_exit = True
            hub_srv.should_exit = True


if __name__ == "__main__":
    main()
