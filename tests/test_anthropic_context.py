"""Claude's long conversations are compacted on the server and its old
screenshot_view pictures cleared there (#389, #388): the request the provider
builds, and a history holding a ``compaction`` block, kept, saved and sent back
after a restart. No API key: the Anthropic client is a fake that plays back a
scripted answer and keeps what it was sent."""

import asyncio
import json
from types import SimpleNamespace as NS

from anthropic.types.beta import BetaCompactionBlock, BetaTextBlock, BetaThinkingBlock, BetaToolUseBlock

from exuvia.agent import TOOLS, Agent
from exuvia.llm import AnthropicProvider
from exuvia.workspace import Workspace


class FakeStream:
    def __init__(self, blocks, stop_reason):
        self.blocks, self.stop_reason = blocks, stop_reason

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    def __aiter__(self):
        return self._events()

    async def _events(self):
        for b in self.blocks:
            yield NS(type="content_block_start", content_block=b)
            if b.type == "text":
                yield NS(type="content_block_delta", delta=NS(type="text_delta", text=b.text))

    async def get_final_message(self):
        return NS(content=list(self.blocks), stop_reason=self.stop_reason)


class FakeAnthropic:
    """Answers each request with the next scripted (blocks, stop_reason)."""

    def __init__(self, answers):
        self.answers, self.sent = list(answers), []
        self.beta = NS(messages=NS(stream=self.stream))

    def stream(self, **kw):
        self.sent.append(json.loads(json.dumps(kw, default=lambda o: o.model_dump(mode="json", exclude_none=True))))
        return FakeStream(*self.answers.pop(0))


def provider(answers):
    p = AnthropicProvider.__new__(AnthropicProvider)
    p.model, p.effort, p.client = "claude-opus-5-5", "medium", FakeAnthropic(answers)
    return p


def text(t):
    return BetaTextBlock(type="text", text=t)


def compaction(summary):
    return BetaCompactionBlock(type="compaction", content=summary)


def say(agent, session, message):
    async def go():
        agent.ws.bus.bind(asyncio.get_running_loop())
        return [ev async for ev in agent.chat(session, message, None)]

    return asyncio.run(go())


def test_every_request_compacts_long_conversations_and_clears_old_pictures():
    p = provider([([text("hi")], "end_turn")])

    async def go():
        return [ev async for ev in p.turn("system", TOOLS, [{"role": "user", "content": "hello"}])]

    asyncio.run(go())
    (sent,) = p.client.sent
    assert sent["betas"] == ["server-side-fallback-2026-07-01", "compact-2026-01-12", "context-management-2025-06-27"]
    assert sent["fallbacks"] == "default" and sent["cache_control"] == {"type": "ephemeral"}
    assert sent["thinking"] == {"type": "adaptive", "display": "summarized"}
    clear, compact = sent["context_management"]["edits"]
    names = [t["name"] for t in TOOLS]
    assert clear == {
        "type": "clear_tool_uses_20250919",
        "trigger": {"type": "input_tokens", "value": 50_000},
        "keep": {"type": "tool_uses", "value": 2},
        "clear_at_least": {"type": "input_tokens", "value": 10_000},
        # Every tool but screenshot_view is kept whole: only pictures are cleared.
        "exclude_tools": [n for n in names if n != "screenshot_view"],
    }
    assert "screenshot_view" in names and len(clear["exclude_tools"]) == len(names) - 1
    assert compact["type"] == "compact_20260112"
    # The API refuses a trigger under 50,000; 150,000 is far inside a 1M window.
    assert compact["trigger"] == {"type": "input_tokens", "value": 150_000}
    assert "Do not call any tools" in compact["instructions"]


def test_tools_from_outside_are_kept_whole_too():
    edits = provider([]).context_management([*TOOLS, {"name": "mcp_search"}])["edits"]
    assert "mcp_search" in edits[0]["exclude_tools"] and "screenshot_view" not in edits[0]["exclude_tools"]
    # Without the picture tool there is nothing to clear: only compaction.
    (only,) = provider([]).context_management([{"name": "read_node"}])["edits"]
    assert only["type"] == "compact_20260112"


def test_a_compacted_history_is_kept_saved_and_sent_back_after_a_restart(tmp_path):
    ws = Workspace(tmp_path)
    agent = Agent(ws)
    agent.provider = provider([
        ([compaction("SUMMARY: the codename is BLUEHERON"),
          BetaThinkingBlock(type="thinking", thinking="", signature="sig"), text("It is BLUEHERON.")], "end_turn"),
    ])
    events = say(agent, "s1", "the codename?")
    # The summary arrives as a content block of its own: shown as thinking, never as text.
    assert [e["type"] for e in events] == ["session", "thinking", "thinking", "text", "done"]
    assert "".join(e.get("text", "") for e in events) == "It is BLUEHERON."
    assert [b.type for b in agent.sessions["s1"][-1]["content"]] == ["compaction", "thinking", "text"]

    restarted = Agent(Workspace(tmp_path))
    restarted.provider = provider([([text("Still BLUEHERON.")], "end_turn")])
    say(restarted, "s1", "and now?")
    (sent,) = restarted.provider.client.sent
    assert [m["role"] for m in sent["messages"]] == ["user", "assistant", "user"]
    # Sent back whole and unchanged, so the API starts from the summary.
    assert sent["messages"][1]["content"] == [
        {"type": "compaction", "content": "SUMMARY: the codename is BLUEHERON"},
        {"type": "thinking", "thinking": "", "signature": "sig"},
        {"type": "text", "text": "It is BLUEHERON."},
    ]
    assert sent["messages"][2]["content"] == "and now?"
    assert [e["type"] for e in restarted.transcript("s1")] == ["user", "text", "user", "text"]


def test_an_answer_that_stops_at_the_summary_is_asked_to_carry_on(tmp_path):
    agent = Agent(Workspace(tmp_path))
    agent.provider = provider([
        ([compaction("SUMMARY"), BetaThinkingBlock(type="thinking", thinking="", signature="s")], "end_turn"),
        ([text("BLUEHERON.")], "end_turn"),
    ])
    events = say(agent, "s1", "the codename?")
    assert "".join(e.get("text", "") for e in events) == "BLUEHERON."
    first, second = agent.provider.client.sent
    nudge = second["messages"][-1]
    assert nudge == {"role": "user", "content": AnthropicProvider.AFTER_COMPACTION}
    # The history stays append-only: the request before is a prefix of the one after.
    assert second["messages"][: len(first["messages"])] == first["messages"]


def test_a_summary_followed_by_a_tool_call_goes_on_with_the_call():
    p = provider([([compaction("SUMMARY"), BetaToolUseBlock(type="tool_use", id="t1", name="list_nodes", input={})],
                   "tool_use")])
    history = [{"role": "user", "content": "go on"}]

    async def go():
        return [ev async for ev in p.turn("system", TOOLS, history)]

    end = asyncio.run(go())[-1]["turn"]
    assert end.status == "tool_use" and [c.name for c in end.calls] == ["list_nodes"]
    assert len(history) == 2  # no note added
