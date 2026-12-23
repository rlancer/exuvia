"""Token-efficiency, prompt-caching, usage-tracking, and read-only CLI safety tests."""

from __future__ import annotations

import asyncio
import json
import time
from types import SimpleNamespace as NS

import httpx
import openai

from exuvia.agent import RESOURCE_TOOLS, Agent
from exuvia.llm import DYNAMIC_SYSTEM_SPLIT, AnthropicProvider, OpenAICompatProvider
from exuvia.mcp_server import PROJECT_ARG, LocalBackend
from exuvia.workspace import Workspace


class _FakeStream:
    def __init__(self, chunks):
        self.chunks = chunks

    def __aiter__(self):
        async def gen():
            for c in self.chunks:
                yield c

        return gen()


def _compat(model: str, chunks, *, provider_name: str = "openrouter"):
    p = OpenAICompatProvider.__new__(OpenAICompatProvider)
    p.name, p.model = provider_name, model
    sent: list[dict] = []

    async def create(**kw):
        sent.append(kw)
        return _FakeStream(chunks)

    p.client = NS(chat=NS(completions=NS(create=create)))
    return p, sent


def test_openrouter_claude_adds_cache_control_without_mutating_history():
    usage = NS(
        prompt_tokens=12000,
        completion_tokens=200,
        prompt_tokens_details=NS(cached_tokens=11500, cache_write_tokens=0),
        cost=0.0025,
    )
    chunks = [
        NS(choices=[NS(delta=NS(content="Done.", tool_calls=None, model_extra={}), finish_reason="stop")], usage=None),
        NS(choices=[], usage=usage),
    ]
    p, sent = _compat("anthropic/claude-sonnet-5.6", chunks)
    history = [
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": None, "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "list_nodes", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "c1", "content": "[]"},
    ]
    system = "STATIC GUIDE" + DYNAMIC_SYSTEM_SPLIT + "DYNAMIC PROJECT"

    async def go():
        return [ev async for ev in p.turn(system, [{"name": "list_nodes", "description": "d", "input_schema": {"type": "object"}}], history)]

    events = asyncio.run(go())
    req = sent[0]
    assert req["stream_options"] == {"include_usage": True}
    assert req["messages"][0] == {
        "role": "system",
        "content": [
            {"type": "text", "text": "STATIC GUIDE", "cache_control": {"type": "ephemeral"}},
            {"type": "text", "text": "DYNAMIC PROJECT"},
        ],
    }
    # Trailing tool message gets a cache breakpoint on the wire without mutating stored history.
    assert req["messages"][-1]["content"] == [{"type": "text", "text": "[]", "cache_control": {"type": "ephemeral"}}]
    assert history[2]["content"] == "[]"
    turn = events[-1]["turn"]
    assert turn.usage == {
        "input_tokens": 12000,
        "output_tokens": 200,
        "cache_read_tokens": 11500,
        "cache_write_tokens": 0,
        "cost": 0.0025,
    }


def test_openrouter_non_claude_strips_dynamic_marker_and_falls_back_on_stream_options():
    calls = 0

    async def create(**kw):
        nonlocal calls
        calls += 1
        if "stream_options" in kw:
            resp = httpx.Response(400, request=httpx.Request("POST", "https://example.invalid/v1/chat/completions"))
            raise openai.BadRequestError("unknown field: stream_options", response=resp, body={"error": {"message": "unknown field: stream_options"}})
        return _FakeStream([NS(choices=[NS(delta=NS(content="OK", tool_calls=None, model_extra={}), finish_reason="stop")])])

    p = OpenAICompatProvider.__new__(OpenAICompatProvider)
    p.name, p.model = "openai", "custom-model"
    p.client = NS(chat=NS(completions=NS(create=create)))
    history = [{"role": "user", "content": "hi"}]

    async def go():
        return [ev async for ev in p.turn("STATIC" + DYNAMIC_SYSTEM_SPLIT + "DYNAMIC", [], history)]

    events = asyncio.run(go())
    assert calls == 2
    assert p.stream_usage_off is True
    assert events[-1]["turn"].status == "end"
    assert p._messages("STATIC" + DYNAMIC_SYSTEM_SPLIT + "DYNAMIC", [])[0] == {
        "role": "system",
        "content": "STATIC\n\nDYNAMIC",
    }


def test_anthropic_provider_pins_tools_and_splits_static_system():
    provider = object.__new__(AnthropicProvider)
    provider.model, provider.effort = "claude-opus-5-5", "high"
    tools = [
        {"name": "list_nodes", "description": "d1", "input_schema": {"type": "object"}},
        {"name": "run_node", "description": "d2", "input_schema": {"type": "object"}},
    ]
    req = provider._request("STATIC" + DYNAMIC_SYSTEM_SPLIT + "DYNAMIC", tools, [{"role": "user", "content": "hi"}])
    assert req["system"] == [
        {"type": "text", "text": "STATIC", "cache_control": {"type": "ephemeral"}},
        {"type": "text", "text": "DYNAMIC"},
    ]
    assert "cache_control" not in req["tools"][0]
    assert req["tools"][-1]["cache_control"] == {"type": "ephemeral"}


def test_agent_static_prefix_stays_stable_and_standalone_omits_hub_only_tools(tmp_path):
    ws = Workspace(tmp_path)
    agent = Agent(ws)
    before_static, before_dyn = agent._system_for_model().split(DYNAMIC_SYSTEM_SPLIT)
    ws.set_param("as_of", {"type": "date", "default": "today", "description": "run date"})
    ws.write_doc("README.md", "# Updated readme\n")
    after_static, after_dyn = agent._system_for_model().split(DYNAMIC_SYSTEM_SPLIT)
    assert before_static == after_static
    assert before_dyn != after_dyn

    model_tool_names = {t["name"] for t in agent._model_tools()}
    assert not (model_tool_names & RESOURCE_TOOLS)
    assert "describe_integration" not in model_tool_names
    assert len(PROJECT_ARG["description"]) <= 80


def test_read_only_workspace_and_local_backend_do_not_fail_active_runs(tmp_path):
    (tmp_path / "nodes").mkdir()
    ws = Workspace(tmp_path)
    run_id = ws.store.create_run("slow_node", batch_id="b1", trigger="cli")
    ws.store.update_run(run_id, status="running", started_at=time.time())

    # Opening with recover_interrupted=False (as `exuvia status` and `exuvia tool --project` do)
    # must leave the active run untouched.
    ws_ro = Workspace(tmp_path, recover_interrupted=False)
    assert ws_ro.store.run(run_id)["status"] == "running"

    backend = LocalBackend(tmp_path, recover_interrupted=False)
    ok, text = asyncio.run(backend.call("list_runs", {"limit": 5}))
    assert ok
    runs = json.loads(text)
    assert any(r["id"] == run_id and r["status"] == "running" for r in runs)
