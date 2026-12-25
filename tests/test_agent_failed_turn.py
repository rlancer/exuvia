"""A turn of the built-in agent that fails is taken back out of the model
history (#443); what the chat shows keeps the message and the error. A turn
the person stops keeps what it did, with no call left without a result. No
API key: the providers' clients are fakes that keep what they were sent."""

import asyncio
import json
from types import SimpleNamespace as NS

import anthropic
import httpx2
import openai
from anthropic.types.beta import BetaTextBlock

from exuvia import agent as agent_mod
from exuvia.agent import Agent
from exuvia.llm import AnthropicProvider, OpenAICompatProvider, ToolCall, Turn
from exuvia.workspace import Workspace


def say(agent, session, message):
    async def go():
        agent.ws.bus.bind(asyncio.get_running_loop())
        return [ev async for ev in agent.chat(session, message, None)]

    return asyncio.run(go())


def status_error(cls, status, message):
    response = httpx2.Response(status, request=httpx2.Request("POST", "https://llm.example/v1/x"))
    return cls(message, response=response, body={"error": {"message": message}})


# -- the repro: a model the provider no longer serves, then one it does ---------------------
class Chunks:
    def __init__(self, text):
        self.text = text

    def __aiter__(self):
        async def gen():
            delta = NS(content=self.text, tool_calls=None, model_extra={})
            yield NS(choices=[NS(delta=delta, finish_reason="stop")])

        return gen()


def openrouter(sent):
    p = OpenAICompatProvider.__new__(OpenAICompatProvider)
    p.name, p.model = "openrouter", "retired/model"

    async def create(**kw):
        sent.append(json.loads(json.dumps(kw)))
        if kw["model"] == "retired/model":
            raise status_error(openai.NotFoundError, 404, "No endpoints found for retired/model.")
        return Chunks("Hello.")

    p.client = NS(chat=NS(completions=NS(create=create)))
    return p


def test_a_failed_turn_on_openrouter_is_taken_out_of_the_model_history(tmp_path):
    agent = Agent(Workspace(tmp_path))
    sent = []
    agent.provider = openrouter(sent)
    events = say(agent, "s1", "first")
    # The API's message, not the SDK's repr of the whole error.
    assert [e["error"] for e in events if e["type"] == "error"] == [
        "openrouter API error 404: No endpoints found for retired/model. (not found: check the model id)"]
    assert agent.sessions["s1"] == [] and agent.ws.store.agent_session("s1")["history"] == []

    agent.provider.model = "working/model"  # EXUVIA_MODEL set to a model it serves
    say(agent, "s1", "second")
    # One user message, the new one: not two in a row.
    assert sent[-1]["model"] == "working/model"
    assert [m["role"] for m in sent[-1]["messages"]] == ["system", "user"]
    assert sent[-1]["messages"][1] == {"role": "user", "content": "second"}
    assert agent.sessions["s1"] == [{"role": "user", "content": "second"}, {"role": "assistant", "content": "Hello."}]
    # The chat keeps both messages and the error between them.
    shown = [(e["type"], e.get("text") or e.get("error")) for e in agent.transcript("s1")]
    assert shown[0] == ("user", "first") and shown[1][0] == "error" and "404" in shown[1][1]
    assert shown[2:] == [("user", "second"), ("text", "Hello.")]


class FakeAnthropic:
    def __init__(self, answers):
        self.answers, self.sent = list(answers), []
        self.beta = NS(messages=NS(stream=self.stream))

    def stream(self, **kw):
        self.sent.append(json.loads(json.dumps(kw, default=lambda o: o.model_dump(mode="json", exclude_none=True))))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return Stream(answer)


class Stream:
    def __init__(self, blocks):
        self.blocks = blocks

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    def __aiter__(self):
        async def gen():
            for b in self.blocks:
                yield NS(type="content_block_start", content_block=b)

        return gen()

    async def get_final_message(self):
        return NS(content=list(self.blocks), stop_reason="end_turn")


def test_a_failed_turn_on_claude_is_taken_out_of_the_model_history(tmp_path):
    agent = Agent(Workspace(tmp_path))
    p = AnthropicProvider.__new__(AnthropicProvider)
    p.model, p.effort = "claude-retired", "medium"
    p.client = FakeAnthropic([
        status_error(anthropic.NotFoundError, 404, "model: claude-retired"),
        [BetaTextBlock(type="text", text="Hello.")],
    ])
    agent.provider = p
    say(agent, "s1", "first")
    assert agent.sessions["s1"] == []
    say(agent, "s1", "second")
    assert p.client.sent[-1]["messages"] == [{"role": "user", "content": "second"}]


# -- failing after some rounds, and stopping -----------------------------------------
class Scripted:
    """Plays back turns; an Exception is raised, a callable is awaited (to block)."""

    name, model, label = "fake", "fake-1", "fake-1"

    def __init__(self, turns):
        self.turns, self.seen = list(turns), []

    def add_user(self, history, text):
        history.append({"role": "user", "content": text})

    def add_tool_results(self, history, results):
        history.append({"role": "tool", "results": [list(r) for r in results]})

    async def turn(self, system, tools, history):
        self.seen.append(json.loads(json.dumps(history)))
        step = self.turns.pop(0)
        if isinstance(step, Exception):
            raise step
        if callable(step):
            await step()
        text, turn = step
        history.append({"role": "assistant", "content": text, "calls": [c.id for c in turn.calls]})
        yield {"type": "turn_end", "turn": turn}


def list_nodes(*ids):
    return Turn("tool_use", [ToolCall(i, "list_nodes", {}) for i in ids])


def test_an_error_after_some_rounds_takes_the_whole_turn_out(tmp_path):
    agent = Agent(Workspace(tmp_path))
    agent.provider = Scripted([("", Turn("end"))])
    say(agent, "s1", "one")
    kept = json.loads(json.dumps(agent.sessions["s1"]))
    agent.provider.turns = [("", list_nodes("c1")), ("", list_nodes("c2")), RuntimeError("the gateway went away")]
    try:
        say(agent, "s1", "two")
    except RuntimeError:
        pass
    else:
        raise AssertionError("the error is not swallowed")
    assert agent.sessions["s1"] == kept
    assert agent.ws.store.agent_session("s1")["history"] == kept
    agent.provider.turns = [("Done.", Turn("end"))]
    say(agent, "s1", "three")
    assert agent.provider.seen[-1] == [*kept, {"role": "user", "content": "three"}]

    # A fatal turn end after rounds of tool calls: the same.
    agent.provider.turns = [("", list_nodes("c3")), ("", Turn("fatal"))]
    before = json.loads(json.dumps(agent.sessions["s1"]))
    say(agent, "s1", "four")
    assert agent.sessions["s1"] == before


def stop_during(agent, session, message, until):
    """Start a turn in the background and cancel it once ``until()`` holds."""
    async def go():
        agent.ws.bus.bind(asyncio.get_running_loop())
        _, queue = agent.start(session, message, None)
        for _ in range(500):
            if until():
                break
            await asyncio.sleep(0.01)
        assert agent.cancel(session)
        while await queue.get() is not None:
            pass

    asyncio.run(go())


def test_a_turn_stopped_before_any_answer_is_taken_out(tmp_path):
    agent = Agent(Workspace(tmp_path))
    blocked = asyncio.Event
    agent.provider = Scripted([lambda: blocked().wait()])
    stop_during(agent, "s1", "one", lambda: agent.provider.seen)
    assert agent.sessions["s1"] == []
    assert agent.ws.store.agent_session("s1")["history"] == []


def test_a_turn_stopped_mid_tools_keeps_what_ran_and_answers_every_call(tmp_path, monkeypatch):
    agent = Agent(Workspace(tmp_path))
    agent.provider = Scripted([("", list_nodes("c1", "c2"))])
    started = []
    real = agent.call_tool

    async def call_tool(name, args, reader=None):
        started.append(name)
        if len(started) == 2:
            await asyncio.Event().wait()  # the second call hangs until the person stops the turn
        return await real(name, args, reader=reader)

    monkeypatch.setattr(agent, "call_tool", call_tool)
    stop_during(agent, "s1", "one", lambda: len(started) == 2)
    history = agent.sessions["s1"]
    assert history == [
        {"role": "user", "content": "one"},
        {"role": "assistant", "content": "", "calls": ["c1", "c2"]},
        {"role": "tool", "results": [["c1", "[]", False], ["c2", agent_mod.NOT_RUN, True]]},
        {"role": "assistant", "content": agent_mod.STOPPED_NOTE},
    ]
    assert agent.ws.store.agent_session("s1")["history"] == history
    # The chat says where it was stopped, after a reload too.
    assert [e["type"] for e in agent.ws.store.agent_session("s1")["events"]] == [
        "user", "tool", "tool_result", "tool", "stopped",
    ]

    # Stopped between rounds: what was done is kept, and the note closes it.
    agent.provider.turns = [("", list_nodes("c3")), lambda: asyncio.Event().wait()]
    started.clear()
    stop_during(agent, "s1", "two", lambda: len(agent.provider.seen) == 3)
    assert history[4:] == [
        {"role": "user", "content": "two"},
        {"role": "assistant", "content": "", "calls": ["c3"]},
        {"role": "tool", "results": [["c3", "[]", False]]},
        {"role": "assistant", "content": agent_mod.STOPPED_NOTE},
    ]
