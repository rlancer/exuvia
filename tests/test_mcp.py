"""`exuvia mcp`: the agent's tools for MCP clients, in process, relayed to a
running server, and over a real stdio pipe. Also `POST /api/tools/{name}`."""

import ast
import asyncio
import json
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from exuvia.agent import READ_TOOLS, TOOLS
from exuvia.project import Project
from exuvia.server import create_app

mcp = pytest.importorskip("mcp")

from mcp import Client, StdioServerParameters  # noqa: E402

from exuvia.mcp_server import LocalBackend, RemoteBackend, build_server, shell_quote  # noqa: E402

SRC = '''import exuvia


@exuvia.node()
def nums():
    """Three numbers."""
    import duckdb

    return duckdb.sql("select * from (values (1), (2), (3)) t(n)")
'''
TOTAL = "select sum(n) as s from nums\n"
TOOL_NAMES = {"guide", *(t["name"] for t in TOOLS)}
HUB_TOOL_NAMES = {
    "list_projects", "confirm_project", "confirm_projects", "create_project", "fork_project", "export_project", "list_people", "list_groups", "get_group", "create_group", "update_group",
    "delete_group", "set_group_member", "set_project_group", "get_project_sharing", "set_project_member",
    "set_project_access",
}


def text(result) -> str:
    return "".join(c.text for c in result.content)


async def drive(backend) -> dict:
    """Build and run a small graph through an MCP client; return what it saw."""
    await backend.start()
    try:
        server = build_server(backend, await backend.instructions())
        async with Client(server) as client:
            tools = {t.name: t for t in (await client.list_tools()).tools}
            guide = await client.call_tool("guide", {})
            wrote = await client.call_tool("write_node", {"name": "nums", "kind": "python", "source": SRC})
            await client.call_tool("write_node", {"name": "total", "kind": "sql", "source": TOTAL})
            ran = await client.call_tool("run_node", {"name": "total"})
            queried = await client.call_tool("query_data", {"sql": "select max(n) as m from nums"})
            bad = await client.call_tool("write_node", {"name": "x"})
            missing = await client.call_tool("run_node", {"name": "nope"})
        return {
            "tools": tools,
            "guide": text(guide),
            "wrote": wrote,
            "ran": ran,
            "queried": queried,
            "bad": bad,
            "missing": missing,
            "instructions": server.instructions,
        }
    finally:
        await backend.stop()


def check(seen: dict) -> None:
    assert set(seen["tools"]) == TOOL_NAMES
    # readOnlyHint: what a client may call without asking the person first.
    read = {n for n, t in seen["tools"].items() if t.annotations and t.annotations.read_only_hint}
    assert read == {"guide", *READ_TOOLS}
    assert seen["tools"]["write_node"].annotations.read_only_hint is False
    schema = seen["tools"]["run_node"].input_schema
    assert schema["required"] == ["name"] and "params" in schema["properties"]
    # A client is told in a few lines what this is; the guide tool has how it works.
    assert "How exuvia works" in seen["guide"] and "How exuvia works" not in seen["instructions"]
    assert "call `guide` with the topic of the task" in seen["instructions"]
    assert not seen["wrote"].is_error and json.loads(text(seen["wrote"]))["written"] == "nums"
    out = json.loads(text(seen["ran"]))
    assert not seen["ran"].is_error and out["runs"] == {"nums": "success", "total": "success"}
    assert out["head"] == [{"s": 6}]
    assert json.loads(text(seen["queried"])) == [{"m": 3}]
    # Errors come back as tool results the model can read, not protocol errors.
    assert seen["bad"].is_error and text(seen["bad"]).startswith("INVALID_INPUT")
    assert seen["missing"].is_error and "no node named nope" in text(seen["missing"])


def project(tmp_path):
    Project(tmp_path)  # creates nodes/
    return tmp_path


def test_local_backend_runs_the_agent_tools(tmp_path):
    backend = LocalBackend(project(tmp_path))
    check(asyncio.run(drive(backend)))
    # Changes and runs are recorded as the MCP client's.
    ws = backend.ws
    assert ws.code_revisions(node="nums", limit=5)[0]["origin"] == "mcp"
    assert ws.store.runs_for("total")[0]["trigger"] == "mcp"


@pytest.mark.parametrize(("sql", "columns", "expected"), [
    (
        """select 9007199254740993::decimal(19,0) as typed_id,
                  1234567890123456.123456::decimal(22,6) as amount""",
        [{"name": "typed_id", "type": "DECIMAL(19,0)"}, {"name": "amount", "type": "DECIMAL(22,6)"}],
        [{"typed_id": "9007199254740993", "amount": "1234567890123456.123456"}],
    ),
    (
        """select ts from (values (timestamp_ns '2024-06-01 07:00:00.123456789'),
                                  (timestamp_ns '2024-06-01 07:00:00.123456790')) t(ts) order by ts""",
        [{"name": "ts", "type": "TIMESTAMP_NS"}],
        [{"ts": "2024-06-01T07:00:00.123456789"}, {"ts": "2024-06-01T07:00:00.123456790"}],
    ),
], ids=["decimal", "timestamp_ns"])
def test_previews_keep_every_digit(tmp_path, sql, columns, expected):
    root = project(tmp_path)
    (root / "nodes" / "precision_example.sql").write_text(sql)

    async def preview():
        backend = LocalBackend(root)
        await backend.start()
        try:
            async with Client(build_server(backend, "")) as client:
                run = await client.call_tool("run_node", {"name": "precision_example"})
                query = await client.call_tool("query_data", {"sql": "select * from precision_example"})
                assert json.loads(text(run))["head"] == expected
                assert json.loads(text(query)) == expected
        finally:
            await backend.stop()

    asyncio.run(preview())
    with TestClient(create_app(root)) as client:
        for data in (client.get("/api/nodes/precision_example/data?limit=3").json(),
                     client.post("/api/query", json={"sql": sql}).json()):
            assert data["columns"] == columns
            assert data["rows"] == [list(row.values()) for row in expected]
        assert client.get("/api/nodes/precision_example/export?format=json").json() == expected


def test_tools_route(tmp_path):
    with TestClient(create_app(project(tmp_path))) as client:
        guide = client.get("/api/guide").json()
        assert {t["name"] for t in guide["tools"]} == TOOL_NAMES - {"guide"}
        assert all(t["input_schema"]["type"] == "object" for t in guide["tools"])

        r = client.post("/api/tools/write_node", json={"name": "nums", "kind": "python", "source": SRC},
                        headers={"X-Exuvia-Origin": "my-bot"})
        assert r.status_code == 200 and r.json()["ok"] and r.json()["node"] == "nums"
        revs = client.get("/api/code/revisions", params={"node": "nums"}).json()
        assert revs[0]["origin"] == "my-bot"

        r = client.post("/api/tools/run_node", json={"name": "nums"}).json()
        assert r["ok"] and json.loads(r["text"])["rows"] == 3
        assert client.get("/api/nodes/nums/runs").json()[0]["trigger"] == "api"

        r = client.post("/api/tools/list_nodes").json()  # no body: no arguments
        assert r["ok"] and [n["name"] for n in json.loads(r["text"])] == ["nums"]

        r = client.post("/api/tools/write_node", json=["not", "an", "object"]).json()
        assert not r["ok"] and r["text"].startswith("INVALID_INPUT: tool input must be an object. `")
        assert client.post("/api/tools/drop_everything", json={}).status_code == 404


@pytest.fixture
def served(tmp_path):
    """`exuvia serve` on a real port, in a thread."""
    import uvicorn

    root = project(tmp_path)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(create_app(root), host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 30
    while not server.started:
        assert time.monotonic() < deadline, "server did not start"
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}", root
    server.should_exit = True
    thread.join(timeout=10)


def test_remote_backend_relays_to_a_running_server(served):
    url, root = served
    check(asyncio.run(drive(RemoteBackend(url))))
    # The server did the work: its project has the nodes, recorded as "mcp".
    with TestClient(create_app(root)) as client:
        revs = client.get("/api/code/revisions", params={"node": "total"}).json()
        assert revs[0]["origin"] == "mcp"


def test_remote_backend_starts_without_a_running_server():
    """No workbench yet: the relay still lists the tools, and calls (and
    the guide) say how to start one, so the agent can fix it itself."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]  # nothing listens here once the socket closes

    async def go():
        backend = RemoteBackend(f"http://127.0.0.1:{port}")
        await backend.start()
        try:
            return await backend.tools(), await backend.instructions(), await backend.call("list_nodes", {})
        finally:
            await backend.stop()

    tools, instructions, (ok, text) = asyncio.run(go())
    assert {t["name"] for t in tools} == {t["name"] for t in TOOLS}
    assert not ok
    for said in (text, instructions):
        assert "could not reach exuvia" in said and f"exuvia serve <project folder> --port {port}" in said


def test_remote_backend_picks_up_a_server_started_later(served):
    url, _ = served

    async def go():
        backend = RemoteBackend("http://127.0.0.1:1")  # nothing there
        await backend.start()
        backend.api = f"{url}/api"  # ...until the workbench comes up
        try:
            return await backend.call("list_nodes", {}), await backend.instructions()
        finally:
            await backend.stop()

    (ok, _), instructions = asyncio.run(go())
    assert ok and "could not reach" not in instructions


def test_stdio_end_to_end(tmp_path):
    """The real command, spoken to over its stdin/stdout."""
    root = project(tmp_path)
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "exuvia.cli", "mcp", str(root)],
        env={**os.environ, "EXUVIA_MAX_PARALLEL": "1"},
    )

    async def go():
        async with Client(params) as client:
            tools = {t.name for t in (await client.list_tools()).tools}
            await client.call_tool("write_node", {"name": "nums", "kind": "python", "source": SRC})
            ran = await client.call_tool("run_node", {"name": "nums"})
            return tools, ran

    tools, ran = asyncio.run(go())
    assert tools == TOOL_NAMES
    assert not ran.is_error and json.loads(text(ran))["rows"] == 3
    assert (root / "nodes" / "nums.py").read_text(encoding="utf-8") == SRC


def test_refuses_a_directory_that_is_not_a_project(tmp_path, capsys):
    from exuvia.mcp_server import main

    with pytest.raises(SystemExit, match="not an exuvia project"):
        main(str(tmp_path), None)
    assert not (tmp_path / "nodes").exists()


def _serve(app):
    """An app on a real port, in a thread; returns (url, server, thread)."""
    import uvicorn

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 30
    while not server.started:
        assert time.monotonic() < deadline, "server did not start"
        time.sleep(0.05)
    return f"http://127.0.0.1:{port}", server, thread


@pytest.fixture
def hub_served(tmp_path, monkeypatch):
    """`exuvia hub` with a token on a real port."""
    from exuvia.server import create_hub_app

    monkeypatch.setenv("EXUVIA_API_TOKEN", "s3cret")
    url, server, thread = _serve(create_hub_app(tmp_path / "hub"))
    yield url
    server.should_exit = True
    thread.join(timeout=10)


def test_a_hub_url_relays_to_every_project(hub_served):
    """`exuvia mcp --url <hub>`: one server for the whole hub. The agent
    lists and creates projects, and names the project on every tool call."""
    from exuvia.mcp_server import HubBackend, remote_backend

    async def go():
        backend = await remote_backend(hub_served, "s3cret")
        assert isinstance(backend, HubBackend)
        await backend.start()
        try:
            server = build_server(backend, await backend.instructions())
            async with Client(server) as client:
                tools = {t.name: t for t in (await client.list_tools()).tools}
                empty = text(await client.call_tool("list_projects", {}))
                made = await client.call_tool("create_project", {"id": "books", "name": "Books"})
                await client.call_tool("create_project", {"id": "other"})
                dup = await client.call_tool("create_project", {"id": "books"})
                wrote = await client.call_tool("write_node", {"project": "books", "name": "nums", "kind": "python", "source": SRC})
                ran = await client.call_tool("run_node", {"project": "books", "name": "nums"})
                forked = await client.call_tool("fork_project", {"project": "books", "id": "books2"})
                other = await client.call_tool("list_nodes", {"project": "other"})
                no_project = await client.call_tool("list_nodes", {})
                missing = await client.call_tool("list_nodes", {"project": "nope"})
                hub_guide = text(await client.call_tool("guide", {}))
                book_guide = await client.call_tool("guide", {"project": "books"})
                listing = json.loads(text(await client.call_tool("list_projects", {})))
                docs = await client.call_tool("docs", {"topic": "Kerberos"})
                no_id = json.loads(text(await client.call_tool("create_project", {"name": "Named only"})))
            return locals() | {"instructions": server.instructions}
        finally:
            await backend.stop()

    seen = asyncio.run(go())
    tools = seen["tools"]
    assert set(tools) == {"guide", *HUB_TOOL_NAMES, *(t["name"] for t in TOOLS)}
    run_schema = tools["run_node"].input_schema
    assert run_schema["required"] == ["project", "name"] and "project" in run_schema["properties"]
    assert "project" not in tools["guide"].input_schema.get("required", [])
    hint = {n: t.annotations.read_only_hint for n, t in tools.items()}
    assert hint["list_projects"] and hint["get_group"] and hint["read_node"] and hint["guide"]
    assert not hint["create_project"] and not hint["delete_group"] and not hint["write_node"]
    assert "project" not in tools["docs"].input_schema["properties"]  # about exuvia, not a project
    assert not seen["docs"].is_error and text(seen["docs"]).startswith("## Kerberos")
    assert "no projects yet" in seen["instructions"]
    assert json.loads(seen["empty"])["projects"] == []

    assert not seen["made"].is_error
    assert json.loads(text(seen["made"])) == {"id": "books", "name": "Books", "workbench": f"{hub_served}/p/books/"}
    assert seen["dup"].is_error and "already exists" in text(seen["dup"])
    forked = json.loads(text(seen["forked"]))
    assert forked["name"] == "Copy of Books" and forked["forked_from"]["project"] == "books"
    assert forked["workbench"] == f"{hub_served}/p/books2/"
    assert seen["no_id"]["id"].startswith("named-only-")  # no id: the hub makes one from the name
    assert not seen["wrote"].is_error
    assert not seen["ran"].is_error and json.loads(text(seen["ran"]))["rows"] == 3
    assert json.loads(text(seen["other"])) == []  # each project is its own
    assert seen["no_project"].is_error and "name the project" in text(seen["no_project"])
    assert "ask them" in text(seen["no_project"])
    assert seen["missing"].is_error and "no project nope" in text(seen["missing"])

    assert "Every project tool takes the project's id" in seen["hub_guide"] and "- books: Books" in seen["hub_guide"]
    # With several projects and no word on which, the agent asks instead of taking the first.
    assert "ask the user which one" in seen["hub_guide"] and "never the first one listed" in seen["hub_guide"]
    assert "ask them first" in run_schema["properties"]["project"]["description"]
    assert not seen["book_guide"].is_error and "How exuvia works" in text(seen["book_guide"])
    assert {p["id"]: p["nodes"] for p in seen["listing"]["projects"]} == {"books": 1, "books2": 1, "other": 0}


def test_a_hub_url_organizes_groups(hub_served):
    """Through the relay, the agent makes groups, starts a project in one,
    moves projects between groups and renames and deletes a group, with the
    hub API's checks: a hub nobody signs in to (the token only) has no
    people to add."""
    from exuvia.mcp_server import remote_backend

    async def go():
        backend = await remote_backend(hub_served, "s3cret")
        await backend.start()
        try:
            async with Client(build_server(backend, "")) as client:
                async def call(name, args):
                    r = await client.call_tool(name, args)
                    return r.is_error, text(r)

                _, made = await call("create_group", {"name": "Research"})
                gid = json.loads(made)["id"]
                in_group = await call("create_project", {"id": "books", "group": gid})
                await call("create_project", {"id": "loose"})
                moved = await call("set_project_group", {"project": "loose", "group": gid})
                group = await call("get_group", {"group": gid})
                out = await call("set_project_group", {"project": "loose", "group": None})
                renamed = await call("update_group", {"group": gid, "name": "Lab"})
                listed = await call("list_groups", {})
                person = await call("set_group_member", {"group": gid, "email": "bob@example.com", "role": "editor"})
                both = await call("set_group_member", {"group": gid, "user": "u1", "email": "b@x.org", "role": "viewer"})
                nothing = await call("update_group", {"group": gid})
                no_group = await call("create_project", {"id": "x", "group": "nope"})
                sneaky = await call("get_group", {"group": "../projects"})
                bad_project = await call("set_project_group", {"project": "../api", "group": gid})
                deleted = await call("delete_group", {"group": gid})
                after = await call("list_projects", {})
            return locals()
        finally:
            await backend.stop()

    seen = asyncio.run(go())
    err, made = seen["in_group"]
    assert not err and json.loads(made)["group"]["id"] == seen["gid"]
    assert json.loads(made)["workbench"] == f"{hub_served}/p/books/"
    assert not seen["moved"][0]
    err, group = seen["group"]
    assert not err and {p["id"] for p in json.loads(group)["projects"]} == {"books", "loose"}
    assert not seen["out"][0] and json.loads(seen["out"][1])["group"] is None
    assert not seen["renamed"][0] and json.loads(seen["renamed"][1])["name"] == "Lab"
    assert [(g["name"], g["projects"]) for g in json.loads(seen["listed"][1])["groups"]] == [("Lab", 1)]
    assert seen["person"][0] and "nobody signs in" in seen["person"][1]
    assert seen["both"][0] and "give one of `user`" in seen["both"][1]
    assert seen["nothing"][0] and "INVALID_INPUT" in seen["nothing"][1]
    assert seen["no_group"][0] and "no group nope" in seen["no_group"][1]
    assert seen["sneaky"][0] and "INVALID_INPUT: no group ../projects" in seen["sneaky"][1]
    assert seen["bad_project"][0] and "no project ../api" in seen["bad_project"][1]
    assert not seen["deleted"][0] and json.loads(seen["deleted"][1])["projects"] == ["books"]
    assert {p["id"]: p["group"] for p in json.loads(seen["after"][1])["projects"]} == {"books": None, "loose": None}


def test_a_hub_url_needs_the_token(hub_served):
    from exuvia.mcp_server import remote_backend

    async def go():
        backend = await remote_backend(hub_served, None)
        await backend.start()

    with pytest.raises(RuntimeError, match="turned the token away"):
        asyncio.run(go())


def test_which_urls_relay_to_a_whole_hub(hub_served, served):
    """Only a hub's own address; a hub project or an `exuvia serve` is one project."""
    from exuvia.mcp_server import HubBackend, remote_backend

    async def kinds():
        out = []
        for url in (hub_served, hub_served + "/", f"{hub_served}/p/books", served[0], "http://127.0.0.1:1"):
            b = await remote_backend(url, "s3cret")
            out.append(type(b).__name__)
            await b.http.aclose()
        return out

    assert asyncio.run(kinds()) == ["HubBackend", "HubBackend", "RemoteBackend", "RemoteBackend", "RemoteBackend"]
    assert HubBackend  # imported for the names above


def test_hub_tools_route(tmp_path):
    from exuvia.server import create_hub_app

    with TestClient(create_hub_app(tmp_path / "hub")) as hub:
        tools = hub.get("/api/tools").json()["tools"]
        assert {t["name"] for t in tools} == TOOL_NAMES - {"guide"}


# -- MCP over HTTP: the server's own /mcp (exuvia/mcp_http.py) ------------------


def http_client(url: str, token: str | None = None):
    """An MCP client of a Streamable HTTP endpoint, as Claude Code or Codex
    connect with just the address (and a bearer token)."""
    from mcp.client.streamable_http import streamable_http_client
    from mcp.shared._httpx_utils import create_mcp_http_client

    headers = {"Authorization": f"Bearer {token}"} if token else None
    return Client(streamable_http_client(url, http_client=create_mcp_http_client(headers=headers)))


async def drive_http(url: str, token: str | None = None) -> dict:
    async with http_client(url, token) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
        guide = text(await client.call_tool("guide", {}))
        wrote = await client.call_tool("write_node", {"name": "nums", "kind": "python", "source": SRC})
        await client.call_tool("write_node", {"name": "total", "kind": "sql", "source": TOTAL})
        ran = await client.call_tool("run_node", {"name": "total"})
        queried = await client.call_tool("query_data", {"sql": "select max(n) as m from nums"})
        bad = await client.call_tool("write_node", {"name": "x"})
        missing = await client.call_tool("run_node", {"name": "nope"})
        instructions = client.instructions
    return locals()


def test_serve_answers_mcp_over_http(served):
    """`exuvia serve` is its own MCP server at /mcp: no `exuvia mcp` needed."""
    url, root = served
    check(asyncio.run(drive_http(f"{url}/mcp")))
    with TestClient(create_app(root)) as client:
        revs = client.get("/api/code/revisions", params={"node": "total"}).json()
        assert revs[0]["origin"] == "mcp"
        assert client.get("/api/nodes/total/runs").json()[0]["trigger"] == "mcp"
    # Some clients add a trailing slash.
    assert asyncio.run(drive_http(f"{url}/mcp/"))["instructions"]


def test_a_hub_answers_mcp_over_http(hub_served):
    """<hub>/mcp: every project, the same tools as `exuvia mcp --url <hub>`;
    <hub>/p/<id>/mcp: one project. Both behind the API's token."""
    async def hub_wide(token):
        async with http_client(f"{hub_served}/mcp", token) as client:
            tools = {t.name: t for t in (await client.list_tools()).tools}
            empty = client.instructions
            made = await client.call_tool("create_project", {"id": "books", "name": "Books"})
            dup = await client.call_tool("create_project", {"id": "books"})
            bad_id = await client.call_tool("create_project", {"id": "no spaces"})
            wrote = await client.call_tool("write_node", {"project": "books", "name": "nums", "kind": "python", "source": SRC})
            ran = await client.call_tool("run_node", {"project": "books", "name": "nums"})
            forked = await client.call_tool("fork_project", {"project": "books", "id": "books2"})
            no_project = await client.call_tool("list_nodes", {})
            missing = await client.call_tool("list_nodes", {"project": "nope"})
            hub_guide = text(await client.call_tool("guide", {}))
            book_guide = await client.call_tool("guide", {"project": "books"})
            listing = json.loads(text(await client.call_tool("list_projects", {})))
            docs = await client.call_tool("docs", {"query": "kerberos keytab"})
        async with http_client(f"{hub_served}/mcp", token) as client:
            later = client.instructions  # worked out again for each client
        return locals()

    seen = asyncio.run(hub_wide("s3cret"))
    assert set(seen["tools"]) == {"guide", *HUB_TOOL_NAMES, *(t["name"] for t in TOOLS)}
    assert seen["tools"]["run_node"].input_schema["required"] == ["project", "name"]
    assert "project" not in seen["tools"]["docs"].input_schema["properties"]
    assert not seen["docs"].is_error and "## Deploying > Kerberos" in text(seen["docs"])
    assert "no projects yet" in seen["empty"] and "- books: Books" in seen["later"]
    assert json.loads(text(seen["made"])) == {"id": "books", "name": "Books", "workbench": f"{hub_served}/p/books/"}
    assert seen["dup"].is_error and "already exists" in text(seen["dup"])
    forked = json.loads(text(seen["forked"]))
    assert forked["name"] == "Copy of Books" and forked["forked_from"]["project"] == "books"
    assert forked["workbench"] == f"{hub_served}/p/books2/"
    assert seen["bad_id"].is_error and "project ids are" in text(seen["bad_id"])
    assert not seen["wrote"].is_error
    assert not seen["ran"].is_error and json.loads(text(seen["ran"]))["rows"] == 3
    assert seen["no_project"].is_error and "name the project" in text(seen["no_project"])
    assert seen["missing"].is_error and "no project nope" in text(seen["missing"])
    assert "Every project tool takes the project's id" in seen["hub_guide"]
    assert not seen["book_guide"].is_error and "How exuvia works" in text(seen["book_guide"])
    assert [p["id"] for p in seen["listing"]["projects"]] == ["books", "books2"]

    async def one_project():
        async with http_client(f"{hub_served}/p/books/mcp", "s3cret") as client:
            tools = {t.name for t in (await client.list_tools()).tools}
            nodes = json.loads(text(await client.call_tool("list_nodes", {})))
            asked = json.loads(text(await client.call_tool("request_secret", {"name": "API_KEY", "reason": "x"})))
            instructions = client.instructions
        async with http_client(f"{hub_served}/mcp", "s3cret") as client:
            hub_asked = json.loads(text(await client.call_tool(
                "request_secret", {"project": "books", "name": "HUB_KEY", "reason": "x"})))
        return tools, nodes, instructions, asked, hub_asked

    tools, nodes, instructions, asked, hub_asked = asyncio.run(one_project())
    assert tools == TOOL_NAMES and [n["name"] for n in nodes] == ["nums"]
    assert "exuvia, a DAG workbench" in instructions
    # No back-channel over the stateless endpoint: the link is in the answer.
    assert asked["workbench"] == f"{hub_served}/p/books/#env=API_KEY"
    assert asked["terminal"] == f"exuvia env set API_KEY --url {hub_served}/p/books"
    assert hub_asked["workbench"] == f"{hub_served}/p/books/#env=HUB_KEY"

    import httpx

    init = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}}}
    accept = {"Accept": "application/json, text/event-stream"}
    for path in ("/mcp", "/p/books/mcp"):  # no token, no tools
        r = httpx.post(hub_served + path, json=init, headers=accept)
        assert r.status_code == 401, (path, r.status_code)
    r = httpx.post(f"{hub_served}/p/nope/mcp", json=init, headers={**accept, "Authorization": "Bearer s3cret"})
    assert r.status_code == 404 and "no project nope" in r.text


def test_a_hub_leaves_out_the_tools_its_settings_turn_off(tmp_path, monkeypatch):
    """EXUVIA_SHARING=off and EXUVIA_AGENT_PACKAGES=off: the hub's MCP does
    not offer the sharing tools or the package requests, which could only be
    refused there; a project's own /p/<id>/mcp leaves out the package requests."""
    from exuvia.agent import PACKAGE_REQUEST_TOOLS
    from exuvia.mcp_server import SHARING_TOOLS
    from exuvia.server import create_hub_app

    monkeypatch.setenv("EXUVIA_API_TOKEN", "s3cret")
    monkeypatch.setenv("EXUVIA_SHARING", "off")
    monkeypatch.setenv("EXUVIA_AGENT_PACKAGES", "off")
    url, server, thread = _serve(create_hub_app(tmp_path / "hub"))
    try:
        async def listed():
            async with http_client(f"{url}/mcp", "s3cret") as client:
                hub = {t.name for t in (await client.list_tools()).tools}
                await client.call_tool("create_project", {"id": "books"})
            async with http_client(f"{url}/p/books/mcp", "s3cret") as client:
                project = {t.name for t in (await client.list_tools()).tools}
            return hub, project

        hub, project = asyncio.run(listed())
    finally:
        server.should_exit = True
        thread.join(timeout=10)
    every = {"guide", *HUB_TOOL_NAMES, *(t["name"] for t in TOOLS)}
    assert SHARING_TOOLS <= HUB_TOOL_NAMES and PACKAGE_REQUEST_TOOLS <= TOOL_NAMES
    assert hub == every - SHARING_TOOLS - PACKAGE_REQUEST_TOOLS
    assert project == TOOL_NAMES - PACKAGE_REQUEST_TOOLS


def test_mcp_over_http_works_as_the_agent_tokens_owner(tmp_path, monkeypatch):
    """A person's agent token signs the MCP client in as them: what it
    changes and runs is theirs, as through the API."""
    import httpx

    from exuvia.server import create_hub_app

    for name in ("EXUVIA_API_TOKEN", "EXUVIA_AUTH_TRUSTED_PROXIES", "EXUVIA_DB", "EXUVIA_ADMINS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("EXUVIA_AUTH", "headers")
    alice = {"X-Forwarded-User": "alice", "X-Forwarded-Email": "alice@example.com"}
    url, server, thread = _serve(create_hub_app(tmp_path / "hub"))
    try:
        token = httpx.post(f"{url}/api/me/tokens", json={"name": "codex"}, headers=alice).json()["token"]
        uid = httpx.get(f"{url}/api/me", headers=alice).json()["user"]["uid"]

        async def go():
            async with http_client(f"{url}/mcp", token) as client:
                await client.call_tool("create_project", {"id": "a"})
                await client.call_tool("write_node", {"project": "a", "name": "nums", "kind": "python", "source": SRC})
                return await client.call_tool("run_node", {"project": "a", "name": "nums"})

        assert not asyncio.run(go()).is_error
        [rev] = httpx.get(f"{url}/p/a/api/code/revisions", params={"node": "nums"}, headers=alice).json()
        assert (rev["author"], rev["author_user"], rev["origin"]) == ("alice", uid, "mcp")
        [run] = httpx.get(f"{url}/p/a/api/nodes/nums/runs", headers=alice).json()
        assert (run["started_by"], run["started_by_user"], run["trigger"]) == ("alice", uid, "mcp")

        # Without a token or the proxy's headers, nobody gets in.
        r = httpx.post(f"{url}/mcp", json={}, headers={"Accept": "application/json, text/event-stream"})
        assert r.status_code == 401 and "agent token" in r.json()["detail"]
    finally:
        server.should_exit = True
        thread.join(timeout=10)


# -- the links MCP gives agents: EXUVIA_PUBLIC_URL, else the request's address ----


def rpc(client, path: str, method: str, params: dict, headers: dict | None = None, token: str | None = "s3cret") -> dict:
    """One JSON-RPC request to a stateless /mcp, through a TestClient: plain
    http, as a proxy that drops X-Forwarded-Proto hands it on."""
    auth = {"Authorization": f"Bearer {token}"} if token else {}
    r = client.post(path, json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params}, headers={
        "Accept": "application/json, text/event-stream", **auth, **(headers or {})})
    assert r.status_code == 200, r.text
    [data] = [line[len("data:"):] for line in r.text.splitlines() if line.startswith("data:")]
    return json.loads(data)["result"]


def mcp_init(client, path: str, headers: dict | None = None) -> str:
    return rpc(client, path, "initialize", {
        "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}}, headers)["instructions"]


def mcp_call(client, path: str, name: str, args: dict, headers: dict | None = None, token: str | None = "s3cret") -> dict:
    out = rpc(client, path, "tools/call", {"name": name, "arguments": args}, headers, token)
    assert not out.get("isError"), out
    return json.loads("".join(c["text"] for c in out["content"]))


@pytest.fixture
def a_hub(tmp_path, monkeypatch):
    from exuvia.server import create_hub_app

    monkeypatch.setenv("EXUVIA_API_TOKEN", "s3cret")
    monkeypatch.delenv("EXUVIA_PUBLIC_URL", raising=False)
    return create_hub_app(tmp_path / "hub")


def test_mcp_links_use_the_public_url_behind_a_plain_http_proxy(a_hub, monkeypatch):
    """#521: a proxy in front speaks plain http to the hub and drops
    X-Forwarded-Proto; EXUVIA_PUBLIC_URL still makes every link https, as
    in emails."""
    monkeypatch.setenv("EXUVIA_PUBLIC_URL", " https://exuvia.example.com/ ")
    pub = "https://exuvia.example.com"
    with TestClient(a_hub) as hub:  # http://testserver, no X-Forwarded-Proto
        assert f"An exuvia hub at {pub}: " in mcp_init(hub, "/mcp")
        assert "testserver" not in mcp_init(hub, "/mcp")
        made = mcp_call(hub, "/mcp", "create_project", {"id": "books", "name": "Books"})
        assert made["workbench"] == f"{pub}/p/books/"
        confirmed = mcp_call(hub, "/mcp", "confirm_project", {"project": "books"})
        assert confirmed["workbench"] == f"{pub}/p/books/"
        asked = mcp_call(hub, "/mcp", "request_secret", {"project": "books", "name": "HUB_KEY", "reason": "x"})
        assert asked["workbench"] == f"{pub}/p/books/#env=HUB_KEY"
        assert asked["terminal"] == f"exuvia env set HUB_KEY --url {pub}/p/books"
        # The project's own endpoint, with and without the trailing slash some clients add.
        for path in ("/p/books/mcp", "/p/books/mcp/"):
            asked = mcp_call(hub, path, "request_secret", {"name": "API_KEY", "reason": "x"})
            assert asked["workbench"] == f"{pub}/p/books/#env=API_KEY", path
            assert asked["terminal"] == f"exuvia env set API_KEY --url {pub}/p/books", path


def test_mcp_links_use_the_public_url_on_exuvia_serve(tmp_path, monkeypatch):
    monkeypatch.setenv("EXUVIA_API_TOKEN", "s3cret")
    monkeypatch.setenv("EXUVIA_PUBLIC_URL", "https://bench.example.com")
    with TestClient(create_app(project(tmp_path))) as client:
        asked = mcp_call(client, "/mcp", "request_secret", {"name": "API_KEY", "reason": "x"})
    assert asked["workbench"] == "https://bench.example.com/#env=API_KEY"
    assert asked["terminal"] == "exuvia env set API_KEY --url https://bench.example.com"


def test_mcp_links_follow_a_path_in_the_public_url_once(a_hub, monkeypatch):
    """Mounted at /exuvia (uvicorn --root-path, which puts the prefix in the
    path too) with EXUVIA_PUBLIC_URL=https://x.example/exuvia: the prefix
    appears once, as in emails (mail.project_link)."""
    monkeypatch.setenv("EXUVIA_PUBLIC_URL", "https://x.example/exuvia/")
    with TestClient(a_hub, root_path="/exuvia") as hub:
        assert "An exuvia hub at https://x.example/exuvia: " in mcp_init(hub, "/exuvia/mcp")
        made = mcp_call(hub, "/exuvia/mcp", "create_project", {"id": "books"})
        assert made["workbench"] == "https://x.example/exuvia/p/books/"
        asked = mcp_call(hub, "/exuvia/p/books/mcp", "request_secret", {"name": "API_KEY", "reason": "x"})
        assert asked["workbench"] == "https://x.example/exuvia/p/books/#env=API_KEY"


def test_without_a_public_url_mcp_links_follow_the_request(a_hub):
    """EXUVIA_PUBLIC_URL unset: the address the client used, as a TLS proxy
    names it in X-Forwarded-Proto and X-Forwarded-Host."""
    with TestClient(a_hub) as hub:
        assert "An exuvia hub at http://testserver: " in mcp_init(hub, "/mcp")
        tls = {"X-Forwarded-Proto": "https", "X-Forwarded-Host": "exuvia.example.com"}
        assert "An exuvia hub at https://exuvia.example.com: " in mcp_init(hub, "/mcp", tls)
        made = mcp_call(hub, "/mcp", "create_project", {"id": "books"}, tls)
        assert made["workbench"] == "https://exuvia.example.com/p/books/"
        asked = mcp_call(hub, "/p/books/mcp", "request_secret", {"name": "API_KEY", "reason": "x"}, tls)
        assert asked["workbench"] == "https://exuvia.example.com/p/books/#env=API_KEY"
        asked = mcp_call(hub, "/p/books/mcp", "request_secret", {"name": "API_KEY", "reason": "x"})
        assert asked["workbench"] == "http://testserver/p/books/#env=API_KEY"


def test_without_a_public_url_mcp_links_carry_the_mount_prefix_once(a_hub):
    with TestClient(a_hub, root_path="/exuvia") as hub:
        mcp_call(hub, "/exuvia/mcp", "create_project", {"id": "books"})
        assert "An exuvia hub at http://testserver/exuvia: " in mcp_init(hub, "/exuvia/mcp")
        asked = mcp_call(hub, "/exuvia/p/books/mcp", "request_secret", {"name": "API_KEY", "reason": "x"})
        assert asked["workbench"] == "http://testserver/exuvia/p/books/#env=API_KEY"


# -- request_secret: the value never passes through the client ----------------------

@pytest.mark.parametrize("mode", ["auto", "legacy"])  # 2026-07-28 input_required / 2025-11-25 elicitation/create
def test_request_secret_asks_the_client_to_open_the_workbench(served, mode):
    import httpx
    import mcp_types as types

    url, _root = served
    asked = []

    async def on_elicit(_ctx, params):
        asked.append(params)
        return types.ElicitResult(action="accept")

    # The real command over stdio: the server asks the client back on it.
    params = StdioServerParameters(command=sys.executable, args=["-m", "exuvia.cli", "mcp", "--url", url])

    async def go():
        async with Client(params, elicitation_callback=on_elicit, mode=mode) as client:
            eliciting = await client.call_tool("request_secret", {"name": "FRED_API_KEY", "reason": "the rates node"})
        async with Client(params, mode=mode) as plain:  # a client without elicitation
            linked = await plain.call_tool("request_secret", {"name": "OTHER_KEY", "reason": "x"})
        return eliciting, linked

    eliciting, linked = asyncio.run(go())
    [params] = asked
    assert params.mode == "url" and params.url == f"{url}/#env=FRED_API_KEY"
    assert "FRED_API_KEY" in params.message and "the rates node" in params.message
    res = json.loads(text(eliciting))
    assert res["status"] == "requested" and res["user"] == "opened the link to set it"
    assert res["terminal"] == f"exuvia env set FRED_API_KEY --url {url}"
    res = json.loads(text(linked))
    assert "user" not in res and res["workbench"] == f"{url}/#env=OTHER_KEY" and "Never ask for the value" in res["message"]
    # The server holds both requests for the workbench to show.
    waiting = httpx.get(f"{url}/api/env").json()["requests"]
    assert {r["name"] for r in waiting} >= {"FRED_API_KEY", "OTHER_KEY"} and waiting[0]["origin"] == "mcp"
    # Setting it answers the request.
    httpx.put(f"{url}/api/env/FRED_API_KEY", json={"value": "k-123456"})
    assert "FRED_API_KEY" not in {r["name"] for r in httpx.get(f"{url}/api/env").json()["requests"]}
    httpx.delete(f"{url}/api/env/FRED_API_KEY")


def test_request_secret_on_a_local_project_points_at_the_terminal(tmp_path):
    from exuvia.mcp_server import LocalBackend

    root = project(tmp_path)

    async def go():
        backend = LocalBackend(root)
        await backend.start()
        try:
            return await backend.call("request_secret", {"name": "FRED_API_KEY", "reason": "rates"})
        finally:
            await backend.stop()

    ok, out = asyncio.run(go())
    res = json.loads(out)
    assert ok and "workbench" not in res and res["terminal"] == f"exuvia env set FRED_API_KEY {shell_quote(str(root))}"


# -- request_env: a plain variable changes only when the user approves -------------------

def test_request_env_asks_the_client_to_open_the_workbench_to_approve(served):
    """#607: the proposal goes to the workbench for the user to approve;
    the agent gets the link (and a client with URL elicitation asks the
    user to open it), and nothing changes until it is approved."""
    import httpx
    import mcp_types as types

    url, _root = served
    httpx.put(f"{url}/api/env/AUTO_PUBLISH_ENABLED", json={"value": "false", "secret": False})
    asked = []

    async def on_elicit(_ctx, params):
        asked.append(params)
        return types.ElicitResult(action="accept")

    params = StdioServerParameters(command=sys.executable, args=["-m", "exuvia.cli", "mcp", "--url", url])
    change = {"name": "AUTO_PUBLISH_ENABLED", "value": "true", "reason": "publish the daily video"}

    async def go():
        async with Client(params, elicitation_callback=on_elicit) as client:
            eliciting = await client.call_tool("request_env", change)
        async with Client(params) as plain:
            linked = await plain.call_tool("request_env", change)
            httpx.post(f"{url}/api/env/changes/AUTO_PUBLISH_ENABLED", json={"value": "true"})
            approved = await plain.call_tool("request_env", change)
        return eliciting, linked, approved

    try:
        eliciting, linked, approved = asyncio.run(go())
        [params] = asked
        assert params.mode == "url" and params.url == f"{url}/#env=AUTO_PUBLISH_ENABLED"
        assert "'false'" in params.message and "'true'" in params.message and "daily video" in params.message
        res = json.loads(text(eliciting))
        assert res["status"] == "pending" and res["user"] == "opened the link to answer it"
        res = json.loads(text(linked))
        assert res["status"] == "pending" and "user" not in res
        assert res["workbench"] == f"{url}/#env=AUTO_PUBLISH_ENABLED" and res["workbench"] in res["message"]
        assert json.loads(text(approved))["status"] == "approved"
    finally:
        httpx.delete(f"{url}/api/env/AUTO_PUBLISH_ENABLED")


def test_request_env_on_a_local_project_points_at_the_terminal(tmp_path):
    from exuvia.mcp_server import LocalBackend

    root = project(tmp_path / "local")

    async def go():
        backend = LocalBackend(root)
        await backend.start()
        try:
            return await backend.call("request_env", {"name": "REGION", "value": "eu-west-1", "reason": "x"})
        finally:
            await backend.stop()

    ok, out = asyncio.run(go())
    res = json.loads(out)
    assert ok and "workbench" not in res and res["terminal"] == f"exuvia env set REGION --plain {shell_quote(str(root))}"
    assert "'eu-west-1'" in res["message"]


def test_request_env_on_a_hub_links_the_projects_workbench(a_hub, monkeypatch):
    monkeypatch.setenv("EXUVIA_PUBLIC_URL", "https://exuvia.example.com")
    with TestClient(a_hub) as hub:
        mcp_call(hub, "/mcp", "create_project", {"id": "books", "name": "Books"})
        mcp_call(hub, "/mcp", "confirm_project", {"project": "books"})
        asked = mcp_call(hub, "/mcp", "request_env", {"project": "books", "name": "REGION", "value": "eu", "reason": "x"})
        assert asked["status"] == "pending" and asked["workbench"] == "https://exuvia.example.com/p/books/#env=REGION"
        asked = mcp_call(hub, "/p/books/mcp", "request_env", {"name": "MODE", "value": "fast", "reason": "x"})
        assert asked["workbench"] == "https://exuvia.example.com/p/books/#env=MODE"


@pytest.mark.parametrize("name", ["plain", "two words", "it's", "a & b", "a;b", "100%", "a$HOME", "a`b", ""])
def test_a_shell_takes_a_quoted_path_as_one_word(name, tmp_path):
    """Pasted into sh, or on Windows into PowerShell or cmd. ``""`` is the
    disk's root, which ends in a separator."""
    path = str(tmp_path / name) if name else tmp_path.anchor
    line = f'{shell_quote(sys.executable)} -c "import sys; print(sys.argv[1:])" {shell_quote(path)}'
    shells: list = [line]
    if sys.platform == "win32":
        shells = [["powershell", "-NoProfile", "-Command", f"& {line}"]]
        if "$" not in name and "`" not in name:  # no quoting of these suits both
            shells.append(line)
    for cmd in shells:
        out = subprocess.run(cmd, shell=isinstance(cmd, str), capture_output=True, text=True, timeout=60)
        assert out.returncode == 0, out.stderr
        [word] = ast.literal_eval(out.stdout)
        assert Path(word) == Path(path), cmd


@pytest.fixture
def released(monkeypatch):
    """A uvx install of 0.3.5 with 0.4.0 out on PyPI (no test reaches PyPI)."""
    from exuvia import about

    for name in ("EXUVIA_DEPLOYED", "EXUVIA_UPDATE_CHECK"):
        monkeypatch.delenv(name, raising=False)
    about._cache.update(latest=None, error=None, checked_at=0.0)
    about._lock = None

    async def fetch() -> str:
        return "0.4.0"

    monkeypatch.setattr(about, "_fetch", fetch)
    monkeypatch.setattr(about, "__version__", "0.3.5")
    monkeypatch.setattr(about, "install_kind", lambda: "uvx")


def test_the_version_tool_says_how_to_update(tmp_path, released):
    """`version`: the running exuvia, the latest release and the command that
    updates this install, so an agent can update exuvia without a skill."""
    backend = LocalBackend(project(tmp_path))

    async def go():
        await backend.start()
        try:
            return (
                await backend.instructions(),
                await backend.call("version", {}),
                await backend.call("version", {"refresh": "yes"}),
            )
        finally:
            await backend.stop()

    guide, (ok, out), (bad_ok, bad) = asyncio.run(go())
    v = json.loads(out)
    assert ok and v["version"] == "0.3.5" and v["latest"] == "0.4.0" and v["update"] == "available"
    assert v["upgrade"] == "uvx exuvia@latest mcp <folder>"
    assert not bad_ok and bad.startswith("INVALID_INPUT")
    # The guide sends CLI questions to `docs` and update questions to `version`.
    assert "the `exuvia` command line" in guide and "`version` says which exuvia is running" in guide


def test_a_relay_answers_version_for_the_server_and_this_machine(served, released):
    url, _ = served

    async def go(where):
        backend = RemoteBackend(where)
        await backend.start()
        try:
            return await backend.call("version", {})
        finally:
            await backend.stop()

    ok, out = asyncio.run(go(url))
    v = json.loads(out)
    assert ok and v["server"]["url"] == url and v["server"]["upgrade"] == "uvx exuvia@latest serve <folder>"
    assert v["this_machine"]["upgrade"] == f"uvx exuvia@latest mcp --url {url}"

    with socket.socket() as s:  # nothing answers: this machine's exuvia still does
        s.bind(("127.0.0.1", 0))
        down = f"http://127.0.0.1:{s.getsockname()[1]}"
    ok, out = asyncio.run(go(down))
    v = json.loads(out)
    assert ok and "could not reach exuvia" in v["server"]["error"] and v["this_machine"]["version"] == "0.3.5"


def test_a_hub_answers_version_without_a_project(hub_served, released):
    from exuvia.mcp_server import remote_backend

    async def relay():
        backend = await remote_backend(hub_served, "s3cret")
        await backend.start()
        try:
            tools = {t["name"]: t for t in await backend.tools()}
            return tools, await backend.call("version", {})
        finally:
            await backend.stop()

    tools, (ok, out) = asyncio.run(relay())
    assert "project" not in tools["version"]["input_schema"]["properties"]
    v = json.loads(out)
    assert ok and v["server"]["upgrade"] == "uvx exuvia@latest hub <folder>"
    assert v["this_machine"]["upgrade"] == f"uvx exuvia@latest mcp --url {hub_served}"

    async def over_http():
        async with http_client(f"{hub_served}/mcp", "s3cret") as client:
            return await client.call_tool("version", {})

    res = asyncio.run(over_http())
    assert not res.is_error and json.loads(text(res))["upgrade"] == "uvx exuvia@latest hub <folder>"


@pytest.mark.parametrize("url,start", [
    ("http://127.0.0.1:8123", True),
    ("http://localhost:8123", True),
    ("http://[::1]:8123", True),
    ("https://exuvia.example.com", False),
    ("http://10.0.0.5:8123", False),
    ("http://127.0.0.1:8123/p/sales", False),  # a hub project: no one command starts it
])
def test_remote_backend_suggests_starting_only_a_local_workbench(url, start, monkeypatch):
    """Only a workbench on this machine can be started by the agent; for any
    other address the message says the server there is unreachable."""
    import httpx

    for name in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.delenv(name, raising=False)
    said = RemoteBackend(url).offline_message(httpx.ConnectError("refused"))
    assert said.startswith(f"could not reach exuvia at {url}")
    assert ("`exuvia serve" in said) == start
    assert ("unreachable" in said) != start


def test_backends_share_one_tool_call_layer(served):
    """list_tools puts the guide first; call() answers the guide as any other
    tool, with a ToolResult that says whether the server did not answer."""
    from exuvia.mcp_server import ToolResult
    from exuvia.remote import Unreachable

    url, _ = served
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        down = f"http://127.0.0.1:{s.getsockname()[1]}"

    async def go():
        up, gone = RemoteBackend(url), RemoteBackend(down)
        try:
            listed = await up.list_tools()
            bare = await up.list_tools(include_guide=False)
            guide = await up.call("guide", {})
            nodes = await up.call("list_nodes", {})
            missing = await gone.call("list_nodes", {})
            try:
                await gone.list_tools(live=True)
                live = None
            except Unreachable as e:
                live = e
            return listed, bare, guide, nodes, missing, live, await gone.list_tools()
        finally:
            await up.stop()
            await gone.stop()

    listed, bare, guide, nodes, missing, live, fallback = asyncio.run(go())
    assert listed[0]["name"] == "guide" and [t["name"] for t in listed[1:]] == [t["name"] for t in bare]
    assert isinstance(guide, ToolResult) and guide.ok and "exuvia" in guide.text and not guide.unreachable
    assert nodes.ok and not nodes.unreachable
    assert not missing.ok and missing.unreachable and missing.text.startswith("could not reach exuvia")
    assert isinstance(live, Unreachable)  # toolcli: not this install's list when the server is down
    assert {t["name"] for t in fallback} == {"guide"} | {t["name"] for t in TOOLS}  # the stdio relay still starts


# -- hub resources over MCP (#549) --------------------------------------------


def test_mcp_editor_lists_requests_and_withdraws_hub_resources(tmp_path, monkeypatch):
    """Editors discover hub secrets and databases, see pending/granted states
    with the project settings link, and request or withdraw access without
    ever seeing values, connection strings or other projects' requests;
    viewers are denied on every endpoint and approvals stay admin-only."""
    from exuvia.server import create_hub_app

    monkeypatch.setenv("EXUVIA_AUTH", "headers")
    monkeypatch.setenv("EXUVIA_ADMINS", "admin")
    monkeypatch.setenv("EXUVIA_PUBLIC_URL", "https://hub.example.com")

    admin = {"X-Forwarded-User": "admin", "X-Forwarded-Email": "admin@example.com"}
    editor = {"X-Forwarded-User": "alice", "X-Forwarded-Email": "alice@example.com"}
    viewer = {"X-Forwarded-User": "bob", "X-Forwarded-Email": "bob@example.com"}
    other = {"X-Forwarded-User": "carol", "X-Forwarded-Email": "carol@example.com"}

    with TestClient(create_hub_app(tmp_path / "hub")) as hub:
        # Admin creates a secret and a PostgreSQL connection.
        r1 = hub.post("/api/admin/resources", json={
            "name": "SERVICE_TOKEN", "kind": "secret", "value": "super-secret-value",
        }, headers=admin)
        assert r1.status_code == 200
        r2 = hub.post("/api/admin/resources", json={
            "name": "warehouse", "kind": "postgres", "value": "postgresql://reader:dbpass@db.internal/sales",
        }, headers=admin)
        assert r2.status_code == 200
        by_name = {r["name"]: r["id"] for r in r2.json()}

        # Alice creates project `a` (private, Bob is viewer); Carol creates `b` and requests `warehouse`.
        assert hub.post("/api/projects", json={"id": "a", "access": "private"}, headers=editor).status_code == 200
        assert hub.put("/api/projects/a/sharing/people", json={"email": "bob@example.com", "role": "viewer"}, headers=editor).status_code == 200
        assert hub.post("/api/projects", json={"id": "b", "access": "private"}, headers=other).status_code == 200
        assert hub.put(f"/api/projects/b/resources/{by_name['warehouse']}/request", headers=other).status_code == 200

        # Editor sees resource tools on /p/a/mcp (readOnlyHint only on list_resources; no admin tools).
        listed_tools = {t["name"]: t for t in rpc(hub, "/p/a/mcp", "tools/list", {}, headers=editor, token=None)["tools"]}
        assert {"list_resources", "request_resource", "withdraw_resource_request"} <= set(listed_tools)
        assert listed_tools["list_resources"]["annotations"]["readOnlyHint"] is True
        assert listed_tools["request_resource"]["annotations"]["readOnlyHint"] is False
        assert listed_tools["withdraw_resource_request"]["annotations"]["readOnlyHint"] is False
        assert not any("grant" in n or "approve" in n for n in listed_tools)

        # Editor lists resources: sees names, kinds, null status, settings link; never secrets/URLs/other projects.
        raw_list = rpc(hub, "/p/a/mcp", "tools/call", {"name": "list_resources", "arguments": {}}, headers=editor, token=None)
        assert not raw_list.get("isError"), raw_list
        list_text = "".join(c["text"] for c in raw_list["content"])
        for sensitive in ("super-secret-value", "dbpass", "db.internal", "carol", '"b"'):
            assert sensitive not in list_text
        catalog = json.loads(list_text)
        assert catalog["workbench"] == "https://hub.example.com/p/a/#env"
        assert [(r["name"], r["kind"], r["status"]) for r in catalog["resources"]] == [
            ("SERVICE_TOKEN", "secret", None),
            ("warehouse", "postgres", None),
        ]

        # Editor requests access, then sends a duplicate request (idempotent).
        req1 = mcp_call(hub, "/p/a/mcp", "request_resource", {"name": "warehouse"}, headers=editor, token=None)
        assert req1["status"] == "pending" and req1["workbench"] == "https://hub.example.com/p/a/#env"
        assert "https://hub.example.com/p/a/#env" in req1["message"] and "Admin → Databases" in req1["message"]
        req2 = mcp_call(hub, "/p/a/mcp", "request_resource", {"name": "warehouse"}, headers=editor, token=None)
        assert req2["status"] == "pending" and req2.get("already_pending") is True

        # list_resources shows pending state.
        after_req = mcp_call(hub, "/p/a/mcp", "list_resources", {}, headers=editor, token=None)
        assert {r["name"]: r["status"] for r in after_req["resources"]} == {"SERVICE_TOKEN": None, "warehouse": "pending"}

        # Editor withdraws pending request, then withdraws again (no-op).
        wd1 = mcp_call(hub, "/p/a/mcp", "withdraw_resource_request", {"name": "warehouse"}, headers=editor, token=None)
        assert wd1["status"] is None and wd1["withdrawn"] is True and wd1["workbench"] == "https://hub.example.com/p/a/#env"
        wd2 = mcp_call(hub, "/p/a/mcp", "withdraw_resource_request", {"name": "warehouse"}, headers=editor, token=None)
        assert wd2["status"] is None and wd2["withdrawn"] is False

        # Re-request via hub /mcp (list_resources needs no confirm_project; request_resource does).
        hub_list = mcp_call(hub, "/mcp", "list_resources", {"project": "a"}, headers=editor, token=None)
        assert hub_list["workbench"] == "https://hub.example.com/p/a/#env"
        unconf = rpc(hub, "/mcp", "tools/call", {"name": "request_resource", "arguments": {"project": "a", "name": "warehouse"}}, headers=editor, token=None)
        assert unconf.get("isError") and "CONFIRM_PROJECT" in unconf["content"][0]["text"]
        mcp_call(hub, "/mcp", "confirm_project", {"project": "a"}, headers=editor, token=None)
        hub_req = mcp_call(hub, "/mcp", "request_resource", {"project": "a", "name": "warehouse"}, headers=editor, token=None)
        assert hub_req["status"] == "pending" and hub_req["workbench"] == "https://hub.example.com/p/a/#env"

        # Non-admin editor cannot approve via admin API; admin approves the grant.
        assert hub.put(f"/api/admin/resources/{by_name['warehouse']}/grants/a", headers=editor).status_code == 403
        assert hub.put(f"/api/admin/resources/{by_name['warehouse']}/grants/a", headers=admin).status_code == 200

        # Editor sees granted state; duplicate request and withdrawal after grant never demote or revoke it.
        granted_list = mcp_call(hub, "/p/a/mcp", "list_resources", {}, headers=editor, token=None)
        assert {r["name"]: r["status"] for r in granted_list["resources"]} == {"SERVICE_TOKEN": None, "warehouse": "granted"}
        dup_after = mcp_call(hub, "/p/a/mcp", "request_resource", {"name": "warehouse"}, headers=editor, token=None)
        assert dup_after["status"] == "granted" and "-- connection: warehouse" in dup_after["message"]
        wd_after = mcp_call(hub, "/p/a/mcp", "withdraw_resource_request", {"name": "warehouse"}, headers=editor, token=None)
        assert wd_after["status"] == "granted" and wd_after["withdrawn"] is False
        assert "admin" in wd_after["message"]

        # Unknown resource returns an actionable tool error.
        missing = rpc(hub, "/p/a/mcp", "tools/call", {"name": "request_resource", "arguments": {"name": "nope"}}, headers=editor, token=None)
        assert missing.get("isError") and "list_resources" in missing["content"][0]["text"]

        # Viewer is denied: tools hidden on /p/a/mcp, and direct calls refused on /p/a/mcp, /mcp, and HTTP tool API.
        viewer_tools = {t["name"] for t in rpc(hub, "/p/a/mcp", "tools/list", {}, headers=viewer, token=None)["tools"]}
        assert not ({"list_resources", "request_resource", "withdraw_resource_request"} & viewer_tools)
        for tool, args in [
            ("list_resources", {}),
            ("request_resource", {"name": "warehouse"}),
            ("withdraw_resource_request", {"name": "warehouse"}),
        ]:
            r_proj = rpc(hub, "/p/a/mcp", "tools/call", {"name": tool, "arguments": args}, headers=viewer, token=None)
            assert r_proj.get("isError") and "PERMISSION" in r_proj["content"][0]["text"], tool
            r_hub = rpc(hub, "/mcp", "tools/call", {"name": tool, "arguments": {"project": "a", **args}}, headers=viewer, token=None)
            assert r_hub.get("isError") and "PERMISSION" in r_hub["content"][0]["text"], tool
            assert hub.post(f"/p/a/api/tools/{tool}", json=args, headers=viewer).status_code == 403, tool


def test_mcp_resource_tools_on_standalone_project(tmp_path):
    """Outside a hub, list_resources returns an empty list and request/withdraw say hub-only."""
    from exuvia.mcp_server import resource_links

    with TestClient(create_app(project(tmp_path))) as client:
        listed = mcp_call(client, "/mcp", "list_resources", {}, token=None)
        assert listed["resources"] == []
        req = rpc(client, "/mcp", "tools/call", {"name": "request_resource", "arguments": {"name": "warehouse"}}, token=None)
        assert req.get("isError") and "hub" in req["content"][0]["text"].lower()
    enriched = json.loads(resource_links(json.dumps({"resources": [], "message": "Done."}), "https://hub.example/p/a/"))
    assert enriched["workbench"] == "https://hub.example/p/a/#env"
    assert "https://hub.example/p/a/#env" in enriched["message"]


def test_hub_backend_confirm_strips_whitespace_and_guide_validates_project(hub_served):
    """Whitespace around a project id cannot bypass confirm_project on HubBackend,
    and guide() rejects invalid project ids before constructing a URL."""
    import httpx

    from exuvia.mcp_server import HubBackend

    r = httpx.post(f"{hub_served}/api/projects", json={"id": "books"}, headers={"Authorization": "Bearer s3cret"})
    assert r.status_code == 200

    async def go():
        backend = HubBackend(hub_served, "s3cret", confirm=True)
        await backend.start()
        try:
            # Invalid project id in guide() must fail locally without hitting /p/...
            bad_guide = await backend.guide({"project": "../admin"})
            assert bad_guide[0] is False

            # Whitespace-padded project id on a HUB_PROJECT_CHANGES tool must still trigger CONFIRM_PROJECT!
            res = await backend.call_tool("set_project_access", {"project": " books ", "access": "view"})
            assert res.ok is False and res.text.startswith("CONFIRM_PROJECT:")
        finally:
            await backend.http.aclose()

    asyncio.run(go())


# -- DNS-rebinding protection (Host / Origin checks) on loopback /mcp ------------


def test_loopback_serve_mcp_blocks_dns_rebinding_and_foreign_origin(tmp_path, monkeypatch):
    """Unauthenticated loopback `exuvia serve` validates Host and Origin on /mcp."""
    import httpx

    for var in ("EXUVIA_API_TOKEN", "EXUVIA_AUTH", "EXUVIA_PUBLIC_URL", "EXUVIA_CORS_ORIGINS"):
        monkeypatch.delenv(var, raising=False)

    init = {
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}},
    }
    accept = {"Accept": "application/json, text/event-stream"}

    app = create_app(project(tmp_path), host="127.0.0.1")
    with TestClient(app, base_url="http://127.0.0.1:7420") as client:
        for ok_headers in (
            {},
            {"Host": "localhost:7420"},
            {"Host": "localhost"},
            {"Host": "[::1]:7420"},
            {"Origin": "http://localhost:7420"},
            {"Origin": "https://127.0.0.1:7420"},
        ):
            r = client.post("/mcp", json=init, headers={**accept, **ok_headers})
            assert r.status_code == 200, (ok_headers, r.status_code, r.text)

        for path in ("/mcp", "/mcp/"):
            r = client.post(path, json=init, headers={**accept, "Host": "evil.com:7420"})
            assert r.status_code == 421, (path, r.status_code, r.text)
            r = client.post(path, json=init, headers={**accept, "Origin": "https://evil.com"})
            assert r.status_code == 403, (path, r.status_code, r.text)

        r = client.post("/mcp", content="{}", headers={**accept, "Content-Type": "text/plain"})
        assert r.status_code == 400

    # Real TCP socket with uvicorn: spoofed Host / Origin rejected, valid loopback works.
    url, server, thread = _serve(create_app(project(tmp_path / "live"), host="127.0.0.1"))
    try:
        assert httpx.post(f"{url}/mcp", json=init, headers=accept).status_code == 200
        assert httpx.post(f"{url}/mcp", json=init, headers={**accept, "Host": "evil.com:7420"}).status_code == 421
        assert httpx.post(f"{url}/mcp", json=init, headers={**accept, "Origin": "https://evil.com"}).status_code == 403
    finally:
        server.should_exit = True
        thread.join(timeout=10)

    # serving.run() sets app.state.bind_host before lifespan starts even when host= is omitted.
    app_state = create_app(project(tmp_path / "state"))
    app_state.state.bind_host = "127.0.0.1"
    with TestClient(app_state, base_url="http://127.0.0.1:7420") as client:
        assert client.post("/mcp", json=init, headers=accept).status_code == 200
        assert client.post("/mcp", json=init, headers={**accept, "Host": "evil.com:7420"}).status_code == 421


def test_loopback_hub_mcp_blocks_dns_rebinding_on_hub_and_project_paths(tmp_path, monkeypatch):
    """Unauthenticated loopback `exuvia hub` protects both /mcp and /p/<id>/mcp."""
    from exuvia.server import create_hub_app

    for var in ("EXUVIA_API_TOKEN", "EXUVIA_AUTH", "EXUVIA_PUBLIC_URL", "EXUVIA_CORS_ORIGINS"):
        monkeypatch.delenv(var, raising=False)

    init = {
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}},
    }
    accept = {"Accept": "application/json, text/event-stream"}

    app = create_hub_app(tmp_path / "hub", host="localhost")
    with TestClient(app, base_url="http://localhost:7420") as client:
        assert client.post("/api/projects", json={"id": "books"}).status_code == 200
        for path in ("/mcp", "/p/books/mcp"):
            assert client.post(path, json=init, headers=accept).status_code == 200
            assert client.post(path, json=init, headers={**accept, "Host": "rebind.evil:7420"}).status_code == 421
            assert client.post(path, json=init, headers={**accept, "Origin": "https://evil.example"}).status_code == 403


def test_loopback_mcp_allows_public_url_and_cors_origins(tmp_path, monkeypatch):
    """EXUVIA_PUBLIC_URL and EXUVIA_CORS_ORIGINS extend the loopback allowlist."""
    for var in ("EXUVIA_API_TOKEN", "EXUVIA_AUTH"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("EXUVIA_PUBLIC_URL", "https://bench.example.com:8443/exuvia")
    monkeypatch.setenv("EXUVIA_CORS_ORIGINS", "https://embed.example.com/, *")

    init = {
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}},
    }
    accept = {"Accept": "application/json, text/event-stream"}

    app = create_app(project(tmp_path), host="127.0.0.1")
    with TestClient(app, base_url="http://127.0.0.1:7420") as client:
        assert client.post("/mcp", json=init, headers={**accept, "Host": "bench.example.com:8443"}).status_code == 200
        assert client.post(
            "/mcp", json=init, headers={**accept, "Host": "bench.example.com:8443", "Origin": "https://bench.example.com:8443"}
        ).status_code == 200
        assert client.post("/mcp", json=init, headers={**accept, "Origin": "https://embed.example.com"}).status_code == 200
        # Different port or unconfigured domain still rejected.
        assert client.post("/mcp", json=init, headers={**accept, "Host": "bench.example.com:9999"}).status_code == 421
        assert client.post("/mcp", json=init, headers={**accept, "Host": "evil.com"}).status_code == 421
        assert client.post("/mcp", json=init, headers={**accept, "Origin": "https://other.example.com"}).status_code == 403


def test_mcp_transport_security_skips_non_loopback_and_authenticated_servers(tmp_path, monkeypatch):
    """Non-loopback binds (0.0.0.0) and authenticated servers keep reverse-proxy hosts working."""
    from exuvia.server import create_hub_app

    for var in ("EXUVIA_API_TOKEN", "EXUVIA_AUTH", "EXUVIA_PUBLIC_URL", "EXUVIA_CORS_ORIGINS"):
        monkeypatch.delenv(var, raising=False)

    init = {
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}},
    }
    accept = {"Accept": "application/json, text/event-stream"}

    # Non-loopback bind: accepts arbitrary Host header (container/LAN/proxy).
    app_all = create_app(project(tmp_path / "lan"), host="0.0.0.0")
    with TestClient(app_all, base_url="http://bench.internal:7420") as client:
        assert client.post("/mcp", json=init, headers=accept).status_code == 200

    # Authenticated loopback hub: require_auth rejects missing token with 401,
    # and a reverse-proxied Host header with valid token still succeeds.
    monkeypatch.setenv("EXUVIA_API_TOKEN", "s3cret")
    app_auth = create_hub_app(tmp_path / "hub", host="127.0.0.1")
    with TestClient(app_auth, base_url="http://hub.corp.internal") as client:
        assert client.post("/mcp", json=init, headers=accept).status_code == 401
        r = client.post("/mcp", json=init, headers={**accept, "Authorization": "Bearer s3cret"})
        assert r.status_code == 200


