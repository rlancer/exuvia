"""What the project routes (``project_router`` in server.py and the
``routes_*`` modules it is made of) share: ``Ctx``, one loaded project; the
dependency that records who changed code (``X-Exuvia-Origin``); the 404 for
a node that is not there; and the request bodies more than one area takes."""

from __future__ import annotations

import contextvars
from dataclasses import dataclass
from typing import Any, Callable

from fastapi import HTTPException, Request
from pydantic import BaseModel

from .agent import Agent
from .workspace import Workspace, acting_as


# The FastAPI app handling the current request, bound by _AppContextMiddleware.
# Lets create_app / create_hub_app reuse one compiled list of APIRoutes per
# app shape instead of recompiling ~290 FastAPI/Pydantic routes on every start.
_current_app: contextvars.ContextVar[Any] = contextvars.ContextVar("exuvia_current_app", default=None)


class _AppContextMiddleware:
    """Outermost ASGI middleware that binds the serving FastAPI app."""

    def __init__(self, app: Any, fastapi_app: Any):
        self.app = app
        self.fastapi_app = fastapi_app

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] in ("http", "websocket"):
            tok = _current_app.set(self.fastapi_app)
            try:
                await self.app(scope, receive, send)
            finally:
                _current_app.reset(tok)
        else:
            await self.app(scope, receive, send)


def current_app() -> Any:
    return _current_app.get()


def current_state(attr: str) -> Any:
    return getattr(_current_app.get().state, attr)


class _StateProxy:
    """Attribute-forwarding proxy to a non-nullable object on ``app.state``."""

    def __init__(self, attr: str):
        object.__setattr__(self, "_attr", attr)

    def _target(self) -> Any:
        return getattr(_current_app.get().state, object.__getattribute__(self, "_attr"))

    def __getattr__(self, name: str) -> Any:
        return getattr(self._target(), name)

    def __setattr__(self, name: str, value: Any) -> None:
        setattr(self._target(), name, value)


def state_call(attr: str) -> Callable[..., Any]:
    """Callable forwarding to a function stored on ``app.state``."""

    def _call(*args: Any, **kwargs: Any) -> Any:
        return getattr(_current_app.get().state, attr)(*args, **kwargs)

    return _call


@dataclass
class Ctx:
    """One loaded project: its workspace and its agent."""

    ws: Workspace
    agent: Agent


async def _origin(request: Request) -> Any:
    """Code changed by this request is recorded as ``X-Exuvia-Origin``'s
    (a host can say ``ui`` or ``mcp``), or as ``api``."""
    with acting_as(request.headers.get("x-exuvia-origin") or "api"):
        yield


def _need(ws: Workspace, name: str) -> None:
    if name not in ws.graph.nodes and ws.project.path_for(name) is None:
        raise HTTPException(404, f"no node named {name}")


class FileWrite(BaseModel):
    source: str


class EnvVarReq(BaseModel):
    # None keeps the saved value (making a plain variable secret, or toggling locked).
    value: str | None = None
    secret: bool = True
    # None keeps the saved lock state on an existing plain variable (false for a new one).
    locked: bool | None = None


class EnvChangeApprove(BaseModel):
    # The proposed value the person was shown (request_env).
    value: str
