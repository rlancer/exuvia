"""llm.run_tools: a tool-calling loop for node code, on both providers, against fake clients."""

import copy
import dataclasses
import json
from typing import Any, Literal, Optional

import anthropic
import openai
import pydantic
import pytest
from anthropic.types import Message
from openai.types.chat import ChatCompletion

from exuvia import llm


@pytest.fixture
def clean_env(monkeypatch):
    for k in ("EXUVIA_PROVIDER", "EXUVIA_MODEL", "EXUVIA_BASE_URL", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN",
              "OPENROUTER_API_KEY", "OPEN_ROUTER_KEY", "OPENAI_API_KEY", "PORTKEY_API_KEY", "PORTKEY_BASE_URL",
              llm.NODE_LLM_BASE_URL, llm.NODE_LLM_MODEL, *llm.PORTKEY_HEADERS):
        monkeypatch.delenv(k, raising=False)
    return monkeypatch


# -- OpenAI-compatible -------------------------------------------------------------
def oa_reply(text=None, calls=(), finish="tool_calls", usage=(10, 5), cost=None):
    """A chat completion in the SDK's own type: calls are (id, name, arguments as a JSON string)."""
    u: dict[str, Any] = {"prompt_tokens": usage[0], "completion_tokens": usage[1], "total_tokens": sum(usage)}
    if cost is not None:
        u["cost"] = cost  # OpenRouter's addition
    return ChatCompletion.model_validate({
        "id": "c", "object": "chat.completion", "created": 0, "model": "m", "usage": u,
        "choices": [{"index": 0, "finish_reason": finish, "message": {
            "role": "assistant", "content": text,
            "tool_calls": [{"id": i, "type": "function", "function": {"name": n, "arguments": a}} for i, n, a in calls] or None,
        }}],
    })


@pytest.fixture
def openai_fake(clean_env):
    """Scripted replies from an OpenAI-compatible endpoint; ``requests`` holds what was sent."""
    clean_env.setenv("EXUVIA_PROVIDER", "openai")
    clean_env.setenv("EXUVIA_BASE_URL", "http://llm.internal/v1")
    clean_env.setenv("EXUVIA_MODEL", "some/model")
    clean_env.setenv("OPENAI_API_KEY", "k")
    fake = type("Fake", (), {})()
    fake.replies, fake.requests = [], []

    class Client:
        def __init__(self, **kwargs):
            self.chat = type("C", (), {"completions": type("CC", (), {"create": staticmethod(self.create)})()})()

        def create(self, **kwargs):
            fake.requests.append(copy.deepcopy(kwargs))
            reply = fake.replies.pop(0)
            if isinstance(reply, Exception):
                raise reply
            return reply

    clean_env.setattr(openai, "OpenAI", Client)
    return fake


# -- Anthropic ---------------------------------------------------------------------
def an_reply(text=None, calls=(), stop="tool_use", usage=(10, 5), cache=(0, 0)):
    """A Message in the SDK's own type: calls are (id, name, input)."""
    content = ([{"type": "text", "text": text}] if text else []) + [
        {"type": "tool_use", "id": i, "name": n, "input": a} for i, n, a in calls
    ]
    return Message.model_validate({
        "id": "m", "type": "message", "role": "assistant", "model": "claude", "content": content, "stop_reason": stop,
        "usage": {"input_tokens": usage[0], "output_tokens": usage[1],
                  "cache_creation_input_tokens": cache[0], "cache_read_input_tokens": cache[1]},
    })


@pytest.fixture
def anthropic_fake(clean_env):
    clean_env.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    clean_env.setenv("EXUVIA_EFFORT", "max")  # the agent's setting: run_tools does not use it
    fake = type("Fake", (), {})()
    fake.replies, fake.requests = [], []

    class Client:
        def __init__(self, **kwargs):
            self.messages = type("M", (), {"create": staticmethod(self.create)})()

        def create(self, **kwargs):
            # The history holds the SDK's own blocks: keep them as the API would receive them.
            kwargs = {**kwargs, "messages": [
                {**m, "content": [b.model_dump() if hasattr(b, "model_dump") else b for b in m["content"]]}
                if isinstance(m["content"], list) else dict(m) for m in kwargs["messages"]
            ]}
            fake.requests.append(copy.deepcopy(kwargs))
            reply = fake.replies.pop(0)
            if isinstance(reply, Exception):
                raise reply
            return reply

    clean_env.setattr(anthropic, "Anthropic", Client)
    return fake


PRICES = {"ACME": [101.2, 99.8, 97.5]}


def price_history(ticker: str) -> list[float]:
    """Closing prices of a ticker, newest first.

    Only the last three days."""
    return PRICES[ticker]


def base_rate(sector: Literal["tech", "retail"]) -> float:
    """The base rate of a sector."""
    return {"tech": 0.12, "retail": 0.05}[sector]


def submit(decision: Literal["keep", "drop"], reason: str) -> None:
    """Submit the decision."""


TOOLS = {"price_history": price_history, "base_rate": base_rate, "submit": submit}


def test_openai_loop_runs_the_tools_and_ends_on_the_finish_call(openai_fake):
    openai_fake.replies = [
        oa_reply(calls=[("a", "price_history", '{"ticker": "ACME"}'), ("b", "base_rate", '{"sector": "tech"}')],
                 usage=(100, 20), cost=0.001),
        oa_reply(calls=[("c", "submit", '{"decision": "keep", "reason": "falling"}')], usage=(150, 30), cost=0.002),
    ]
    run = llm.run_tools("Vet ACME.", tools=TOOLS, system="Be brief.", finish="submit")
    assert run.answer == {"decision": "keep", "reason": "falling"} and run.stopped is None and run.turns == 2
    assert run.calls == [
        ("price_history", {"ticker": "ACME"}, "[101.2, 99.8, 97.5]", True),
        ("base_rate", {"sector": "tech"}, "0.12", True),
        ("submit", {"decision": "keep", "reason": "falling"}, "null", True),
    ]
    assert run.usage == {"input_tokens": 250, "output_tokens": 50, "cost": pytest.approx(0.003)}

    first, second = openai_fake.requests
    assert first["model"] == "some/model" and first["max_tokens"] == 4000 and "tool_choice" not in first
    assert first["messages"] == [{"role": "system", "content": "Be brief."}, {"role": "user", "content": "Vet ACME."}]
    assert first["tools"][0] == {"type": "function", "function": {
        "name": "price_history", "description": "Closing prices of a ticker, newest first.",
        "parameters": {"type": "object", "properties": {"ticker": {"type": "string"}}, "required": ["ticker"]},
    }}
    # The second turn sends the assistant's calls back, then one tool message per call.
    assert second["messages"][2]["tool_calls"][1] == {
        "id": "b", "type": "function", "function": {"name": "base_rate", "arguments": '{"sector": "tech"}'}}
    assert second["messages"][3:] == [
        {"role": "tool", "tool_call_id": "a", "content": "[101.2, 99.8, 97.5]"},
        {"role": "tool", "tool_call_id": "b", "content": "0.12"},
    ]


def test_openai_forces_the_finish_tool_on_the_last_turn(openai_fake):
    openai_fake.replies = [
        oa_reply(calls=[("a", "price_history", '{"ticker": "ACME"}')]),
        oa_reply(calls=[("b", "submit", '{"decision": "drop", "reason": "r"}')], finish="stop"),
    ]
    run = llm.run_tools("Vet.", tools=TOOLS, finish="submit", max_turns=2)
    assert run.answer == {"decision": "drop", "reason": "r"} and run.turns == 2
    assert "tool_choice" not in openai_fake.requests[0]
    assert openai_fake.requests[1]["tool_choice"] == {"type": "function", "function": {"name": "submit"}}
    # No cost reported: it stays None rather than 0.
    assert run.usage == {"input_tokens": 20, "output_tokens": 10, "cost": None}


def test_without_finish_the_answer_is_the_final_text(openai_fake):
    openai_fake.replies = [oa_reply(calls=[("a", "base_rate", '{"sector": "retail"}')]),
                           oa_reply(text="  It is 0.05.  ", finish="stop")]
    run = llm.run_tools("Rate?", tools=TOOLS)
    assert run.answer == "It is 0.05." and run.stopped is None and run.turns == 2
    assert all("tool_choice" not in r for r in openai_fake.requests)


def _bad_request(text):
    import httpx

    response = httpx.Response(400, request=httpx.Request("POST", "https://api.anthropic.com/v1/messages"))
    return anthropic.BadRequestError(text, response=response, body={"error": {"type": "invalid_request_error", "message": text}})


def test_anthropic_asks_in_words_where_a_model_takes_no_forced_tool(anthropic_fake):
    """Opus 5.5 and others refuse a forced tool_choice with a 400: the last turn asks for the finish tool in words."""
    refused = 'tool_choice: type "tool" and "any" are not supported for this model.'
    anthropic_fake.replies = [
        an_reply(calls=[("t1", "price_history", {"ticker": "ACME"})]),
        _bad_request(refused),
        an_reply(calls=[("t2", "submit", {"decision": "keep", "reason": "ok"})]),
    ]
    run = llm.run_tools("Vet ACME.", tools=TOOLS, finish="submit", max_turns=2)
    assert run.answer == {"decision": "keep", "reason": "ok"} and run.stopped is None and run.turns == 2
    _, forced, asked = anthropic_fake.requests
    assert forced["tool_choice"] == {"type": "tool", "name": "submit"}
    assert isinstance(asked["tool_choice"], anthropic.NotGiven)
    last = asked["messages"][-1]["content"]
    assert last[0]["type"] == "tool_result" and last[-1] == {
        "type": "text", "text": "This is the last turn. Call only the submit tool now, with your best answer from what "
                                "you have: no other tool will be run."}

    # On the first turn the prompt is a string: it is kept, with the request after it.
    anthropic_fake.requests.clear()
    anthropic_fake.replies = [_bad_request(refused), an_reply(text="It is fine.", stop="end_turn")]
    run = llm.run_tools("Vet ACME.", tools=TOOLS, finish="submit", max_turns=1)
    assert run.answer is None and run.stopped.startswith("the model answered in text instead of calling submit")
    assert anthropic_fake.requests[1]["messages"][-1]["content"][0] == {"type": "text", "text": "Vet ACME."}

    # Any other 400, or one on a turn that forced nothing, is an error as before.
    anthropic_fake.replies = [_bad_request("messages: too long")]
    with pytest.raises(llm.LLMError, match="too long"):
        llm.run_tools("Vet ACME.", tools=TOOLS, finish="submit", max_turns=1)


def test_openai_asks_in_words_where_a_model_takes_no_forced_tool(openai_fake):
    import httpx

    def refusal(text):
        response = httpx.Response(400, request=httpx.Request("POST", "http://llm.internal/v1/chat/completions"))
        return openai.BadRequestError(text, response=response, body={"message": text})

    refused = refusal("This model does not support forced tool use. Use automatic tool choice.")  # as OpenRouter says it
    openai_fake.replies = [refused, oa_reply(calls=[("b", "submit", '{"decision": "drop", "reason": "r"}')])]
    run = llm.run_tools("Vet.", tools=TOOLS, finish="submit", max_turns=1)
    assert run.answer == {"decision": "drop", "reason": "r"}
    forced, asked = openai_fake.requests
    assert "tool_choice" in forced and "tool_choice" not in asked
    assert asked["messages"][-1]["content"].startswith("This is the last turn. Call only the submit tool now")
    openai_fake.replies = [refusal("max_tokens is too large")]
    with pytest.raises(llm.LLMError, match="too large"):
        llm.run_tools("Vet.", tools=TOOLS, finish="submit", max_turns=1)


def test_a_long_conversation_is_read_from_the_cache(openai_fake, clean_env, anthropic_fake):
    """Each turn sends all that was said before: marked for the cache where Claude needs it said, and only in what is sent."""
    turns = [oa_reply(calls=[("a", "price_history", '{"ticker": "ACME"}')]), oa_reply("done", finish="stop")]
    openai_fake.replies = list(turns)
    llm.run_tools("Vet.", tools=TOOLS)
    assert "cache_control" not in str(openai_fake.requests)
    clean_env.setattr(llm, "resolve_endpoint", lambda: llm.Endpoint("openrouter", "anthropic/claude-x", api_key="k", base_url="http://x"))
    openai_fake.replies, openai_fake.requests[:] = list(turns), []
    llm.run_tools("Vet.", tools=TOOLS)
    first, second = openai_fake.requests
    assert first["messages"][-1]["content"][0]["cache_control"] == second["messages"][-1]["content"][0]["cache_control"] == {"type": "ephemeral"}
    assert second["messages"][0]["content"] == "Vet."
    clean_env.setattr(llm, "resolve_endpoint", lambda: llm.Endpoint("anthropic", "claude", api_key="k"))
    anthropic_fake.replies = [an_reply("done", stop="end_turn")]
    llm.run_tools("Vet.", tools=TOOLS)
    assert anthropic_fake.requests[0]["cache_control"] == {"type": "ephemeral"}


def test_anthropic_loop_is_a_plain_call_and_forces_finish_last(anthropic_fake):
    anthropic_fake.replies = [
        an_reply(text="Looking.", calls=[("t1", "price_history", {"ticker": "ACME"})], usage=(100, 20), cache=(5, 7)),
        an_reply(calls=[("t2", "base_rate", {"sector": "nope"})], usage=(150, 30)),
        an_reply(calls=[("t3", "submit", {"decision": "keep", "reason": "ok"})], usage=(200, 40)),
    ]
    run = llm.run_tools("Vet ACME.", tools=TOOLS, finish="submit", max_turns=3, max_tokens=900, system="Be brief.")
    assert run.answer == {"decision": "keep", "reason": "ok"} and run.turns == 3 and run.stopped is None
    assert [c[3] for c in run.calls] == [True, False, True]
    assert run.calls[1][2] == "KeyError: 'nope'"
    assert run.usage == {"input_tokens": 462, "output_tokens": 90, "cost": None}

    first, second, third = anthropic_fake.requests
    assert first["model"] == llm.ANTHROPIC_DEFAULT and first["max_tokens"] == 900 and first["system"] == "Be brief."
    # As complete() calls it: no thinking, effort, betas or fallbacks from the agent's settings.
    for r in (first, second, third):
        assert not {"thinking", "output_config", "betas", "fallbacks"} & set(r)
    assert isinstance(first["tool_choice"], anthropic.NotGiven) and isinstance(second["tool_choice"], anthropic.NotGiven)
    assert third["tool_choice"] == {"type": "tool", "name": "submit"}
    assert first["tools"][1] == {"name": "base_rate", "description": "The base rate of a sector.", "input_schema": {
        "type": "object", "properties": {"sector": {"enum": ["tech", "retail"], "type": "string"}}, "required": ["sector"]}}
    assert first["messages"] == [{"role": "user", "content": "Vet ACME."}]
    assert second["messages"][1]["content"][1]["type"] == "tool_use"
    assert second["messages"][2] == {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "t1", "content": "[101.2, 99.8, 97.5]", "is_error": False}]}
    assert third["messages"][4] == {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "t2", "content": "KeyError: 'nope'", "is_error": True}]}


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
def test_every_turn_calls_the_model_it_is_given(request, provider):
    """#455: model= picks the model on the configured provider, for every turn of the run."""
    fake = request.getfixturevalue(f"{provider}_fake")
    reply = oa_reply if provider == "openai" else an_reply
    fake.replies = [reply(calls=[("a", "base_rate", {"sector": "tech"} if provider == "anthropic"
                                  else '{"sector": "tech"}')]),
                    reply(text="0.12", **({"finish": "stop"} if provider == "openai" else {"stop": "end_turn"}))]
    model = "deepseek/deepseek-v4-flash" if provider == "openai" else "claude-haiku-5-5"
    run = llm.run_tools("Rate?", tools=TOOLS, model=model)
    assert run.answer == "0.12" and [r["model"] for r in fake.requests] == [model, model]
    # Without it, the default is as before.
    fake.replies = [reply(text="0.12", **({"finish": "stop"} if provider == "openai" else {"stop": "end_turn"}))]
    llm.run_tools("Rate?", tools=TOOLS)
    assert fake.requests[-1]["model"] == ("some/model" if provider == "openai" else llm.ANTHROPIC_DEFAULT)


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
def test_each_stopped_reason_returns_what_was_done(request, provider):
    fake = request.getfixturevalue(f"{provider}_fake")
    if provider == "openai":
        call = lambda i, name, args: oa_reply(calls=[(i, name, json.dumps(args))])  # noqa: E731
        text = lambda t: oa_reply(text=t, finish="stop")  # noqa: E731
        cut = oa_reply(text="half", finish="length")
        declined = oa_reply(text=None, finish="content_filter")
    else:
        call = lambda i, name, args: an_reply(calls=[(i, name, args)])  # noqa: E731
        text = lambda t: an_reply(text=t, stop="end_turn")  # noqa: E731
        cut = an_reply(text="half", stop="max_tokens")
        declined = an_reply(stop="refusal")

    # Out of turns, without a finish tool to force.
    fake.replies = [call("a", "base_rate", {"sector": "tech"}), call("b", "base_rate", {"sector": "tech"})]
    run = llm.run_tools("q", tools=TOOLS, max_turns=2)
    assert run.answer is None and run.stopped == "no answer after max_turns=2 turns" and run.turns == 2
    assert len(run.calls) == 2 and run.usage["input_tokens"] == 20

    # Text where the finish call was due.
    fake.replies = [call("a", "base_rate", {"sector": "tech"}), text("Keep it.")]
    run = llm.run_tools("q", tools=TOOLS, finish="submit")
    assert run.answer is None and run.stopped == "the model answered in text instead of calling submit: Keep it."
    assert run.calls == [("base_rate", {"sector": "tech"}, "0.12", True)] and run.turns == 2

    # The forced finish call itself fails on the last turn: out of turns.
    fake.replies = [call("a", "submit", {"decision": "maybe"})]
    run = llm.run_tools("q", tools=TOOLS, finish="submit", max_turns=1)
    assert run.answer is None and run.stopped == "no answer after max_turns=1 turns"
    assert run.calls[0][3] is False and "reason" in run.calls[0][2]

    fake.replies = [cut]
    run = llm.run_tools("q", tools=TOOLS, max_tokens=50)
    assert run.answer is None and run.stopped == "the reply was cut off at max_tokens=50"

    fake.replies = [declined]
    assert llm.run_tools("q", tools=TOOLS).stopped == "the model declined this request"

    fake.replies = [text("")]
    assert llm.run_tools("q", tools=TOOLS).stopped == "the model returned no text"


def test_the_error_cap_counts_errors_in_a_row(openai_fake):
    def flaky(n: int) -> int:
        """Fails on odd numbers."""
        if n % 2:
            raise RuntimeError(f"odd {n}")
        return n

    def calls(*ns):
        return [oa_reply(calls=[(f"c{n}", "flaky", json.dumps({"n": n}))]) for n in ns]

    # Two errors, a success (the count starts again), then three in a row.
    openai_fake.replies = calls(1, 3, 2, 5, 7, 9)
    run = llm.run_tools("q", tools={"flaky": flaky})
    assert run.stopped == "3 tool errors in a row (max_tool_errors=3)" and run.turns == 6 and run.answer is None
    assert [c[3] for c in run.calls] == [False, False, True, False, False, False]
    assert openai_fake.requests[1]["messages"][-1] == {"role": "tool", "tool_call_id": "c1", "content": "ERROR: RuntimeError: odd 1"}

    # The cap is a keyword argument; unknown tools and arguments that are not JSON count as errors too.
    openai_fake.replies = [oa_reply(calls=[("x", "nope", "{}"), ("y", "flaky", "{not json")])]
    run = llm.run_tools("q", tools={"flaky": flaky}, max_tool_errors=2)
    assert run.stopped == "2 tool errors in a row (max_tool_errors=2)" and run.turns == 1
    assert run.calls[0] == ("nope", {}, "there is no tool 'nope'", False)
    assert run.calls[1][1] is None and run.calls[1][2].startswith("the arguments were not valid JSON")


def test_a_long_result_is_cut_with_a_note_and_json_at_whole_items(openai_fake):
    rows = [{"day": i, "close": 100 + i, "note": "x" * 50} for i in range(500)]

    def history() -> list:
        """All rows."""
        return rows

    def log() -> str:
        """A long log."""
        return "line\n" * 5000

    openai_fake.replies = [oa_reply(calls=[("a", "history", "{}"), ("b", "log", "{}")]), oa_reply(text="done", finish="stop")]
    run = llm.run_tools("q", tools={"history": history, "log": log})
    sent = {m["tool_call_id"]: m["content"] for m in openai_fake.requests[1]["messages"] if m["role"] == "tool"}
    for text in sent.values():
        assert len(text) <= 8000 and text.endswith("characters: ask for less)")
    body, note = sent["a"].rsplit("\n(", 1)
    kept = json.loads(body)  # still JSON: whole rows, the first ones
    assert 0 < len(kept) < len(rows) and kept == rows[: len(kept)]
    assert note.startswith(f"cut to fit 8,000 of {len(json.dumps(rows)):,} characters")
    assert sent["b"].startswith("line\nline\n")
    assert len(run.calls[0][2]) == llm.PREVIEW_CHARS  # the preview kept in calls is shorter still

    # The limit is a keyword argument, and a list holding one huge item is cut inside it.
    openai_fake.replies = [oa_reply(calls=[("a", "big", "{}")]), oa_reply(text="done", finish="stop")]
    llm.run_tools("q", tools={"big": lambda: {"rows": [{"text": "y" * 5000}], "n": 1}}, max_result_chars=1000)
    text = openai_fake.requests[-1]["messages"][-1]["content"]
    assert len(text) <= 1000
    cut = json.loads(text.rsplit("\n(", 1)[0])
    assert cut["rows"][0]["text"].startswith("yyy") and cut["rows"][0]["text"].endswith("…")


def test_non_string_results_go_through_json_with_default_str(openai_fake):
    import datetime

    openai_fake.replies = [oa_reply(calls=[("a", "when", "{}")]), oa_reply(text="ok", finish="stop")]
    run = llm.run_tools("q", tools={"when": lambda: {"at": datetime.date(2026, 1, 2)}})
    assert run.calls[0][2] == '{"at": "2026-01-02"}'


class Window(pydantic.BaseModel):
    start: str
    days: int = 30


@dataclasses.dataclass
class Filter:
    sector: Literal["tech", "retail"]
    min_close: Optional[float] = None
    tags: list[str] = dataclasses.field(default_factory=list)


def lookup(ticker: str, n: int, ratio: float, live: bool, rows: list, extra: dict, kind: Literal["a", "b"],
           maybe: Optional[int] = None, names: list[str] | None = None, window: Window | None = None,
           where: Filter | None = None, anything=None) -> dict:
    """Look a ticker up.

    Second paragraph, not in the description."""
    return {"window": type(window).__name__, "days": window.days if window else None,
            "where": type(where).__name__, "sector": where.sector if where else None}


def test_schemas_are_built_from_signatures(openai_fake):
    tool = llm._tool("lookup", lookup)
    assert tool.description == "Look a ticker up."
    schema = tool.input_schema
    assert schema["required"] == ["ticker", "n", "ratio", "live", "rows", "extra", "kind"]
    props = schema["properties"]
    assert props["ticker"] == {"type": "string"} and props["n"] == {"type": "integer"}
    assert props["ratio"] == {"type": "number"} and props["live"] == {"type": "boolean"}
    assert props["rows"] == {"type": "array"} and props["extra"] == {"type": "object"}
    assert props["kind"] == {"enum": ["a", "b"], "type": "string"}
    assert props["maybe"] == {"anyOf": [{"type": "integer"}, {"type": "null"}]}
    assert props["names"] == {"anyOf": [{"type": "array", "items": {"type": "string"}}, {"type": "null"}]}
    assert props["window"]["anyOf"][0] == Window.model_json_schema()
    assert props["where"]["anyOf"][0] == {"type": "object", "required": ["sector"], "properties": {
        "sector": {"enum": ["tech", "retail"], "type": "string"},
        "min_close": {"anyOf": [{"type": "number"}, {"type": "null"}]},
        "tags": {"type": "array", "items": {"type": "string"}},
    }}
    assert props["anything"] == {}

    # A string annotation (from __future__ import annotations) reads the same; no docstring: the name.
    def plain(n: "int"):
        return n

    assert llm._tool("plain", plain).input_schema["properties"] == {"n": {"type": "integer"}}
    assert llm._tool("plain", plain).description == "plain"

    # A pydantic model or a dataclass argument reaches the function as one.
    args = {"ticker": "A", "n": 1, "ratio": 1.0, "live": True, "rows": [], "extra": {}, "kind": "a",
            "window": {"start": "2026-01-01", "days": 7}, "where": {"sector": "tech"}}
    openai_fake.replies = [oa_reply(calls=[("a", "lookup", json.dumps(args))]), oa_reply(text="ok", finish="stop")]
    run = llm.run_tools("q", tools={"lookup": lookup})
    assert json.loads(run.calls[0][2]) == {"window": "Window", "days": 7, "where": "Filter", "sector": "tech"}


def test_an_explicit_schema_is_sent_as_given(openai_fake):
    schema = {"type": "object", "properties": {"q": {"type": "string", "minLength": 1}}, "required": ["q"]}
    seen = []
    openai_fake.replies = [oa_reply(calls=[("a", "search", '{"q": "acme"}')]), oa_reply(text="ok", finish="stop")]
    llm.run_tools("q", tools={"search": {"function": lambda **kw: seen.append(kw) or "hit",
                                         "description": "Search the notes.", "input_schema": schema}})
    assert openai_fake.requests[0]["tools"] == [
        {"type": "function", "function": {"name": "search", "description": "Search the notes.", "parameters": schema}}]
    assert seen == [{"q": "acme"}]


def test_an_unmappable_annotation_fails_before_any_call(openai_fake):
    def bad(ticker: str, when: set[int]):
        """Takes a set."""

    with pytest.raises(TypeError, match=r"tool 'bad', parameter 'when': cannot turn the annotation set\[int\]"):
        llm.run_tools("q", tools={"ok": price_history, "bad": bad})

    @dataclasses.dataclass
    class Holder:
        at: complex

    def nested(h: Holder):
        """Takes a dataclass with a complex in it."""

    with pytest.raises(TypeError, match="tool 'nested', parameter 'h', field 'at'"):
        llm.run_tools("q", tools={"nested": nested})
    with pytest.raises(ValueError, match="finish='submit' is not one of the tools"):
        llm.run_tools("q", tools={"ok": price_history}, finish="submit")
    assert openai_fake.requests == []


def test_a_model_id_the_provider_does_not_know_raises_with_the_status(anthropic_fake):
    import httpx2

    response = httpx2.Response(404, request=httpx2.Request("POST", "https://api.anthropic.com/v1/messages"))
    message = "model: claude-no-such-model"
    anthropic_fake.replies = [anthropic.NotFoundError(message, response=response,
                                                      body={"error": {"type": "not_found_error", "message": message}})]
    with pytest.raises(llm.LLMError) as info:
        llm.run_tools("q", tools=TOOLS, model="claude-no-such-model")
    assert str(info.value) == "Anthropic API error 404: model: claude-no-such-model (not found: check the model id)"


def test_errors_complete_raises_for_still_raise_with_the_run_so_far(openai_fake, clean_env):
    openai_fake.replies = [
        oa_reply(calls=[("a", "base_rate", '{"sector": "tech"}')], usage=(7, 3)),
        openai.APITimeoutError(request=None),
    ]
    with pytest.raises(llm.LLMError, match="did not answer within 5s") as info:
        llm.run_tools("q", tools=TOOLS, timeout=5)
    assert openai_fake.requests[0]["timeout"] == 5
    assert info.value.run.calls == [("base_rate", {"sector": "tech"}, "0.12", True)]
    assert info.value.run.usage["input_tokens"] == 7

    clean_env.delenv("EXUVIA_PROVIDER")
    clean_env.delenv("OPENAI_API_KEY")
    with pytest.raises(llm.LLMError, match="no model is configured"):
        llm.run_tools("q", tools=TOOLS)



@pytest.mark.parametrize("provider", ["openai", "anthropic"])
def test_run_tools_takes_a_model(request, provider):
    fake = request.getfixturevalue(f"{provider}_fake")
    reply = oa_reply("done", finish="stop") if provider == "openai" else an_reply("done", stop="end_turn")
    fake.replies = [reply, reply]
    assert llm.run_tools("Go.", tools=TOOLS).answer == "done"
    assert llm.run_tools("Go.", tools=TOOLS, model="vendor/other-model").answer == "done"
    default = "some/model" if provider == "openai" else llm.ANTHROPIC_DEFAULT
    assert [r["model"] for r in fake.requests] == [default, "vendor/other-model"]


# -- cost, citations, parallel calls, the cap --------------------------------------
@pytest.fixture
def meter(monkeypatch):
    """A meter of its own: outside a run they share the process's."""
    m = llm._Meter()
    monkeypatch.setattr(llm, "_repl_meter", m)
    return m


def priced(reply, **usage):
    """The reply with OpenRouter's own usage fields."""
    data = reply.model_dump()
    data["usage"] |= usage
    return ChatCompletion.model_validate(data)


def cited(reply, *pages):
    data = reply.model_dump()
    data["choices"][0]["message"]["annotations"] = [
        {"type": "url_citation", "url_citation": {"url": u, "title": t, "content": c, "start_index": 0, "end_index": 1}}
        for u, t, c in pages
    ]
    return ChatCompletion.model_validate(data)


@pytest.mark.parametrize("fields, cost", [
    ({"cost": 0, "is_byok": True, "cost_details": {"upstream_inference_cost": 0.02}}, 0.02),
    ({"cost": 0.001, "is_byok": True, "cost_details": {"upstream_inference_cost": 0.02}}, 0.021),
    # Without a key of the account's own the upstream's price is already in the cost.
    ({"cost": 0.02, "is_byok": False, "cost_details": {"upstream_inference_cost": 0.02}}, 0.02),
    ({"cost": 0.02, "is_byok": True, "cost_details": {"upstream_inference_cost": None}}, 0.02),
    ({"cost": 0.02, "is_byok": True}, 0.02),
    ({}, None),
])
def test_a_call_paid_with_the_accounts_own_provider_key_costs_what_the_provider_charges(openai_fake, meter, fields, cost):
    openai_fake.replies = [priced(oa_reply("ok", finish="stop"), **fields), priced(oa_reply("ok", finish="stop"), **fields)]
    assert llm.run_tools("q", tools=TOOLS).usage["cost"] == pytest.approx(cost)
    assert llm.complete("q").usage == {"input_tokens": 10, "output_tokens": 5, "cost": pytest.approx(cost)}
    assert llm.spent() == {"calls": 2, "input_tokens": 20, "output_tokens": 10, "cost": pytest.approx(cost and cost * 2)}


def test_the_pages_a_model_cites_come_back_with_its_answer(openai_fake, meter):
    a, b = ("https://a.example/1", "A", "first"), ("https://b.example", "B", "")
    openai_fake.replies = [
        cited(oa_reply("Yes.", finish="stop"), a, b, ("https://a.example/1", "A", "second")),
        cited(oa_reply(calls=[("c", "base_rate", '{"sector": "tech"}')]), a),
        cited(oa_reply("Yes.", finish="stop"), a, b),
    ]
    answer = llm.complete("Is it?")
    assert answer == "Yes." and isinstance(answer, str)
    assert answer.citations == [
        {"url": "https://a.example/1", "title": "A", "excerpt": "first\nsecond"}, {"url": "https://b.example", "title": "B", "excerpt": ""},
    ]
    run = llm.run_tools("Is it?", tools=TOOLS)
    assert [c["url"] for c in run.citations] == ["https://a.example/1", "https://b.example"]


def test_claudes_web_citations_come_back_too(anthropic_fake, meter):
    reply = an_reply("Shannon was born in 1916.", stop="end_turn")
    reply.content[0].citations = [type("C", (), {"url": "https://w.example", "title": "W", "cited_text": "born 1916"})()]
    anthropic_fake.replies = [reply]
    assert llm.complete("When?").citations == [{"url": "https://w.example", "title": "W", "excerpt": "born 1916"}]


def test_an_answer_is_stored_like_any_text():
    import copy as copies
    import pickle

    import pandas as pd
    import pyarrow as pa

    answer = llm.Answer("héllo", [{"url": "u", "title": "", "excerpt": ""}], {"cost": 1})
    assert json.dumps({"a": answer}) == json.dumps({"a": "héllo"}) and type(str(answer)) is str
    table = pa.Table.from_pandas(pd.DataFrame({"a": [answer, "b"]}))
    assert table["a"].to_pylist() == ["héllo", "b"] and pa.types.is_string(pa.array([answer]).type)
    for same in (pickle.loads(pickle.dumps(answer)), copies.deepcopy(answer)):
        assert same == answer and same.citations == answer.citations and same.usage == {"cost": 1}


def test_calls_of_one_turn_run_at_once_when_asked_and_stay_in_order(openai_fake, meter):
    import threading

    together = threading.Barrier(3, timeout=20)  # broken, so an error, unless three calls are in it at once
    done = []

    def look(n: int) -> int:
        together.wait()
        done.append(n)
        return n

    openai_fake.replies = [
        oa_reply(calls=[*((str(i), "look", json.dumps({"n": i})) for i in range(3)), ("f", "submit", '{"decision": "keep", "reason": "r"}'),
                        ("late", "look", '{"n": 9}')]),
    ]
    run = llm.run_tools("q", tools={"look": look, "submit": submit}, finish="submit", parallel=3)
    assert run.answer == {"decision": "keep", "reason": "r"}
    assert [(c[0], c[2], c[3]) for c in run.calls] == [("look", "0", True), ("look", "1", True), ("look", "2", True), ("submit", "null", True)]
    assert sorted(done) == [0, 1, 2]  # nothing after the finish call was started


def test_parallel_calls_count_errors_and_answer_the_model_in_order(openai_fake, meter):
    def odd(n: int) -> int:
        if n % 2 == 0:
            raise ValueError(f"no {n}")
        return n

    turn = oa_reply(calls=[(str(i), "odd", json.dumps({"n": i})) for i in range(4)])
    openai_fake.replies = [turn, oa_reply("done", finish="stop")]
    run = llm.run_tools("q", tools={"odd": odd}, parallel=8, max_tool_errors=2)  # never two in a row
    assert run.answer == "done" and [c[3] for c in run.calls] == [False, True, False, True]
    sent = [(m["tool_call_id"], m["content"]) for m in openai_fake.requests[1]["messages"] if m["role"] == "tool"]
    assert sent == [("0", "ERROR: ValueError: no 0"), ("1", "1"), ("2", "ERROR: ValueError: no 2"), ("3", "3")]
    openai_fake.replies = [turn]
    assert llm.run_tools("q", tools={"odd": odd}, parallel=8, max_tool_errors=1).stopped == "1 tool errors in a row (max_tool_errors=1)"
    for bad in (0, True, 1.5):
        with pytest.raises(ValueError, match="parallel"):
            llm.run_tools("q", tools={"odd": odd}, parallel=bad)


def test_a_cap_stops_the_next_call_and_keeps_what_was_done(openai_fake, meter):
    llm.limit(cost=0.05)
    call = oa_reply(calls=[("a", "base_rate", '{"sector": "tech"}')], cost=0.03)
    openai_fake.replies = [call, call, call]
    with pytest.raises(llm.LimitReached, match=r"spent \$0.06 .* allows \$0.05") as e:
        llm.run_tools("q", tools=TOOLS)
    assert len(openai_fake.requests) == 2 and len(e.value.run.calls) == 2 and e.value.run.usage["cost"] == pytest.approx(0.06)
    with pytest.raises(llm.LimitReached):
        llm.complete("q")
    llm.limit(tokens=40)
    openai_fake.replies = [oa_reply("ok", finish="stop")]
    assert llm.complete("q") == "ok"  # 30 tokens so far
    with pytest.raises(llm.LimitReached, match="45 tokens"):
        llm.complete("q")
    llm.limit()
    openai_fake.replies = [oa_reply("ok", finish="stop")]
    assert llm.complete("q") == "ok"
    for bad in ({"cost": 0}, {"tokens": -1}, {"cost": "2"}, {"tokens": True}):
        with pytest.raises(ValueError, match="above zero"):
            llm.limit(**bad)


def test_a_cost_cap_is_refused_where_no_cost_is_said(request, meter, openai_fake):
    llm.limit(cost=1)
    openai_fake.replies = [oa_reply("ok", finish="stop")]
    assert llm.complete("q") == "ok"  # nothing said yet: the first reply shows it
    with pytest.raises(llm.LLMError, match=r"doesn't say what a call costs.*tokens=") as e:
        llm.complete("q")
    assert not isinstance(e.value, llm.LimitReached)


def test_a_cost_cap_is_refused_on_anthropic_before_any_call(anthropic_fake, meter):
    llm.limit(cost=1)
    with pytest.raises(llm.LLMError, match="Anthropic's API doesn't say"):
        llm.complete("q")
    assert not anthropic_fake.requests
