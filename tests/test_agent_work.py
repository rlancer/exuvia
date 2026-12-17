"""What an outside agent is doing in a project (exuvia/agentwork.py), which
lights up the workbench, and the project an agent on a whole hub has to
confirm before it changes anything (mcp_server.CONFIRM_TOOL)."""

import asyncio
import json

import pytest
from fastapi.testclient import TestClient
from mcp import Client

from exuvia import agentwork, auth, mcp_server
from exuvia.agentwork import AgentWork
from exuvia.auth import Identity
from exuvia.mcp_server import build_server, remote_backend
from exuvia.project import Project
from exuvia.server import create_app, create_hub_app

from tests.test_mcp import SRC, _serve, http_client, text

ALICE = Identity(user="alice", email="alice@example.com", method="headers", uid="u-alice")
MCP = {"Authorization": "Bearer s3cret", "X-Exuvia-Origin": "mcp"}


def test_each_call_goes_out_with_who_and_what_it_is_on():
    events: list[dict] = []
    work = AgentWork(events.append)
    with auth.signed_in(ALICE):
        cid = work.start("write_node", {"name": "prices", "source": "x"})
    [started] = events
    assert started["type"] == "agent_work"
    [call] = started["work"]["active"]
    assert (call["tool"], call["node"], call["by"]) == ("write_node", "prices", "alice")
    assert work.busy()["calls"] == 1

    work.end(cid, ok=False)
    state = events[-1]["work"]
    assert state["active"] == []
    assert [(c["tool"], c["node"], c["ok"]) for c in state["recent"]] == [("write_node", "prices", False)]
    busy = work.busy()  # still working: its model thinks between calls
    assert busy is not None and busy["calls"] == 0 and busy["by"] == "alice"

    work.end(cid, ok=True)  # an id that has ended already: nothing more
    assert len(events) == 2

    # A share link alone sees what is going on, not who does it.
    hidden = AgentWork.shown(work.state(), by_link=True)
    assert [c["by"] for c in hidden["recent"]] == [None]


def test_an_agent_stops_counting_as_busy_a_while_after_its_last_call(monkeypatch):
    work = AgentWork(lambda _e: None)
    now = [1000.0]
    monkeypatch.setattr(agentwork.time, "time", lambda: now[0])
    work.end(work.start("list_nodes", {}), ok=True)
    now[0] += agentwork.LINGER_S - 1
    assert work.busy() is not None
    now[0] += 2
    assert work.busy() is None
    cid = work.start("run_node", {"name": "slow"})
    now[0] += agentwork.LINGER_S * 10  # a call still going is work, however long it takes
    assert work.busy()["node"] == "slow"
    work.end(cid, ok=True)


def test_mcp_calls_light_up_the_project_and_the_hub(tmp_path, monkeypatch):
    """A call through /api/tools as `mcp` shows in the project's state (the
    stream's hello carries it) and on the hub's home page (/api/working);
    the workbench's own agent and plain API calls do not."""
    monkeypatch.setenv("EXUVIA_API_TOKEN", "s3cret")
    with TestClient(create_hub_app(tmp_path / "hub")) as client:
        assert client.post("/api/projects", json={"id": "books"}, headers=MCP).status_code == 200
        assert client.get("/api/working", headers=MCP).json() == {"working": {}}
        r = client.post("/p/books/api/tools/list_nodes", json={}, headers={**MCP, "X-Exuvia-Origin": "api"})
        assert r.json()["ok"]
        assert client.get("/api/working", headers=MCP).json() == {"working": {}}

        r = client.post("/p/books/api/tools/write_node", json={"name": "nums", "kind": "python", "source": SRC}, headers=MCP)
        assert r.json()["ok"], r.json()
        working = client.get("/api/working", headers=MCP).json()["working"]
        assert working["books"]["tool"] == "write_node" and working["books"]["node"] == "nums"
        [listed] = client.get("/api/projects", headers=MCP).json()["projects"]
        assert listed["working"]["tool"] == "write_node"


def test_a_tab_opened_mid_work_is_told_in_its_hello(tmp_path):
    Project(tmp_path)
    with TestClient(create_app(tmp_path)) as client:
        r = client.post("/api/tools/list_nodes", json={}, headers={"X-Exuvia-Origin": "mcp"})
        assert r.json()["ok"]
        with client.stream("GET", "/api/events") as stream:
            for line in stream.iter_lines():
                if line.startswith("data: "):
                    hello = json.loads(line[6:])
                    break
        assert hello["type"] == "hello"
        assert [c["tool"] for c in hello["agent_work"]["recent"]] == ["list_nodes"]


@pytest.fixture
def hub_with_a_project(tmp_path, monkeypatch):
    """A hub with a project the agent did not make: `books`, with a node."""
    monkeypatch.setenv("EXUVIA_API_TOKEN", "s3cret")
    url, server, thread = _serve(create_hub_app(tmp_path / "hub"))
    import httpx

    with httpx.Client(base_url=url, headers={"Authorization": "Bearer s3cret"}, timeout=60.0) as http:
        assert http.post("/api/projects", json={"id": "books", "name": "Books"}).status_code == 200
        r = http.post("/p/books/api/tools/write_node", json={"name": "nums", "kind": "python", "source": SRC})
        assert r.json()["ok"]
    yield url
    server.should_exit = True
    thread.join(timeout=10)


async def confirm_flow(client) -> dict:
    async def call(name, args):
        r = await client.call_tool(name, args)
        return r.is_error, text(r)

    read = await call("read_node", {"project": "books", "name": "nums"})
    refused = await call("write_node", {"project": "books", "name": "more", "kind": "sql", "source": "select 1 as n"})
    shared = await call("set_project_access", {"project": "books", "access": "view"})
    missing = await call("confirm_project", {"project": "nope"})
    confirmed = await call("confirm_project", {"project": "books"})
    wrote = await call("write_node", {"project": "books", "name": "more", "kind": "sql", "source": "select 1 as n"})
    made = await call("create_project", {"id": "fresh"})
    in_made = await call("write_node", {"project": "fresh", "name": "a", "kind": "sql", "source": "select 1 as n"})
    return locals()


def check_confirm_flow(seen: dict, url: str) -> None:
    assert not seen["read"][0]  # reading needs no confirmation
    err, refusal = seen["refused"]
    assert err and refusal.startswith("CONFIRM_PROJECT: write_node would change project \"Books\" (books)")
    assert f"{url}/p/books/" in refusal and "Nothing was changed" in refusal and "confirm_project" in refusal
    assert seen["shared"][0] and "CONFIRM_PROJECT" in seen["shared"][1]
    assert seen["missing"][0] and "no project nope" in seen["missing"][1]
    err, answer = seen["confirmed"]
    assert not err
    answer = json.loads(answer)
    assert (answer["id"], answer["name"], answer["workbench"]) == ("books", "Books", f"{url}/p/books/")
    assert not seen["wrote"][0], seen["wrote"]
    assert not seen["in_made"][0], seen["in_made"]  # a project it made is the one it means


def test_a_relay_to_a_hub_confirms_the_project_before_changing_it(hub_with_a_project):
    async def go():
        backend = await remote_backend(hub_with_a_project, "s3cret")
        await backend.start()
        try:
            tools = {t["name"] for t in await backend.list_tools()}
            async with Client(build_server(backend, "")) as client:
                hints = {t.name: t.annotations.read_only_hint for t in (await client.list_tools()).tools}
                return {**await confirm_flow(client), "tools": tools, "hints": hints}
        finally:
            await backend.stop()

    seen = asyncio.run(go())
    assert "confirm_project" in seen["tools"]
    assert seen["hints"]["confirm_project"] is False  # a client asks the person before it confirms
    check_confirm_flow(seen, hub_with_a_project)


def test_the_hubs_own_mcp_confirms_the_project_before_changing_it(hub_with_a_project):
    async def go():
        async with http_client(f"{hub_with_a_project}/mcp", "s3cret") as client:
            return await confirm_flow(client)

    check_confirm_flow(asyncio.run(go()), hub_with_a_project)


def test_one_project_endpoint_asks_nothing(hub_with_a_project):
    async def go():
        async with http_client(f"{hub_with_a_project}/p/books/mcp", "s3cret") as client:
            r = await client.call_tool("write_node", {"name": "more", "kind": "sql", "source": "select 1 as n"})
            return r.is_error, text(r)

    err, answer = asyncio.run(go())
    assert not err, answer


def test_a_confirmation_lapses_after_a_while_without_work(monkeypatch):
    now = [100.0]
    monkeypatch.setattr("time.monotonic", lambda: now[0])
    kept = mcp_server.Confirmed()
    kept.confirm("alice", "books")
    now[0] += mcp_server.CONFIRM_IDLE_S - 1
    assert kept.ok("alice", "books") and not kept.ok("bob", "books") and not kept.ok("alice", "other")
    kept.confirm("alice", "books")  # working in it keeps it confirmed
    now[0] += mcp_server.CONFIRM_IDLE_S - 1
    assert kept.ok("alice", "books")
    now[0] += 2
    assert not kept.ok("alice", "books")


def test_exuvia_tool_on_a_hub_asks_nothing(hub_with_a_project):
    """Each `exuvia tool` command is a process of its own: it can't keep a confirmation."""
    from exuvia.toolcli import _backend

    async def go():
        backend = await _backend(hub_with_a_project, None)
        try:
            return await backend.call("write_node", {"project": "books", "name": "more", "kind": "sql", "source": "select 1 as n"})
        finally:
            await backend.stop()

    res = asyncio.run(go())
    assert res.ok, res.text


@pytest.fixture
def hub_with_three_projects(tmp_path, monkeypatch):
    """A hub with three projects (`alpha`, `beta`, `gamma`), each with a runnable node."""
    monkeypatch.setenv("EXUVIA_API_TOKEN", "s3cret")
    url, server, thread = _serve(create_hub_app(tmp_path / "hub"))
    import httpx

    with httpx.Client(base_url=url, headers={"Authorization": "Bearer s3cret"}, timeout=60.0) as http:
        for pid, title in (("alpha", "Alpha"), ("beta", "Beta"), ("gamma", "Gamma")):
            assert http.post("/api/projects", json={"id": pid, "name": title}).status_code == 200
            r = http.post(f"/p/{pid}/api/tools/write_node", json={"name": "nums", "kind": "sql", "source": "select 1 as n"})
            assert r.json()["ok"], r.json()
    yield url
    server.should_exit = True
    thread.join(timeout=10)


async def confirm_projects_flow(client) -> dict:
    async def call(name, args):
        r = await client.call_tool(name, args)
        return r.is_error, text(r)

    empty = await call("confirm_projects", {"projects": []})
    wildcard_only = await call("confirm_projects", {"projects": ["*"]})
    batch = await call("confirm_projects", {"projects": ["alpha", "beta", "nope", "alpha", "g*"]})
    run_alpha = await call("run_node", {"project": "alpha", "name": "nums"})
    run_beta = await call("run_node", {"project": "beta", "name": "nums"})
    run_gamma = await call("run_node", {"project": "gamma", "name": "nums"})
    return locals()


def check_confirm_projects_flow(seen: dict, url: str) -> None:
    assert seen["empty"][0]
    err_wc, body_wc = seen["wildcard_only"]
    assert err_wc
    wc = json.loads(body_wc)
    assert wc["confirmed"] == [] and wc["needs_attention"] == ["*"]
    assert wc["projects"][0]["status"] == "invalid" and "wildcard" in wc["projects"][0]["error"]

    err_batch, body_batch = seen["batch"]
    assert not err_batch, body_batch
    ans = json.loads(body_batch)
    assert ans["confirmed"] == ["alpha", "beta"]
    assert ans["needs_attention"] == ["nope", "g*"]
    by_id = {p["id"]: p for p in ans["projects"]}
    assert [p["id"] for p in ans["projects"]] == ["alpha", "beta", "nope", "g*"]  # deduplicated, order kept
    assert by_id["alpha"]["status"] == "confirmed" and by_id["alpha"]["workbench"] == f"{url}/p/alpha/"
    assert by_id["beta"]["status"] == "confirmed" and by_id["beta"]["workbench"] == f"{url}/p/beta/"
    assert by_id["nope"]["status"] == "missing" and "no project nope" in by_id["nope"]["error"]
    assert by_id["g*"]["status"] == "invalid" and "wildcard" in by_id["g*"]["error"]

    assert not seen["run_alpha"][0], seen["run_alpha"]
    assert not seen["run_beta"][0], seen["run_beta"]
    err_gamma, msg_gamma = seen["run_gamma"]
    assert err_gamma and msg_gamma.startswith('CONFIRM_PROJECT: run_node would change project "Gamma" (gamma)')


def test_confirm_projects_over_relay(hub_with_three_projects):
    async def go():
        backend = await remote_backend(hub_with_three_projects, "s3cret")
        await backend.start()
        try:
            async with Client(build_server(backend, "")) as client:
                hints = {t.name: t.annotations.read_only_hint for t in (await client.list_tools()).tools}
                return {**await confirm_projects_flow(client), "hints": hints}
        finally:
            await backend.stop()

    seen = asyncio.run(go())
    assert seen["hints"]["confirm_projects"] is False
    check_confirm_projects_flow(seen, hub_with_three_projects)


def test_confirm_projects_over_hub_http(hub_with_three_projects):
    async def go():
        async with http_client(f"{hub_with_three_projects}/mcp", "s3cret") as client:
            hints = {t.name: t.annotations.read_only_hint for t in (await client.list_tools()).tools}
            return {**await confirm_projects_flow(client), "hints": hints}

    seen = asyncio.run(go())
    assert seen["hints"]["confirm_projects"] is False
    check_confirm_projects_flow(seen, hub_with_three_projects)


def test_activity_in_one_confirmed_project_does_not_extend_another(monkeypatch):
    now = [100.0]
    monkeypatch.setattr("time.monotonic", lambda: now[0])
    kept = mcp_server.Confirmed()
    kept.confirm("alice", "alpha")
    kept.confirm("alice", "beta")
    now[0] += mcp_server.CONFIRM_IDLE_S - 10
    kept.confirm("alice", "alpha")  # work in alpha only
    now[0] += 20
    assert kept.ok("alice", "alpha")
    assert not kept.ok("alice", "beta")

