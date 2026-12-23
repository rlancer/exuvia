"""What the project routes (``project_router`` in server.py and the
``routes_*`` modules it is made of) share: ``Ctx``, one loaded project; the
dependency that records who changed code (``X-Exuvia-Origin``); the 404 for
a node that is not there; and the request bodies more than one area takes."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from fastapi import HTTPException, Request
from pydantic import BaseModel

from .agent import Agent
from .workspace import Workspace, acting_as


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
