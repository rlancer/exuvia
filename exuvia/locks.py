"""Projects whose code is managed somewhere else.

A hub can hold a project whose code comes from outside it: a git
repository a deploy applies as a template on every start, say
(``PUT /api/projects/{id}/template``). An edit made on the hub would be
overwritten at the next sync, and until then would change what the project
does. ``EXUVIA_LOCKED_PROJECTS`` names such projects; for each the hub
refuses every change to its code and settings, whoever asks (an owner, an
admin, the operator's token, the agent, an MCP client), and says where the
code comes from. Everything else still works: reading it, its runs and
their history, outputs, publishing, queries and views.

The setting is a JSON object, project id to where its code comes from::

    EXUVIA_LOCKED_PROJECTS='{"etl": "git: acme/pipelines, folder etl"}'

or, with more to say, an object::

    {"etl": {"source": "git: acme/pipelines, folder etl",
             "run_confirm": "Runs here write the production warehouse."}}

``run_confirm`` makes the workbench ask before it starts a run, with that
text: for a project whose runs reach something that matters.

Read when the hub starts; a malformed value stops it with the reason. Only
the hub's own template route (an operator's) changes a locked project's
code, which is how its source keeps it current.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from typing import Any

ENV = "EXUVIA_LOCKED_PROJECTS"
MAX_TEXT = 300


@dataclass(frozen=True)
class Lock:
    """Why a project's code can't be changed here."""

    source: str
    run_confirm: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {"source": self.source, "run_confirm": self.run_confirm}

    def refusal(self, what: str = "this project") -> str:
        return (
            f"the code of {what} is managed outside this hub ({self.source}): it can't be changed here. "
            "Change it at its source; its runs, outputs and history still work here."
        )


def _text(project: str, key: str, value: Any, required: bool) -> str | None:
    if value is None and not required:
        return None
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_TEXT:
        raise SystemExit(f"{ENV}: {project}'s {key} must be text of 1-{MAX_TEXT} characters")
    return value.strip()


def parse(raw: str) -> dict[str, Lock]:
    """The locks ``raw`` (the setting's value) declares; SystemExit says what is wrong."""
    from .hub import PROJECT_ID

    if not raw.strip():
        return {}
    try:
        data = json.loads(raw)
    except ValueError as e:
        raise SystemExit(f"{ENV} must be a JSON object: {e}") from e
    if not isinstance(data, dict):
        raise SystemExit(f"{ENV} must be a JSON object of project id to where its code comes from")
    out: dict[str, Lock] = {}
    for project, spec in data.items():
        if not PROJECT_ID.match(project):
            raise SystemExit(f"{ENV}: {project!r} is not a project id")
        if isinstance(spec, str):
            spec = {"source": spec}
        if not isinstance(spec, dict) or set(spec) - {"source", "run_confirm"}:
            raise SystemExit(f"{ENV}: {project} must be text, or an object with source and run_confirm")
        source = _text(project, "source", spec.get("source"), True)
        assert source is not None
        out[project] = Lock(source, _text(project, "run_confirm", spec.get("run_confirm"), False))
    return out


def from_env() -> dict[str, Lock]:
    return parse(os.environ.get(ENV, ""))


# What a locked project still takes besides reads (GET), by its API path
# after /p/<id>/api: runs and their control, files put in a folder, rows entered in a table, publishing, the read-only
# POSTs (queries, presence, a view's refresh), what a view's page reports
# back, the agent (whose tools check the lock themselves, LOCKED_TOOLS) and
# the scheduler's tick. Everything else changes code or settings.
_ALLOWED = re.compile(
    r"^/("
    r"nodes/[^/]+/(run|publish|push|retract|files|filter)"
    r"|folders/[^/]+/(check|files|change|discard|erase)"
    r"|(views/[^/]+/)?tables/[^/]+/(rows|check|revert|publish)"
    r"|push-batches(/[^/]+(/(nodes/[^/]+|commit))?)?"
    r"|run|run-stale|cascade|backfill|runs/[^/]+/cancel|schedule/tick"
    r"|query(/export)?|views/[^/]+/query(/export)?|timeline/[^/]+/query(/export)?|presence"
    r"|views/[^/]+/(refresh|run|report|log|external-link|tasks/[^/]+/(claim|result))"
    r"|actions/[^/]+"
    r"|tools/[^/]+"
    r"|agent(/[^/]+(/cancel)?)?"
    r")$"
)


def allows(method: str, rest: str) -> bool:
    """Whether a locked project takes ``method`` on ``rest``, its API path
    after ``/api`` (``/nodes/x/run``)."""
    return method in ("GET", "HEAD", "OPTIONS") or bool(_ALLOWED.match(rest or "/"))


# The agent's tools that change something but not the code: runs, and rows of tables its code opens to agents. With
# agent.READ_TOOLS, all a locked project's agent and MCP clients may call.
LOCKED_TOOLS = frozenset({"run_node", "backfill", "cancel_run", "interact_view", "edit_rows"})


def refuse(locks: dict[str, Lock], project: str) -> None:
    """403 when ``project`` is locked: for the hub's own routes that change
    a project's settings (rename, delete, its group, its apps)."""
    lock = locks.get(project)
    if lock is not None:
        from fastapi import HTTPException

        raise HTTPException(403, {"message": lock.refusal(), "locked": lock.as_dict()})
