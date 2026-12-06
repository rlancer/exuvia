"""Claude's long conversations are compacted on the server and its old
screenshot_view pictures cleared there (#389, #388): the request the provider
builds, and a history holding a ``compaction`` block, kept, saved and sent back
after a restart. No API key: the Anthropic client is a fake that plays back a
scripted answer and keeps what it was sent."""

import asyncio
import json
from types import SimpleNamespace as NS

import anthropic
import httpx2
from anthropic.types.beta import BetaCompactionBlock, BetaTextBlock, BetaThinkingBlock, BetaToolUseBlock

from exuvia.agent import TOOLS, Agent
from exuvia.llm import AnthropicProvider
from exuvia.workspace import Workspace


class FakeStream:
    def __init__(self, blocks, stop_reason, fail_after=None):
        self.blocks, self.stop_reason, self.fail_after = blocks, stop_reason, fail_after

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
        if self.fail_after is not None:  # an error once the answer has begun streaming
            raise self.fail_after

    async def get_final_message(self):
        return NS(content=list(self.blocks), stop_reason=self.stop_reason)


class FakeAnthropic:
    """Answers each request with the next scripted (blocks, stop_reason)."""

    def __init__(self, answers):
        self.answers, self.sent = list(answers), []
        self.beta = NS(messages=NS(stream=self.stream))

    def stream(self, **kw):
        self.sent.append(json.loads(json.dumps(kw, default=lambda o: o.model_dump(mode="json", exclude_none=True))))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):  # refused before anything streams, as the SDK does on a 400
            raise answer
        return FakeStream(*answer)


def bad_request(message):
    response = httpx2.Response(400, request=httpx2.Request("POST", "https://api.anthropic.com/v1/messages"))
    body = {"type": "error", "error": {"type": "invalid_request_error", "message": message}}
    return anthropic.BadRequestError(message, response=response, body=body)


REFUSED = "'claude-haiku-4-5-20251001' does not support the 'compact_20260112' context management strategy."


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


def run_turn(p, history):
    async def go():
        return [ev async for ev in p.turn("system", TOOLS, history)]

    return asyncio.run(go())


def test_a_model_that_refuses_context_management_goes_on_without_it(capsys):
    p = provider([bad_request(REFUSED), ([text("ok")], "end_turn"), ([text("again")], "end_turn")])
    history = [{"role": "user", "content": "hello"}]
    events = run_turn(p, history)
    assert [e["type"] for e in events] == ["text", "turn_end"] and events[-1]["turn"].status == "end"
    refused, retried = p.client.sent
    assert "context_management" in refused and "context_management" not in retried
    # Exactly the request from before #389: the fallback beta alone, the rest unchanged.
    assert retried["betas"] == ["server-side-fallback-2026-07-01"]
    assert {k: v for k, v in refused.items() if k not in ("betas", "context_management")} == {
        k: v for k, v in retried.items() if k != "betas"}
    err = capsys.readouterr().err
    assert err.startswith("exuvia: claude-opus-5-5 refused server-side context management") and REFUSED in err

    # The next turn on the same provider goes without it from the start, and says nothing more.
    history.append({"role": "user", "content": "more"})
    run_turn(p, history)
    assert len(p.client.sent) == 3 and "context_management" not in p.client.sent[2]
    assert capsys.readouterr().err == ""


def test_another_bad_request_is_not_retried():
    p = provider([bad_request("messages.0.content: Field required")])
    events = run_turn(p, [{"role": "user", "content": "hello"}])
    assert events[-1]["turn"].status == "fatal" and "Field required" in events[0]["error"]
    assert len(p.client.sent) == 1 and not p.context_off


def test_a_refusal_after_the_answer_began_is_not_retried():
    p = provider([([text("half")], "end_turn", bad_request(REFUSED))])
    events = run_turn(p, [{"role": "user", "content": "hello"}])
    assert [e["type"] for e in events] == ["text", "error", "turn_end"] and events[-1]["turn"].status == "fatal"
    assert len(p.client.sent) == 1 and not p.context_off


def test_a_second_refusal_is_not_retried_again():
    p = provider([bad_request(REFUSED), bad_request("context_management: still refused")])
    events = run_turn(p, [{"role": "user", "content": "hello"}])
    assert events[-1]["turn"].status == "fatal" and len(p.client.sent) == 2


# -- #453: a compacted conversation once context management is off ---------------------
def stored_compacted():
    """A history compacted earlier, as it is read back from the store."""
    return [
        {"role": "user", "content": "long ago " * 50},
        {"role": "assistant", "content": [{"type": "text", "text": "old answer"}]},
        {"role": "user", "content": "the codename?"},
        {"role": "assistant", "content": [
            {"type": "compaction", "content": "SUMMARY: the codename is BLUEHERON"},
            {"type": "thinking", "thinking": "", "signature": "sig-1"},
            {"type": "tool_use", "id": "t1", "name": "list_nodes", "input": {}},
        ]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "[]", "is_error": False}]},
        {"role": "assistant", "content": [
            {"type": "thinking", "thinking": "", "signature": "sig-2"}, {"type": "text", "text": "It is BLUEHERON."}]},
        {"role": "user", "content": "and now?"},
    ]


SUMMARY_MESSAGE = {"role": "user", "content": [{"type": "text", "text": AnthropicProvider.SUMMARY_TEXT.format(
    summary="SUMMARY: the codename is BLUEHERON")}]}


def test_a_compacted_conversation_goes_on_from_its_summary_once_context_management_is_refused(capsys):
    p = provider([bad_request(REFUSED),
                  ([BetaThinkingBlock(type="thinking", thinking="", signature="sig-3"), text("Still BLUEHERON.")],
                   "end_turn"),
                  ([text("Yes.")], "end_turn")])
    history = stored_compacted()
    events = run_turn(p, history)
    assert events[-1]["turn"].status == "end"
    refused, retried = p.client.sent
    # Sent whole while context management was on, as before #453.
    assert refused["messages"] == stored_compacted()
    # Without it: no compaction block, nothing from before it (the API did not
    # read that again either), and no thinking bound to what came before.
    sent = json.dumps(retried)
    assert "compaction" not in sent and "long ago" not in sent and "sig-1" not in sent and "sig-2" not in sent
    assert retried["messages"] == [
        SUMMARY_MESSAGE,
        {"role": "assistant", "content": [{"type": "tool_use", "id": "t1", "name": "list_nodes", "input": {}}]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "[]", "is_error": False}]},
        {"role": "assistant", "content": [{"type": "text", "text": "It is BLUEHERON."}]},
        {"role": "user", "content": "and now?"},
    ]
    # The history itself is rewritten once, so it is append-only from here:
    # the next request starts with the one before, thinking of the new answer kept.
    history.append({"role": "user", "content": "sure?"})
    run_turn(p, history)
    after = p.client.sent[2]["messages"]
    assert after[: len(retried["messages"])] == retried["messages"]
    assert after[-2] == {"role": "assistant", "content": [
        {"type": "thinking", "thinking": "", "signature": "sig-3"}, {"type": "text", "text": "Still BLUEHERON."}]}
    assert "refused server-side context management" in capsys.readouterr().err


def test_a_compaction_held_as_sdk_blocks_is_rewritten_too(tmp_path):
    agent = Agent(Workspace(tmp_path))
    agent.provider = provider([
        ([compaction("SUMMARY: the codename is BLUEHERON"),
          BetaThinkingBlock(type="thinking", thinking="", signature="sig")], "end_turn"),
        ([text("BLUEHERON.")], "end_turn"),
        ([text("Still BLUEHERON.")], "end_turn"),
    ])
    say(agent, "s1", "the codename?")  # stopped at the summary: asked to carry on (AFTER_COMPACTION)
    agent.provider.context_off = True  # e.g. EXUVIA_MODEL changed to a model that refuses it
    say(agent, "s1", "and now?")
    sent = agent.provider.client.sent[-1]
    assert sent["messages"] == [
        SUMMARY_MESSAGE,
        # The summarized answer held nothing but thinking: no empty message is sent.
        {"role": "user", "content": AnthropicProvider.AFTER_COMPACTION},
        {"role": "assistant", "content": [{"type": "text", "text": "BLUEHERON."}]},
        {"role": "user", "content": "and now?"},
    ]
    assert "context_management" not in sent and "compaction" not in json.dumps(sent)
    # Saved as rewritten, and read back the same after a restart.
    restarted = Agent(Workspace(tmp_path))
    restarted.provider = provider([([text("Yes.")], "end_turn")])
    restarted.provider.context_off = True
    say(restarted, "s1", "sure?")
    assert restarted.provider.client.sent[0]["messages"][:4] == sent["messages"]


def test_the_latest_compaction_is_the_one_kept_and_an_empty_summary_says_so():
    history = [
        {"role": "user", "content": "a"},
        {"role": "assistant", "content": [{"type": "compaction", "content": "FIRST"}, {"type": "text", "text": "b"}]},
        {"role": "user", "content": "c"},
        {"role": "assistant", "content": [{"type": "compaction", "content": None}, {"type": "text", "text": "d"}]},
    ]
    assert AnthropicProvider.uncompact(history)
    assert history == [
        {"role": "user", "content": [{"type": "text", "text": AnthropicProvider.NO_SUMMARY}]},
        {"role": "assistant", "content": [{"type": "text", "text": "d"}]},
    ]
    # Nothing to rewrite: the history is left exactly as it was.
    plain = [{"role": "user", "content": "a"},
             {"role": "assistant", "content": [{"type": "thinking", "thinking": "", "signature": "s"}, text("b")]}]
    assert not AnthropicProvider.uncompact(plain) and plain[1]["content"][0]["signature"] == "s"


# -- a model without adaptive thinking (claude-haiku-4-5) ------------------------------------------
def test_an_api_error_in_the_chat_is_the_api_message_not_the_sdk_repr():
    response = httpx2.Response(404, request=httpx2.Request("POST", "https://api.anthropic.com/v1/messages"))
    body = {"type": "error", "error": {"type": "not_found_error", "message": "model: claude-no-such-model"},
            "request_id": "req_0123"}
    p = provider([anthropic.NotFoundError("Error code: 404 - " + json.dumps(body), response=response, body=body)])

    async def go():
        return [ev async for ev in p.turn("system", TOOLS, [{"role": "user", "content": "hello"}])]

    events = asyncio.run(go())
    assert events[0] == {"type": "error",
                         "error": "Anthropic API error 404: model: claude-no-such-model (not found: check the model id)"}


NO_ADAPTIVE = "adaptive thinking is not supported on this model"


def test_a_model_without_adaptive_thinking_goes_on_without_it(capsys):
    """claude-haiku-4-5 refuses adaptive thinking and effort on the first request
    of a conversation: drop both, keep everything else, and remember it."""
    p = provider([bad_request(NO_ADAPTIVE), ([text("ok")], "end_turn"), ([text("again")], "end_turn")])
    p.model = "claude-haiku-4-5"
    history = [{"role": "user", "content": "hello"}]
    events = run_turn(p, history)
    assert [e["type"] for e in events] == ["text", "turn_end"] and events[-1]["turn"].status == "end"
    refused, retried = p.client.sent
    assert refused["thinking"] == {"type": "adaptive", "display": "summarized"}
    assert refused["output_config"] == {"effort": "medium"}
    assert {k: v for k, v in refused.items() if k not in ("thinking", "output_config")} == retried
    assert p.thinking_off and not p.context_off and "context_management" in retried
    err = capsys.readouterr().err
    assert err.startswith("exuvia: claude-haiku-4-5 refused adaptive thinking") and NO_ADAPTIVE in err

    history.append({"role": "user", "content": "more"})
    run_turn(p, history)
    assert len(p.client.sent) == 3 and "thinking" not in p.client.sent[2] and "output_config" not in p.client.sent[2]
    assert capsys.readouterr().err == ""


def test_a_model_that_refuses_thinking_then_context_management_goes_on_without_both():
    # As claude-haiku-4-5 answers the request today (tried, 2026-12-06).
    p = provider([bad_request(NO_ADAPTIVE), bad_request(REFUSED), ([text("ok")], "end_turn")])
    events = run_turn(p, [{"role": "user", "content": "hello"}])
    assert events[-1]["turn"].status == "end" and p.thinking_off and p.context_off
    last = p.client.sent[-1]
    assert not {"thinking", "output_config", "context_management"} & set(last)


def test_a_second_thinking_refusal_is_not_retried_again():
    p = provider([bad_request(NO_ADAPTIVE), bad_request(NO_ADAPTIVE)])
    events = run_turn(p, [{"role": "user", "content": "hello"}])
    assert events[-1]["turn"].status == "fatal" and len(p.client.sent) == 2


def test_current_models_still_get_adaptive_thinking_and_effort():
    p = provider([([text("ok")], "end_turn")])
    run_turn(p, [{"role": "user", "content": "hello"}])
    sent = p.client.sent[0]
    assert sent["thinking"] == {"type": "adaptive", "display": "summarized"} and sent["output_config"] == {"effort": "medium"}
