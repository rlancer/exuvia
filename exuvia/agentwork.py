"""What an outside agent (an MCP client, ``exuvia tool``) is doing in a
project right now, for the workbench to show while it works.

Every tool call with the origin ``mcp`` (agent.Agent.call_tool) starts and
ends here. Each change goes out on the project's event stream as
``{"type": "agent_work", "work": {...}}``, the whole state, and the stream's
``hello`` carries it too, so a tab opened mid-work sees it at once:

* ``active``: the calls going on now, each ``{id, tool, node, by, since}``;
* ``recent``: the last RECENT calls that ended, newest first, each
  ``{tool, node, by, ok, at}``;
* ``last_at``: when a call last started or ended (epoch seconds), or None.

An agent works in a string of short calls with its model thinking between
them, so "working" is more than "a call is going on": the workbench counts
the agent busy until LINGER_S after its last call, and so does a hub's home
page (``busy``). ``by`` is the person the call signed in as (their name), or
None: a hub nobody signs in to, the API token. Someone let in by a share
link alone gets the state without names (``shown``).

Like presence.py, it lives in the process and nothing is written anywhere.
"""

from __future__ import annotations

import itertools
import threading
import time
from collections import deque
from typing import Any, Callable

from . import auth

# How many ended calls the state keeps.
RECENT = 12
# How long after its last call an agent still counts as working: the time its
# model takes to think between calls, mostly. ui/src/agentWork.ts has the same.
LINGER_S = 20.0
# Arguments that name what a call is on, in the order they are looked for.
_ON = ("name", "node", "view", "helper", "path", "stage", "tag")


def _on(args: Any) -> str | None:
    """What a call is on (a node, view, helper ...), from its arguments."""
    if not isinstance(args, dict):
        return None
    for k in _ON:
        v = args.get(k)
        if isinstance(v, str) and v:
            return v[:128]
    return None


class AgentWork:
    def __init__(self, publish: Callable[[dict[str, Any]], None]):
        self.publish = publish
        self._active: dict[int, dict[str, Any]] = {}
        self._recent: deque[dict[str, Any]] = deque(maxlen=RECENT)
        self._last: float | None = None
        self._ids = itertools.count(1)
        self._lock = threading.Lock()

    def start(self, tool: str, args: Any) -> int:
        """A call of ``tool`` began, as the request's person: its id, for ``end``."""
        now = time.time()
        with self._lock:
            cid = next(self._ids)
            self._active[cid] = {"id": cid, "tool": tool, "node": _on(args), "by": auth.current_id(), "since": now}
            self._last = now
        self._send()
        return cid

    def end(self, cid: int, ok: bool) -> None:
        now = time.time()
        with self._lock:
            call = self._active.pop(cid, None)
            if call is None:
                return
            self._recent.appendleft({"tool": call["tool"], "node": call["node"], "by": call["by"], "ok": bool(ok), "at": now})
            self._last = now
        self._send()

    def state(self) -> dict[str, Any]:
        with self._lock:
            return {
                "active": sorted(self._active.values(), key=lambda c: c["id"]),
                "recent": list(self._recent),
                "last_at": self._last,
            }

    def busy(self) -> dict[str, Any] | None:
        """For a hub's home page: who is working and on what, while a call is
        going on or for LINGER_S after the last one; None when nobody is."""
        s = self.state()
        latest = s["active"][-1] if s["active"] else (s["recent"][0] if s["recent"] else None)
        if latest is None or (not s["active"] and time.time() - (s["last_at"] or 0) > LINGER_S):
            return None
        return {"tool": latest["tool"], "node": latest["node"], "by": latest["by"], "at": s["last_at"],
                "calls": len(s["active"])}

    @staticmethod
    def shown(state: dict[str, Any], *, by_link: bool) -> dict[str, Any]:
        """``state`` as a viewer may see it: without names for someone let in
        by a share link alone (presence.py does the same)."""
        if not by_link:
            return state
        return {
            **state,
            "active": [{**c, "by": None} for c in state["active"]],
            "recent": [{**c, "by": None} for c in state["recent"]],
        }

    def _send(self) -> None:
        self.publish({"type": "agent_work", "work": self.state()})
