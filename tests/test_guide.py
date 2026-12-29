"""The guide by topic, the short MCP instructions, the compact tool list
(guide.py), the skill `exuvia setup … --cli` writes (setup_skill.py), and
what the agent says each turn used."""

import asyncio
import json
import re
import subprocess
import sys

import pytest
from fastapi.testclient import TestClient

from exuvia import setup_skill
from exuvia.agent import GUIDE_TOOL, READ_TOOLS, TOOLS, Agent, _record, _unquoted
from exuvia.guide import (
    CORE_TOOLS,
    SYSTEM,
    TOPICS,
    brief,
    compact_system,
    compact_tools,
    expand_call,
    guide_args,
    topic_text,
    topics_line,
)
from exuvia.llm import Turn
from exuvia.mcp_server import LocalBackend, build_server, hub_brief
from exuvia.project import Project
from exuvia.server import create_app
from exuvia.workspace import Workspace

mcp = pytest.importorskip("mcp")

from mcp import Client  # noqa: E402

KEPT = 4096  # Claude Code cuts a server's instructions here
NAMES = {t["name"] for t in TOOLS}


def read_only(name):
    return name in READ_TOOLS


# -- topics --------------------------------------------------------------------
def test_every_tool_is_in_a_topic_and_every_topic_names_real_tools():
    named = {n for _, _, tools in TOPICS.values() for n in tools}
    assert named == NAMES


def test_the_topics_together_say_what_the_whole_guide_says():
    """Nothing of the guide is only in the whole: each of its lines is in the
    compact prompt or in a topic."""
    parts = compact_system() + "".join(topic_text(t, TOOLS) for t in TOPICS)
    missing = [line for line in SYSTEM.splitlines() if line.strip() and not line.startswith("#") and line not in parts]
    assert missing == []


def test_node_chart_guidance_forbids_fixed_theme_colours():
    for text in (SYSTEM, compact_system(), topic_text("nodes", TOOLS)):
        assert "leave out `background`" in text
        assert "light and dark mode" in text


def test_guide_answers_whole_by_topic_and_by_tool(tmp_path):
    agent = Agent(Workspace(tmp_path))
    ok, whole = agent.guide({})
    assert ok and whole.startswith(SYSTEM)
    ok, views = agent.guide({"topic": "views"})
    assert ok and "useTable(node)" in views and "write_view_file(" in views and "exuvia.email" not in views
    ok, tool = agent.guide({"tool": "write_view"})
    assert ok and json.loads(tool)["input_schema"] == next(t for t in TOOLS if t["name"] == "write_view")["input_schema"]
    ok, text = agent.guide({"topic": "nope"})
    assert not ok and "the topics are nodes, folders, tables, sql" in text
    ok, text = agent.guide({"tool": "nope"})
    assert not ok and "no tool 'nope'" in text
    # One given as the other is what was meant.
    assert guide_args({"tool": "views"}) == {"topic": "views"}
    assert guide_args({"topic": "write_view"}) == {"tool": "write_view"}


def test_api_guide_by_topic(tmp_path):
    Project(tmp_path)
    with TestClient(create_app(tmp_path)) as client:
        whole = client.get("/api/guide").json()
        assert whole["instructions"].startswith(SYSTEM) and set(whole["topics"]) == set(TOPICS)
        assert len(whole["brief"]) < KEPT
        assert "useTable(node)" in client.get("/api/guide", params={"topic": "views"}).json()["instructions"]
        assert client.get("/api/guide", params={"topic": "nope"}).status_code == 400


# -- what a client is told when it connects --------------------------------------
def test_instructions_fit_what_clients_keep():
    notes = "\n".join(f"- note {i}: always check the totals against the ledger" for i in range(500))
    projects = [{"id": f"project{i}", "name": f"Project number {i}"} for i in range(500)]
    for text in (brief([], None), brief(["as_of"], notes, "\n\nLOCKED."), hub_brief("https://hub.example.com", projects)):
        assert len(text) < KEPT
        # Codex: the first 512 characters should say enough by themselves.
        assert "exuvia" in text[:60] and "dashboards" in text[:512] and "Use the" in text[:512]
    assert "`guide` has all of the notes" in brief([], notes)
    assert "500 in all: list_projects" in hub_brief("https://hub.example.com", projects)


# -- the compact list ------------------------------------------------------------
def test_compact_list_is_smaller_and_leaves_no_tool_out():
    full = [GUIDE_TOOL, *TOOLS]
    small = compact_tools(full, read_only)
    assert len(json.dumps(small)) < len(json.dumps(full)) / 2
    typed = {t["name"] for t in small}
    assert typed == {*(n for n in CORE_TOOLS if n in NAMES), "guide", "read", "write"}
    under = {t["name"]: set(re.findall(r"^(\w+)\(", t["description"], re.M)) for t in small if t["name"] in ("read", "write")}
    assert under["read"] | under["write"] | typed == {*NAMES, "guide", "read", "write"}
    assert under["read"] <= READ_TOOLS and not under["write"] & READ_TOOLS


@pytest.mark.parametrize(("name", "args", "expected"), [
    ("run_node", {"name": "a"}, ("run_node", {"name": "a"}, None)),
    ("read", {"tool": "read_view", "args": {"name": "v"}}, ("read_view", {"name": "v"}, None)),
    ("write", {"tool": "write_view", "args": '{"name": "v"}'}, ("write_view", {"name": "v"}, None)),
    ("write", {"tool": "write_view", "args": {}, "name": "v"}, ("write_view", {"name": "v"}, None)),
    ("read", {"tool": "list_views"}, ("list_views", {}, None)),
    ("write(define_param)", {"args": {"name": "a"}}, ("define_param", {"name": "a"}, None)),
    ("write(tool=define_param)", {"args": '{"name": "a"}'}, ("define_param", {"name": "a"}, None)),
])
def test_expand_call(name, args, expected):
    assert expand_call(name, args, read_only) == expected


@pytest.mark.parametrize(("name", "args", "says"), [
    ("read", {"tool": "delete_view", "args": {"name": "v"}}, "delete_view is not one of `read`'s tools"),
    ("read(delete_view)", {"args": {"name": "v"}}, "delete_view is not one of `read`'s tools"),
    ("write", {"args": {}}, "takes `tool`"),
    ("write", {"tool": "write", "args": {}}, "takes `tool`"),
    ("write", {"tool": "write_view", "args": "{nope"}, "not valid JSON"),
    ("write", {"tool": "write_view", "args": [1]}, "must be an object"),
])
def test_expand_call_refuses(name, args, says):
    assert says in expand_call(name, args, read_only)[2]


def said(result) -> str:
    return "".join(c.text for c in result.content)


def test_compact_mcp_server(tmp_path):
    Project(tmp_path)

    async def go():
        backend = LocalBackend(tmp_path)
        await backend.start()
        try:
            async with Client(build_server(backend, "", compact=lambda: True)) as client:
                tools = {t.name: t for t in (await client.list_tools()).tools}
                assert {"guide", "run_node", "read", "write"} <= set(tools) and "write_view" not in tools
                assert tools["read"].annotations.read_only_hint is True
                assert tools["write"].annotations.read_only_hint is False
                view = {"name": "v", "title": "V"}
                made = await client.call_tool("write", {"tool": "write_view", "args": view})
                assert not made.is_error, said(made)
                listed = await client.call_tool("read", {"tool": "list_views", "args": {}})
                assert '"v"' in said(listed)
                # A client lets `read` through without asking the person: it changes nothing.
                refused = await client.call_tool("read", {"tool": "delete_view", "args": {"name": "v"}})
                assert refused.is_error and (tmp_path / "views" / "v").is_dir()
                topic = await client.call_tool("guide", {"topic": "views"})
                assert "useTable(node)" in said(topic)
        finally:
            await backend.stop()

    asyncio.run(go())


def test_mode_compact_over_http(tmp_path):
    Project(tmp_path)
    ask = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    headers = {"Accept": "application/json, text/event-stream", "MCP-Protocol-Version": "2025-06-18"}
    with TestClient(create_app(tmp_path)) as client:
        def names(path):
            r = client.post(path, json=ask, headers=headers)
            body = r.text if r.text.startswith("{") else next(x[5:] for x in r.text.splitlines() if x.startswith("data:"))
            return {t["name"] for t in json.loads(body)["result"]["tools"]}

        assert names("/mcp") == {"guide", *NAMES}
        assert "write_view" not in names("/mcp?mode=compact") and "write" in names("/mcp?mode=compact")
        assert names("/mcp") == {"guide", *NAMES}


def test_arguments_sent_as_json_text_are_read():
    args = {"name": "v", "title": "[1]", "reads": '["prices"]'}
    assert _unquoted("write_view", args) == {"name": "v", "title": "[1]", "reads": ["prices"]}
    assert _unquoted("write_view", {"reads": "prices"}) == {"reads": "prices"}  # left for the validator to refuse
    assert _unquoted("no_such_tool", {"a": "[1]"}) == {"a": "[1]"}


# -- what a turn used --------------------------------------------------------------
class Provider:
    name, model, label = "fake", "fake-1", "fake-1"

    def __init__(self, turns):
        self.turns = list(turns)

    def add_user(self, history, text):
        history.append({"role": "user", "content": text})

    def add_tool_results(self, history, results):
        history.append({"role": "tool", "results": results})

    async def turn(self, system, tools, history):
        yield {"type": "text", "text": "Hello."}
        yield {"type": "turn_end", "turn": self.turns.pop(0)}


def usage(n, **more):
    return {"input_tokens": 100 * n, "output_tokens": n, "cache_read_tokens": 90 * n, "cache_write_tokens": 0, **more}


def test_each_message_keeps_what_it_used(tmp_path):
    from types import SimpleNamespace as NS

    agent = Agent(Workspace(tmp_path))
    call = NS(id="1", name="list_nodes", args={}, parse_error=None)
    agent.provider = Provider([
        Turn("tools", [call], usage=usage(1, cost=0.25)), Turn("end", usage=usage(2, cost=0.5)), Turn("end", usage=usage(4)),
    ])

    async def say(sid):
        agent.ws.bus.bind(asyncio.get_running_loop())
        return [e async for e in agent.chat(sid, "hi", None)]

    events = asyncio.run(say(None))
    assert [e["input_tokens"] for e in events if e["type"] == "usage"] == [100, 200]
    sid = events[0]["session_id"]
    asyncio.run(say(sid))
    kept = [e for e in agent.transcript(sid) if e["type"] == "usage"]
    assert kept == [{"type": "usage", **usage(3, cost=0.75)}, {"type": "usage", **usage(4)}]


def test_usage_is_one_entry_for_each_message():
    seen = [{"type": "user", "text": "a"}]
    for ev in ({"type": "usage", **usage(1)}, {"type": "tool", "id": "1"}, {"type": "usage", **usage(1)}):
        _record(seen, ev)
    assert [e["type"] for e in seen] == ["user", "tool", "usage"] and seen[-1]["input_tokens"] == 200


# -- the skill ---------------------------------------------------------------------
URLS = [None, "https://hub.example.com", "https://hub.example.com/p/sales"]


def commands(text):
    """Every exuvia command in the skill's code block, without `uvx exuvia@latest`."""
    return [m.split() for m in re.findall(r"^uvx exuvia@latest (.+)$", text, re.M)]


@pytest.mark.parametrize("url", URLS)
def test_everything_the_skill_names_exists(url):
    text = setup_skill.render("claude", url)
    found = commands(text)
    assert found
    help_of = {}
    for words in found:
        if words[0] not in help_of:
            r = subprocess.run([sys.executable, "-m", "exuvia.cli", words[0], "--help"], capture_output=True, text=True, timeout=60)
            assert r.returncode == 0, r.stderr
            help_of[words[0]] = r.stdout
        for flag in (w for w in words if re.match(r"--?[a-z]", w)):
            assert re.search(rf"(^|[\s\[,|]){re.escape(flag)}\b", help_of[words[0]]), f"{flag} of {' '.join(words)}"
    hub_tools = {"list_projects"} if url and "/p/" not in url else set()
    skip = {"--url", url, "-a", "-", "<<'JSON'", "<tool>", "--schema"}
    called = {next((w for w in words[1:] if w not in skip), None) for words in found if words[0] == "tool"} - {None}
    assert "guide" in called and called <= {"guide", *NAMES, *hub_tools}
    for words in found:  # and the fields given with -a are that tool's own
        tool = next((w for w in words[1:] if w not in skip), None)
        spec = next((t for t in [GUIDE_TOOL, *TOOLS] if t["name"] == tool), None)
        fields = {words[i + 1].split("=")[0] for i, w in enumerate(words) if w == "-a"} - {"project"}
        assert spec is None or fields <= set(spec["input_schema"]["properties"])
    assert topics_line() in text


def test_setup_cli_writes_the_skill_and_guide_says_when_it_is_old(tmp_path):
    Project(tmp_path)
    (tmp_path / "nodes").mkdir(exist_ok=True)

    def run(*args):
        return subprocess.run([sys.executable, "-m", "exuvia.cli", *args], capture_output=True, text=True, timeout=120, cwd=tmp_path)

    for agent, folder in setup_skill.SKILL_DIRS.items():
        r = run("setup", agent, "--cli")
        assert r.returncode == 0, r.stderr
        assert (tmp_path / folder / "exuvia" / "SKILL.md").read_text().startswith("---\nname: exuvia\n")
    path = tmp_path / ".claude/skills/exuvia/SKILL.md"
    path.write_text(path.read_text().replace("# exuvia\n", "# exuvia, for us\n"))  # a person's own edit
    r = run("tool", "guide", "-a", "topic=params")
    assert r.returncode == 0 and "define_param" in r.stdout and "out of date" not in r.stderr
    path.write_text(re.sub(r"hash=\w+", "hash=000000000000", path.read_text()))  # what another version wrote
    r = run("tool", "guide", "-a", "topic=params")
    assert "setup claude --cli` rewrites it" in r.stderr and "out of date" not in r.stdout
    r = run("setup", "claude", "--cli", "--cloud")
    assert r.returncode != 0 and "--cloud does not go with it" in r.stderr
