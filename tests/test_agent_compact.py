"""A long conversation with an OpenAI-compatible provider has its whole model
history replaced by a summary (agent._compact); what the workbench shows of it
is kept as it was. No API key needed: the model is scripted."""

import asyncio
import json
from types import SimpleNamespace

from exuvia import agent as agent_mod
from exuvia.agent import Agent, _compact
from exuvia.llm import OpenAICompatProvider, ToolCall, Turn
from exuvia.workspace import Workspace


class FakeClient:
    """The summary call: answers ``summary`` (or raises ``fail``) and keeps what it was asked."""

    def __init__(self, summary="SUMMARY OF IT", finish="stop", fail=None):
        self.asked: list[dict] = []
        self.summary, self.finish, self.fail = summary, finish, fail
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    async def create(self, **kw):
        self.asked.append(kw)
        if self.fail:
            raise self.fail
        message = SimpleNamespace(content=self.summary)
        return SimpleNamespace(choices=[SimpleNamespace(message=message, finish_reason=self.finish)])


class Scripted(OpenAICompatProvider):
    """An OpenAI-compatible provider whose turns are scripted: (text, tool names)."""

    def __init__(self, turns, client):
        self.name, self.model, self.client, self.turns = "openrouter", "fake-1", client, list(turns)

    async def turn(self, system, tools, history):
        text, names = self.turns.pop(0)
        calls = [{"id": f"c{i}", "type": "function", "function": {"name": n, "arguments": "{}"}} for i, n in enumerate(names)]
        history.append({"role": "assistant", "content": text or None, **({"tool_calls": calls} if calls else {})})
        if text:
            yield {"type": "text", "text": text}
        yield {"type": "turn_end", "turn": Turn("tool_use" if names else "end",
                                                [ToolCall(c["id"], c["function"]["name"], {}) for c in calls])}


def say(agent, message):
    async def go():
        agent.ws.bus.bind(asyncio.get_running_loop())
        return [ev async for ev in agent.chat("s1", message, None)]

    return asyncio.run(go())


def test_a_long_history_is_replaced_by_a_summary_and_the_transcript_is_kept(tmp_path, monkeypatch):
    agent = Agent(Workspace(tmp_path))
    client = FakeClient()
    agent.provider = Scripted([("", ["list_nodes"]), ("Done. " + "y" * 2000, [])], client)
    say(agent, "one")
    assert client.asked == []  # short of the size: nothing summarized

    monkeypatch.setattr(agent_mod, "COMPACT_CHARS", 1000)
    agent.provider.turns = [("", ["list_nodes"]), ("Two done.", [])]
    events = say(agent, "two")
    assert {"type": "thinking"} in events and events[-1]["type"] == "done"

    # The whole history before "two" went to the model to summarize, "two" itself did not.
    (asked,) = client.asked
    told = asked["messages"][1]["content"]
    assert asked["model"] == "fake-1" and "tools" not in asked
    assert "USER: one" in told and "ASSISTANT CALLED list_nodes" in told and "TOOL RESULT: []" in told
    assert "y" * 2000 in told and "two" not in told

    history = agent.sessions["s1"]
    assert "<summary>\nSUMMARY OF IT\n</summary>" in history[0]["content"] and history[0]["role"] == "user"
    assert history[1:3] == [{"role": "assistant", "content": "Understood."}, {"role": "user", "content": "two"}]
    assert [m["role"] for m in history[3:]] == ["assistant", "tool", "assistant"]  # this turn's, after it

    # What the workbench shows is the whole conversation, saved as it was.
    saved = agent.ws.store.agent_session("s1")
    assert [e["text"] for e in saved["events"] if e["type"] == "user"] == ["one", "two"]
    assert any(e["type"] == "text" and e["text"].startswith("Done. yyy") for e in saved["events"])
    assert saved["history"] == history


def call(i, name="read_node"):
    return {"role": "assistant", "content": None, "reasoning_content": f"plan {i}",
            "tool_calls": [{"id": f"c{i}", "type": "function", "function": {"name": name, "arguments": "{}"}}]}


def test_a_summary_inside_the_tool_loop_keeps_the_request_word_for_word():
    history = [
        {"role": "user", "content": "make it"},
        call(0), {"role": "tool", "tool_call_id": "c0", "content": "z" * 10000},
        call(1), {"role": "tool", "tool_call_id": "c1", "content": "w" * 10000},
    ]
    unread = json.loads(json.dumps(history[3:]))
    provider = Scripted([], FakeClient())
    assert asyncio.run(_compact(provider, history, "make it", begun=True))
    told = provider.client.asked[0]["messages"][1]["content"]
    assert "USER: make it" in told and "z" * agent_mod.COMPACT_TOOL_TEXT + "… (" in told and "z" * 3001 not in told
    assert "SUMMARY OF IT" in history[0]["content"]
    assert history[2]["content"].startswith("make it\n\n(You have begun on this")
    # The round the model has not answered yet is not summarized: its call and
    # result follow the request as they were, so the model reads the result.
    assert "w" not in told and history[3:] == unread


def test_a_message_longer_than_the_threshold_asks_for_no_summary_each_round(tmp_path, monkeypatch):
    """#449: the person's message is kept word for word after a summary, so on
    its own it does not count towards the threshold: no summary on every round."""
    agent = Agent(Workspace(tmp_path))
    client = FakeClient()
    agent.provider = Scripted([("Done. " + "y" * 2000, [])], client)
    say(agent, "one")
    monkeypatch.setattr(agent_mod, "COMPACT_CHARS", 1000)
    big = "x" * 5000
    agent.provider.turns = [("", ["list_nodes"]), ("", ["list_nodes"]), ("", ["list_nodes"]), ("Two done.", [])]
    say(agent, big)
    assert len(client.asked) == 1  # the earlier turn, once; never the message itself
    told = client.asked[0]["messages"][1]["content"]
    assert "y" * 2000 in told and big not in told
    history = agent.sessions["s1"]
    assert history[2] == {"role": "user", "content": big}
    assert [m["role"] for m in history[3:]] == ["assistant", "tool"] * 3 + ["assistant"]

    # The next turn: the long message is history now, and is summarized once,
    # from its start (COMPACT_SAID_TEXT) rather than in full.
    monkeypatch.setattr(agent_mod, "COMPACT_SAID_TEXT", 1000)
    agent.provider.turns = [("", ["list_nodes"]), ("", ["list_nodes"]), ("Three done.", [])]
    say(agent, "three")
    assert len(client.asked) == 2
    told = client.asked[1]["messages"][1]["content"]
    assert "x" * 1000 + "… (4000 more characters)" in told and "x" * 1001 not in told
    assert agent.sessions["s1"][2] == {"role": "user", "content": "three"}


def test_a_large_tool_result_is_read_before_it_is_summarized(tmp_path, monkeypatch):
    """A result longer than the threshold on its own is not summarized away
    before the model has read it: it would read it again, and again."""
    ws = Workspace(tmp_path)
    source = "import exuvia\n\n\n@exuvia.node()\ndef big():\n    return " + repr("b" * 5000) + "\n"
    ws.project.write_node("big", source, "python")
    agent = Agent(ws)
    client = FakeClient()
    seen = []

    class Reader(Scripted):
        async def turn(self, system, tools, history):
            seen.append(json.loads(json.dumps(history)))
            text, names = self.turns.pop(0)
            calls = [{"id": f"r{len(seen)}", "type": "function",
                      "function": {"name": n, "arguments": json.dumps({"name": "big"})}} for n in names]
            history.append({"role": "assistant", "content": text or None, **({"tool_calls": calls} if calls else {})})
            yield {"type": "turn_end", "turn": Turn("tool_use" if names else "end",
                                                    [ToolCall(c["id"], n, {"name": "big"}) for c, n in zip(calls, names, strict=True)])}

    monkeypatch.setattr(agent_mod, "COMPACT_CHARS", 1000)
    agent.provider = Reader([("", ["read_node"]), ("", ["read_node"]), ("", ["read_node"]), ("Read.", [])], client)
    say(agent, "read big")
    # Every round after a read, the model is sent the whole source it asked for.
    for history in seen[1:]:
        assert history[-1]["role"] == "tool" and history[-1]["content"] == source
    # A result is summarized once the model has answered it: one summary per
    # result read, none in the round right after the read.
    assert len(client.asked) == 2


def test_a_summary_that_cannot_be_had_is_asked_for_once_a_turn(tmp_path, monkeypatch):
    agent = Agent(Workspace(tmp_path))
    client = FakeClient(fail=RuntimeError("down"))
    agent.provider = Scripted([("Done. " + "y" * 2000, [])], client)
    say(agent, "one")
    monkeypatch.setattr(agent_mod, "COMPACT_CHARS", 1000)
    agent.provider.turns = [("", ["list_nodes"]), ("", ["list_nodes"]), ("Two done.", [])]
    say(agent, "two")
    assert len(client.asked) == 1
    assert agent.sessions["s1"][0] == {"role": "user", "content": "one"}  # the history stays as it was
    agent.provider.turns = [("Three done.", [])]
    say(agent, "three")
    assert len(client.asked) == 2  # tried again on the next turn


def test_no_summary_leaves_the_history_as_it_was():
    history = [{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"}, {"role": "user", "content": "c"}]
    before = json.loads(json.dumps(history))
    for client in (FakeClient(fail=RuntimeError("down")), FakeClient(summary="  "), FakeClient(finish="length")):
        asyncio.run(_compact(Scripted([], client), history, "c", begun=False))
        assert history == before


def test_other_providers_are_not_summarized(tmp_path, monkeypatch):
    """Claude's history is not replaced on the client: the API compacts it (#389, test_anthropic_context.py)."""
    class Claude:
        name, model, label = "anthropic", "fake-1", "fake-1"

        def add_user(self, history, text):
            history.append({"role": "user", "content": text})

        async def turn(self, system, tools, history):
            yield {"type": "turn_end", "turn": Turn("end")}

    monkeypatch.setattr(agent_mod, "COMPACT_CHARS", 0)
    agent = Agent(Workspace(tmp_path))
    agent.provider = Claude()
    say(agent, "one")
    say(agent, "two")
    assert [m["content"] for m in agent.sessions["s1"]] == ["one", "two"]
