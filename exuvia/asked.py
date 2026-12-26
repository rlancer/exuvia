"""What the built-in agent asks in its chat: a choice (the ``ask`` tool), or
one of the requests that wait for a person, drawn as a card they answer in
place: a variable's new value (request_env), a secret (request_secret) or
packages (request_packages).

The request itself lives where it always has (Workspace, Packages), so it can
be answered from the chat, the Settings page or an MCP client's link alike.
The conversation keeps what was asked (a ``tool_result`` event's ``asked``)
and, once a person answered, what they said, which the model is told with the
next message. A secret's value never comes near either.
"""

from __future__ import annotations

import json
import time
import uuid
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .workspace import Workspace

MAX_OPTIONS = 6
MAX_OPTION = 120  # characters: a button's worth
MAX_QUESTION = 500

# Offered in the built-in agent's chat only, like `show`: an MCP client asks its own way.
ASK_TOOL: dict[str, Any] = {
    "name": "ask",
    "description": (
        "Ask the user a question in this chat with a few answers to click (they can also write their own). Ends your turn: "
        "the answer comes as their next message."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "question": {"type": "string"},
            "options": {
                "type": "array",
                "items": {"type": "string"},
                "description": f"2 to {MAX_OPTIONS} short answers, each complete on its own, the one you recommend first",
            },
        },
        "required": ["question", "options"],
        "additionalProperties": False,
    },
}

# What the built-in agent is told beside the tool.
ASK_NOTE = """

## Asking in the chat
- When a request can be read in ways that lead to different work, and neither the project nor the conversation says which, ask with `ask`, before doing any of it. Don't ask what you can look up, or for leave to go on with what was asked. Don't write the question out as text too.
- `request_env`, `request_secret` and `request_packages` show the user a card in this chat to answer on. Only their click there approves it: what they write does not, and nothing you do can. Say in a sentence what it is for, do what doesn't depend on it, and end your turn: you are told when they have answered."""


def choice(args: dict[str, Any]) -> tuple[bool, str, dict[str, Any]]:
    """The ``ask`` tool: (whether it could be asked, what the model reads, ``{"asked": block}``)."""
    question = str(args["question"]).strip()
    options = list(dict.fromkeys(o for o in (" ".join(str(x).split()) for x in args["options"]) if o))
    if not question or len(question) > MAX_QUESTION:
        return False, f"INVALID_INPUT: `question` is one question, up to {MAX_QUESTION} characters", {}
    if not 2 <= len(options) <= MAX_OPTIONS:
        return False, f"INVALID_INPUT: `options` takes 2 to {MAX_OPTIONS} different answers", {}
    if long := next((o for o in options if len(o) > MAX_OPTION), None):
        return False, f"INVALID_INPUT: an option is up to {MAX_OPTION} characters: {long[:60]!r}... is {len(long)}", {}
    return True, "Asked. The user's answer comes as their next message.", block("choice", question=question, options=options)


def block(kind: str, **what: Any) -> dict[str, Any]:
    """The ``asked`` of a tool's result: ``name`` and ``at`` say which request it is."""
    return {"asked": {"id": uuid.uuid4().hex[:12], "kind": kind, **what}}


def key(what: dict[str, Any]) -> tuple[str, str, float]:
    """Which request a block is about: the same one asked for twice is one."""
    return what["kind"], what["name"], what["at"]


def _asked(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The requests in a conversation; a choice is answered by the next message."""
    return [e["asked"] for e in events if e.get("asked") and e["asked"]["kind"] != "choice"]


def record(events: list[dict[str, Any]], which: tuple[str, str, float], status: str, by: str | None) -> bool:
    """Keep a person's answer with the request in the conversation; False when it is not there."""
    found = [a for a in _asked(events) if key(a) == which]
    for a in found:
        a["answer"] = {"status": status, "by": by, "at": time.time()}
    return bool(found)


def untold(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The requests answered since the model was last told, each once."""
    news = {key(a): a for a in _asked(events) if a.get("answer") and not a.get("told")}
    return list(news.values())


def said(what: dict[str, Any], as_data: Any = json.dumps) -> str:
    """A person's answer, for the model."""
    kind, name, yes = what["kind"], what["name"], what["answer"]["status"] != "declined"
    if kind == "secret":
        return f"The user set the secret {name}: nodes read it from now on." if yes else f"The user will not set {name}."
    if kind == "packages":
        if yes:
            return f"The user approved installing {name}: running a node waits for the install."
        return f"The user declined installing {name}. Don't ask again unless they tell you to."
    if yes:
        return f"The user approved changing {name}: it is now {as_data(what['value'])} for runs started from now on."
    return f"The user declined changing {name} to {as_data(what['value'])}. Don't ask again unless they tell you to."


def states(ws: "Workspace", events: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Where each request of a conversation stands, by its block's id:
    ``waiting`` (a variable's with its value now), ``approved``, ``set`` or
    ``declined`` (with who and when, if it was answered as a request),
    ``replaced`` (asked again since, differently) or ``gone`` (taken back, or
    the server restarted: requests wait in its memory)."""
    out: dict[str, dict[str, Any]] = {}
    env: dict[str, Any] | None = None
    for a in _asked(events):
        if a.get("answer"):
            out[a["id"]] = a["answer"]
        elif a["kind"] == "packages":
            out[a["id"]] = {"status": "waiting" if ws.packages.waits(a["request"], a["at"]) else "gone"}
        else:
            env = env or ws.env_state()
            out[a["id"]] = _variable(env, a)
    return out


def _variable(env: dict[str, Any], a: dict[str, Any]) -> dict[str, Any]:
    waiting = next((r for r in env["changes" if a["kind"] == "env" else "requests"] if r["name"] == a["name"]), None)
    if waiting is not None:
        if waiting["at"] != a["at"]:
            return {"status": "replaced"}
        return {"status": "waiting", **{k: waiting[k] for k in ("current", "source") if k in waiting}}
    # The project's own comes first, then what overrides what among the ones it is given.
    now = next((v for v in (*env["variables"], *env["inherited"]) if v["name"] == a["name"] and not v.get("overridden")), None)
    has_it = now is not None and now["readable"] and (a["kind"] == "secret" or (not now["secret"] and now["value"] == a["value"]))
    return {"status": "set" if has_it else "gone"}
