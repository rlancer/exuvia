"""LLM providers for the agent, and ``complete()`` and ``run_tools()`` for node code.

The agent loop is provider-neutral; each provider owns its wire format and
its own message history shape. Two implementations:

* ``AnthropicProvider`` — Claude via the Anthropic SDK (default when
  ``ANTHROPIC_API_KEY`` is set).
* ``OpenAICompatProvider`` — any OpenAI-compatible chat-completions endpoint:
  OpenRouter (DeepSeek, Qwen, Llama, …), the Portkey AI gateway, DeepSeek's
  own API, vLLM, Ollama, Azure OpenAI, a gateway at work.

Selection (``resolve_provider``):
    EXUVIA_PROVIDER   anthropic | openrouter | portkey | openai   (auto-detected if unset)
    EXUVIA_MODEL      model id (provider default if unset; portkey and openai need one)
    EXUVIA_BASE_URL   OpenAI-compatible base URL (openai provider; overrides the
                      openrouter and portkey defaults)
    keys             ANTHROPIC_API_KEY · OPENROUTER_API_KEY (or OPEN_ROUTER_KEY) ·
                     PORTKEY_API_KEY · OPENAI_API_KEY
    portkey extras   PORTKEY_BASE_URL (a self-hosted gateway) · PORTKEY_CONFIG ·
                     PORTKEY_PROVIDER · PORTKEY_VIRTUAL_KEY, sent as x-portkey-* headers
    portkey metadata who asked, per call (``portkey_metadata``): PORTKEY_USER_ID
                     (uid | email | name) · PORTKEY_SERVICE_USER · PORTKEY_METADATA

Node code calls a model with ``complete()`` and ``run_tools()``, and caps what
a run spends on them with ``limit()``; ``model=``
picks the model for one call, on whichever endpoint the node has. A node does
not get the settings above (pool.py): its endpoint is its own key, set as a
project, group or hub variable (``ANTHROPIC_API_KEY``, ``OPENROUTER_API_KEY``),
or else the one the host gives every node:
    EXUVIA_NODE_LLM_BASE_URL   an OpenAI-compatible base URL that needs no key
                               (a gateway that adds its own); the server passes
                               it to node processes as it is
    EXUVIA_NODE_LLM_MODEL      the model a call without ``model=`` gets there

Every provider's ``turn`` yields UI events (``thinking`` / ``text`` /
``tool_start`` / ``error``) and ends with exactly one
``{"type": "turn_end", "status": ..., "calls": [...]}`` where status is
``tool_use`` (run the calls), ``end`` (done), ``retry`` (loop again; the
provider already appended a corrective note), or ``fatal`` (stop).
"""

from __future__ import annotations

import json
import os
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from typing import Any, AsyncIterator, Iterator, Protocol

ANTHROPIC_DEFAULT = "claude-opus-5-5"
OPENROUTER_DEFAULT = "deepseek/deepseek-v4-pro"
OPENROUTER_URL = "https://openrouter.ai/api/v1"
PORTKEY_URL = "https://api.portkey.ai/v1"


@dataclass
class ToolCall:
    id: str
    name: str
    args: dict[str, Any] | None
    parse_error: str | None = None


@dataclass
class Turn:
    status: str
    calls: list[ToolCall] = field(default_factory=list)
    usage: dict[str, Any] | None = None


# Optional delimiter separating the static prompt prefix from dynamic per-project
# context (Agent.instructions). Providers place a prompt-cache breakpoint on the
# static prefix so editing docs, installing packages, or changing parameters never
# invalidates the cached system instructions or tool schemas.
DYNAMIC_SYSTEM_SPLIT = "\n<!-- exuvia:dynamic -->\n"


def _split_system(system: str) -> tuple[str, str]:
    """Split ``system`` into (static_prefix, dynamic_suffix)."""
    static, sep, dynamic = system.partition(DYNAMIC_SYSTEM_SPLIT)
    return (static, dynamic) if sep else (system, "")


def _anthropic_usage(u: Any) -> dict[str, Any] | None:
    if u is None:
        return None
    cache_read = int(getattr(u, "cache_read_input_tokens", None) or 0)
    cache_write = int(getattr(u, "cache_creation_input_tokens", None) or 0)
    inp = int(getattr(u, "input_tokens", None) or 0) + cache_read + cache_write
    out = int(getattr(u, "output_tokens", None) or 0)
    return {"input_tokens": inp, "output_tokens": out, "cache_read_tokens": cache_read, "cache_write_tokens": cache_write}


def _openai_cost(u: Any) -> float | None:
    """What an OpenRouter reply says the call cost, in dollars; None when the
    endpoint doesn't say. With the account's own provider key (``is_byok``)
    ``cost`` is only OpenRouter's fee, and what that provider charges is in
    ``cost_details.upstream_inference_cost``: the call cost both. Without one,
    ``cost`` already covers the upstream's."""
    def read(o: Any, name: str) -> Any:
        return o.get(name) if isinstance(o, dict) else getattr(o, name, None)

    cost = read(u, "cost")
    if isinstance(cost, bool) or not isinstance(cost, (int, float)):
        return None
    if read(u, "is_byok"):
        upstream = read(read(u, "cost_details"), "upstream_inference_cost")
        if isinstance(upstream, (int, float)):
            cost += upstream
    return cost


def _openai_usage(u: Any) -> dict[str, Any] | None:
    if u is None:
        return None
    inp = int(getattr(u, "prompt_tokens", None) or 0)
    out = int(getattr(u, "completion_tokens", None) or 0)
    details = getattr(u, "prompt_tokens_details", None)
    if details is None and isinstance(u, dict):
        details = u.get("prompt_tokens_details")
    cache_read = int(getattr(details, "cached_tokens", None) or (details.get("cached_tokens") if isinstance(details, dict) else 0) or 0)
    cache_write = int(getattr(details, "cache_write_tokens", None) or (details.get("cache_write_tokens") if isinstance(details, dict) else 0) or 0)
    res: dict[str, Any] = {
        "input_tokens": inp,
        "output_tokens": out,
        "cache_read_tokens": cache_read,
        "cache_write_tokens": cache_write,
    }
    cost = _openai_cost(u)
    if cost is not None:
        res["cost"] = cost
    return res


ToolOutcome = tuple[Any, ...]  # (id, text, is_error) or (id, text, is_error, images)


class Provider(Protocol):
    name: str
    model: str

    @property
    def label(self) -> str: ...
    def add_user(self, history: list[Any], text: str) -> None: ...
    # Each result is (call id, text, is error), and optionally a fourth item:
    # pictures the tool took, as [{"type": "image/png", "data": base64}]
    # (screenshot_view). A provider that can't show them says so in the text.
    def add_tool_results(self, history: list[Any], results: list[ToolOutcome]) -> None: ...
    def turn(self, system: str, tools: list[dict[str, Any]], history: list[Any]) -> AsyncIterator[dict[str, Any]]: ...


# -- Anthropic -----------------------------------------------------------------
class AnthropicProvider:
    name = "anthropic"
    FALLBACK_BETA = "server-side-fallback-2026-07-01"
    # Context management on the server (#389, #388); the history sent stays
    # append-only, which keeps the prompt cache and the model's kept thinking.
    COMPACT_BETA = "compact-2026-01-12"
    CONTEXT_BETA = "context-management-2025-06-27"
    # Once a request's input reaches this many tokens, the API summarizes the
    # conversation so far into a ``compaction`` block at the head of its
    # answer; what came before that block is not read again. The API's own
    # default (it takes no less than 50,000): a sixth of the 1M window of the
    # current models, claude-opus-5-5 among them, so a history with a few
    # large tool results on top never comes near it, and small enough that
    # what every round re-reads stays cheap.
    COMPACT_TOKENS = 150_000
    # The API's default summary can come back empty when tools are defined
    # (the model calls a tool instead of writing it), so say what to write.
    COMPACT_INSTRUCTIONS = (
        "Write a summary of the conversation so far, between a user and an AI agent working on an exuvia data "
        "project (nodes, views, documents, runs) through tools. The agent continues from your summary alone, so "
        "leave out nothing it needs: what the user asked for and wants, in their words where it matters; what has "
        "been done (files, nodes and views written or changed, runs and their outcomes); facts learned (names, "
        "columns, numbers, errors and their causes, decisions and why); what is in progress and what is still to "
        "do. Be specific and concise. Wrap the summary in <summary></summary> tags. Do not call any tools while "
        "writing it; respond with text only."
    )
    # Sent when a compacting answer stopped at the summary (compacted_silently).
    AFTER_COMPACTION = (
        "(The conversation was summarized just now, and nothing came after the summary. Carry on from it: "
        "answer or do what the latest request in it asks.)"
    )
    # Old screenshot_view pictures are cleared on the server: all but the
    # latest KEEP_PICTURES, once the input passes PICTURES_TOKENS, and only
    # when that takes out at least PICTURES_CLEAR_AT_LEAST tokens (clearing
    # re-writes the cache after the first picture cleared, so not one at a
    # time). ``keep`` counts only the tool uses that may be cleared: the
    # other tools are excluded and never cleared.
    PICTURE_TOOL = "screenshot_view"
    KEEP_PICTURES = 2
    PICTURES_TOKENS = 50_000
    PICTURES_CLEAR_AT_LEAST = 10_000
    context_off = False  # set once a 400 refused the context management (turn)
    thinking_off = False  # set once a 400 refused adaptive thinking or effort (turn)
    # What a ``compaction`` block becomes once context management is off (#453).
    SUMMARY_TEXT = "(Earlier messages of this conversation were replaced by this summary of them.)\n\n{summary}"
    NO_SUMMARY = "(Earlier messages of this conversation were replaced by a summary, which came back empty.)"

    def __init__(self, model: str, effort: str):
        import anthropic

        self.model = model
        self.effort = effort
        self.client = anthropic.AsyncAnthropic()

    @property
    def label(self) -> str:
        return self.model

    def add_user(self, history: list[Any], text: str) -> None:
        history.append({"role": "user", "content": text})

    def add_tool_results(self, history: list[Any], results: list[ToolOutcome]) -> None:
        blocks = []
        for i, t, e, *rest in results:
            images = rest[0] if rest else None
            content: Any = t
            if images:
                content = [{"type": "text", "text": t}, *(
                    {"type": "image", "source": {"type": "base64", "media_type": img["type"], "data": img["data"]}}
                    for img in images
                )]
            blocks.append({"type": "tool_result", "tool_use_id": i, "content": content, "is_error": e})
        history.append({"role": "user", "content": blocks})

    def _request(self, system: str, tools: list[dict[str, Any]], history: list[Any]) -> dict[str, Any]:
        context: dict[str, Any] = {}
        if not self.context_off:
            context = {"context_management": self.context_management(tools),
                       "betas": [self.FALLBACK_BETA, self.COMPACT_BETA, self.CONTEXT_BETA]}
        static_sys, dynamic_sys = _split_system(system)
        sys_blocks: list[dict[str, Any]] = [{"type": "text", "text": static_sys, "cache_control": {"type": "ephemeral"}}]
        if dynamic_sys:
            sys_blocks.append({"type": "text", "text": dynamic_sys})
        wire_tools = [{**t, "eager_input_streaming": True} for t in tools]
        if wire_tools:
            # Pin the tool schema prefix in Anthropic's prompt cache so system
            # edits never invalidate the tool definitions.
            wire_tools[-1] = {**wire_tools[-1], "cache_control": {"type": "ephemeral"}}
        return {
            "model": self.model,
            "max_tokens": 64000,
            "system": sys_blocks,
            # And the conversation so far: each turn of the tool loop resends
            # every earlier tool result, read from the cache rather than paid
            # in full again.
            "cache_control": {"type": "ephemeral"},
            **({} if self.thinking_off else {
                "thinking": {"type": "adaptive", "display": "summarized"},
                "output_config": {"effort": self.effort},
            }),
            "tools": wire_tools,
            "messages": history,
            "betas": [self.FALLBACK_BETA],
            "fallbacks": "default",
            **context,
        }

    @classmethod
    def refuses_context(cls, e: Any) -> bool:
        """A 400 about the context management this provider sends: a model
        without compaction ("does not support the 'compact_20260112' context
        management strategy"), or a gateway refusing the betas. claude-haiku-4-5
        says that only once adaptive thinking and effort are dropped: it
        refuses those first (refuses_thinking; tried, 2026-12-06)."""
        text = str(getattr(e, "message", e)).lower()
        return any(k in text for k in ("context_management", "context management", "compact", "clear_tool_uses",
                                        cls.CONTEXT_BETA))

    @staticmethod
    def refuses_thinking(e: Any) -> bool:
        """A 400 about the adaptive thinking or the effort this provider sends,
        from a model without them. claude-haiku-4-5 says "adaptive thinking is
        not supported on this model", or for effort alone "This model does not
        support the effort parameter." (tried, 2026-12-06)."""
        text = str(getattr(e, "message", e)).lower()
        return any(k in text for k in ("adaptive thinking", "thinking.type", "effort", "output_config"))

    def context_management(self, tools: list[dict[str, Any]]) -> dict[str, Any]:
        """The ``context_management`` of every request: clear old pictures,
        then compact the conversation once it is long."""
        edits: list[dict[str, Any]] = []
        names = [t["name"] for t in tools]
        if self.PICTURE_TOOL in names:
            edits.append({
                "type": "clear_tool_uses_20250919",
                "trigger": {"type": "input_tokens", "value": self.PICTURES_TOKENS},
                "keep": {"type": "tool_uses", "value": self.KEEP_PICTURES},
                "clear_at_least": {"type": "input_tokens", "value": self.PICTURES_CLEAR_AT_LEAST},
                "exclude_tools": [n for n in names if n != self.PICTURE_TOOL],
            })
        edits.append({
            "type": "compact_20260112",
            "trigger": {"type": "input_tokens", "value": self.COMPACT_TOKENS},
            "instructions": self.COMPACT_INSTRUCTIONS,
        })
        return {"edits": edits}

    @classmethod
    def uncompact(cls, history: list[Any]) -> bool:
        """Rewrite ``history`` in place to start from its latest ``compaction``
        block as plain text, for requests without context management (#453),
        and say whether there was one. Without the compaction beta a request
        holding the block may be refused, and the messages before it, which
        the API does not read again once it has the block, would all be read
        again: the history becomes what the model read, a user message
        holding the summary followed by what came after it.

        Thinking blocks from the summarized answer on are dropped: each one is
        bound to what came before it as it was sent, which began at the
        compaction block and does not any more. Rewritten once, the history
        stays append-only from here, so the thinking of later answers is kept."""
        def kind(block: Any) -> Any:
            return block.get("type") if isinstance(block, dict) else getattr(block, "type", None)

        at = next((i for i in range(len(history) - 1, -1, -1) if history[i].get("role") == "assistant"
                   and isinstance(history[i].get("content"), list)
                   and any(kind(b) == "compaction" for b in history[i]["content"])), None)
        if at is None:
            return False
        blocks = history[at]["content"]
        head = max(i for i, b in enumerate(blocks) if kind(b) == "compaction")
        summary = blocks[head].get("content") if isinstance(blocks[head], dict) else getattr(blocks[head], "content", None)
        thought = ("thinking", "redacted_thinking")
        rest: list[Any] = [{"role": "assistant", "content": blocks[head + 1:]}, *history[at + 1:]]
        out: list[Any] = [{"role": "user", "content": [
            {"type": "text", "text": cls.SUMMARY_TEXT.format(summary=summary) if summary else cls.NO_SUMMARY}]}]
        for m in rest:
            if m.get("role") == "assistant" and isinstance(m.get("content"), list):
                content = [b for b in m["content"] if kind(b) not in thought]
                if not content:  # nothing but thinking: an empty message is refused
                    continue
                m = {**m, "content": content}
            out.append(m)
        history[:] = out
        return True

    async def turn(self, system: str, tools: list[dict[str, Any]], history: list[Any]) -> AsyncIterator[dict[str, Any]]:
        import anthropic

        try:
            started = False
            while True:
                if self.context_off:
                    self.uncompact(history)
                try:
                    async with self.client.beta.messages.stream(**self._request(system, tools, history)) as stream:
                        async for event in stream:
                            started = True
                            # A compaction block (the summary, in one delta) is kept in
                            # the history with the rest of the answer; it shows as thinking.
                            if event.type == "content_block_start" and event.content_block.type in ("thinking", "compaction"):
                                yield {"type": "thinking"}
                            elif event.type == "content_block_delta" and event.delta.type == "text_delta":
                                yield {"type": "text", "text": event.delta.text}
                            elif event.type == "content_block_start" and event.content_block.type == "tool_use":
                                yield {"type": "tool_start", "id": event.content_block.id, "name": event.content_block.name}
                        response = await stream.get_final_message()
                    break
                except anthropic.BadRequestError as e:
                    if started:
                        raise
                    if not self.thinking_off and self.refuses_thinking(e):
                        # An older model (claude-haiku-4-5): go on without
                        # adaptive thinking and effort, as it was asked before.
                        self.thinking_off = True
                        print(f"exuvia: {self.model} refused adaptive thinking or effort, so conversations go on "
                              f"without them: {_err_text(e)}", file=sys.stderr)
                    elif not self.context_off and self.refuses_context(e):
                        # A model or gateway that refuses context management
                        # (an older model, a proxy that drops betas): go on without it.
                        self.context_off = True
                        print(f"exuvia: {self.model} refused server-side context management, so conversations go on "
                              f"without compaction or clearing old pictures: {_err_text(e)}", file=sys.stderr)
                    else:
                        raise
        except ValueError as e:  # tool-input JSON the SDK could not parse at all
            history.append({"role": "user", "content": f"(Your last tool call had malformed JSON input: {e}. Please retry.)"})
            yield {"type": "turn_end", "turn": Turn("retry")}
            return
        except anthropic.AuthenticationError:
            for ev in fatal("Anthropic authentication failed — check ANTHROPIC_API_KEY."):
                yield ev
            return
        except anthropic.RateLimitError:
            for ev in fatal("Rate limited by the Anthropic API — try again shortly."):
                yield ev
            return
        except anthropic.APIStatusError as e:
            for ev in fatal(_api_error("Anthropic", e)):
                yield ev
            return
        except anthropic.APIConnectionError:
            for ev in fatal("Could not reach the Anthropic API."):
                yield ev
            return

        usage = _anthropic_usage(getattr(response, "usage", None))
        history.append({"role": "assistant", "content": response.content})
        if response.stop_reason == "refusal":
            yield {"type": "error", "error": "The model declined this request."}
            yield {"type": "turn_end", "turn": Turn("fatal", usage=usage)}
            return
        if response.stop_reason == "pause_turn":
            yield {"type": "turn_end", "turn": Turn("retry", usage=usage)}
            return
        uses = [b for b in response.content if b.type == "tool_use"]
        if response.stop_reason == "max_tokens" and uses:
            self.add_tool_results(history, [
                (b.id, "Output was cut off (max_tokens); input incomplete. Retry with a smaller edit.", True) for b in uses
            ])
            yield {"type": "turn_end", "turn": Turn("retry", usage=usage)}
            return
        calls = [ToolCall(b.id, b.name, b.input if isinstance(b.input, dict) else None) for b in uses]
        if not calls and self.compacted_silently(response.content):
            history.append({"role": "user", "content": self.AFTER_COMPACTION})
            yield {"type": "turn_end", "turn": Turn("retry", usage=usage)}
            return
        yield {"type": "turn_end", "turn": Turn("tool_use" if calls else "end", calls, usage=usage)}

    @staticmethod
    def compacted_silently(content: list[Any]) -> bool:
        """The answer is a summary and nothing to show: no text, no tool call
        after the compaction block. Tried on claude-opus-5-5: when the last
        message asked for an answer, the reply to it after compacting was a
        thinking block alone, so the person would get no answer."""
        kinds = [getattr(b, "type", None) for b in content]
        return "compaction" in kinds and not {"text", "tool_use"} & set(kinds[kinds.index("compaction"):])


# -- OpenAI-compatible (OpenRouter, DeepSeek, vLLM, Ollama, …) ------------------
# Where thinking models stream their reasoning: OpenRouter uses ``reasoning``;
# DeepSeek's own API, vLLM and most other servers use ``reasoning_content``.
# The assistant message keeps it under the same key, so the next request sends
# it back. Thinking models need that across a tool loop: DeepSeek's thinking
# mode expects every earlier ``reasoning_content`` once tools are in play, and
# without it the model loses its plan after each tool result — mistakes pile
# up until it writes its own tool-call template out as plain text.
REASONING_KEYS = ("reasoning", "reasoning_content")


def _wants_anthropic_cache(provider: str, model: str) -> bool:
    """Claude models routed through OpenRouter require explicit ``cache_control``
    breakpoints on system/message blocks; without them every turn pays full
    uncached input price on the entire tool schema + system prompt."""
    low = model.lower()
    return provider == "openrouter" and (low.startswith("anthropic/") or "/claude" in low)


def _with_cache_control(msg: dict[str, Any]) -> dict[str, Any]:
    """Return a shallow copy of ``msg`` with an ephemeral cache breakpoint on its last text part."""
    out = dict(msg)
    content = out.get("content")
    if isinstance(content, str) and content:
        out["content"] = [{"type": "text", "text": content, "cache_control": {"type": "ephemeral"}}]
    elif isinstance(content, list) and content:
        parts = [dict(p) if isinstance(p, dict) else p for p in content]
        if isinstance(parts[-1], dict):
            parts[-1]["cache_control"] = {"type": "ephemeral"}
        out["content"] = parts
    return out


class OpenAICompatProvider:
    # The project the calls are for, a tag on Portkey (call_headers); the agent sets it.
    project: str | None = None
    stream_usage_off = False  # set once a 400 refuses stream_options

    def __init__(self, name: str, model: str, base_url: str, api_key: str, headers: dict[str, str] | None = None):
        AsyncOpenAI = openai_sdk().AsyncOpenAI

        self.name = name
        self.model = model
        self.client = AsyncOpenAI(api_key=api_key, base_url=base_url, default_headers=headers or None)

    def call_options(self) -> dict[str, Any]:
        """This call's own headers, as ``create()`` takes them: who asked, on
        Portkey (#478). Read when each request is made, from the turn's
        context, never kept on the client. Empty when there are none."""
        headers = call_headers(self.name, self.project)
        return {"extra_headers": headers} if headers else {}

    @property
    def label(self) -> str:
        return f"{self.model} · {self.name}"

    def add_user(self, history: list[Any], text: str) -> None:
        history.append({"role": "user", "content": text})

    def add_tool_results(self, history: list[Any], results: list[ToolOutcome]) -> None:
        for call_id, text, is_error, *rest in results:
            if rest and rest[0]:
                # A tool message is text only, and not every model behind an
                # OpenAI-compatible endpoint reads images: say what was left out.
                text += f"\n\n({len(rest[0])} picture(s) not shown: this model is sent text only.)"
            history.append({"role": "tool", "tool_call_id": call_id, "content": ("ERROR: " if is_error else "") + text})

    @staticmethod
    def _tools(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [
            {"type": "function", "function": {"name": t["name"], "description": t["description"], "parameters": t["input_schema"]}}
            for t in tools
        ]

    def _messages(self, system: str, history: list[Any]) -> list[dict[str, Any]]:
        static_sys, dynamic_sys = _split_system(system)
        if _wants_anthropic_cache(self.name, self.model):
            parts: list[dict[str, Any]] = [{"type": "text", "text": static_sys, "cache_control": {"type": "ephemeral"}}]
            if dynamic_sys:
                parts.append({"type": "text", "text": dynamic_sys})
            wire_history = list(history)
            if wire_history and isinstance(wire_history[-1], dict):
                wire_history[-1] = _with_cache_control(wire_history[-1])
            return [{"role": "system", "content": parts}, *wire_history]
        full_sys = f"{static_sys}\n\n{dynamic_sys}" if dynamic_sys else static_sys
        return [{"role": "system", "content": full_sys}, *history]

    async def turn(self, system: str, tools: list[dict[str, Any]], history: list[Any]) -> AsyncIterator[dict[str, Any]]:
        openai = openai_sdk()

        text = ""
        reasoning = ""
        reasoning_key: str | None = None
        acc: dict[int, dict[str, str]] = {}
        finish = None
        thinking_sent = False
        raw_usage: Any = None
        try:
            started = False
            while True:
                opts: dict[str, Any] = {
                    "model": self.model,
                    "messages": self._messages(system, history),
                    "tools": self._tools(tools),
                    "stream": True,
                    **self.call_options(),
                }
                if not self.stream_usage_off:
                    opts["stream_options"] = {"include_usage": True}
                try:
                    stream = await self.client.chat.completions.create(**opts)
                    async for chunk in stream:
                        started = True
                        if getattr(chunk, "usage", None) is not None:
                            raw_usage = chunk.usage
                        if not chunk.choices:
                            continue
                        choice = chunk.choices[0]
                        delta = choice.delta
                        extra = getattr(delta, "model_extra", None) or {}
                        piece = next(((k, v) for k in REASONING_KEYS if isinstance(v := extra.get(k), str) and v), None)
                        if piece:
                            reasoning_key = reasoning_key or piece[0]
                            if piece[0] == reasoning_key:
                                reasoning += piece[1]
                        if piece and not thinking_sent and not text:
                            thinking_sent = True
                            yield {"type": "thinking"}
                        if delta.content:
                            text += delta.content
                            yield {"type": "text", "text": delta.content}
                        for tc in delta.tool_calls or []:
                            slot = acc.setdefault(tc.index, {"id": "", "name": "", "args": ""})
                            if tc.id:
                                slot["id"] = tc.id
                            if tc.function and tc.function.name:
                                if not slot["name"]:
                                    yield {"type": "tool_start", "id": tc.id or f"call_{tc.index}", "name": tc.function.name}
                                slot["name"] += tc.function.name
                            if tc.function and tc.function.arguments:
                                slot["args"] += tc.function.arguments
                        if choice.finish_reason:
                            finish = choice.finish_reason
                    break
                except openai.BadRequestError as e:
                    if not started and not self.stream_usage_off and "stream_options" in _err_text(e).lower():
                        self.stream_usage_off = True
                        continue
                    raise
        except openai.AuthenticationError:
            for ev in fatal(f"{self.name} authentication failed — check the API key."):
                yield ev
            return
        except openai.RateLimitError:
            for ev in fatal(f"Rate limited by {self.name} — try again shortly."):
                yield ev
            return
        except openai.APIStatusError as e:
            for ev in fatal(_api_error(self.name, e)):
                yield ev
            return
        except openai.APIConnectionError:
            for ev in fatal(f"Could not reach {self.name}."):
                yield ev
            return

        calls: list[ToolCall] = []
        wire_calls = []
        for i in sorted(acc):
            slot = acc[i]
            call_id = slot["id"] or f"call_{i}"
            wire_calls.append({"id": call_id, "type": "function", "function": {"name": slot["name"], "arguments": slot["args"] or "{}"}})
            try:
                args = json.loads(slot["args"] or "{}")
                calls.append(ToolCall(call_id, slot["name"], args if isinstance(args, dict) else None))
            except json.JSONDecodeError as e:
                calls.append(ToolCall(call_id, slot["name"], None, f"INVALID_JSON: {e}"))
        msg: dict[str, Any] = {"role": "assistant", "content": text or None}
        if reasoning_key:
            msg[reasoning_key] = reasoning
        if wire_calls:
            msg["tool_calls"] = wire_calls
        history.append(msg)

        usage = _openai_usage(raw_usage)
        if finish == "content_filter":
            yield {"type": "error", "error": "The model declined this request."}
            yield {"type": "turn_end", "turn": Turn("fatal", usage=usage)}
            return
        if finish == "length" and calls:
            self.add_tool_results(history, [
                (c.id, "Output was cut off (length); input incomplete. Retry with a smaller edit.", True) for c in calls
            ])
            yield {"type": "turn_end", "turn": Turn("retry", usage=usage)}
            return
        yield {"type": "turn_end", "turn": Turn("tool_use" if calls else "end", calls, usage=usage)}


def _err_text(e: Any) -> str:
    body = getattr(e, "body", None)
    if isinstance(body, dict):
        err = body.get("error", body)
        if isinstance(err, dict):
            return str(err.get("message") or err)[:300]
    return str(getattr(e, "message", e))[:300]


def _api_error(provider: str, e: Any) -> str:
    """An API error for a person: the provider, the status and the API's own
    message (not the SDK's repr with its request id); a 404 is most often a
    model id the provider does not know."""
    status = getattr(e, "status_code", None)
    text = f"{provider} API error" + (f" {status}" if status else "") + f": {_err_text(e)}"
    return text + (" (not found: check the model id)" if status == 404 else "")


def fatal(msg: str) -> list[dict[str, Any]]:
    """An error event followed by a fatal turn end."""
    return [{"type": "error", "error": msg}, {"type": "turn_end", "turn": Turn("fatal")}]


# -- selection -------------------------------------------------------------------
def openrouter_key() -> str | None:
    return os.environ.get("OPENROUTER_API_KEY") or os.environ.get("OPEN_ROUTER_KEY")


@dataclass
class Endpoint:
    """Which model to call and how, read from the environment."""

    provider: str  # anthropic | openrouter | portkey | openai
    model: str
    base_url: str | None = None
    api_key: str | None = None
    headers: dict[str, str] = field(default_factory=dict)


# Optional Portkey settings and the gateway headers they become. A config
# (id or JSON) can carry routing, fallbacks, caching and guardrails; a provider
# slug or a (legacy) virtual key picks the upstream when the model id does not
# name one as ``@slug/model``.
PORTKEY_HEADERS = {
    "PORTKEY_CONFIG": "x-portkey-config",
    "PORTKEY_PROVIDER": "x-portkey-provider",
    "PORTKEY_VIRTUAL_KEY": "x-portkey-virtual-key",
}


def portkey_endpoint(model: str | None) -> Endpoint | None:
    key = os.environ.get("PORTKEY_API_KEY")
    if not key:
        return None
    if not model:
        raise ValueError("EXUVIA_PROVIDER=portkey needs EXUVIA_MODEL, e.g. @openai-prod/gpt-4o (a Model Catalog slug)")
    url = os.environ.get("PORTKEY_BASE_URL") or os.environ.get("EXUVIA_BASE_URL") or PORTKEY_URL
    # The OpenAI SDK sends the key as a bearer token, which the hosted gateway
    # accepts; x-portkey-api-key is the header every gateway version reads.
    headers = {"x-portkey-api-key": key}
    headers.update({h: v for env, h in PORTKEY_HEADERS.items() if (v := os.environ.get(env))})
    portkey_metadata()  # a mistake in the metadata settings shows when the server starts, not on a call
    return Endpoint("portkey", model, url, key, headers)


# Who asked, on every call through Portkey (#478), so its analytics can group
# requests, tokens and cost by person: the person signed in to the request
# that started the call, which a background agent turn inherits with the rest
# of its context (asyncio copies it into the task), so two people's turns at
# once are never mixed. ``_user`` is the key Portkey's user analytics read.
PORTKEY_METADATA_HEADER = "x-portkey-metadata"
PORTKEY_USER_KINDS = ("uid", "email", "name")
PORTKEY_VALUE_MAX = 128  # characters of a metadata value Portkey keeps
PORTKEY_OWN_KEYS = ("_user", "user_id_type", "project")  # set by exuvia, not PORTKEY_METADATA


def _portkey_tags() -> dict[str, str]:
    """``PORTKEY_METADATA``: a JSON object of tags every call carries, such as
    ``{"app": "exuvia", "environment": "prod"}``. Portkey takes strings of at
    most 128 characters; anything else is a mistake in the setting."""
    raw = (os.environ.get("PORTKEY_METADATA") or "").strip()
    if not raw:
        return {}
    try:
        tags = json.loads(raw)
    except json.JSONDecodeError as e:
        raise ValueError(f"PORTKEY_METADATA is not JSON: {e}") from None
    if not isinstance(tags, dict):
        raise ValueError('PORTKEY_METADATA must be a JSON object, e.g. {"app": "exuvia", "environment": "prod"}')
    for k, v in tags.items():
        if k in PORTKEY_OWN_KEYS:
            raise ValueError(f"PORTKEY_METADATA: {k!r} is set by exuvia for each call"
                             + (" (PORTKEY_SERVICE_USER names who calls when nobody is signed in)" if k == "_user" else ""))
        if not isinstance(v, str) or len(v) > PORTKEY_VALUE_MAX:
            raise ValueError(f"PORTKEY_METADATA: {k!r} must be a string of at most {PORTKEY_VALUE_MAX} characters")
    return tags


def _portkey_user() -> dict[str, str]:
    """``_user`` and ``user_id_type`` for the call being made: the signed-in
    person's id of the kind ``PORTKEY_USER_ID`` names (``uid``, the stable id
    of the user list, by default; ``email``; ``name``, the name records show),
    or their sign-in name when they have no id of that kind yet. With nobody
    signed in (a local server, the API token, a share link alone) it is
    ``PORTKEY_SERVICE_USER`` if set, else no user at all."""
    kind = (os.environ.get("PORTKEY_USER_ID") or "uid").strip().lower()
    if kind not in PORTKEY_USER_KINDS:
        raise ValueError(f"PORTKEY_USER_ID must be one of {' | '.join(PORTKEY_USER_KINDS)}, not {kind!r}")
    from . import auth

    ident = auth.current()
    if ident is not None and ident.id:
        value = {"uid": ident.uid, "email": ident.email, "name": ident.id}[kind]
        return {"_user": value, "user_id_type": kind} if value else {"_user": ident.id, "user_id_type": "name"}
    service = (os.environ.get("PORTKEY_SERVICE_USER") or "").strip()
    return {"_user": service, "user_id_type": "service"} if service else {}


def portkey_metadata(project: str | None = None) -> dict[str, str]:
    """The ``x-portkey-metadata`` of a call made now: ``PORTKEY_METADATA``'s
    tags, ``project`` when given, and who asked (``_portkey_user``). Read on
    each call, never kept on a client, so it is always this call's caller.
    Values longer than Portkey keeps are cut to fit."""
    meta = _portkey_tags()
    if project:
        meta["project"] = project
    meta.update(_portkey_user())
    return {k: v[:PORTKEY_VALUE_MAX] for k, v in meta.items()}


def call_headers(provider: str, project: str | None = None) -> dict[str, str]:
    """Headers for one call to ``provider`` beyond its endpoint's own: on
    Portkey, the call's metadata (``portkey_metadata``); none elsewhere."""
    if provider != "portkey":
        return {}
    meta = portkey_metadata(project)
    return {PORTKEY_METADATA_HEADER: json.dumps(meta, separators=(",", ":"))} if meta else {}


def resolve_endpoint() -> Endpoint | None:
    """The configured model endpoint; None when no provider is set up."""
    choice = (os.environ.get("EXUVIA_PROVIDER") or "").lower()
    model = os.environ.get("EXUVIA_MODEL")
    anthropic_key = os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN")
    if not choice:
        if anthropic_key:
            choice = "anthropic"
        elif openrouter_key():
            choice = "openrouter"
        elif os.environ.get("PORTKEY_API_KEY") and model:
            choice = "portkey"
        elif os.environ.get("OPENAI_API_KEY") and os.environ.get("EXUVIA_BASE_URL"):
            choice = "openai"
        else:
            return None
    if choice == "anthropic":
        if not anthropic_key:
            return None
        return Endpoint("anthropic", model or ANTHROPIC_DEFAULT)
    if choice == "openrouter":
        key = openrouter_key()
        if not key:
            return None
        url = os.environ.get("EXUVIA_BASE_URL", OPENROUTER_URL)
        return Endpoint("openrouter", model or OPENROUTER_DEFAULT, url, key, {"X-Title": "exuvia"} if "openrouter.ai" in url else {})
    if choice == "portkey":
        return portkey_endpoint(model)
    if choice == "openai":
        key, url = os.environ.get("OPENAI_API_KEY"), os.environ.get("EXUVIA_BASE_URL")
        if not key or not url or not model:
            raise ValueError("EXUVIA_PROVIDER=openai needs OPENAI_API_KEY, EXUVIA_BASE_URL and EXUVIA_MODEL")
        return Endpoint("openai", model, url, key)
    raise ValueError(f"unknown EXUVIA_PROVIDER {choice!r} (anthropic | openrouter | portkey | openai)")


def resolve_provider() -> Provider | None:
    """Pick a provider from the environment; None means the agent is off."""
    endpoint = resolve_endpoint()
    if endpoint is None:
        return None
    if endpoint.provider == "anthropic":
        return AnthropicProvider(endpoint.model, os.environ.get("EXUVIA_EFFORT", "medium"))
    assert endpoint.base_url and endpoint.api_key
    return OpenAICompatProvider(endpoint.provider, endpoint.model, endpoint.base_url, endpoint.api_key, endpoint.headers)


# -- one-shot completions for node code ---------------------------------------------
def openai_sdk() -> Any:
    """The ``openai`` package, with ``httpx`` loaded before it. It takes a look at ``httpx`` if anything has begun
    to load it, so a thread that is only halfway through (``web.fetch`` loads it) made another one's call fail (#1006)."""
    import httpx  # noqa: F401
    import openai

    return openai


class LLMError(RuntimeError):
    """The model could not be reached or returned no text."""


class LimitReached(LLMError):
    """The run has spent what ``llm.limit`` lets it: the call was not made."""


class _Meter:
    """What the model calls and searches of one node run have used, and how
    much they may. A node's threads share it."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.used: dict[str, Any] = {"calls": 0, "input_tokens": 0, "output_tokens": 0, "cost": None}
        self.unpriced = False  # a call whose cost the endpoint did not say
        self.max_cost: float | None = None
        self.max_tokens: int | None = None

    def check(self, provider: str) -> None:
        """LimitReached when there is nothing left to spend."""
        with self.lock:
            cost, tokens = self.used["cost"] or 0, self.used["input_tokens"] + self.used["output_tokens"]
            if self.max_cost is not None:
                if provider == "anthropic" or self.unpriced:
                    raise LLMError(
                        "llm.limit(cost=...) can't be kept here: "
                        + ("Anthropic's API" if provider == "anthropic" else "this endpoint")
                        + " doesn't say what a call costs (OpenRouter does). Use llm.limit(tokens=...)"
                    )
                if cost >= self.max_cost:
                    raise LimitReached(f"this run has spent ${cost:.4g} on model calls, and llm.limit allows ${self.max_cost:g}")
            if self.max_tokens is not None and tokens >= self.max_tokens:
                raise LimitReached(f"this run has used {tokens:,} tokens, and llm.limit allows {self.max_tokens:,}")

    def add(self, usage: dict[str, Any]) -> None:
        with self.lock:
            self.used["calls"] += 1
            self.unpriced = self.unpriced or usage.get("cost") is None
            _add_usage(self.used, usage)


def _add_usage(total: dict[str, Any], usage: dict[str, Any]) -> None:
    total["input_tokens"] += usage.get("input_tokens") or 0
    total["output_tokens"] += usage.get("output_tokens") or 0
    if usage.get("cost") is not None:
        total["cost"] = (total["cost"] or 0) + usage["cost"]


_repl_meter = _Meter()


def _meter() -> _Meter:
    """The running node's meter; outside a run, this process's."""
    import exuvia

    rt = exuvia._runtime
    return _repl_meter if rt is None else rt.setdefault("llm_meter", _Meter())


def limit(*, cost: float | None = None, tokens: int | None = None) -> None:
    """Cap what the running node's model calls may use, in dollars or tokens.

        llm.limit(cost=2.00)

    It covers every ``complete()``, ``run_tools()`` and ``exuvia.web.search()``
    of this attempt of the run, on all its threads, with what they used
    before the cap was set. Once it is used up the next call is not made and
    raises ``LimitReached`` (an ``LLMError``), which a node can catch to
    return what it has. The check comes before a call, whose cost is only
    known after it, so a run can go over by the calls then under way: one, or
    as many as the node has threads. A retry starts from zero.

    ``cost`` needs an endpoint that says what each call cost, as OpenRouter
    does. Where none is said (Anthropic's own API, most gateways) a call under
    a ``cost`` cap raises ``LLMError`` instead of running uncapped: use
    ``tokens``, input and output together. Call it again to change the cap;
    ``limit()`` takes it off."""
    for name, v in (("cost", cost), ("tokens", tokens)):
        if v is not None and (isinstance(v, bool) or not isinstance(v, (int, float)) or not v > 0):
            raise ValueError(f"llm.limit: {name} is a number above zero, not {v!r}")
    m = _meter()
    with m.lock:
        m.max_cost, m.max_tokens = cost, tokens


def spent() -> dict[str, Any]:
    """What this attempt of the run has used so far on model calls and web
    searches: ``calls``, ``input_tokens``, ``output_tokens`` and ``cost`` (in
    dollars; None when no call's cost was said)."""
    m = _meter()
    with m.lock:
        return dict(m.used)


class Answer(str):
    """The text ``complete()`` returns: a string, with ``citations`` (the
    pages the model says it drew on, ``{"url", "title", "excerpt"}`` each,
    for a model that searches the web) and ``usage`` (``input_tokens``,
    ``output_tokens``, ``cost``). Whatever is made from it (``.strip()``, a
    slice, a column of a table) is plain text without them."""

    citations: list[dict[str, str]]
    usage: dict[str, Any]

    def __new__(cls, text: str, citations: list[dict[str, str]] | None = None, usage: dict[str, Any] | None = None) -> "Answer":
        self = super().__new__(cls, text)
        self.citations = citations or []
        self.usage = usage or {}
        return self

    def __reduce__(self) -> Any:
        return (Answer, (str(self), self.citations, self.usage))


def _cite(found: list[dict[str, str]], url: Any, title: Any, excerpt: Any) -> None:
    """Add a page to ``found``, once per address: a second passage of it joins the first."""
    if not isinstance(url, str) or not url:
        return
    title, excerpt = (v.strip() if isinstance(v, str) else "" for v in (title, excerpt))
    for c in found:
        if c["url"] == url:
            c["title"] = c["title"] or title
            if excerpt and excerpt not in c["excerpt"]:
                c["excerpt"] = f"{c['excerpt']}\n{excerpt}".strip()
            return
    found.append({"url": url, "title": title, "excerpt": excerpt})


def _openai_citations(message: Any, found: list[dict[str, str]]) -> None:
    """The ``url_citation`` annotations of an OpenAI-compatible reply."""
    def read(o: Any, name: str) -> Any:
        return o.get(name) if isinstance(o, dict) else getattr(o, name, None)

    for a in read(message, "annotations") or []:
        c = read(a, "url_citation")
        if c is not None:
            _cite(found, read(c, "url"), read(c, "title"), read(c, "content"))


def _anthropic_citations(content: Any, found: list[dict[str, str]]) -> None:
    """The web pages cited in the text blocks of a Claude reply."""
    for block in content:
        for c in getattr(block, "citations", None) or []:
            _cite(found, getattr(c, "url", None), getattr(c, "title", None), getattr(c, "cited_text", None))


MODEL_MAX = 200  # characters of a model id passed as ``model=``


def _check_model(model: Any) -> str | None:
    """``complete(model=...)`` and ``run_tools(model=...)``: None, or a model
    id as a provider takes it (``claude-haiku-5-5``, ``deepseek/deepseek-v4-flash``,
    ``@openai-prod/gpt-5``); anything else raises before a call is made."""
    if model is None:
        return None
    if not isinstance(model, str):
        raise TypeError(f"model= takes a model id as a string, not {type(model).__name__}")
    if not model or len(model) > MODEL_MAX or any(c.isspace() or not c.isprintable() for c in model):
        raise ValueError(f"model= is not a model id: {model[:MODEL_MAX]!r} (one word of at most {MODEL_MAX} characters, "
                         "such as claude-haiku-5-5)")
    return model


# A model endpoint the host gives every node: an OpenAI-compatible base URL
# that takes no key, such as a gateway in front of the model that adds the
# key itself (and may decide which models a node can use). The server's own
# environment sets them and node processes get them unchanged (pool.py), the
# only EXUVIA_* settings they do; a project cannot set them (envvars.py).
NODE_LLM_BASE_URL = "EXUVIA_NODE_LLM_BASE_URL"
NODE_LLM_MODEL = "EXUVIA_NODE_LLM_MODEL"  # the model a call without model= gets
# The OpenAI SDK will not start without a key; the endpoint ignores this one.
NODE_LLM_PLACEHOLDER_KEY = "no-key"


def host_endpoint(model: str | None = None) -> Endpoint | None:
    """The keyless endpoint the host gives nodes (``EXUVIA_NODE_LLM_BASE_URL``);
    None when the host gives none."""
    url = (os.environ.get(NODE_LLM_BASE_URL) or "").strip()
    if not url:
        return None
    model = model or (os.environ.get(NODE_LLM_MODEL) or "").strip()
    if not model:
        raise LLMError(f"no model is named for the host's model endpoint: pass model=, or set {NODE_LLM_MODEL} on the server")
    return Endpoint("host", model, url, NODE_LLM_PLACEHOLDER_KEY)


def _node_endpoint(model: str | None = None) -> Endpoint:
    """The endpoint ``complete()`` and ``run_tools()`` call, with ``model`` in
    place of its own when given: the configured one (in a node, the node's
    own key), else the host's (``host_endpoint``). LLMError when there is
    neither; ``model`` that is not a model id raises before any call (_check_model)."""
    model = _check_model(model)
    endpoint = resolve_endpoint()
    if endpoint is not None:
        return replace(endpoint, model=model) if model else endpoint
    endpoint = host_endpoint(model)
    if endpoint is not None:
        return endpoint
    import exuvia

    if exuvia._runtime is not None:
        raise LLMError(
            "no model is configured for this node: a node does not get the server's model settings or keys; "
            f"set ANTHROPIC_API_KEY or OPENROUTER_API_KEY as a project variable (or the server's {NODE_LLM_BASE_URL})"
        )
    raise LLMError("no model is configured (set EXUVIA_PROVIDER and its key)")


def complete(
    prompt: str, *, system: str | None = None, max_tokens: int = 4000, timeout: float | None = None, model: str | None = None
) -> Answer:
    """Ask the configured model one question from inside a node and return its text.

        from exuvia import llm

        @exuvia.node()
        def note(ranked):
            return {"text": llm.complete(f"Describe this table in two sentences:\\n{ranked.to_csv(index=False)}")}

    In a node the model comes from the node's own key, set as a project,
    group or hub variable (``ANTHROPIC_API_KEY`` or ``OPENROUTER_API_KEY``):
    a node never gets the server's model settings or keys (pool.py), so this
    is not the agent's model. Without a key of its own a node calls the
    endpoint the host gives nodes, if it gives one (``EXUVIA_NODE_LLM_BASE_URL``,
    OpenAI-compatible and keyless). Elsewhere it is the configured one
    (``EXUVIA_PROVIDER`` / ``EXUVIA_MODEL``, see the module docstring).

    ``model`` names the model for this call (``"claude-sonnet-5-5"`` on
    Anthropic, ``"anthropic/claude-sonnet-5.5"`` on OpenRouter or a gateway),
    in place of the endpoint's default: the provider's own default, or on
    the host's endpoint ``EXUVIA_NODE_LLM_MODEL``. It does not change the
    endpoint, and a model the endpoint does not serve fails the call (no
    other model is tried). The call is blocking, has no tools and keeps no
    history (``run_tools`` is the call with tools). A node that calls it is not reproducible: a re-run can word the
    answer differently, so compute every number in code and pass it in.
    ``max_tokens`` covers the model's reasoning as well as its answer.
    ``timeout`` is how many seconds the call may take (the SDK's own limit,
    ten minutes, when not given). What comes back is a string that also has
    ``citations``, the pages a model that searches the web says it drew on
    (``openai/gpt-5.2:online`` on OpenRouter; ``exuvia.web`` searches with any
    model), and ``usage``. ``limit()`` caps what a run may spend. A ``model``
    that is not a model id (not
    a string, empty, spaces in it) raises before any call. Raises
    ``LLMError`` when no provider is configured, the call fails (an id the
    provider does not know among the reasons) or runs out of time, or the
    answer is empty or cut off.
    """
    endpoint = _node_endpoint(model)
    meter = _meter()
    meter.check(endpoint.provider)
    citations: list[dict[str, str]] = []
    if endpoint.provider == "anthropic":
        import anthropic

        try:
            message = anthropic.Anthropic().messages.create(
                model=endpoint.model,
                max_tokens=max_tokens,
                system=system or anthropic.NOT_GIVEN,
                messages=[{"role": "user", "content": prompt}],
                timeout=anthropic.NOT_GIVEN if timeout is None else timeout,
            )
        except anthropic.APITimeoutError as e:
            raise LLMError(f"the model did not answer within {timeout:g}s") from e
        except anthropic.APIError as e:
            raise LLMError(_api_error("Anthropic", e)) from e
        usage = _node_usage(_anthropic_usage(getattr(message, "usage", None)))
        _anthropic_citations(message.content, citations)
        text = "".join(block.text for block in message.content if block.type == "text")
        cut_off = message.stop_reason == "max_tokens"
    else:
        openai = openai_sdk()

        client = openai.OpenAI(api_key=endpoint.api_key, base_url=endpoint.base_url,
                               default_headers={**endpoint.headers, **call_headers(endpoint.provider)} or None)
        messages = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt}]
        limit = {} if timeout is None else {"timeout": timeout}
        try:
            response = client.chat.completions.create(model=endpoint.model, messages=messages, max_tokens=max_tokens, **limit)
        except openai.APITimeoutError as e:
            raise LLMError(f"the model did not answer within {timeout:g}s") from e
        except openai.APIError as e:
            raise LLMError(_api_error(endpoint.provider, e)) from e
        usage = _node_usage(_openai_usage(getattr(response, "usage", None)))
        choice = response.choices[0] if response.choices else None
        text = (choice.message.content or "") if choice else ""
        if choice:
            _openai_citations(choice.message, citations)
        cut_off = bool(choice) and choice.finish_reason == "length"
    meter.add(usage)
    text = text.strip()
    # Cut off comes first: a model that reasons can spend every token before it writes a word.
    if cut_off:
        raise LLMError(f"the answer was cut off at max_tokens={max_tokens}; raise it or ask for less")
    if not text:
        raise LLMError("the model returned no text")
    return Answer(text, citations, usage)


def _node_usage(u: dict[str, Any] | None) -> dict[str, Any]:
    """One call's usage as ``complete()`` and ``run_tools()`` report it."""
    u = u or {}
    return {"input_tokens": u.get("input_tokens", 0), "output_tokens": u.get("output_tokens", 0), "cost": u.get("cost")}


# -- a tool-calling loop for node code ------------------------------------------------
@dataclass
class ToolRun:
    """What ``run_tools`` did: see its docstring."""

    answer: Any = None
    calls: list[tuple[str, Any, str, bool]] = field(default_factory=list)  # (tool, args, result preview, ok)
    usage: dict[str, Any] = field(default_factory=lambda: {"input_tokens": 0, "output_tokens": 0, "cost": None})
    turns: int = 0
    stopped: str | None = None
    citations: list[dict[str, str]] = field(default_factory=list)  # {url, title, excerpt} each


PREVIEW_CHARS = 500  # of each tool result, kept in ToolRun.calls
_NO_ANNOTATION = object()


@dataclass
class _Tool:
    name: str
    fn: Any
    description: str
    input_schema: dict[str, Any]
    hints: dict[str, Any] | None  # parameter annotations to convert arguments by; None for an explicit schema

    def wire(self) -> dict[str, Any]:
        return {"name": self.name, "description": self.description, "input_schema": self.input_schema}


@dataclass
class _Reply:
    text: str
    calls: list[ToolCall]
    stop: str | None  # why the run cannot go on after this turn: cut off, declined
    usage: dict[str, Any]
    citations: list[dict[str, str]] = field(default_factory=list)


def _describe(fn: Any) -> str:
    import inspect

    doc = inspect.getdoc(fn) or ""
    return " ".join(doc.split("\n\n")[0].split())


def _schema(tp: Any, where: str) -> dict[str, Any]:
    """A JSON schema for a parameter annotation; TypeError naming ``where`` for one it cannot map."""
    import dataclasses
    import types
    import typing

    if tp is _NO_ANNOTATION or tp is Any:
        return {}
    if tp is type(None):
        return {"type": "null"}
    simple = {str: "string", bool: "boolean", int: "integer", float: "number", list: "array", dict: "object"}
    if tp in simple:
        return {"type": simple[tp]}
    origin, args = typing.get_origin(tp), typing.get_args(tp)
    if origin is typing.Literal:
        schema: dict[str, Any] = {"enum": list(args)}
        kinds = {type(a) for a in args}
        if len(kinds) == 1 and next(iter(kinds)) in simple:
            schema["type"] = simple[next(iter(kinds))]
        return schema
    if origin in (typing.Union, types.UnionType):
        return {"anyOf": [_schema(a, where) for a in args]}
    if origin is list and len(args) == 1:
        return {"type": "array", "items": _schema(args[0], where)}
    if origin is dict and len(args) == 2:
        return {"type": "object", "additionalProperties": _schema(args[1], where)}
    if isinstance(tp, type) and callable(getattr(tp, "model_json_schema", None)):  # a pydantic model
        return tp.model_json_schema()
    if isinstance(tp, type) and dataclasses.is_dataclass(tp):
        hints = typing.get_type_hints(tp)
        props, required = {}, []
        for f in dataclasses.fields(tp):
            props[f.name] = _schema(hints.get(f.name, Any), f"{where}, field {f.name!r}")
            if f.default is dataclasses.MISSING and f.default_factory is dataclasses.MISSING:
                required.append(f.name)
        return {"type": "object", "properties": props, "required": required}
    raise TypeError(
        f"{where}: cannot turn the annotation {tp!r} into a JSON schema (it takes str, int, float, bool, list, dict, "
        "Optional, Literal, a dataclass or a pydantic model); give the tool an explicit input_schema"
    )


def _tool(name: str, spec: Any) -> _Tool:
    """One entry of ``run_tools(tools=...)``: a callable, or {"function", "description", "input_schema"}."""
    import inspect
    import typing

    if isinstance(spec, dict):
        fn = spec.get("function")
        if not callable(fn):
            raise TypeError(f"run_tools: tool {name!r} needs a callable under 'function'")
        if "input_schema" in spec:
            return _Tool(name, fn, spec.get("description") or _describe(fn) or name, spec["input_schema"], None)
        built = _tool(name, fn)
        built.description = spec.get("description") or built.description
        return built
    if not callable(spec):
        raise TypeError(f"run_tools: tool {name!r} is not callable")
    try:
        hints = typing.get_type_hints(spec)
    except Exception as e:  # an annotation naming something that is not there
        raise TypeError(f"run_tools: tool {name!r}: cannot read its annotations: {e}") from e
    props: dict[str, Any] = {}
    required: list[str] = []
    for p in inspect.signature(spec).parameters.values():
        if p.kind in (p.VAR_POSITIONAL, p.VAR_KEYWORD):
            continue
        props[p.name] = _schema(hints.get(p.name, _NO_ANNOTATION), f"run_tools: tool {name!r}, parameter {p.name!r}")
        if p.default is p.empty:
            required.append(p.name)
    return _Tool(name, spec, _describe(spec) or name, {"type": "object", "properties": props, "required": required}, hints)


def _convert(tp: Any, value: Any) -> Any:
    """An argument as its annotation's type where that is a dataclass or a pydantic model (also in a list or Optional)."""
    import dataclasses
    import types
    import typing

    origin, args = typing.get_origin(tp), typing.get_args(tp)
    if origin in (typing.Union, types.UnionType):
        options = [a for a in args if a is not type(None)]
        return value if value is None or len(options) != 1 else _convert(options[0], value)
    if origin is list and args and isinstance(value, list):
        return [_convert(args[0], v) for v in value]
    if isinstance(tp, type) and isinstance(value, dict):
        if callable(getattr(tp, "model_validate", None)):
            return tp.model_validate(value)
        if dataclasses.is_dataclass(tp):
            hints = typing.get_type_hints(tp)
            return tp(**{k: _convert(hints.get(k, Any), v) for k, v in value.items()})
    return value


def _cut(value: Any, limit: int) -> str:
    """A tool's return value as text within ``limit`` characters. A longer
    string keeps its start; JSON keeps whole items (the first ones of each list
    or object it cuts) so it still parses. A note after it says it was cut."""
    text = value if isinstance(value, str) else json.dumps(value, default=str)
    if len(text) <= limit:
        return text
    note = f"\n(cut to fit {limit:,} of {len(text):,} characters: ask for less)"
    room = max(limit - len(note), 0)
    if isinstance(value, str):
        return text[:room] + note
    return json.dumps(_shrink(json.loads(text), room)) + note


def _shrink(v: Any, room: int) -> Any:
    """Plain JSON ``v`` cut to at most ``room`` characters as JSON: a list or an
    object to its first items, a string to its start and an ellipsis."""
    if len(json.dumps(v)) <= room:
        return v
    if isinstance(v, str):
        n = room - 3
        while n > 0 and (over := len(json.dumps(v[:n] + "…")) - room) > 0:
            n -= over
        return v[:n] + "…" if n > 0 else ""
    if not isinstance(v, (list, dict)):
        return v
    pairs = list(v.items()) if isinstance(v, dict) else [(None, x) for x in v]
    kept: list[tuple[Any, Any]] = []
    used = 2  # the brackets
    for key, item in pairs:
        head = (0 if key is None else len(json.dumps(key)) + 2) + (2 if kept else 0)
        size = len(json.dumps(item))
        if used + head + size > room:
            left = room - used - head
            if left >= 40 and isinstance(item, (str, list, dict)):  # the first one that does not fit, itself cut
                kept.append((key, _shrink(item, left)))
            break
        kept.append((key, item))
        used += head + size
    return dict(kept) if isinstance(v, dict) else [x for _, x in kept]


# To a model that can't be made to call a tool.
LAST_TURN = "This is the last turn. Call only the {} tool now, with your best answer from what you have: no other tool will be run."


def _anthropic_chat(endpoint: Endpoint, system: str | None, max_tokens: int, timeout: float | None) -> Any:
    """A function that sends the conversation so far (plus new tool results) to Claude and reads the reply."""
    import anthropic

    client = anthropic.Anthropic()
    messages: list[Any] = []

    def ask(prompt: str | None, results: list[tuple[str, str, bool]], tools: list[_Tool], force: str | None) -> _Reply:
        if prompt is not None:
            messages.append({"role": "user", "content": prompt})
        if results:
            messages.append({"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": i, "content": t, "is_error": e} for i, t, e in results
            ]})

        def create(choice: Any) -> Any:
            # A plain call, as complete() makes: no thinking, whatever the agent's settings.
            return client.messages.create(
                model=endpoint.model,
                max_tokens=max_tokens,
                system=system or anthropic.NOT_GIVEN,
                messages=messages,
                tools=[t.wire() for t in tools],
                tool_choice=choice,
                cache_control={"type": "ephemeral"},  # each turn sends the conversation again: read it from the cache
                timeout=anthropic.NOT_GIVEN if timeout is None else timeout,
            )

        try:
            try:
                message = create({"type": "tool", "name": force} if force else anthropic.NOT_GIVEN)
            except anthropic.BadRequestError as e:
                # Some models take no forced tool_choice (Opus 5.5 and others answer 400: "tool_choice: type
                # "tool" and "any" are not supported for this model"): ask in words instead. A model that
                # answers in text all the same ends the run as "answered in text" (run_tools).
                if not force or "tool_choice" not in _err_text(e):
                    raise
                last = messages[-1]
                said = last["content"]
                last["content"] = [
                    *([{"type": "text", "text": said}] if isinstance(said, str) else said),
                    {"type": "text", "text": LAST_TURN.format(force)},
                ]
                message = create(anthropic.NOT_GIVEN)
        except anthropic.APITimeoutError as e:
            raise LLMError(f"the model did not answer within {timeout:g}s") from e
        except anthropic.APIError as e:
            raise LLMError(_api_error("Anthropic", e)) from e
        citations: list[dict[str, str]] = []
        _anthropic_citations(message.content, citations)
        messages.append({"role": "assistant", "content": message.content})
        text = "".join(b.text for b in message.content if b.type == "text")
        calls = [
            ToolCall(b.id, b.name, b.input if isinstance(b.input, dict) else None, "the arguments were not a JSON object")
            for b in message.content if b.type == "tool_use"
        ]
        stop = {
            "max_tokens": f"the reply was cut off at max_tokens={max_tokens}",
            "refusal": "the model declined this request",
            "model_context_window_exceeded": "the conversation outgrew the model's context window",
        }.get(message.stop_reason or "")
        return _Reply(text, calls, stop, _node_usage(_anthropic_usage(message.usage)), citations)

    return ask


def _openai_chat(endpoint: Endpoint, system: str | None, max_tokens: int, timeout: float | None) -> Any:
    """``_anthropic_chat`` for an OpenAI-compatible endpoint."""
    openai = openai_sdk()

    client = openai.OpenAI(api_key=endpoint.api_key, base_url=endpoint.base_url,
                           default_headers={**endpoint.headers, **call_headers(endpoint.provider)} or None)
    messages: list[Any] = [{"role": "system", "content": system}] if system else []
    limit = {} if timeout is None else {"timeout": timeout}
    cached = _wants_anthropic_cache(endpoint.provider, endpoint.model)  # each turn sends the conversation again

    def ask(prompt: str | None, results: list[tuple[str, str, bool]], tools: list[_Tool], force: str | None) -> _Reply:
        if prompt is not None:
            messages.append({"role": "user", "content": prompt})
        for call_id, text, is_error in results:
            messages.append({"role": "tool", "tool_call_id": call_id, "content": ("ERROR: " if is_error else "") + text})

        def create(**choice: Any) -> Any:
            sent = [*messages[:-1], _with_cache_control(messages[-1])] if cached else messages
            return client.chat.completions.create(
                model=endpoint.model,
                messages=sent,
                tools=OpenAICompatProvider._tools([t.wire() for t in tools]),
                max_tokens=max_tokens,
                **choice,
                **limit,
            )

        try:
            try:
                response = create(**({"tool_choice": {"type": "function", "function": {"name": force}}} if force else {}))
            except openai.BadRequestError as e:
                # As in _anthropic_chat; OpenRouter says "This model does not support forced tool use".
                if not force or not any(said in _err_text(e).lower() for said in ("tool_choice", "forced tool", "tool choice")):
                    raise
                messages.append({"role": "user", "content": LAST_TURN.format(force)})
                response = create()
        except openai.APITimeoutError as e:
            raise LLMError(f"the model did not answer within {timeout:g}s") from e
        except openai.APIError as e:
            raise LLMError(_api_error(endpoint.provider, e)) from e
        usage = _node_usage(_openai_usage(response.usage))
        choice = response.choices[0] if response.choices else None
        if choice is None:
            return _Reply("", [], "the model returned no reply", usage)
        citations: list[dict[str, str]] = []
        _openai_citations(choice.message, citations)
        calls, wire = [], []
        for i, tc in enumerate(choice.message.tool_calls or []):
            fn = getattr(tc, "function", None)
            if fn is None:  # a custom tool call: run_tools offers none
                continue
            call_id = tc.id or f"call_{i}"
            wire.append({"id": call_id, "type": "function", "function": {"name": fn.name, "arguments": fn.arguments or "{}"}})
            try:
                args = json.loads(fn.arguments or "{}")
            except json.JSONDecodeError as e:
                calls.append(ToolCall(call_id, fn.name, None, f"the arguments were not valid JSON: {e}"))
                continue
            calls.append(ToolCall(call_id, fn.name, args if isinstance(args, dict) else None, "the arguments were not a JSON object"))
        msg: dict[str, Any] = {"role": "assistant", "content": choice.message.content}
        if wire:
            msg["tool_calls"] = wire
        messages.append(msg)
        stop = {
            "length": f"the reply was cut off at max_tokens={max_tokens}",
            "content_filter": "the model declined this request",
        }.get(choice.finish_reason or "")
        return _Reply(choice.message.content or "", calls, stop, usage, citations)

    return ask


def run_tools(
    prompt: str,
    *,
    tools: dict[str, Any],
    system: str | None = None,
    finish: str | None = None,
    max_turns: int = 10,
    max_tokens: int = 4000,
    timeout: float | None = None,
    max_tool_errors: int = 3,
    max_result_chars: int = 8000,
    model: str | None = None,
    parallel: int = 1,
) -> ToolRun:
    """Let the configured model call Python functions from inside a node until it answers.

        from typing import Literal
        from exuvia import llm

        def closes(ticker: str, days: int = 30) -> list[dict]:
            # The docstring's first paragraph is what the model reads about the tool.
            ...

        def submit(decision: Literal["keep", "drop"], reason: str) -> None:
            ...

        run = llm.run_tools(f"Keep or drop this trade? {row}", tools={"closes": closes, "submit": submit},
                            finish="submit")
        run.answer   # {"decision": "drop", "reason": "..."}, or None with run.stopped saying why

    The model is the one ``complete()`` calls (the node's own key, or the
    host's endpoint), on Anthropic or an OpenAI-compatible endpoint, called
    plainly (no thinking, whatever the agent's settings); ``model`` picks
    another one on the same endpoint, as in ``complete()``. The call is
    blocking.

    ``tools`` maps a name to a function, or to ``{"function": fn,
    "description": ..., "input_schema": {...}}``. Without a schema one is
    built from the signature: ``str``, ``int``, ``float``, ``bool``,
    ``list``, ``dict`` (and ``list[X]``, ``dict[str, X]``), ``Optional``,
    ``Literal``, a dataclass or a pydantic model (the function gets an
    instance); a parameter without a default is required. The description
    is the docstring's first paragraph. An annotation it cannot map raises
    ``TypeError`` before the model is called.

    A tool's return value goes back to the model as text (anything but a
    string through ``json.dumps(default=str)``), cut to ``max_result_chars``
    with a note; JSON is cut at whole items. A tool that raises sends the
    model the error instead, and ``max_tool_errors`` errors in a row stop
    the run.

    ``finish`` names one of ``tools`` whose arguments are the answer: when
    the model calls it (and it does not raise) the run ends, and on the last
    of ``max_turns`` turns the model is made to call it (asked to in words,
    where a model takes no forced tool call). Without ``finish``
    the answer is the model's final text.

    ``parallel`` is how many of the calls a model makes in one turn may run
    at once, on threads: worth it for tools that wait on a network (a search,
    a page), and only for tools that are safe to call from several threads.
    The default runs them one after another. Results go back to the model,
    and into ``calls``, in the order it made them either way, and ``finish``
    is never run beside others: it runs after them.

    Returns a ``ToolRun``: ``answer`` (the finish tool's arguments, or the
    text), ``calls`` (``(tool, args, result_preview, ok)`` for each call),
    ``usage`` (``input_tokens``, ``output_tokens`` and ``cost``, which is
    None unless the provider reports it, as OpenRouter does), ``citations``
    (the pages a model that searches the web on its own says it drew on:
    ``url``, ``title``, ``excerpt``), ``turns``, and
    ``stopped``: None when there is an answer, else why there is none (out
    of turns, the error cap, text where ``finish`` was due, a reply cut off
    at ``max_tokens``, which is per turn). Those do not raise, so a node can
    record them per row. Like ``complete()``, it raises ``LLMError`` when no
    model is configured or a call fails or runs out of ``timeout`` (seconds,
    per call), or when ``limit()`` is reached; the error's ``run`` holds the
    run until then.

    Outputs are not reproducible: a re-run can call other tools and answer
    differently. Put ``calls`` and ``usage`` in the node's output so a run
    can be audited.
    """
    specs = {name: _tool(name, spec) for name, spec in tools.items()}
    if finish is not None and finish not in specs:
        raise ValueError(f"run_tools: finish={finish!r} is not one of the tools ({', '.join(specs) or 'none'})")
    if isinstance(parallel, bool) or not isinstance(parallel, int) or parallel < 1:
        raise ValueError(f"run_tools: parallel is how many tool calls may run at once, 1 or more, not {parallel!r}")
    endpoint = _node_endpoint(model)
    chat = (_anthropic_chat if endpoint.provider == "anthropic" else _openai_chat)(endpoint, system, max_tokens, timeout)
    meter = _meter()
    run = ToolRun()
    errors = 0
    results: list[tuple[str, str, bool]] = []
    for turn in range(1, max_turns + 1):
        force = finish if finish and turn == max_turns else None
        try:
            meter.check(endpoint.provider)
            reply = chat(prompt if turn == 1 else None, results, list(specs.values()), force)
        except LLMError as e:
            e.run = run  # type: ignore[attr-defined]
            raise
        meter.add(reply.usage)
        _add_usage(run.usage, reply.usage)
        for c in reply.citations:
            _cite(run.citations, c["url"], c["title"], c["excerpt"])
        run.turns = turn
        if reply.stop:
            run.stopped = reply.stop
            return run
        if not reply.calls:
            said = " ".join(reply.text.split())
            if finish:
                run.stopped = f"the model answered in text instead of calling {finish}" + (f": {said[:300]}" if said else "")
            elif said:
                run.answer = reply.text.strip()
            else:
                run.stopped = "the model returned no text"
            return run
        results = []
        for call, (ok, text) in _run_calls(specs, reply.calls, max_result_chars, parallel, finish):
            run.calls.append((call.name, call.args, text[:PREVIEW_CHARS], ok))
            if ok and call.name == finish:
                run.answer = call.args
                return run
            errors = 0 if ok else errors + 1
            if errors >= max_tool_errors:
                run.stopped = f"{errors} tool errors in a row (max_tool_errors={max_tool_errors})"
                return run
            results.append((call.id, text, not ok))
    run.stopped = f"no answer after max_turns={max_turns} turns"
    return run


def _run_calls(
    specs: dict[str, _Tool], calls: list[ToolCall], limit: int, parallel: int, finish: str | None
) -> Iterator[tuple[ToolCall, tuple[bool, str]]]:
    """Each call of one turn with what came of it, in order. Up to
    ``parallel`` run at once: those before a call of ``finish``, which ends
    the run, so what comes after it is not started."""
    i = 0
    while i < len(calls):
        end = i
        while parallel > 1 and end < len(calls) and calls[end].name != finish:
            end += 1
        batch = calls[i:end]
        if len(batch) < 2:
            yield calls[i], _run_call(specs.get(calls[i].name), calls[i], limit)
            i += 1
            continue
        with ThreadPoolExecutor(max_workers=min(parallel, len(batch)), thread_name_prefix="exuvia-tool") as pool:
            yield from zip(batch, list(pool.map(lambda c: _run_call(specs.get(c.name), c, limit), batch)), strict=True)
        i = end


def _run_call(tool: _Tool | None, call: ToolCall, limit: int) -> tuple[bool, str]:
    """(ok, the text the model is sent) for one tool call."""
    if tool is None:
        return False, f"there is no tool {call.name!r}"
    if call.args is None:
        return False, call.parse_error or "the arguments were not a JSON object"
    try:
        args = call.args
        if tool.hints is not None:
            args = {k: _convert(tool.hints[k], v) if k in tool.hints else v for k, v in args.items()}
        value = tool.fn(**args)
    except Exception as e:  # noqa: BLE001 - the model sees what went wrong and can try again
        return False, _cut(f"{type(e).__name__}: {e}", limit)
    return True, _cut(value, limit)
