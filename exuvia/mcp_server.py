"""exuvia as an MCP server (``exuvia mcp``).

Gives any MCP client (Claude Code, Claude Desktop, Cursor, ...) the same tools
the built-in agent has (agent.TOOL_SPECS): list, read and write nodes, helpers
and views, arrange nodes in stages, run a node and follow or cancel its runs,
query outputs, define parameters, browse and restore revisions, tag the
project's code, see packages and secrets by name, and read exuvia's docs. The
server's ``instructions`` say in a few lines what exuvia is and to read the
``guide`` tool, which returns how exuvia works with this project's parameters
and notes: whole, one topic, or one tool's schema (guide.py).

With ``--compact`` (``?mode=compact`` over HTTP) the client gets the tools
nearly every task uses, and the rest behind ``read`` and ``write``
(guide.compact_tools): for a client that puts every tool's schema in the
model's context, where the whole list is some 10,000 tokens of each request.

Three ways to reach projects:

* ``exuvia mcp DIR``: open the project in this process. Nothing else needs to
  be running. Schedules don't fire here (``exuvia serve`` runs them).
* ``exuvia mcp --url URL``: relay to a running ``exuvia serve`` (``URL`` is
  its address) or one hub project (``URL`` is ``<hub>/p/<project>``) through
  ``POST /api/tools/{name}``. The server stays the only process that owns the
  project, so its UI shows every change as it happens. If nothing answers at
  ``URL``, the relay starts anyway and each tool call says how to start the
  workbench.
* ``exuvia mcp --url HUB``: a hub's address (its ``/healthz`` says ``"mode":
  "hub"``) relays to every project on it: ``list_projects`` and
  ``create_project`` and ``fork_project``, the tools that organize the hub (groups, moving a
  project between groups, sharing; ORGANIZE_TOOLS), and each project tool
  takes a ``project`` argument.

``EXUVIA_API_TOKEN`` is sent as a bearer token when set: the server's shared
API token, or a person's agent token (``exv_...``, made in the hub's Connect
agent), which signs the session in as them.

Changes and runs are recorded with the origin ``mcp``.

The servers themselves also speak MCP over HTTP at ``/mcp`` (mcp_http.py), so
a client that supports remote servers needs none of this; the relay is for
clients that only run commands, and for reading the token from a file.
"""

from __future__ import annotations

import asyncio
import json
import os
import shlex
import sys
from collections.abc import Awaitable, Callable, Iterator
from pathlib import Path
from dataclasses import dataclass
from typing import Any

from .guide import (
    BRIEF_MAX, TOOL_ARG, TOPIC_ARG, clip, compact_tools, expand_call, guide_args, integrations_line, tool_answer, topic_problem, topic_text, topics_line,
)

ORIGIN = "mcp"
GUIDE_TOOL = {
    "name": "guide",
    "description": (
        "How exuvia works and how to write this project's nodes, helpers, views and parameters, "
        "with the project's own parameters and notes. Read it, or the `topic` of the task, before you write or "
        "change anything."
    ),
    "input_schema": {
        "type": "object", "properties": {"topic": TOPIC_ARG, "tool": TOOL_ARG}, "additionalProperties": False,
    },
}
REMOTE_TIMEOUT = 900.0  # a run_node call waits for the run to finish (wait_seconds, at most 900)
# While a tool call is still going, a progress notification this often (when
# the client asked for progress), so a client that times out idle calls
# does not give up on a long run_node.
HEARTBEAT_S = 15.0

# A hub's own tools (HubBackend), besides every project tool with a `project` argument.
# Keep this short: it is repeated on ~60 project tools in hub_tool_list. The full
# project-selection rule lives in hub_instructions, list_projects, and NO_PROJECT.
PROJECT_ARG = {
    "type": "string",
    "description": "Project id (from list_projects); ask them first if unclear.",
}
OPTIONAL_PROJECT_ARG = {
    "type": "string",
    "description": "Optional project id (from list_projects) to include connection status.",
}
# Project tools that also work hub-wide without a `project` argument.
HUB_OPTIONAL_PROJECT = frozenset({"describe_integration"})
# A project tool called without `project`, on a hub.
NO_PROJECT = (
    "INVALID_INPUT: name the project as `project` (its id; list_projects shows them). "
    "If the user has not said which project, ask them; don't pick one yourself."
)
HUB_TOOLS: list[dict[str, Any]] = [
    {
        "name": "list_projects",
        "description": (
            "The projects on this exuvia hub (id, name, number of nodes, and connected hub integration ids "
            "when integrations are configured), the templates a new one can start from, and the hub's "
            "configured integrations catalog when any exist. Every other tool works in one project, named "
            "by its `project` argument (except `guide` and `describe_integration`, where `project` is optional). "
            "The list is not a choice: its order means nothing, so when the user has not said which project to "
            "work in, show them the projects and ask."
        ),
        "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "create_project",
        "description": (
            "Create a project on this hub, empty, from a template, or from another hub's export (`from_export`, "
            "the link export_project gave there), and return its id and workbench URL. From an export it is a copy: "
            "every schedule starts paused, and its variables are asked for again by name (the answer's `needs`). "
            "Ask the user before creating one they did not ask for."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "id": {
                    "type": "string",
                    "description": (
                        "1-64 letters, digits, `-` or `_`, starting with a letter or digit; it is in the project's URL. "
                        "Leave it out for one made from the name (a hub that picks ids itself takes none)."
                    ),
                },
                "name": {"type": "string", "description": "A display name (defaults to the id)."},
                "template": {"type": "string", "description": "A template from list_projects to start from."},
                "from_export": {
                    "type": "string",
                    "description": (
                        "An export link (export_project's `url`, on this hub or another) to make the project from; "
                        "this hub downloads it. Not with `template`. A full export needs a hub admin here."
                    ),
                },
                "group": {"type": "string", "description": "A group id (list_groups) to start it in; needs editor on the group."},
                "access": {
                    "type": "string", "enum": ["private", "view", "edit"],
                    "description": "On a hub with sharing: what everyone else signed in gets (default: the hub's).",
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "fork_project",
        "description": (
            "Copy a project's code into a new project the user owns, to change without touching the original. "
            "Only the code comes along: no run history or outputs, no secrets (their names are asked for in the "
            "copy's environment), no group or sharing, and every schedule starts paused. Returns what the copy "
            "still needs. Ask the user before making one they did not ask for."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "project": {"type": "string", "description": "The project to copy, as list_projects shows it."},
                "id": {"type": "string", "description": "The copy's id: 1-64 letters, digits, `-` or `_` (default: one made from its name)."},
                "name": {"type": "string", "description": "The copy's display name (default: \"Copy of <name>\")."},
                "group": {"type": "string", "description": "A group id (list_groups) to start it in; needs editor on the group."},
                "access": {
                    "type": "string", "enum": ["private", "view", "edit"],
                    "description": "On a hub with sharing: what everyone else signed in gets (default: the hub's).",
                },
            },
            "required": ["project"],
            "additionalProperties": False,
        },
    },
    {
        "name": "export_project",
        "description": (
            "A link to download a project as an export (.zip): to copy it to another hub (pass the link to "
            "create_project's `from_export` there) or to keep a backup (download it, e.g. with curl). The link lasts "
            "10 minutes, needs no sign-in, and stops working once the project's code changes. `code` (anyone who can "
            "edit it): nodes, helpers, views, docs, stages, parameters, exuvia.json, pyproject.toml and uv.lock. "
            "`full` (a hub admin): the code with its history, runs, outputs and sharing, to move a project between "
            "hubs. Neither carries a variable's value, only names. Treat the link as a password while it lasts."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "project": {"type": "string", "description": "The project to export, as list_projects shows it."},
                "tier": {"type": "string", "enum": ["code", "full"], "description": "code (default) or full (hub admins)."},
            },
            "required": ["project"],
            "additionalProperties": False,
        },
    },
]

# Organizing a hub: groups and who can open what. Both hub backends answer
# these through the hub's own HTTP API (HubBackend over the network,
# mcp_http.HubLocalBackend in process), so the API's permission checks and
# answers are the tools' too.
_GROUP_ARG = {"type": "string", "description": "The group's id, as list_groups shows it."}
_WHO = {
    "user": {"type": "string", "description": "A user id (list_people finds it)."},
    "email": {"type": "string", "description": "Or an email, for someone who may not have signed in yet."},
}
_SHARE_ROLE = {
    "type": "string", "enum": ["viewer", "editor", "none"],
    "description": "viewer: can open; editor: can change and run; none: take them off.",
}
ORGANIZE_TOOLS: list[dict[str, Any]] = [
    {
        "name": "list_people",
        "description": "People who sign in to this hub whose name or email contains `query`: their user ids, for sharing.",
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Part of a name or email (empty: anyone)."},
                "limit": {"type": "integer", "description": "At most this many (default 20, at most 100)."},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "list_groups",
        "description": (
            "The groups you have a role on. A group is a folder of projects: its people get their group role "
            "(viewer or editor) on every project in it, and its projects share its environment variables."
        ),
        "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "get_group",
        "description": "A group: its owner, its people and their roles, its projects, and its variables' names.",
        "input_schema": {"type": "object", "properties": {"group": _GROUP_ARG}, "required": ["group"], "additionalProperties": False},
    },
    {
        "name": "create_group",
        "description": "Create a group, owned by you, and return it. Ask the user before creating one they did not ask for.",
        "input_schema": {
            "type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"], "additionalProperties": False,
        },
    },
    {
        "name": "update_group",
        "description": "Rename a group, or hand it to another owner (who must be a user; you stay on as an editor). Owner only.",
        "input_schema": {
            "type": "object",
            "properties": {
                "group": _GROUP_ARG,
                "name": {"type": "string", "description": "The new name."},
                "owner": {"type": "string", "description": "The new owner's user id. Confirm with the user first."},
            },
            "required": ["group"],
            "additionalProperties": False,
        },
    },
    {
        "name": "delete_group",
        "description": (
            "Delete a group and its variables (secrets included); its projects stay, outside any group, and its "
            "people lose the access the group gave them. It can't be undone: confirm with the user first. Owner only."
        ),
        "input_schema": {"type": "object", "properties": {"group": _GROUP_ARG}, "required": ["group"], "additionalProperties": False},
    },
    {
        "name": "set_group_member",
        "description": (
            "Add someone to a group, change their role, or (role `none`) take them off; their group role applies "
            "to every project in the group. Give `user` or `email`. Owner only (anyone may take themselves off)."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"group": _GROUP_ARG, **_WHO, "role": _SHARE_ROLE},
            "required": ["group", "role"],
            "additionalProperties": False,
        },
    },
    {
        "name": "set_project_group",
        "description": (
            "Put a project in a group, move it to another, or (`group`: null) take it out. Adding needs ownership "
            "of the project and editor on the group. The group's people get their role on the project, and "
            "everyone who can edit the project can read the group's secrets: say so to the user first."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "project": PROJECT_ARG,
                "group": {"type": ["string", "null"], "description": "A group id, or null to take the project out of its group."},
            },
            "required": ["project", "group"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_project_sharing",
        "description": (
            "Who can open a project: its owner, general access (what everyone else signed in gets), the people it "
            "is shared with, and its group. On a hub with sharing."
        ),
        "input_schema": {"type": "object", "properties": {"project": PROJECT_ARG}, "required": ["project"], "additionalProperties": False},
    },
    {
        "name": "set_project_member",
        "description": "Share a project with someone, change their role, or (role `none`) stop sharing with them. Give `user` or `email`. Owner only.",
        "input_schema": {
            "type": "object",
            "properties": {"project": PROJECT_ARG, **_WHO, "role": _SHARE_ROLE},
            "required": ["project", "role"],
            "additionalProperties": False,
        },
    },
    {
        "name": "set_project_access",
        "description": (
            "Change a project's general access (`private`: only people it is shared with; `view` or `edit`: "
            "everyone signed in), or hand it to another owner (you stay on as an editor; confirm with the user "
            "first). Owner only."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "project": PROJECT_ARG,
                "access": {"type": "string", "enum": ["private", "view", "edit"]},
                "owner": {"type": "string", "description": "The new owner's user id."},
            },
            "required": ["project"],
            "additionalProperties": False,
        },
    },
]
HUB_TOOLS += ORGANIZE_TOOLS
# The hub tools answered through the hub's HTTP API (hub_api_call).
HUB_API_TOOLS = {"create_project", "fork_project", "export_project", *(t["name"] for t in ORGANIZE_TOOLS)}
# The hub's own tools that change nothing (the project tools': agent.READ_TOOLS).
# The tools about who a project is shared with: a hub without sharing
# (server.py `sharing_store`) can only refuse them, so it does not offer them.
SHARING_TOOLS = frozenset({"get_project_sharing", "set_project_member", "set_project_access"})
HUB_READ_TOOLS = {"list_projects", "list_people", "list_groups", "get_group", "get_project_sharing"}

# Confirming the project. An agent on a whole hub picks the project itself, so
# before its first change to one the hub makes it say which project that is
# and hear the user agree: the change is refused (CONFIRM_PROJECT) until the
# agent calls confirm_project with it. Reads need no confirmation. A confirmed
# project stays so while the agent keeps working in it, and lapses after
# CONFIRM_IDLE_S without a call there. Making a project (create_project,
# fork_project) confirms the new one. An endpoint bound to one project
# (``<hub>/p/<project>/mcp``, ``exuvia serve``, ``exuvia mcp DIR``) has nothing
# to choose between and asks nothing.
CONFIRM_IDLE_S = 1800.0
CONFIRM_TOOL: dict[str, Any] = {
    "name": "confirm_project",
    "description": (
        "Confirm the project you are about to change, once the user has agreed it is the one they mean. Every "
        "change to a project on this hub (writing, deleting or running anything, its sharing) is refused with "
        "CONFIRM_PROJECT until you call this with that project. Before you call it, tell the user the project's "
        "name, id and workbench link (list_projects or the refusal gives them) and ask whether that is the project "
        "they mean; never call it on their behalf without asking. Returns the project's name, id and link: "
        "say them to the user again as you start. It lasts while you keep working in the project and lapses after "
        f"{int(CONFIRM_IDLE_S // 60)} minutes without a call there."
    ),
    "input_schema": {
        "type": "object",
        "properties": {"project": {"type": "string", "description": "The project's id, as list_projects shows it."}},
        "required": ["project"],
        "additionalProperties": False,
    },
}
CONFIRM_PROJECTS_TOOL: dict[str, Any] = {
    "name": "confirm_projects",
    "description": (
        "Confirm a specific set of projects you are about to change in one step, once the user has reviewed "
        "and approved that exact list (for example, rerunning checks across several projects). Before you call "
        "it, show each project's name, id and workbench link together (list_projects gives them), let the user "
        "narrow the list, and confirm only the projects they approved; never call it on their behalf without "
        "asking, and never pass wildcards or try to select every project implicitly. Keep using confirm_project "
        "for a single project. Each approved project keeps its own "
        f"{int(CONFIRM_IDLE_S // 60)}-minute inactivity timer (activity in one does not extend another), and "
        "normal permission checks still apply on every call. Returns a status for each requested project so you "
        "can report which ones are confirmed and which still need attention."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "projects": {
                "type": "array",
                "items": {"type": "string"},
                "minItems": 1,
                "description": "Explicit project ids on this hub, as list_projects shows them (no wildcards).",
            },
        },
        "required": ["projects"],
        "additionalProperties": False,
    },
}
HUB_TOOLS.insert(1, CONFIRM_TOOL)
HUB_TOOLS.insert(2, CONFIRM_PROJECTS_TOOL)
HUB_TOOL_NAMES = frozenset(t["name"] for t in HUB_TOOLS)
# The hub tools that change a project (its group or who can open it): confirmed first, as project tools are.
HUB_PROJECT_CHANGES = {"set_project_group", "set_project_member", "set_project_access"}


def needs_confirm(name: str) -> bool:
    """Whether hub tool ``name`` changes a project: a project tool that is
    not read-only, or one of HUB_PROJECT_CHANGES."""
    from .agent import READ_TOOLS

    if name in HUB_PROJECT_CHANGES:
        return True
    return name not in READ_TOOLS and name not in PROJECT_FREE and name not in HUB_TOOL_NAMES and name != "guide"


class Confirmed:
    """The projects an agent has confirmed (confirm_project / confirm_projects),
    by who it signs in as (``who``: a person's name, "" for the API token or
    nobody), each with when it was last confirmed or worked in. A relay
    (``exuvia mcp --url``) is one agent's session and keeps its own; the hub's
    ``/mcp`` serves every client statelessly and keeps one per person, in the
    process."""

    def __init__(self) -> None:
        self._at: dict[tuple[str, str], float] = {}

    def ok(self, who: str, project: str) -> bool:
        import time

        at = self._at.get((who, project))
        return at is not None and time.monotonic() - at < CONFIRM_IDLE_S

    def confirm(self, who: str, project: str) -> None:
        """Confirmed now, or worked in now (which keeps it confirmed)."""
        import time

        now = time.monotonic()
        self._at[(who, project)] = now
        for k, at in list(self._at.items()):  # forget the lapsed
            if now - at >= CONFIRM_IDLE_S:
                del self._at[k]


def unconfirmed(project: str, name: str, workbench: str, title: str | None = None) -> str:
    """The refusal of a change to ``project`` the agent has not confirmed."""
    called = f'"{title}" ({project})' if title and title != project else project
    return (
        f"CONFIRM_PROJECT: {name} would change project {called} on this hub, at {workbench}, and you have not "
        "confirmed it is the project the user means. Nothing was changed. Tell the user that project's name, id and "
        "link, ask whether it is the one they want you to work in, and wait for their answer. If they say yes, call "
        f'confirm_project with project "{project}", then call {name} again. If they mean another project, work there '
        "instead (list_projects shows them). Never confirm a project on the user's behalf."
    )


def _confirm_entry(entry: dict[str, Any], workbench: str) -> dict[str, Any]:
    out = {k: entry.get(k) for k in ("id", "name", "description", "nodes") if entry.get(k) not in (None, "")}
    owner = entry.get("owner")
    if isinstance(owner, dict) and owner.get("name"):
        out["owner"] = owner["name"]
    out["workbench"] = workbench
    return out


def confirm_answer(entry: dict[str, Any], workbench: str) -> str:
    """confirm_project's answer: the project, from the hub's listing."""
    out = _confirm_entry(entry, workbench)
    out["message"] = (
        f"Confirmed: you may change {entry.get('name') or entry['id']} ({entry['id']}) while you keep working in it "
        f"(it lapses after {int(CONFIRM_IDLE_S // 60)} minutes without a call there). Tell the user you are starting "
        "in it, with its link: its workbench lights up while you work."
    )
    return json.dumps(out, indent=1)


def parse_confirm_projects(raw: Any) -> tuple[list[Any] | None, str | None]:
    """Validate and deduplicate ``confirm_projects``'s ``projects`` argument."""
    if not isinstance(raw, list) or not raw:
        return None, "projects must be a non-empty list of explicit project ids on this hub (no wildcards): list_projects shows them"
    seen: set[str] = set()
    ordered: list[Any] = []
    for item in raw:
        if isinstance(item, str):
            if item in seen:
                continue
            seen.add(item)
        ordered.append(item)
    return ordered, None


def invalid_project_reason(project: Any) -> str | None:
    """Why ``project`` is not a valid explicit project id for confirm_projects, or None."""
    from .hub import PROJECT_ID

    if isinstance(project, str) and any(c in project for c in "*?"):
        return f"wildcards like {project!r} are not allowed: pass explicit project ids as list_projects shows them"
    if not isinstance(project, str) or not PROJECT_ID.match(project):
        return f"invalid project id {project!r}: pass explicit project ids as list_projects shows them"
    return None


def confirm_projects_answer(results: list[dict[str, Any]]) -> tuple[bool, str]:
    """``confirm_projects``'s structured per-project answer."""
    confirmed = [r["id"] for r in results if r["status"] == "confirmed"]
    attention = [r["id"] for r in results if r["status"] != "confirmed"]
    mins = int(CONFIRM_IDLE_S // 60)
    if confirmed and not attention:
        msg = (
            f"Confirmed {len(confirmed)} project(s): {', '.join(confirmed)} (each lapses after {mins} minutes "
            "without a call in that project; activity in one does not extend another). Tell the user which projects "
            "you are starting in, with their links."
        )
    elif confirmed:
        msg = (
            f"Confirmed {len(confirmed)} project(s) ({', '.join(confirmed)}); {len(attention)} still need attention "
            f"({', '.join(str(x) for x in attention)}). Each confirmed project keeps its own {mins}-minute inactivity "
            "timer."
        )
    else:
        msg = f"No projects were confirmed; {len(attention)} need attention ({', '.join(str(x) for x in attention)})."
    return bool(confirmed), json.dumps(
        {"confirmed": confirmed, "needs_attention": attention, "projects": results, "message": msg},
        indent=1,
    )


def made_project(name: str, ok: bool, text: str) -> str | None:
    """The id of the project create_project or fork_project just made, if it did."""
    if not ok or name not in ("create_project", "fork_project"):
        return None
    try:
        answer = json.loads(text)
    except ValueError:
        return None
    pid = answer.get("id") if isinstance(answer, dict) else None
    return pid if isinstance(pid, str) else None


def read_only(name: str) -> bool:
    """Whether tool ``name`` only reads, for MCP's ``readOnlyHint``: clients
    use it to call a tool without asking the person first. A name this
    install does not know (a relayed server's newer tool) counts as one that
    changes something."""
    from .agent import READ_TOOLS

    return name == "guide" or name in READ_TOOLS or name in HUB_READ_TOOLS
HUB_GUIDE_TOOL = {
    "name": "guide",
    "description": (
        "With `project`: how exuvia works and how to write that project's nodes, helpers, views and parameters, "
        "with the project's own parameters and notes; read it, or the `topic` of the task, before you write or change "
        "anything there. Without: how this hub works and its projects."
    ),
    "input_schema": {
        "type": "object", "properties": {"project": PROJECT_ARG, "topic": TOPIC_ARG, "tool": TOOL_ARG},
        "additionalProperties": False,
    },
}


# Project tools that are about exuvia, not a project: a hub offers them
# without a `project` argument and answers them itself.
PROJECT_FREE = {"docs", "version"}


def with_local_tools(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """A server's tool list plus the PROJECT_FREE tools this install answers
    itself, for a relay to an older server that does not list them."""
    from .agent import TOOLS

    have = {t["name"] for t in tools}
    return [*tools, *(
        {"name": t["name"], "description": t["description"], "input_schema": t["input_schema"]}
        for t in TOOLS if t["name"] in PROJECT_FREE and t["name"] not in have
    )]


async def project_free(name: str, args: dict[str, Any], command: str, target: str = "<folder>") -> tuple[bool, str]:
    """A PROJECT_FREE tool, answered by this process: the docs of this
    install, or its version (``command`` and ``target``: what it runs, for
    the uvx update command)."""
    import json

    from .agent import _validate

    problem = _validate(name, args)
    if problem:
        return False, f"INVALID_INPUT: {problem}"
    if name == "docs":
        from . import docs

        return docs.tool(args)
    from . import about

    return True, json.dumps(await about.about(args.get("refresh") is True, command, target))


async def relay_version(server: tuple[bool, str], url: str, args: dict[str, Any]) -> tuple[bool, str]:
    """``version`` through a relay (``exuvia mcp --url``): the server's answer
    (``server``: its ``version`` tool's result) and this machine's exuvia,
    which runs the relay and can be another version."""
    import json

    ok, local = await project_free("version", args, "mcp", f"--url {url}")
    if not ok:
        return ok, local
    s_ok, s_text = server
    try:
        srv = json.loads(s_text) if s_ok else {"error": s_text}
    except ValueError:
        srv = {"error": s_text}
    return True, json.dumps({
        "server": {"url": url, **srv},
        "this_machine": json.loads(local),
        "note": (
            "`server` is the exuvia at that URL: its `upgrade` runs where that server runs (null: whoever runs it "
            "deploys the new image). `this_machine` is the `exuvia mcp` this client starts, the `exuvia` command "
            "on the user's machine; after updating it, the MCP client has to restart it."
        ),
    })


# A request to the hub's HTTP API: (method, path, JSON body, query) ->
# (status, the answer's JSON, or its text when it is not JSON).
HubRequest = Callable[[str, str, Any, "dict[str, Any] | None"], Awaitable[tuple[int, Any]]]


def _api_error(status: int, body: Any) -> str:
    detail = body.get("detail", body) if isinstance(body, dict) else body
    if not isinstance(detail, str):
        detail = json.dumps(detail)
    if status == 404 and detail.startswith("Not Found"):
        detail += " (this hub's exuvia may be too old for this tool: ask whoever runs it to upgrade)"
    return f"HTTP {status}: {detail[:2000]}"


async def hub_api_call(name: str, args: dict[str, Any], request: HubRequest, base_url: str) -> tuple[bool, str]:
    """A HUB_API_TOOLS tool, as the request to the hub's HTTP API that the
    hub's own UI makes (``base_url``: the hub's address, for links)."""
    from urllib.parse import quote

    from .hub import PROJECT_ID
    from .sharing import email_principal, user_principal

    def arg(key: str, required: bool = False) -> str | None:
        v = args.get(key)
        if v is None and not required:
            return None
        if not isinstance(v, str) or not v.strip():
            raise ValueError(f"`{key}` is {'required and ' if required else ''}a non-empty string")
        return v.strip()

    # Ids go in the request's path, which the server routes after decoding
    # it, so quoting alone would let a `/` through: check them instead.
    def seg(key: str) -> str:
        v = arg(key, True) or ""
        if not PROJECT_ID.match(v):
            raise ValueError(f"no {key} {v}: list_groups shows them")
        return v

    def project() -> str:
        p = arg("project", True) or ""
        if not PROJECT_ID.match(p):
            raise ValueError(f"no project {p} on this hub: list_projects shows them")
        return p

    def member(base: str) -> tuple[str, str, Any]:
        user, email, role = arg("user"), arg("email"), arg("role", True)
        if (user is None) == (email is None):
            raise ValueError("give one of `user` (a user id: list_people) or `email`")
        if "/" in (user or email or ""):
            raise ValueError(f"no user {user or email}")
        if role == "none":
            principal = user_principal(user) if user else email_principal(email or "")
            return "DELETE", f"{base}/people/{quote(principal, safe='')}", None
        return "PUT", f"{base}/people", {"user": user, "email": email, "role": role}

    try:
        query: dict[str, Any] | None = None
        body: Any = None
        if name == "create_project":
            method, path = "POST", "/api/projects"
            body = {k: arg(k) for k in ("id", "name", "template", "from_export", "group", "access") if args.get(k) is not None}
        elif name == "export_project":
            tier = arg("tier") or "code"
            method, path, body = "POST", f"/api/projects/{project()}/export", {"tier": tier}
        elif name == "fork_project":
            method, path = "POST", f"/api/projects/{project()}/fork"
            body = {k: arg(k) for k in ("id", "name", "group", "access") if args.get(k) is not None}
        elif name == "list_people":
            limit = args.get("limit", 20)
            if isinstance(limit, bool) or not isinstance(limit, int):
                raise ValueError("`limit` is a whole number")
            method, path, query = "GET", "/api/people", {"q": args.get("query") or "", "limit": limit}
        elif name == "list_groups":
            method, path = "GET", "/api/groups"
        elif name == "get_group":
            method, path = "GET", f"/api/groups/{seg('group')}"
        elif name == "create_group":
            method, path, body = "POST", "/api/groups", {"name": arg("name", True)}
        elif name == "update_group":
            body = {k: arg(k) for k in ("name", "owner") if args.get(k) is not None}
            if not body:
                raise ValueError("give `name`, `owner` or both")
            method, path = "PATCH", f"/api/groups/{seg('group')}"
        elif name == "delete_group":
            method, path = "DELETE", f"/api/groups/{seg('group')}"
        elif name == "set_group_member":
            method, path, body = member(f"/api/groups/{seg('group')}")
        elif name == "set_project_group":
            if "group" not in args:
                raise ValueError("`group` is required: a group id, or null to take the project out of its group")
            method, path, body = "PUT", f"/api/projects/{project()}/group", {"group": arg("group")}
        elif name == "get_project_sharing":
            method, path = "GET", f"/api/projects/{project()}/sharing"
        elif name == "set_project_member":
            method, path, body = member(f"/api/projects/{project()}/sharing")
        elif name == "set_project_access":
            pid = project()
            body = {"general": arg("access"), "owner": arg("owner")}
            body = {k: v for k, v in body.items() if v is not None}
            if not body:
                raise ValueError("give `access`, `owner` or both")
            method, path = "PATCH", f"/api/projects/{pid}/sharing"
        else:
            raise ValueError(f"unknown tool {name}")
    except ValueError as e:
        return False, f"INVALID_INPUT: {e}"
    status, answer = await request(method, path, body, query)
    email = args.get("email")
    if status == 404 and method == "DELETE" and name in ("set_group_member", "set_project_member") and email:
        # Shared by the email of someone in the user list: stored as that user.
        s, people = await request("GET", "/api/people", None, {"q": email.strip(), "limit": 100})
        uid = next((p["id"] for p in (people.get("people", []) if s == 200 and isinstance(people, dict) else [])
                    if (p.get("email") or "").lower() == email.strip().lower()), None)
        if uid is not None:
            status, answer = await request(method, path.rsplit("/", 1)[0] + "/" + quote(user_principal(uid), safe=""), None, None)
    if not 200 <= status < 300:
        return False, _api_error(status, answer)
    if name in ("create_project", "fork_project") and isinstance(answer, dict) and "id" in answer:
        answer = {**answer, "workbench": f"{base_url}/p/{answer['id']}/"}
    if name == "export_project" and isinstance(answer, dict) and isinstance(answer.get("path"), str) and base_url:
        answer = {**answer, "url": f"{base_url}{answer['path']}"}
    return True, json.dumps(answer, separators=(",", ":"))


def hub_tool_list(project_tools: list[dict[str, Any]], hidden: frozenset[str] = frozenset()) -> list[dict[str, Any]]:
    """A hub's tools: its own but ``hidden``, then each project tool with a
    required ``project`` (or optional for HUB_OPTIONAL_PROJECT; PROJECT_FREE as they are)."""
    out = [t for t in HUB_TOOLS if t["name"] not in hidden]
    for t in project_tools:
        if t["name"] in PROJECT_FREE:
            out.append({"name": t["name"], "description": t["description"], "input_schema": t["input_schema"]})
            continue
        schema = dict(t["input_schema"])
        if t["name"] in HUB_OPTIONAL_PROJECT:
            schema["properties"] = {"project": OPTIONAL_PROJECT_ARG, **schema.get("properties", {})}
            schema["required"] = list(schema.get("required", []))
        else:
            schema["properties"] = {"project": PROJECT_ARG, **schema.get("properties", {})}
            schema["required"] = ["project", *schema.get("required", [])]
        out.append({"name": t["name"], "description": t["description"], "input_schema": schema})
    return out


def hub_instructions(
    url: str,
    projects: list[dict[str, Any]] | str,
    integrations: list[dict[str, Any]] | None = None,
) -> str:
    """What an agent connected to a whole hub is told; ``projects`` is the
    hub's project list, or why it is not available."""
    if isinstance(projects, str):
        listing = f"(The project list is not available: {projects}.)"
    elif not projects:
        listing = "It has no projects yet: create_project makes one."
    else:
        def _row(p: dict[str, Any]) -> str:
            meta = f"{p['nodes']} nodes"
            integs = p.get("integrations")
            if integs:
                meta += f"; integrations: {', '.join(integs)}"
            desc = f": {p['description']}" if p.get("description") else ""
            if p.get("tags"):
                meta += f"; tags: {', '.join(p['tags'])}"
            return f"- {p['id']}: {p['name']} ({meta}){desc}"

        rows = "\n".join(_row(p) for p in projects)
        listing = f"Its projects:\n{rows}"
    integ_section = ""
    if integrations:
        def _irow(it: dict[str, Any]) -> str:
            desc = f" — {it['description']}" if it.get("description") else ""
            spec_hint = (
                f" (call `describe_integration(id={it['id']!r})` for API endpoints and schemas)"
                if it.get("has_spec")
                else ""
            )
            return f"- `{it['id']}` ({it['name']}, {it['mode']}): populates `os.environ[{it['env_var']!r}]`{desc}{spec_hint}"

        integ_section = "\n\nHub integrations (available to projects in Data → Connections & OAuth):\n" + "\n".join(
            _irow(it) for it in integrations
        )
    return (
        f"An exuvia hub at {url}: many exuvia projects (DAG workbenches of Python and SQL nodes), each "
        f"with its own nodes, runs, outputs and views, and its workbench at {url}/p/<project>/. "
        "Every project tool takes the project's id as `project`; `docs` (exuvia's documentation, the `exuvia` "
        "command line included) and `version` (which exuvia this is and how to update it) need none, and "
        "`describe_integration` takes `project` optionally (omit `project` to inspect a hub integration's API spec). "
        "Before you write or change anything in a project, call `guide` with that `project`: it says how "
        "exuvia works and holds the project's own "
        "parameters and notes. Work in the project the user names, or the one this conversation already "
        "works in. When neither says which project and the hub has more than one, ask the user which one "
        "(list its projects for them) before you call any project tool: never pick one yourself, and "
        "never the first one listed just because it is first. With exactly one project, use it. "
        "Then confirm it: before your first change to a project (writing, deleting or running anything in it), "
        "tell the user its name, id and workbench link, ask whether that is the project they mean, and once they "
        "say yes call `confirm_project` with it (or, when the user wants to work across a specific set of projects, "
        "show all of their names, ids and links together, let them narrow the list, and call `confirm_projects` "
        "with only the explicit ids they approved). Until then every change there is refused with CONFIRM_PROJECT, "
        "and reading is not. "
        "When the user asks, create_project makes a project and fork_project copies one's code into a new one; "
        "export_project gives a link to a project's export, for create_project's from_export on another hub or a "
        "local backup. "
        "You can also organize the hub as the person you sign in as, when they ask: groups (list_groups, "
        "create_group, set_group_member, ...), which group a project is in (set_project_group) and who a project "
        "is shared with (get_project_sharing, set_project_member, set_project_access; list_people finds someone). "
        "For an app or notebook of the user's own that should read outputs from several projects, the hub has "
        "read-only data API keys, which the person makes in the workbench: see `docs` topic `Data API`. "
        f"{listing}{integ_section}"
    )


def hub_brief(
    url: str, projects: list[dict[str, Any]] | str, integrations: list[dict[str, Any]] | None = None,
) -> str:
    """What a client connected to a whole hub is told when it connects:
    hub_instructions in short (guide.py says why), with as many of its
    projects as fit."""
    text = (
        f"An exuvia hub at {url}: many exuvia projects, each a DAG workbench of Python and SQL nodes (data pipelines) with "
        "React views (dashboards, apps) on their outputs. Use these tools for data, pipeline, schedule or dashboard work "
        "there. Every project tool takes the project's id as `project`. Before you write or change anything in a project, "
        "call `guide` with that `project` and the topic of the task: exuvia has its own conventions, so don't guess them.\n\n"
        "- Work in the project the user names, or the one this conversation already works in. When neither says which and "
        "the hub has more than one, ask the user which one before you call any project tool: never pick one yourself, and "
        "never the first one listed just because it is first.\n"
        "- Before your first change to a project, tell the user its name, id and workbench link "
        f"({url}/p/<project>/), ask whether that is the project they mean, and once they say yes call `confirm_project` "
        "(`confirm_projects` for an exact list they approved). Until then every change there is refused with "
        "CONFIRM_PROJECT; reading is not.\n"
        "- Create or fork a project, or change its group or sharing, only when the user asks.\n\n"
        f"Topics of `guide`: {topics_line()}. With `tool`, one tool's exact schema. Without `project` or a topic: how this "
        "hub works, its projects and its integrations."
    ) + integrations_line(integrations)
    if isinstance(projects, str):
        return f"{text}\n\n(The project list is not available: {projects}.)"
    if not projects:
        return f"{text}\n\nIt has no projects yet: create_project makes one."
    head = "\n\nIts projects:\n"
    rows = "\n".join(f"- {p['id']}: {p['name']}" for p in projects)
    return text + head + clip(rows, BRIEF_MAX - len(text) - len(head), f"({len(projects)} in all: list_projects shows them)")


def shell_quote(path: str, windows: bool = os.name == "nt") -> str:
    """``path`` as one word of a command for a person to paste. On Windows
    that is in double quotes: PowerShell, cmd and Git Bash all take those, and
    cmd passes single ones on as part of the path."""
    if not windows:
        return shlex.quote(path)
    if "$" in path or "`" in path:  # expanded inside double quotes, except by cmd
        return "'" + path.replace("'", "''") + "'"
    # A closing \" would be read as a quote in the path (a drive's root, a share).
    return f'"{path}\\"' if path.endswith("\\") else f'"{path}"'


def secret_request_links(text: str, workbench: str | None, terminal: str) -> str:
    """A ``request_secret`` answer with where the user sets the value: the
    workbench's Environment dialog opened on it (``workbench``: the project's
    address, when known) and the command for their own terminal
    (``terminal``: ``exuvia env set``'s arguments after the name). Only the
    name travels; the value never passes through the client or the model."""
    import json

    try:
        res = json.loads(text)
    except ValueError:
        return text
    if not isinstance(res, dict) or res.get("status") != "requested":
        return text
    name = res["name"]
    res["terminal"] = f"exuvia env set {name}{(' ' + terminal) if terminal else ''}"
    where = f"in their own terminal: `{res['terminal']}` (it asks for the value without showing it)"
    if workbench:
        res["workbench"] = f"{workbench.rstrip('/')}/#env={name}"
        where = f"at {res['workbench']} (the workbench's Environment dialog), or {where}"
    res["message"] = (
        f"Asked the user to set {name}. Tell them they enter the value {where}. Never ask for the value, never "
        "run that command yourself, and call list_env to see when it is set."
    )
    return json.dumps(res)


def env_change_links(text: str, workbench: str | None, terminal: str) -> str:
    """A ``request_env`` answer that waits for the user, with where they
    approve it: the workbench's Environment dialog opened on the variable
    (``workbench``: the project's address, when known), or else, for a
    project folder no workbench serves, the command that sets it in their
    own terminal (``terminal``: ``exuvia env set``'s arguments after the
    name)."""
    try:
        res = json.loads(text)
    except ValueError:
        return text
    if not isinstance(res, dict) or res.get("status") != "pending":
        return text
    name = res["name"]
    if workbench:
        res["workbench"] = f"{workbench.rstrip('/')}/#env={name}"
        where = f"at {res['workbench']} (the workbench's Environment dialog), where they approve or decline it"
    else:
        res["terminal"] = f"exuvia env set {name} --plain{(' ' + terminal) if terminal else ''}"
        where = f"in their own terminal with `{res['terminal']}`, typing {res['value']!r} when it asks"
    res["message"] = (
        f"{res['message']} They answer it {where}. Never run that yourself; call request_env again with the same "
        "value to see whether they approved it."
    )
    return json.dumps(res)


def request_links(name: str, text: str, workbench: str | None, terminal: str) -> str:
    """A tool's answer with the links its tool gives the user: where to
    set a secret (request_secret), approve a change (request_env) or see
    the project's resources."""
    from .agent import RESOURCE_TOOLS

    if name == "request_secret":
        return secret_request_links(text, workbench, terminal)
    if name == "request_env":
        return env_change_links(text, workbench, terminal)
    if name in RESOURCE_TOOLS:
        return resource_links(text, workbench)
    return text


def resource_links(text: str, workbench: str | None) -> str:
    """Attach the project's Settings → Environment link (``workbench``) to a
    ``list_resources``, ``request_resource`` or ``withdraw_resource_request``
    answer when the workbench address is known."""
    if not workbench:
        return text
    try:
        res = json.loads(text)
    except ValueError:
        return text
    if not isinstance(res, dict):
        return text
    link = f"{workbench.rstrip('/')}/#env"
    res["workbench"] = link
    if isinstance(res.get("message"), str) and link not in res["message"]:
        res["message"] = f"{res['message']} Project settings: {link}"
    return json.dumps(res)


def url_elicitation(text: str) -> tuple[str, str] | None:
    """(message, url) for a ``request_secret`` or ``request_env`` answer
    that has a workbench link, to ask the user through the client (MCP
    URL-mode elicitation)."""
    import json

    try:
        res = json.loads(text)
    except ValueError:
        return None
    if not isinstance(res, dict) or res.get("status") not in ("requested", "pending") or not res.get("workbench"):
        return None
    why = f": {res['reason']}" if res.get("reason") else ""
    if res["status"] == "pending":
        was = "unset" if res.get("current") is None else repr(res["current"])
        return (
            f"Approve changing {res['name']} from {was} to {res['value']!r} in exuvia{why}. You approve or decline it "
            "in exuvia.",
            res["workbench"],
        )
    return f"Set the secret {res['name']} in exuvia{why}. You enter it in exuvia, not here.", res["workbench"]


@dataclass(frozen=True)
class ToolResult:
    """What a tool call answered. ``unreachable``: the exuvia it relays to
    did not answer, so ``text`` says that, not what the tool would say.
    Unpacks as ``ok, text``."""

    ok: bool
    text: str
    unreachable: bool = False
    # Pictures the tool took (screenshot_view): [{"type": "image/png", "data": base64}].
    images: tuple[dict[str, str], ...] = ()

    def __iter__(self) -> Iterator[Any]:
        return iter((self.ok, self.text))


def tool_result(ok: bool, text: str, extra: Any) -> ToolResult:
    """What ``Agent.call_tool`` answered, with its pictures, if any, kept."""
    images = extra.get("images") if isinstance(extra, dict) else None
    return ToolResult(ok, text, images=_images(images))


def _images(raw: Any) -> tuple[dict[str, str], ...]:
    """The pictures in a tool's answer (its ``images``), each a dict with a
    string ``type`` and ``data``; anything else is left out."""
    if not isinstance(raw, list):
        return ()
    return tuple(
        {"type": i["type"], "data": i["data"]}
        for i in raw if isinstance(i, dict) and isinstance(i.get("type"), str) and isinstance(i.get("data"), str)
    )


class Backend:
    """The tool-call layer the MCP server (build_server) and ``exuvia tool``
    (toolcli.py) share. A backend says what it offers (``instructions``,
    the few lines a client gets when it connects, and ``tools``) and answers
    ``call_tool`` and the ``guide`` tool (``tool`` in it is answered here,
    from the tools)."""

    guide_tool: dict[str, Any] = GUIDE_TOOL

    async def instructions(self) -> str:
        raise NotImplementedError

    async def tools(self) -> list[dict[str, Any]]:
        raise NotImplementedError

    async def call_tool(self, name: str, args: dict[str, Any]) -> tuple[bool, str] | ToolResult:
        raise NotImplementedError

    async def guide(self, args: dict[str, Any]) -> tuple[bool, str] | ToolResult:
        raise NotImplementedError

    async def _guide_call(self, args: dict[str, Any]) -> tuple[bool, str] | ToolResult:
        args = guide_args(args)
        if args.get("tool"):
            return tool_answer(args["tool"], await self.list_tools())
        problem = topic_problem(args["topic"]) if args.get("topic") is not None else None
        return (False, problem) if problem else await self.guide(args)

    async def list_tools(self, include_guide: bool = True, *, live: bool = False) -> list[dict[str, Any]]:
        """Every tool, the guide first unless ``include_guide`` is false.
        ``live``: a relay's list as its server has it now, or
        remote.Unreachable (not this install's list when it is down)."""
        tools = await self.tools()
        return [self.guide_tool, *tools] if include_guide else tools

    async def call(self, name: str, args: dict[str, Any]) -> ToolResult:
        """Call tool ``name``, the guide included."""
        res = await (self._guide_call(args) if name == self.guide_tool["name"] else self.call_tool(name, args))
        return res if isinstance(res, ToolResult) else ToolResult(*res)

    def unreachable(self, e: Exception) -> str:
        """What to say when the exuvia a relay calls did not answer
        (remote.Unreachable ``e``); each relay words its own advice."""
        from .remote import unreachable

        return unreachable(getattr(e, "url", ""), e)


class LocalBackend(Backend):
    """A project opened in this process."""

    def __init__(self, root: Path, *, recover_interrupted: bool = True):
        from .agent import Agent
        from .workspace import Workspace

        self.ws = Workspace(root, recover_interrupted=recover_interrupted)
        self.agent = Agent(self.ws, command="mcp")

    async def start(self) -> None:
        await self.ws.start()

    async def stop(self) -> None:
        await self.ws.stop()

    async def instructions(self) -> str:
        return self.agent.brief()

    async def guide(self, args: dict[str, Any]) -> tuple[bool, str] | ToolResult:
        return self.agent.guide(args)

    async def tools(self) -> list[dict[str, Any]]:
        return self.agent.tools()

    async def call_tool(self, name: str, args: dict[str, Any]) -> tuple[bool, str] | ToolResult:
        ok, text, extra = await self.agent.call_tool(name, args, ORIGIN)
        if extra.get("images"):
            return tool_result(ok, text, extra)
        if ok:
            text = request_links(name, text, None, shell_quote(str(self.ws.project.root)))
        return ok, text


class _Relay(Backend):
    """What RemoteBackend and HubBackend share: one client for the running
    exuvia (remote.connect) and one way to ask it something."""

    def __init__(self, url: str, token: str | None):
        import httpx

        from .remote import connect

        # Plain http to another machine is the caller's choice here: `exuvia mcp --url` has always allowed it.
        self.http = connect(url, allow_http=True, origin=ORIGIN, token=token, asynchronous=True,
                            timeout=httpx.Timeout(REMOTE_TIMEOUT, connect=10.0))
        self.url = self.http.where

    async def stop(self) -> None:
        await self.http.aclose()

    async def _request(self, method: str, url: str, *, json: Any = None, also: tuple[int, ...] = ()) -> Any:
        """The response when the server answered 200 (or a status in
        ``also``); a failed ToolResult saying why when it did not answer or
        answered another status."""
        from .remote import Unreachable

        try:
            r = await self.http.request(method, url, json=json)
        except Unreachable as e:
            return ToolResult(False, self.unreachable(e), unreachable=True)
        if r.status_code != 200 and r.status_code not in also:
            return ToolResult(False, f"HTTP {r.status_code}: {r.text[:2000]}")
        return r


class RemoteBackend(_Relay):
    """A project served by a running exuvia: ``<url>/api/guide`` and
    ``<url>/api/tools/{name}``."""

    def __init__(self, url: str, token: str | None = None):
        super().__init__(url, token)
        self.api = self.url + "/api"
        self._guide: dict[str, Any] | None = None

    async def start(self) -> None:
        """Load the guide. A workbench that is not running is not fatal: the
        relay starts anyway, with this package's own tool list, and every
        call says how to start the workbench until one answers. A server
        that answers wrongly (an HTTP error, an old exuvia) is fatal."""
        from .remote import Unreachable

        try:
            await self._load_guide()
        except Unreachable as e:
            print(f"exuvia mcp: {self.offline_message(e)}", file=sys.stderr)
        except RuntimeError:
            await self.http.aclose()
            raise

    def offline_message(self, e: Exception) -> str:
        from urllib.parse import urlsplit

        from .nethttp import loopback
        from .remote import unreachable

        url = urlsplit(self.url)
        if loopback(url.hostname) and not url.path.strip("/"):  # a workbench on this machine: say how to start it
            port = f" --port {url.port}" if url.port else ""
            advice = (
                "the workbench these tools relay to is not running. Start it in the background with "
                f"`exuvia serve <project folder>{port}` (or `uvx exuvia serve ...`), or ask the user to, "
                "then call the tool again."
            )
        else:  # another machine, or a hub project: it cannot be started from here
            advice = (
                "the server at that address is unreachable. Ask the user to check that the exuvia server at that "
                "address is up and reachable, then call the tool again."
            )
        return unreachable(self.url, e, advice=advice)

    unreachable = offline_message

    async def _load_guide(self) -> dict[str, Any]:
        r = await self.http.get(f"{self.api}/guide")
        if r.status_code != 200:
            raise RuntimeError(f"GET {self.api}/guide: HTTP {r.status_code} {r.text[:300]}")
        guide = r.json()
        if any("input_schema" not in t for t in guide.get("tools", [])):
            raise RuntimeError(f"{self.api} is an older exuvia without /api/tools: upgrade the server")
        self._guide = guide
        return guide

    async def instructions(self) -> str:
        from .remote import Unreachable

        try:
            guide = await self._load_guide()
            return guide.get("brief") or guide["instructions"]  # an older server has only the whole guide
        except Unreachable as e:
            return self.offline_message(e)

    async def guide(self, args: dict[str, Any]) -> tuple[bool, str] | ToolResult:
        """The guide as a tool call: a server that does not answer is a
        failed call (``exuvia tool`` exits 2), not instructions to read.
        ``instructions`` still answers with how to start it, for an MCP
        client that connects before the server is up."""
        from .remote import Unreachable

        try:
            if args.get("topic") is None:
                return True, (await self._load_guide())["instructions"]
            r = await self.http.get(f"{self.api}/guide", params={"topic": args["topic"]})
            if r.status_code != 200:
                return False, f"HTTP {r.status_code}: {r.text[:2000]}"
            return True, r.json()["instructions"]
        except Unreachable as e:
            return ToolResult(False, self.offline_message(e), unreachable=True)

    async def tools(self) -> list[dict[str, Any]]:
        from .remote import Unreachable

        if self._guide:
            return with_local_tools(self._guide["tools"])
        try:
            return with_local_tools((await self._load_guide())["tools"])
        except Unreachable:
            from .agent import TOOLS  # the same tools, from this install

            return TOOLS

    async def list_tools(self, include_guide: bool = True, *, live: bool = False) -> list[dict[str, Any]]:
        """As Backend.list_tools. Without ``live``, this install's list
        stands in while the server is down, so the relay can start."""
        if live:
            await self._load_guide()
        return await super().list_tools(include_guide)

    async def call_tool(self, name: str, args: dict[str, Any]) -> tuple[bool, str] | ToolResult:
        if name == "version":
            return await relay_version(await self._post(name, args), self.api.removesuffix("/api"), args)
        res = await self._post(name, args)
        if not res.ok or res.images:
            return res
        ok, text = res
        if ok:
            base = self.api.removesuffix("/api")
            text = request_links(name, text, base, f"--url {base}")
        return ok, text

    async def _post(self, name: str, args: dict[str, Any]) -> ToolResult:
        r = await self._request("POST", f"{self.api}/tools/{name}", json=args)
        if isinstance(r, ToolResult):
            return r
        body = r.json()
        return ToolResult(bool(body.get("ok")), str(body.get("text", "")), images=_images(body.get("images")))


class HubBackend(_Relay):
    """Every project on a running hub: the hub's own tools (list and create
    projects) and each project tool with a ``project`` argument, relayed to
    ``<hub>/p/<project>/api/tools/{name}``."""

    guide_tool = HUB_GUIDE_TOOL

    def __init__(self, url: str, token: str | None = None, *, confirm: bool = True):
        super().__init__(url, token)
        self._project_tools: list[dict[str, Any]] | None = None
        # This relay is one agent's session: the projects it confirmed (confirm_project).
        # ``confirm`` false: every call stands alone (``exuvia tool``), and nothing is asked.
        self.confirm = confirm
        self.confirmed = Confirmed()

    async def start(self) -> None:
        from .remote import Unreachable, auth_error

        try:
            r = await self.http.get(f"{self.url}/api/projects")
            if r.status_code == 401:
                raise RuntimeError(
                    auth_error(
                        self.url,
                        r,
                        lead="turned the token away",
                        hint="set EXUVIA_API_TOKEN (or EXUVIA_API_TOKEN_FILE, a file that holds it) to the hub's "
                             "API token, or to your agent token (the hub's account menu: Connect an agent)",
                    )
                )
            if r.status_code != 200:
                raise RuntimeError(f"GET {self.url}/api/projects: HTTP {r.status_code} {r.text[:300]}")
            # A hub can stop answering between its first reply and the next: that is unreachable too.
            self._project_tools = await self._load_project_tools(r.json().get("projects", []))
        except Unreachable as e:
            await self.http.aclose()
            raise RuntimeError(self.unreachable(e)) from None
        except RuntimeError:
            await self.http.aclose()
            raise

    def unreachable(self, e: Exception) -> str:
        from .remote import unreachable

        return unreachable(self.url, e, what="the exuvia hub", advice="ask the user whether it is running.")

    async def _load_project_tools(self, projects: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """The project tools as the hub defines them (its version may differ
        from this install's): /api/tools, or an older hub's project guide."""
        r = await self.http.get(f"{self.url}/api/tools")
        if r.status_code == 200:
            return r.json()["tools"]
        if projects:
            r = await self.http.get(f"{self.url}/p/{projects[0]['id']}/api/guide")
            if r.status_code == 200:
                return r.json()["tools"]
        from .agent import TOOLS

        return [{"name": t["name"], "description": t["description"], "input_schema": t["input_schema"]} for t in TOOLS]

    async def tools(self) -> list[dict[str, Any]]:
        return hub_tool_list(with_local_tools(self._project_tools or []))

    async def _projects(self) -> dict[str, Any] | ToolResult:
        """The hub's project listing, or a failed ToolResult saying why not."""
        r = await self._request("GET", f"{self.url}/api/projects")
        return r if isinstance(r, ToolResult) else r.json()

    async def _hub_about(self) -> tuple[bool, str]:
        """The hub's own version, as its help menu shows it (``GET /api/about``)."""
        r = await self._request("GET", f"{self.url}/api/about")
        return (False, r.text) if isinstance(r, ToolResult) else (True, r.text)

    async def _api(self, method: str, path: str, body: Any, query: dict[str, Any] | None) -> tuple[int, Any]:
        r = await self.http.request(method, self.url + path, json=body, params=query)
        try:
            return r.status_code, r.json()
        except ValueError:
            return r.status_code, r.text

    async def instructions(self) -> str:
        listing = await self._projects()
        if isinstance(listing, ToolResult):
            return hub_brief(self.url, listing.text)
        return hub_brief(self.url, listing["projects"], listing.get("integrations"))

    async def guide(self, args: dict[str, Any]) -> tuple[bool, str] | ToolResult:
        from .hub import PROJECT_ID

        project, topic = args.get("project"), args.get("topic")
        if not project and topic is not None:
            return True, topic_text(topic, await self.tools())
        if not project:
            listing = await self._projects()
            if isinstance(listing, ToolResult):
                return True, hub_instructions(self.url, listing.text)
            return True, hub_instructions(self.url, listing["projects"], listing.get("integrations"))
        if not isinstance(project, str) or not PROJECT_ID.match(project):
            return False, NO_PROJECT
        where = f"{self.url}/p/{project}/api/guide" + (f"?topic={topic}" if topic is not None else "")
        r = await self._request("GET", where, also=(404,))
        if isinstance(r, ToolResult):
            return r
        if r.status_code == 404:
            return False, f"no project {project} on this hub: list_projects shows them"
        return True, r.json()["instructions"]

    async def _entry(self, project: Any) -> dict[str, Any] | ToolResult:
        """The hub's listing of ``project``, or a failed ToolResult saying why not."""
        from .hub import PROJECT_ID

        if not isinstance(project, str) or not PROJECT_ID.match(project):
            return ToolResult(False, NO_PROJECT)
        listing = await self._projects()
        if isinstance(listing, ToolResult):
            return listing
        entry = next((p for p in listing.get("projects", []) if p.get("id") == project), None)
        return entry if entry is not None else ToolResult(False, f"no project {project} on this hub: list_projects shows them")

    async def _unconfirmed(self, name: str, project: Any) -> ToolResult | None:
        """The refusal of ``name``'s change to ``project`` when it is not confirmed; None when it may go ahead."""
        from .hub import PROJECT_ID

        # hub_api_call strips project ids, so strip here before matching too.
        if not self.confirm or not isinstance(project, str):
            return None
        pid = project.strip()
        if not PROJECT_ID.match(pid):
            return None
        if self.confirmed.ok("", pid):
            return None
        entry = await self._entry(pid)
        if isinstance(entry, ToolResult):
            return entry
        return ToolResult(False, unconfirmed(pid, name, f"{self.url}/p/{pid}/", entry.get("name")))

    async def call_tool(self, name: str, args: dict[str, Any]) -> tuple[bool, str] | ToolResult:
        import json
        from urllib.parse import quote

        from .hub import PROJECT_ID
        from .remote import Unreachable

        try:
            if name == "list_projects":
                listing = await self._projects()
                return listing if isinstance(listing, ToolResult) else (True, json.dumps(listing, indent=1))
            if name == "confirm_project":
                entry = await self._entry(args.get("project"))
                if isinstance(entry, ToolResult):
                    return entry
                self.confirmed.confirm("", entry["id"])
                return True, confirm_answer(entry, f"{self.url}/p/{entry['id']}/")
            if name == "confirm_projects":
                requested, err = parse_confirm_projects(args.get("projects"))
                if err is not None or requested is None:
                    return False, err or "projects must be a non-empty list"
                listing = await self._projects()
                if isinstance(listing, ToolResult):
                    return listing
                by_id = {p["id"]: p for p in listing.get("projects", []) if isinstance(p.get("id"), str)}
                results: list[dict[str, Any]] = []
                for pid in requested:
                    reason = invalid_project_reason(pid)
                    if reason is not None:
                        results.append({"id": pid, "status": "invalid", "error": reason})
                        continue
                    entry = by_id.get(pid)
                    if entry is None:
                        results.append({
                            "id": pid,
                            "status": "missing",
                            "error": f"no project {pid} on this hub: list_projects shows them",
                        })
                        continue
                    self.confirmed.confirm("", pid)
                    results.append({"status": "confirmed", **_confirm_entry(entry, f"{self.url}/p/{pid}/")})
                return confirm_projects_answer(results)
            if name == "version":  # the hub's and this machine's
                return await relay_version(await self._hub_about(), self.url, args)
            if name in PROJECT_FREE:  # the docs of this install, which may be a different version than the hub
                return await project_free(name, args, "mcp", f"--url {self.url}")
            if name in HUB_API_TOOLS:
                refused = await self._unconfirmed(name, args.get("project")) if name in HUB_PROJECT_CHANGES else None
                if refused is not None:
                    return refused
                ok, text = await hub_api_call(name, args, self._api, self.url)
                made = made_project(name, ok, text)
                if made:  # a project the agent made is the one it means
                    self.confirmed.confirm("", made)
                return ok, text
            if name == "describe_integration" and not args.get("project"):
                iid = str(args.get("id") or "").strip()
                if not iid:
                    return False, "INVALID_INPUT: `id` is required"
                r = await self._request("GET", f"{self.url}/api/integrations/{quote(iid, safe='')}/spec", also=(400, 403, 404))
                if isinstance(r, ToolResult):
                    return r
                if r.status_code != 200:
                    try:
                        detail = r.json().get("detail") or r.text
                    except ValueError:
                        detail = r.text
                    return False, str(detail)
                return True, r.text
            if self._project_tools is not None and name not in {t["name"] for t in self._project_tools}:
                return False, f"unknown tool: {name}"
            args = dict(args)
            project = args.pop("project", None)
            if not isinstance(project, str) or not PROJECT_ID.match(project):
                return False, NO_PROJECT
            if needs_confirm(name):
                refused = await self._unconfirmed(name, project)
                if refused is not None:
                    return refused
                self.confirmed.confirm("", project)  # still working in it: it stays confirmed
            r = await self._request("POST", f"{self.url}/p/{project}/api/tools/{name}", json=args, also=(404,))
        except Unreachable as e:  # from hub_api_call
            return ToolResult(False, self.unreachable(e), unreachable=True)
        if isinstance(r, ToolResult):
            return r
        if r.status_code == 404:
            if "no project" in r.text:
                return False, f"no project {project} on this hub: list_projects shows them"
            return False, f"HTTP {r.status_code}: {r.text[:2000]}"
        body = r.json()
        ok, text = bool(body.get("ok")), str(body.get("text", ""))
        if body.get("images"):
            return ToolResult(ok, text, images=_images(body["images"]))
        if ok:
            base = f"{self.url}/p/{project}"
            text = request_links(name, text, base, f"--url {base}")
        return ok, text


async def remote_backend(url: str, token: str | None) -> RemoteBackend | HubBackend:
    """A hub's own address relays to all its projects; any other URL (an
    ``exuvia serve``, a hub project, or nothing answering yet) to one."""
    from urllib.parse import urlsplit

    from .remote import Unreachable, connect

    if not urlsplit(url).path.strip("/"):
        try:
            async with connect(url, allow_http=True, origin=ORIGIN, token=None, timeout=10.0, asynchronous=True) as http:
                r = await http.get("/healthz")
            if r.status_code == 200 and r.json().get("mode") == "hub":
                return HubBackend(url, token)
        except (Unreachable, ValueError):
            pass
    return RemoteBackend(url, token)


ELICIT_KEY = "open_workbench"
ELICITING_TOOLS = ("request_secret", "request_env")
USER_ANSWER = {"accept": "opened the link to set it", "decline": "declined to open the link"}
# For request_env, opening the link is not an answer: they approve or decline it there.
USER_ANSWER_CHANGE = {"accept": "opened the link to answer it", "decline": "declined to open the link"}


def _with_answer(text: str, action: str) -> str:
    import json

    res = json.loads(text)
    answers = USER_ANSWER_CHANGE if res.get("status") == "pending" else USER_ANSWER
    res["user"] = answers.get(action, "dismissed the prompt")
    return json.dumps(res)


async def _elicit_secret(ctx: Any, params: Any, text: str) -> Any:
    """Ask the user, through a client that supports it, to open the
    workbench where they set a requested secret (MCP URL-mode elicitation:
    the value is typed there, never in the client). Returns the tool's
    text, with the user's answer when there is one, or (2026-07-28
    protocol, which has no server-to-client requests) an
    ``InputRequiredResult`` the client answers by calling the tool again.
    A client without URL elicitation gets the text as it was."""
    import uuid

    import mcp_types as types

    answered = (params.input_responses or {}).get(ELICIT_KEY) if params.input_responses else None
    if answered is not None:  # the retry, with the user's answer
        return _with_answer(text, getattr(answered, "action", ""))
    ask = url_elicitation(text)
    session = getattr(ctx, "session", None)
    caps = getattr(session, "client_capabilities", None)
    if ask is None or caps is None or caps.elicitation is None or caps.elicitation.url is None:
        return text
    message, url = ask
    if not session.can_send_request:
        return types.InputRequiredResult(
            input_requests={ELICIT_KEY: types.ElicitRequest(params=types.ElicitRequestURLParams(message=message, url=url))},
            request_state=params.name,
        )
    try:
        answer = await session.elicit_url(
            message=message, url=url, elicitation_id=str(uuid.uuid4()), related_request_id=ctx.request_id
        )
    except Exception as e:  # noqa: BLE001 — a client that fails to ask still gets the link
        print(f"exuvia mcp: could not ask the client to open {url}: {e}", file=sys.stderr)
        return text
    return _with_answer(text, answer.action)


async def _with_heartbeat(ctx: Any, call: Any) -> Any:
    """Await ``call``, reporting progress every HEARTBEAT_S seconds while it
    is still going. Reporting is a no-op when the client sent no progress
    token, and a failure to report never fails the call."""
    task = asyncio.ensure_future(call)
    beats = 0
    try:
        while True:
            done, _ = await asyncio.wait({task}, timeout=HEARTBEAT_S)
            if done:
                return task.result()
            beats += 1
            try:
                await ctx.session.report_progress(beats, None, f"still working ({beats * HEARTBEAT_S:g}s)")
            except Exception:  # noqa: BLE001 — a heartbeat is best effort
                pass
    finally:
        if not task.done():
            task.cancel()


def build_server(
    backend: Backend, instructions: str | Callable[[], str], *, elicit: bool = True,
    compact: Callable[[], bool] = lambda: False,
) -> Any:
    """The MCP server for ``backend``: its tools plus ``guide``. Given a
    function, the instructions are worked out again at each ``initialize``
    (the HTTP endpoint, exuvia/mcp_http.py, serves many clients from one
    server, and a hub's projects come and go). ``elicit``: ask the client
    to open the workbench for a requested secret (``request_secret``), which
    needs a connection that can send the client a request (stdio).
    ``compact``: whether this client asked for the compact tool list
    (guide.compact_tools); asked at each request, as the HTTP endpoint
    serves both kinds from one server."""
    from importlib.metadata import version

    import mcp.types as types
    from mcp.server.lowlevel import Server

    if callable(instructions):
        live = instructions

        class LiveServer(Server):  # type: ignore[misc]
            @property
            def instructions(self) -> str:  # type: ignore[override]
                return live()

            @instructions.setter
            def instructions(self, _: Any) -> None:  # Server.__init__ sets it
                pass

        server_cls: Any = LiveServer
        instructions = ""
    else:
        server_cls = Server

    async def list_tools(_ctx: Any, _params: Any) -> types.ListToolsResult:
        defs = await backend.list_tools()
        if compact():
            defs = compact_tools(defs, read_only)
        return types.ListToolsResult(
            tools=[
                types.Tool(
                    name=t["name"], description=t["description"], input_schema=t["input_schema"],
                    annotations=types.ToolAnnotations(read_only_hint=t["name"] == "read" or read_only(t["name"])),
                )
                for t in defs
            ]
        )

    async def call_tool(ctx: Any, params: types.CallToolRequestParams) -> Any:
        images: tuple[dict[str, str], ...] = ()
        name, args, problem = params.name, params.arguments or {}, None
        if compact():
            name, args, problem = expand_call(name, args, read_only)
        if problem:
            ok, text = False, problem
        elif name == backend.guide_tool["name"]:
            ok, text = await backend.call(name, args)
        else:
            res = await _with_heartbeat(ctx, backend.call(name, args))
            ok, text = res
            images = getattr(res, "images", ())
            if ok and name in ELICITING_TOOLS and elicit:
                asked = await _elicit_secret(ctx, params, text)
                if not isinstance(asked, str):
                    return asked  # the client asks the user, then calls again
                text = asked
        content: list[Any] = [types.TextContent(text=text)]
        content += [types.ImageContent(data=i["data"], mime_type=i["type"]) for i in images]
        return types.CallToolResult(content=content, is_error=not ok)

    return server_cls(
        "exuvia",
        version=version("exuvia"),
        instructions=instructions,
        on_list_tools=list_tools,
        on_call_tool=call_tool,
    )


async def serve_stdio(backend: LocalBackend | RemoteBackend | HubBackend, compact: bool = False) -> None:
    from mcp.server.stdio import stdio_server

    remote = isinstance(backend, (RemoteBackend, HubBackend))
    if remote:
        await backend.start()  # a server that answers wrongly fails here, with a plain message
    # Inside stdio_server, stray prints (the workspace's, a node's) land on
    # stderr instead of corrupting the protocol on stdout.
    async with stdio_server() as (read, write):
        if not remote:
            await backend.start()
        try:
            server = build_server(backend, await backend.instructions(), compact=lambda: compact)
            await server.run(read, write, server.create_initialization_options())
        finally:
            await backend.stop()


def main(directory: str | None, url: str | None, compact: bool = False) -> None:
    """``exuvia mcp``: serve one project, or a hub's projects, over stdio.
    Everything but the MCP wire goes to stderr."""
    try:
        import mcp  # noqa: F401
    except ImportError:
        sys.exit("exuvia mcp needs the MCP SDK, which exuvia installs: reinstall exuvia (pip install -U exuvia)")

    if url:
        if directory:
            sys.exit("exuvia mcp: give a project directory or --url, not both")
        from . import remote

        try:
            backend: LocalBackend | RemoteBackend | HubBackend = asyncio.run(remote_backend(url, remote.token()))
        except ValueError as e:  # not an http(s) address, or EXUVIA_API_TOKEN_FILE unreadable
            sys.exit(f"exuvia mcp: {e}")
        where = f"the hub at {url} (every project)" if isinstance(backend, HubBackend) else url
    else:
        root = Path(directory or ".").resolve()
        if not (root / "nodes").is_dir():
            sys.exit(f"exuvia mcp: {root} is not an exuvia project (no nodes/): run `exuvia init {directory or '.'}` first")
        backend = LocalBackend(root)
        where = str(root)
    print(f"exuvia mcp: serving {where} over stdio", file=sys.stderr)
    try:
        asyncio.run(serve_stdio(backend, compact))
    except KeyboardInterrupt:
        pass
    except RuntimeError as e:
        sys.exit(f"exuvia mcp: {e}")
