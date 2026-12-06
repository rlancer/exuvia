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
