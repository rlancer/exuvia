"""OAuth sign-in to the agent's outside MCP servers (agent_mcp.py): Sign in
registers exuvia with the server's authorization server and hands back the
page to open; the callback trades the code for tokens and keeps them; turns
send them and refresh them; a refused or someone else's callback signs
nobody in. Against a real server over HTTP: another exuvia project behind a
small OAuth authorization server."""

import base64
import hashlib
import json
import secrets
import socket
import threading
import time
from urllib.parse import parse_qs, urlencode

import httpx
import pytest
from fastapi.testclient import TestClient

from exuvia.db import close_shared
from exuvia.project import Project
from exuvia.server import create_app

pytest.importorskip("mcp")

SRC = '''import exuvia


@exuvia.node()
def nums():
    """Three numbers."""
    import pandas as pd

    return pd.DataFrame({"n": [1, 2, 3]})
'''
ALICE = {"X-Forwarded-User": "alice", "X-Forwarded-Email": "alice@example.com"}
BOB = {"X-Forwarded-User": "bob", "X-Forwarded-Email": "bob@example.com"}
HERE = "http://testserver"


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    close_shared()
    for name in ("EXUVIA_API_TOKEN", "EXUVIA_BROWSER_AUTH", "EXUVIA_AUTH", "EXUVIA_AUTH_USER_HEADER",
                 "EXUVIA_AUTH_EMAIL_HEADER", "EXUVIA_AUTH_TRUSTED_PROXIES", "EXUVIA_DB", "EXUVIA_DB_SCOPE",
                 "EXUVIA_AGENT_MCP", "EXUVIA_AGENT_MCP_PRIVATE", "EXUVIA_PUBLIC_URL", "EXUVIA_MCP_SHARED_CLIENT"):
        monkeypatch.delenv(name, raising=False)


class OAuthServer:
    """An MCP server that signs people in with OAuth: an authorization server
    (metadata, dynamic registration, /authorize, /token with PKCE and refresh)
    in front of another exuvia project's /mcp, which it lets in with that
    project's API token once a request carries an access token it issued."""

    def __init__(self, inner):
        self.inner = inner
        self.base = ""
        self.clients: dict[str, list[str]] = {}
        self.codes: dict[str, str] = {}
        self.access: set[str] = set()
        self.refresh: set[str] = set()
        self.expires_in = 3600
        self.issued = 0
        self.token_path = "/token"  # most hosted authorization servers keep it elsewhere
        self.token_hits = 0
        self.cimd = False
        self.optional_auth = False
        self.register_hits = 0
        self.cimd_validator = None  # optional callable(client_id) -> client metadata dict

    def tokens(self):
        self.issued += 1
        access, refresh = f"at-{self.issued}", f"rt-{self.issued}"
        self.access.add(access)
        self.refresh.add(refresh)
        return {"access_token": access, "token_type": "bearer", "expires_in": self.expires_in, "refresh_token": refresh}

    async def __call__(self, scope, receive, send):
        from starlette.requests import Request
        from starlette.responses import JSONResponse, RedirectResponse

        if scope["type"] != "http":
            return await self.inner(scope, receive, send)
        req = Request(scope, receive)
        path = req.url.path
        if path.startswith("/.well-known/oauth-protected-resource"):
            res = JSONResponse({"resource": f"{self.base}/mcp", "authorization_servers": [self.base]})
        elif path.startswith("/.well-known/oauth-authorization-server"):
            meta = {
                "issuer": self.base, "authorization_endpoint": f"{self.base}/authorize",
                "token_endpoint": f"{self.base}{self.token_path}",
                "response_types_supported": ["code"], "grant_types_supported": ["authorization_code", "refresh_token"],
                "code_challenge_methods_supported": ["S256"], "token_endpoint_auth_methods_supported": ["none"],
            }
            if self.cimd:
                meta["client_id_metadata_document_supported"] = True
            else:
                meta["registration_endpoint"] = f"{self.base}/register"
            res = JSONResponse(meta)
        elif path == "/register":
            self.register_hits += 1
            if self.cimd:
                res = JSONResponse({"error": "registration_not_supported"}, status_code=403)
            else:
                body = await req.json()
                cid = f"client-{len(self.clients) + 1}"
                self.clients[cid] = body["redirect_uris"]
                res = JSONResponse({**body, "client_id": cid, "token_endpoint_auth_method": "none"}, status_code=201)
        elif path == "/authorize":
            q = req.query_params
            cid = q["client_id"]
            if self.cimd and self.cimd_validator is not None:
                doc = self.cimd_validator(cid)
                assert doc["client_id"] == cid and q["redirect_uri"] in doc["redirect_uris"]
                assert doc["token_endpoint_auth_method"] == "none"
            else:
                assert q["redirect_uri"] in self.clients[cid]
            assert q["code_challenge_method"] == "S256"
            code = secrets.token_urlsafe(8)
            self.codes[code] = q["code_challenge"]
            res = RedirectResponse(f"{q['redirect_uri']}?{urlencode({'code': code, 'state': q['state']})}")
        elif path == self.token_path:
            self.token_hits += 1
            form = {k: v[0] for k, v in parse_qs((await req.body()).decode()).items()}
            if form["grant_type"] == "authorization_code":
                challenge = self.codes.pop(form["code"])
                digest = base64.urlsafe_b64encode(hashlib.sha256(form["code_verifier"].encode()).digest()).rstrip(b"=")
                assert digest.decode() == challenge
                res = JSONResponse(self.tokens())
            elif form.get("refresh_token") in self.refresh:
                self.refresh.discard(form["refresh_token"])
                res = JSONResponse(self.tokens())
            else:
                res = JSONResponse({"error": "invalid_grant"}, status_code=400)
        elif req.headers.get("authorization", "")[7:] in self.access or self.optional_auth:
            headers = [(k, v) for k, v in scope["headers"] if k != b"authorization"]
            scope = {**scope, "headers": [*headers, (b"authorization", b"Bearer s3cret")]}
            return await self.inner(scope, receive, send)
        else:
            res = JSONResponse({"error": "invalid_token"}, status_code=401, headers={
                "WWW-Authenticate": f'Bearer resource_metadata="{self.base}/.well-known/oauth-protected-resource"'})
        await res(scope, receive, send)


@pytest.fixture
def oauth(tmp_path, monkeypatch):
    import uvicorn

    root = tmp_path / "other"
    Project(root).write_node("nums", SRC, "python")
    monkeypatch.setenv("EXUVIA_API_TOKEN", "s3cret")
    fake = OAuthServer(create_app(root))
    monkeypatch.delenv("EXUVIA_API_TOKEN")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    fake.base = f"http://127.0.0.1:{port}"
    server = uvicorn.Server(uvicorn.Config(fake, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 30
    while not server.started:
        assert time.monotonic() < deadline, "server did not start"
        time.sleep(0.05)
    yield fake
    server.should_exit = True
    thread.join(timeout=10)


def start(client, name="o", headers=None):
    """Press Sign in: the authorization server's page to open."""
    r = client.post(f"/api/me/mcp/{name}/oauth", headers=headers, json={"origin": HERE})
    assert r.status_code == 200, r.text
    return r.json()["url"]


def authorize(url):
    """The person approves: where the authorization server sends them back."""
    back = httpx.get(url, follow_redirects=False).headers["location"]
    assert back.startswith(f"{HERE}/api/me/mcp/oauth/callback?")
    return back[len(HERE):]


def server_row(client, headers=None):
    return client.get("/api/me/mcp", headers=headers).json()["servers"][0]


def test_sign_in_then_connections_use_and_refresh_the_tokens(tmp_path, oauth):
    root = tmp_path / "proj"
    Project(root)
    with TestClient(create_app(root)) as client:
        client.put("/api/me/mcp/o", json={"url": f"{oauth.base}/mcp"})
        before = client.post("/api/me/mcp/o/test").json()
        assert not before["ok"] and before["signin"] and "Sign in" in before["error"]
        assert server_row(client)["signed_in"] is False

        url = start(client)
        assert url.startswith(f"{oauth.base}/authorize?")
        page = client.get(authorize(url))
        assert page.status_code == 200 and "Signed in to o" in page.text and "postMessage" in page.text
        row = server_row(client)
        assert row["signed_in"] is True and "at-1" not in json.dumps(row) and row["headers"] == []
        r = client.post("/api/me/mcp/o/test").json()
        assert r["ok"] and "list_nodes" in {t["name"] for t in r["tools"]}

        # A callback whose sign-in is over, or never was, signs nobody in.
        assert "Not signed in" in client.get("/api/me/mcp/oauth/callback?code=x&state=nope").text

        # The server forgets the token and refreshing isn't due: sign in again.
        oauth.access.clear()
        r = client.post("/api/me/mcp/o/test").json()
        assert not r["ok"] and r["signin"] and "sign in again" in r["error"]

        # An access token that has run out is refreshed, and the new one kept.
        # Kept as already run out (under TOKEN_MARGIN), yet good for the sign-in's own
        # requests: at 1 s, a loaded machine had the SDK refresh it during the sign-in.
        oauth.expires_in = 30
        client.get(authorize(start(client)))
        assert oauth.issued == 2
        assert client.post("/api/me/mcp/o/test").json()["ok"]
        assert oauth.issued == 3
        oauth.expires_in = 3600
        assert client.post("/api/me/mcp/o/test").json()["ok"]
        assert oauth.issued == 4  # rt-3 was kept, so it refreshed again rather than asking for a sign-in

        # Signing out forgets the tokens; so does pointing the server elsewhere.
        assert client.delete("/api/me/mcp/o/oauth").json() == {"ok": True}
        assert server_row(client)["signed_in"] is False
        client.get(authorize(start(client)))
        assert server_row(client)["signed_in"] is True
        client.put("/api/me/mcp/o", json={"url": f"{oauth.base}/mcp/"})
        assert server_row(client)["signed_in"] is False


def test_a_refused_sign_in_and_bad_requests(tmp_path, oauth):
    root = tmp_path / "proj"
    Project(root)
    with TestClient(create_app(root)) as client:
        client.put("/api/me/mcp/o", json={"url": f"{oauth.base}/mcp"})
        state = httpx.URL(start(client)).params["state"]
        page = client.get(f"/api/me/mcp/oauth/callback?error=access_denied&state={state}")
        assert "Not signed in to o" in page.text and "access_denied" in page.text
        assert server_row(client)["signed_in"] is False
        assert client.post("/api/me/mcp/o/oauth", json={"origin": "javascript:alert(1)"}).status_code == 400
        assert client.post("/api/me/mcp/o/oauth", json={"origin": "https://x.example/path"}).status_code == 400
        assert client.post("/api/me/mcp/missing/oauth", json={}).status_code == 404
        assert client.delete("/api/me/mcp/missing/oauth").status_code == 404


def test_each_person_signs_in_for_themselves(tmp_path, oauth, monkeypatch):
    monkeypatch.setenv("EXUVIA_AUTH", "headers")
    monkeypatch.setenv("EXUVIA_AGENT_MCP_PRIVATE", "1")
    root = tmp_path / "proj"
    Project(root)
    with TestClient(create_app(root)) as client:
        client.put("/api/me/mcp/o", headers=ALICE, json={"url": f"{oauth.base}/mcp"})
        client.put("/api/me/mcp/o", headers=BOB, json={"url": f"{oauth.base}/mcp"})
        back = authorize(start(client, headers=ALICE))
        assert "Not signed in" in client.get(back, headers=BOB).text  # Bob can't finish Alice's sign-in
        assert "Signed in to o" in client.get(back, headers=ALICE).text
        assert server_row(client, ALICE)["signed_in"] is True
        assert server_row(client, BOB)["signed_in"] is False
        # An agent token can't start one.
        token = client.post("/api/me/tokens", headers=ALICE, json={"name": "t"}).json()["token"]
        r = client.post("/api/me/mcp/o/oauth", headers={"Authorization": f"Bearer {token}"}, json={"origin": HERE})
        assert r.status_code == 403


def test_a_sign_in_in_the_same_tab_returns_to_the_page(tmp_path, oauth):
    root = tmp_path / "proj"
    Project(root)
    with TestClient(create_app(root)) as client:
        client.put("/api/me/mcp/o", json={"url": f"{oauth.base}/mcp"})
        r = client.post("/api/me/mcp/o/oauth", json={"origin": HERE, "back": f"{HERE}/p/x/?view=a"})
        page = client.get(authorize(r.json()["url"]))
        assert "Signed in to o" in page.text and 'href="http://testserver/p/x/?view=a"' in page.text
        assert "location.replace(m.back)" in page.text
        # Only a page on this server.
        r = client.post("/api/me/mcp/o/oauth", json={"origin": HERE, "back": "https://evil.example/"})
        assert "Back to exuvia" not in client.get(authorize(r.json()["url"])).text


def test_a_refresh_goes_to_the_token_endpoint_the_server_named(tmp_path, oauth):
    # Discovery is kept with the tokens: a later turn refreshes at the
    # authorization server's token endpoint, not at `<server origin>/token`.
    oauth.token_path = "/as/token"
    root = tmp_path / "proj"
    Project(root)
    with TestClient(create_app(root)) as client:
        client.put("/api/me/mcp/o", json={"url": f"{oauth.base}/mcp"})
        # Kept as already run out (under TOKEN_MARGIN), yet good for the sign-in's own
        # requests: at 1 s, a loaded machine had the SDK refresh it during the sign-in.
        oauth.expires_in = 30
        client.get(authorize(start(client)))
        assert oauth.issued == 1 and oauth.token_hits == 1
        r = client.post("/api/me/mcp/o/test").json()
        assert r["ok"], r
        assert oauth.issued == 2 and oauth.token_hits == 2


def test_a_sign_in_is_kept_only_for_the_server_it_was_made_for(tmp_path, oauth):
    root = tmp_path / "proj"
    Project(root)
    with TestClient(create_app(root)) as client:
        # Pointed elsewhere before the person came back.
        client.put("/api/me/mcp/o", json={"url": f"{oauth.base}/mcp"})
        back = authorize(start(client))
        client.put("/api/me/mcp/o", json={"url": "https://other.example/mcp"})
        client.get(back)
        assert server_row(client)["signed_in"] is False
        # Removed and added again with another URL.
        client.put("/api/me/mcp/o", json={"url": f"{oauth.base}/mcp"})
        back = authorize(start(client))
        client.delete("/api/me/mcp/o")
        client.put("/api/me/mcp/o", json={"url": "https://other.example/mcp"})
        client.get(back)
        assert server_row(client)["signed_in"] is False


def test_a_refresh_does_not_undo_a_sign_out(tmp_path):
    from exuvia.agent_mcp import McpServers
    from exuvia.db import SQLiteDatabase

    store = McpServers(SQLiteDatabase(tmp_path / "mcp.db"), people=False, allow_private=True, owns_db=True)
    store.put("", "o", url="https://mcp.example/mcp")
    store.set_oauth("", "o", {"tokens": {"access_token": "a", "token_type": "bearer"}})
    server = store.active("")[0]  # a turn starts with that sign-in
    store.set_oauth("", "o", None)  # the person signs out meanwhile
    server.save_oauth({"tokens": {"access_token": "b", "token_type": "bearer"}})  # and the turn refreshes
    assert store.list("")[0]["signed_in"] is False
    # A turn's own refreshes follow one another.
    store.set_oauth("", "o", {"tokens": {"access_token": "c", "token_type": "bearer"}})
    server = store.active("")[0]
    server.save_oauth({"tokens": {"access_token": "d", "token_type": "bearer"}})
    server.save_oauth({"tokens": {"access_token": "e", "token_type": "bearer"}})
    assert store.get("", "o").oauth["tokens"]["access_token"] == "e"
    store.close()


def test_cimd_client_metadata_document_is_public_and_respects_origin(tmp_path, monkeypatch):
    monkeypatch.setenv("EXUVIA_AUTH", "headers")
    root = tmp_path / "proj"
    Project(root)
    with TestClient(create_app(root)) as client:
        # Unauthenticated external authorization servers must be able to fetch CIMD JSON.
        assert client.get("/api/me/mcp").status_code == 401
        r = client.get(
            "/api/me/mcp/oauth/client-metadata.json",
            headers={"X-Forwarded-Proto": "https", "X-Forwarded-Host": "hub.example.com"},
        )
        assert r.status_code == 200
        assert r.headers["cache-control"] == "public, max-age=3600"
        doc = r.json()
        assert doc == {
            "client_id": "https://hub.example.com/api/me/mcp/oauth/client-metadata.json",
            "client_name": "Exuvia",
            "client_uri": "https://hub.example.com",
            "redirect_uris": ["https://hub.example.com/api/me/mcp/oauth/callback"],
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
        }

        monkeypatch.setenv("EXUVIA_PUBLIC_URL", "https://public.example.com/")
        doc2 = client.get("/api/me/mcp/oauth/client-metadata.json").json()
        assert doc2["client_id"] == "https://public.example.com/api/me/mcp/oauth/client-metadata.json"
        assert doc2["redirect_uris"] == ["https://public.example.com/api/me/mcp/oauth/callback"]

        monkeypatch.setenv("EXUVIA_AGENT_MCP", "off")
        assert client.get("/api/me/mcp/oauth/client-metadata.json").status_code == 404


def test_cimd_sign_in_and_refresh_without_dynamic_registration(tmp_path, oauth):
    oauth.cimd = True
    https_origin = "https://hub.example.com"
    root = tmp_path / "proj"
    Project(root)
    with TestClient(create_app(root)) as client:
        client.put("/api/me/mcp/o", json={"url": f"{oauth.base}/mcp"})

        def fetch_cimd(cid):
            assert cid == f"{https_origin}/api/me/mcp/oauth/client-metadata.json"
            r = client.get(
                "/api/me/mcp/oauth/client-metadata.json",
                headers={"X-Forwarded-Proto": "https", "X-Forwarded-Host": "hub.example.com"},
            )
            assert r.status_code == 200
            return r.json()

        oauth.cimd_validator = fetch_cimd

        # Non-HTTPS origin gives a clear error when the server requires CIMD and has no DCR.
        r_http = client.post("/api/me/mcp/o/oauth", json={"origin": HERE}).json()
        assert not r_http["ok"] and "https://" in r_http["error"] and "CIMD" in r_http["error"]

        # HTTPS origin completes full OAuth sign-in via CIMD without calling /register.
        oauth.register_hits = 0
        r = client.post("/api/me/mcp/o/oauth", json={"origin": https_origin})
        assert r.status_code == 200, r.text
        url = r.json()["url"]
        params = httpx.URL(url).params
        assert params["client_id"] == f"{https_origin}/api/me/mcp/oauth/client-metadata.json"
        assert params["redirect_uri"] == f"{https_origin}/api/me/mcp/oauth/callback"

        back = httpx.get(url, follow_redirects=False).headers["location"]
        assert back.startswith(f"{https_origin}/api/me/mcp/oauth/callback?")
        page = client.get(back[len(https_origin):])
        assert page.status_code == 200 and "Signed in to o" in page.text
        assert oauth.register_hits == 0
        assert server_row(client)["signed_in"] is True

        # Refresh works on subsequent turns with CIMD credentials.
        oauth.expires_in = 30
        r2 = client.post("/api/me/mcp/o/oauth", json={"origin": https_origin})
        back2 = httpx.get(r2.json()["url"], follow_redirects=False).headers["location"]
        assert "Signed in to o" in client.get(back2[len(https_origin):]).text
        assert oauth.issued == 2
        assert client.post("/api/me/mcp/o/test").json()["ok"]
        assert oauth.issued == 3
        assert oauth.register_hits == 0


def test_optional_auth_server_offers_and_runs_proactive_cimd_sign_in(tmp_path, oauth):
    oauth.cimd = True
    oauth.optional_auth = True
    https_origin = "https://hub.example.com"
    root = tmp_path / "proj"
    Project(root)
    with TestClient(create_app(root)) as client:
        client.put("/api/me/mcp/kalshi", json={"url": f"{oauth.base}/mcp"})
        oauth.cimd_validator = lambda cid: client.get(
            "/api/me/mcp/oauth/client-metadata.json",
            headers={"X-Forwarded-Proto": "https", "X-Forwarded-Host": "hub.example.com"},
        ).json()

        # Public tools connect without auth, yet Test advertises optional OAuth sign-in.
        before = client.post("/api/me/mcp/kalshi/test").json()
        assert before["ok"] and before.get("signin") is True
        assert "list_nodes" in {t["name"] for t in before["tools"]}

        # Non-HTTPS origin explains CIMD requires HTTPS.
        r_http = client.post("/api/me/mcp/kalshi/oauth", json={"origin": HERE}).json()
        assert not r_http["ok"] and "https://" in r_http["error"] and "CIMD" in r_http["error"]

        # HTTPS origin proactively runs OAuth via CIMD even though list_tools returned 200.
        oauth.register_hits = 0
        r = client.post("/api/me/mcp/kalshi/oauth", json={"origin": https_origin})
        assert r.status_code == 200, r.text
        url = r.json()["url"]
        assert httpx.URL(url).params["client_id"] == f"{https_origin}/api/me/mcp/oauth/client-metadata.json"

        back = httpx.get(url, follow_redirects=False).headers["location"]
        page = client.get(back[len(https_origin):])
        assert page.status_code == 200 and "Signed in to kalshi" in page.text
        assert oauth.register_hits == 0
        assert server_row(client)["signed_in"] is True

        # Once signed in, Test succeeds without asking to sign in again.
        after = client.post("/api/me/mcp/kalshi/test").json()
        assert after["ok"] and "signin" not in after



def test_localhost_signs_in_with_the_shared_client(tmp_path, oauth, monkeypatch):
    from exuvia import agent_mcp

    local, shared = "http://localhost:7420", "https://auth.exuvia.run"
    oauth.cimd = oauth.optional_auth = True
    monkeypatch.setattr(agent_mcp, "SHARED_CLIENT_PROVIDERS", {f"{oauth.base}/mcp": "kalshi"})
    oauth.cimd_validator = lambda cid: {
        "client_id": f"{shared}/oauth/client.json", "redirect_uris": [f"{shared}/oauth/callback"],
        "token_endpoint_auth_method": "none",
    }

    def through_the_page(url):
        """What auth.exuvia.run does (site/auth/public/signin.js): the request
        to the provider is its own, and the answer goes to the hub's callback."""
        page, _, details = url.partition("#")
        assert page == f"{shared}/start"  # the details follow the #, so no server gets them
        q = {k: v[0] for k, v in parse_qs(details).items()}
        assert set(q) == {"provider", "hub", "state", "code_challenge"}
        assert q["provider"] == "kalshi" and q["hub"] == local
        assert len(q["state"]) >= 32 and len(q["code_challenge"]) == 43
        back = httpx.get(f"{oauth.base}/authorize", params={
            "response_type": "code", "client_id": f"{shared}/oauth/client.json", "redirect_uri": f"{shared}/oauth/callback",
            "state": q["state"], "code_challenge": q["code_challenge"], "code_challenge_method": "S256",
        }).headers["location"]
        assert back.startswith(f"{shared}/oauth/callback?")
        return "/api/me/mcp/oauth/callback?" + back.partition("?")[2]

    root = tmp_path / "proj"
    Project(root)
    with TestClient(create_app(root)) as client:
        client.put("/api/me/mcp/o", json={"url": f"{oauth.base}/mcp"})
        sign_in = lambda origin: client.post("/api/me/mcp/o/oauth", json={"origin": origin}).json()  # noqa: E731

        oauth.expires_in = 30  # so that the next connection refreshes
        page = client.get(through_the_page(sign_in(local)["url"]))
        assert "Signed in to o" in page.text and server_row(client)["signed_in"] is True
        assert oauth.issued == 1 and oauth.register_hits == 0
        assert client.post("/api/me/mcp/o/test").json()["ok"] and oauth.issued == 2

        # A hub on https is its own client; one on plain http elsewhere has none.
        own = httpx.URL(sign_in("https://hub.example.com")["url"])
        assert own.params["client_id"] == "https://hub.example.com/api/me/mcp/oauth/client-metadata.json"
        for origin in ("http://192.168.1.4:7420", "http://localhost.example.com"):
            assert "https://" in sign_in(origin)["error"]

        # A copy of the client, or none.
        monkeypatch.setenv("EXUVIA_MCP_SHARED_CLIENT", "https://signin.example.com/")
        assert sign_in(local)["url"].startswith("https://signin.example.com/start#")
        monkeypatch.setenv("EXUVIA_MCP_SHARED_CLIENT", "off")
        assert "https://" in sign_in(local)["error"]


def test_the_shared_clients_page_knows_its_providers():
    from pathlib import Path

    from exuvia.agent_mcp import SHARED_CLIENT, SHARED_CLIENT_PROVIDERS

    page = (Path(__file__).parents[1] / "site/auth/public/signin.js").read_text(encoding="utf-8")
    assert f'ORIGIN = "{SHARED_CLIENT}"' in page
    for url, name in SHARED_CLIENT_PROVIDERS.items():
        assert f'"{name}"' in page and f'resource: "{url}"' in page
