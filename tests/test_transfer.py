"""Copying a project between hubs (transfer.py): an export link
(POST /api/projects/{project}/export, GET /api/exports/<token>), and a new
project from an export (POST /api/projects/import, create_project's
from_export), for a code export and a full one.
"""

import asyncio
import io
import json
import stat
import time
import zipfile

import httpx
import pytest
from fastapi.testclient import TestClient

from exuvia import envvars, transfer
from exuvia.db import close_shared
from exuvia.mcp_server import hub_api_call
from exuvia.server import create_hub_app

from test_fork import ALICE, BOB, CAROL, source_project


def wait_idle(client: TestClient, who: dict | None = None, timeout: float = 120) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not client.get("/api/hub/state", headers=who or {}).json()["busy"]:
            return
        time.sleep(0.1)
    raise AssertionError("hub stayed busy")


@pytest.fixture(params=["sqlite-local", "sqlite-shared"])
def open_hub(request, tmp_path, monkeypatch):
    """A hub nobody signs in to (everyone is the operator, an admin), its
    records in each project's database or in one they share."""
    for name in ("EXUVIA_API_TOKEN", "EXUVIA_AUTH", "EXUVIA_DB", "EXUVIA_DB_SCOPE", envvars.KEY_ENV,
                 transfer.CODE_MAX_MB_ENV, transfer.FULL_MAX_MB_ENV, transfer.PRIVATE_ENV):
        monkeypatch.delenv(name, raising=False)
    if request.param == "sqlite-shared":
        monkeypatch.setenv("EXUVIA_DB", f"sqlite:///{(tmp_path / 'shared.db').as_posix()}")
    close_shared()
    with TestClient(create_hub_app(tmp_path / "hub")) as client:
        yield client
    close_shared()


@pytest.fixture
def people_hub(tmp_path, monkeypatch):
    """A hub where alice (an admin), bob and carol sign in through a proxy."""
    for name in ("EXUVIA_API_TOKEN", "EXUVIA_BROWSER_AUTH", "EXUVIA_AUTH_USER_HEADER", "EXUVIA_AUTH_EMAIL_HEADER",
                 "EXUVIA_AUTH_TRUSTED_PROXIES", "EXUVIA_DB", "EXUVIA_DB_SCOPE", "EXUVIA_DEFAULT_ACCESS", envvars.KEY_ENV,
                 transfer.PRIVATE_ENV):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("EXUVIA_AUTH", "headers")
    monkeypatch.setenv("EXUVIA_ADMINS", "alice")
    close_shared()
    with TestClient(create_hub_app(tmp_path / "hub")) as client:
        for who in (ALICE, BOB, CAROL):
            client.get("/api/me", headers=who)
        yield client
    close_shared()


def export(client: TestClient, project: str, tier: str = "code", who: dict | None = None) -> bytes:
    r = client.post(f"/api/projects/{project}/export", json={"tier": tier}, headers=who or {})
    assert r.status_code == 200, r.text
    link = r.json()
    assert link["url"].endswith(link["path"]) and link["path"].startswith("/api/exports/")
    assert link["expires_in"] == 600 and link["tier"] == tier
    got = client.get(link["path"])  # no sign-in: the link is the credential
    assert got.status_code == 200, got.text
    return got.content


def upload(client: TestClient, blob: bytes, who: dict | None = None, **params) -> httpx.Response:
    return client.post("/api/projects/import", params=params, content=blob,
                       headers={"Content-Type": "application/zip", **(who or {})})


def names(blob: bytes) -> set[str]:
    with zipfile.ZipFile(io.BytesIO(blob)) as zf:
        return {n.split("/", 1)[1] for n in zf.namelist() if not n.endswith("/")}


def manifest_of(blob: bytes) -> dict:
    with zipfile.ZipFile(io.BytesIO(blob)) as zf:
        return json.loads(zf.read(next(n for n in zf.namelist() if n.endswith(transfer.MANIFEST))))


def test_a_code_export_copies_the_code_and_asks_for_every_variable(open_hub):
    hub = open_hub
    source_project(hub)
    assert hub.post("/p/src/api/nodes/nums/run", json={"wait": 60}).json()["ok"]
    wait_idle(hub)
    hub.put("/p/src/api/env/REGION", json={"value": "eu", "secret": False})
    hub.put("/p/src/api/env/FRED_API_KEY", json={"value": "s3cret-value", "secret": True})

    blob = export(hub, "src")
    assert names(blob) == {"exuvia.json", "nodes/nums.py", "nodes/desk.py", "lib/helpers.py", "views/board/view.json",
                           "views/board/App.tsx", "README.md", "docs/plan.md", transfer.MANIFEST}
    meta = manifest_of(blob)
    assert meta["format"] == 1 and meta["tier"] == "code"
    assert meta["source"]["project"] == "src" and meta["source"]["name"] == "Sales" and meta["source"]["revision"]
    assert meta["env"] == [{"name": "FRED_API_KEY", "kind": "secret"}, {"name": "REGION", "kind": "plain"}]
    assert meta["scheduled"] == ["nums"]
    assert b"s3cret-value" not in blob and b"from-dotenv" not in blob and b"eu" not in json.dumps(meta["env"]).encode()

    r = upload(hub, blob, id="copy")
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["id"] == "copy" and out["name"] == "Copy of Sales" and out["tier"] == "code"
    assert out["forked_from"]["project"] == "src" and out["forked_from"]["tier"] == "code"
    assert out["forked_from"]["revision"] == meta["source"]["revision"]
    # Names only: the plain variable is asked for too.
    assert sorted(out["needs"]) == ["FRED_API_KEY", "REGION"] and out["paused"] == ["nums"] and out["no_data"] == ["desk"]
    src, dst = hub.app.state.hub.root / "src", hub.app.state.hub.root / "copy"
    for rel in ("nodes/nums.py", "lib/helpers.py", "views/board/App.tsx", "docs/plan.md"):
        assert (dst / rel).read_bytes() == (src / rel).read_bytes(), rel
    assert not (dst / ".env").exists() and not (dst / transfer.MANIFEST).exists()
    cfg = json.loads((dst / "exuvia.json").read_text(encoding="utf-8"))
    assert "failure_webhook" not in cfg and cfg["schedules"] == {"desk_report": "0 9 * * 1"}
    env = hub.get("/p/copy/api/env").json()
    assert env["variables"] == [] and sorted(q["name"] for q in env["requests"]) == ["FRED_API_KEY", "REGION"]
    assert {q["origin"] for q in env["requests"]} == {"import"}
    # No history, and its schedule is paused.
    assert hub.get("/p/copy/api/nodes/nums/history").json() == []
    assert {n["name"]: n["paused"] for n in hub.get("/p/copy/api/schedule").json()["nodes"]}["nums"] is True
    assert {r["origin"] for r in hub.get("/p/copy/api/code/revisions").json()} == {"import"}

    # Never over a project: an id taken is refused, and none given makes one.
    assert upload(hub, blob, id="src").status_code == 409
    again = upload(hub, blob).json()
    assert again["id"] not in ("src", "copy") and again["name"] == "Copy of Sales"


def test_the_workbench_code_download_is_an_export(open_hub):
    hub = open_hub
    source_project(hub)
    blob = hub.get("/p/src/api/code/archive").content
    assert manifest_of(blob)["tier"] == "code"
    r = upload(hub, blob, id="fromzip", name="From the zip")
    assert r.status_code == 200, r.text
    assert r.json()["name"] == "From the zip" and r.json()["forked_from"]["hub"] is None
    # A node's own download is not a whole project.
    assert transfer.MANIFEST not in names(hub.get("/p/src/api/code/archive?node=nums").content)


def test_a_full_export_brings_history_outputs_and_sharing(people_hub):
    hub = people_hub
    source_project(hub, ALICE, access="private")
    assert hub.post("/p/src/api/nodes/nums/run", json={"wait": 60}, headers=ALICE).json()["ok"]
    wait_idle(hub, ALICE)
    hub.put("/p/src/api/env/FRED_API_KEY", json={"value": "s3cret-value", "secret": True}, headers=ALICE)
    carol = hub.get("/api/me", headers=CAROL).json()["user"]["uid"]
    hub.put("/api/projects/src/sharing/people", json={"user": carol, "role": "editor"}, headers=ALICE)
    hub.put("/api/projects/src/sharing/people", json={"email": "dave@example.com", "role": "viewer"}, headers=ALICE)

    blob = export(hub, "src", "full", ALICE)
    files = names(blob)
    assert transfer.RECORDS in files and any(f.startswith(".exuvia/artifacts/nums/") for f in files)
    assert not any(f.startswith(".exuvia/") and not f.startswith(".exuvia/artifacts/") for f in files)
    meta = manifest_of(blob)
    assert meta["tier"] == "full" and meta["outputs"] >= 1 and meta["missing_outputs"] == []
    assert meta["sharing"]["owner"] == "alice@example.com" and meta["sharing"]["general"] == "private"
    assert sorted((m["email"], m["role"]) for m in meta["sharing"]["members"]) == [
        ("carol@example.com", "editor"), ("dave@example.com", "viewer")]
    assert b"s3cret-value" not in blob

    # Only an admin imports a full export.
    assert upload(hub, blob, CAROL, id="carols").status_code == 403
    r = upload(hub, blob, ALICE, id="moved")
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["tier"] == "full" and out["records"] > 0 and out["outputs"] >= 1
    assert out["not_shared"] == ["dave@example.com"] and out["needs"] == ["FRED_API_KEY"] and out["paused"] == ["nums"]
    # Its history and output came along: nums is fresh without running again.
    assert len(hub.get("/p/moved/api/nodes/nums/history", headers=ALICE).json()) == 1
    states = {n["name"]: n["state"] for n in hub.get("/p/moved/api/project", headers=ALICE).json()["nodes"]}
    assert states["nums"] == "fresh"
    revs = hub.get("/p/moved/api/code/revisions", headers=ALICE).json()
    assert {"import"} < {r["origin"] for r in revs}  # the original's saves, then the import's
    sharing = hub.get("/api/projects/moved/sharing", headers=ALICE).json()
    assert sharing["general"] == "private" and sharing["owner"]["email"] == "alice@example.com"
    assert [(m["user"]["email"], m["role"]) for m in sharing["people"]] == [("carol@example.com", "editor")]
    assert hub.get("/p/moved/api/project", headers=CAROL).status_code == 200
    assert hub.get("/p/moved/api/project", headers=BOB).status_code == 403
    assert hub.get("/p/moved/api/env", headers=ALICE).json()["variables"] == []


def test_who_may_export_and_how_long_a_link_lasts(people_hub):
    hub = people_hub
    source_project(hub, ALICE)  # bob can view
    assert hub.post("/api/projects/src/export", json={}, headers=BOB).status_code == 403
    bob = hub.get("/api/me", headers=BOB).json()["user"]["uid"]
    hub.put("/api/projects/src/sharing/people", json={"user": bob, "role": "editor"}, headers=ALICE)
    assert hub.post("/api/projects/src/export", json={"tier": "full"}, headers=BOB).status_code == 403
    assert hub.post("/api/projects/src/export", json={"tier": "all"}, headers=ALICE).status_code == 400
    path = hub.post("/api/projects/src/export", json={}, headers=BOB).json()["path"]
    assert hub.get(path).status_code == 200 and hub.get(path).status_code == 200  # more than once
    # Whoever made it must still be allowed to.
    hub.put("/api/projects/src/sharing/people", json={"user": bob, "role": "viewer"}, headers=ALICE)
    assert hub.get(path).status_code == 403
    # It stops once the code changes.
    path = hub.post("/api/projects/src/export", json={}, headers=ALICE).json()["path"]
    assert hub.put("/p/src/api/nodes/nums", json={"source": hub.get("/p/src/api/nodes/nums", headers=ALICE)
                                                  .json()["source"] + "\n"}, headers=ALICE).status_code == 200
    assert hub.get(path).status_code == 410
    assert hub.get("/api/exports/not-a-link").status_code == 404
    # And after ten minutes.
    key = hub.app.state.hub.keyring.keys()
    token = transfer.link_token(key[0], project="src", tier="code", revision=None, by=None)
    assert transfer.open_link(key, token)["project"] == "src"
    with pytest.raises(transfer.TransferError) as e:
        transfer.open_link(key, token, now=time.time() + transfer.LINK_TTL_S + 5)
    assert e.value.status == 410


def zip_of(entries: dict[str, bytes], links: tuple[str, ...] = ()) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
        for name in links:
            info = zipfile.ZipInfo(name)
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            zf.writestr(info, "/etc/passwd")
    return buf.getvalue()


GOOD = {"p/exuvia.json": b"{}", "p/" + transfer.MANIFEST: json.dumps({"format": 1, "tier": "code", "env": []}).encode()}


@pytest.mark.parametrize("entries,links,why", [
    ({**GOOD, "p/../evil.py": b"x"}, (), "outside"),
    ({**GOOD, "/abs.py": b"x"}, (), "outside"),
    (GOOD, ("p/nodes/link.py",), "link"),
    ({**GOOD, "q/nodes/a.py": b"x"}, (), "one folder"),
    ({"p/exuvia.json": b"{}"}, (), "exuvia-export.json"),
    ({**GOOD, "p/.env": b"A=1"}, (), "does not hold .env"),
    ({**GOOD, "p/.exuvia/artifacts/n/x.parquet": b"x"}, (), "does not hold"),
    ({**GOOD, "p/" + transfer.MANIFEST: json.dumps({"format": 99, "tier": "code"}).encode()}, (), "format 99"),
    ({**GOOD, "p/" + transfer.MANIFEST: json.dumps({"format": 1, "tier": "most"}).encode()}, (), "tier"),
])
def test_an_archive_that_is_not_an_export_is_refused(open_hub, entries, links, why):
    hub = open_hub
    r = upload(hub, zip_of(entries, links), id="bad")
    assert r.status_code == 400 and why in r.json()["detail"], r.text
    assert not (hub.app.state.hub.root / "bad").exists()


def test_an_archive_past_the_cap_is_refused(open_hub, monkeypatch):
    hub = open_hub
    assert upload(hub, b"not a zip", id="bad").status_code == 400
    monkeypatch.setenv(transfer.CODE_MAX_MB_ENV, "0.001")
    monkeypatch.setenv(transfer.FULL_MAX_MB_ENV, "0.001")
    r = upload(hub, zip_of({**GOOD, "p/README.md": b"x" * 5000}), id="big")
    assert r.status_code == 413, r.text
    assert not (hub.app.state.hub.root / "big").exists()


def test_create_project_fetches_an_export_link(open_hub, monkeypatch):
    hub = open_hub
    source_project(hub)
    link = hub.post("/api/projects/src/export", json={}).json()
    monkeypatch.setattr(transfer, "_transport", httpx.ASGITransport(app=hub.app))
    r = hub.post("/api/projects", json={"id": "fetched", "from_export": "http://otherhub" + link["path"]})
    assert r.status_code == 200, r.text
    assert r.json()["forked_from"]["project"] == "src" and r.json()["paused"] == ["nums"]
    assert hub.post("/api/projects", json={"id": "x", "from_export": link["url"], "template": "t"}).status_code == 400
    assert hub.post("/api/projects", json={"id": "x", "from_export": "file:///etc/passwd"}).status_code == 400
    bad = hub.post("/api/projects", json={"id": "x", "from_export": "http://otherhub/api/exports/nope"})
    assert bad.status_code == 400 and "404" in bad.json()["detail"]


def test_a_hub_with_sign_in_does_not_fetch_private_addresses(people_hub, monkeypatch):
    hub = people_hub
    r = hub.post("/api/projects", json={"id": "x", "from_export": "http://127.0.0.1:9/api/exports/t"}, headers=ALICE)
    assert r.status_code == 403 and transfer.PRIVATE_ENV in r.json()["detail"]

    def redirect(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/t"):  # to an export link on a private address
            return httpx.Response(302, headers={"location": "http://10.0.0.1/api/exports/t2"})
        return httpx.Response(302, headers={"location": "/admin/secret"})  # to another page

    monkeypatch.setattr(transfer, "_transport", httpx.MockTransport(redirect))
    r = hub.post("/api/projects", json={"id": "x", "from_export": "http://hub.invalid/api/exports/t"}, headers=ALICE)
    assert r.status_code == 403 and "10.0.0.1" in r.json()["detail"]
    # Only export links, there and on every redirect: never another page.
    for url in ("http://hub.invalid/admin", "http://hub.invalid/api/exports/t?x=1", "http://hub.invalid/api/projects"):
        r = hub.post("/api/projects", json={"id": "x", "from_export": url}, headers=ALICE)
        assert r.status_code == 400 and "export link" in r.json()["detail"], url
    r = hub.post("/api/projects", json={"id": "x", "from_export": "http://hub.invalid/hubs/a/api/exports/x2"}, headers=ALICE)
    assert r.status_code == 400 and "export link" in r.json()["detail"], r.text


def test_the_mcp_tool_asks_the_hub_for_a_link():
    calls = []

    async def request(method, path, body, query):
        calls.append((method, path, body))
        return 200, {"path": "/api/exports/tok", "url": "http://hub/api/exports/tok", "id": "c"}

    ok, text = asyncio.run(hub_api_call("export_project", {"project": "src", "tier": "full"}, request, "https://hub.example"))
    assert ok and calls == [("POST", "/api/projects/src/export", {"tier": "full"})]
    assert json.loads(text)["url"] == "https://hub.example/api/exports/tok"
    ok, _ = asyncio.run(hub_api_call("create_project", {"from_export": "https://a/api/exports/t", "id": "c"}, request, ""))
    assert calls[-1] == ("POST", "/api/projects", {"id": "c", "from_export": "https://a/api/exports/t"})


def test_only_an_export_links_path_is_fetched():
    for ok in ("/api/exports/abc_=-", "/hub/a.b/api/exports/x"):
        assert transfer.is_link_path(ok), ok
    for bad in ("", "/api/exports/", "/api/exports/a/b", "/admin", "/../api/exports/x", "api/exports/x",
                "//api/exports/x", "/api/exports/a%2f", "/x/" * 3000 + "api/exports/t"):
        assert not transfer.is_link_path(bad), bad[:40]
    started = time.monotonic()
    assert not transfer.is_link_path("/" + "-/" * 2000 + "!")
    assert time.monotonic() - started < 0.5


def test_from_export_connects_to_the_address_it_checked(people_hub, monkeypatch):
    """A name that answers a public address to the check and a private one
    after is refused: the download dials the checked address, or nothing."""
    import socket

    for name in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.delenv(name, raising=False)
    seen = []

    def getaddrinfo(host, *args, **kwargs):
        seen.append(host)
        addr = "93.184.215.14" if len(seen) == 1 else "10.0.0.5"
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (addr, 0))]

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    r = people_hub.post("/api/projects", json={"id": "x", "from_export": "http://changes.example/api/exports/t"},
                        headers=ALICE)
    assert r.status_code == 403 and "private address" in r.json()["detail"], r.text
    assert seen == ["changes.example", "changes.example"]  # checked, then looked up once to connect: refused
