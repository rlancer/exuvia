"""The skill ``exuvia setup claude|codex|antigravity --cli`` writes, for a
coding agent that uses exuvia from its shell instead of over MCP.

A file in someone's repository does not update itself, so what can go out of
date is kept out of it: it says when to use exuvia and which commands to run,
and the commands answer the rest (``guide`` by topic, ``--schema``) from the
exuvia they run or call. ``uvx exuvia@latest`` keeps the command line itself
current. The skill also carries a stamp, the version that wrote it and a hash
of what it wrote: ``exuvia tool guide``, the first command it asks for, says
so when this version would write something else (``stale``). A person's own
edits to the file don't count as out of date.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

from . import __version__
from .guide import TOPICS, topics_line

# Where each agent looks for a repository's skills.
SKILL_DIRS = {"claude": ".claude/skills", "codex": ".agents/skills", "antigravity": ".agents/skills"}
_STAMP = re.compile(r"<!-- exuvia-skill agent=(\S+) url=(\S+) version=(\S+) hash=(\S+) -->")


def _body(base_url: str | None) -> str:
    tool = "uvx exuvia@latest tool" + (f" --url {base_url}" if base_url else "")
    hub = bool(base_url) and "/p/" not in base_url
    each = " -a project=<id>" if hub else ""
    where = f"the exuvia {'hub' if hub else 'project'} at {base_url}" if base_url else "the exuvia project in this repository"
    description = (
        f"Build, run and query {where}: data pipelines of Python and SQL nodes, their schedules and outputs, and React views "
        "(dashboards, apps) on them. Use it for any data, pipeline, schedule or dashboard work there."
    )
    files = "" if base_url else (
        "\nNodes are files in `nodes/`, views in `views/<name>/`, shared code in `lib/`: read and edit them with your own "
        "file tools, then run what you changed. If a workbench is already serving this project (`exuvia serve`), add "
        "`--url http://127.0.0.1:<port>` to these commands, so the person sees the work as it happens.\n"
    )
    run = f"{tool} run_node{each} -a name=<node>" + ("" if base_url else "\n\n# Run every node that is out of date\nuvx exuvia@latest run .")
    projects = f"\n# The projects on this hub. Ask the person which one they mean; never pick one yourself\n{tool} list_projects\n" if hub else ""
    token = (
        "\nThe commands send `EXUVIA_API_TOKEN` (or the file `EXUVIA_API_TOKEN_FILE` names). On HTTP 401, ask the person to "
        "set it from the hub's account menu, Connect an agent; never ask for the token in the chat, and never print it.\n"
        if base_url else ""
    )
    return f"""---
name: exuvia
description: {description}
---

# exuvia

exuvia has its own conventions for nodes and views. Don't guess them: read the topic of your task first.

```bash{projects}
# How to write it. Topics: {', '.join(TOPICS)}
{tool} guide{each} -a topic=<topic>

# Every tool, and one tool's exact input
{tool}
{tool} <tool> --schema

# Call a tool: fields with -a, or JSON on stdin for source code
{tool} query_data{each} -a sql="select * from <node> limit 5"
{tool} <tool> - <<'JSON'
{{"name": "value"}}
JSON

# Run a node and see what it made or why it failed
{run}
```
{files}{token}
What each topic is about: {topics_line()}.
"""


def _hash(body: str) -> str:
    return hashlib.sha256(body.encode()).hexdigest()[:12]


def render(agent: str, base_url: str | None) -> str:
    body = _body(base_url)
    return f"{body}\n<!-- exuvia-skill agent={agent} url={base_url or '-'} version={__version__} hash={_hash(body)} -->\n"


def write(repo: Path, agent: str, base_url: str | None) -> tuple[Path, bool]:
    """Write the skill into ``repo``: its path, and whether there was one."""
    path = repo / SKILL_DIRS[agent] / "exuvia" / "SKILL.md"
    existed = path.exists()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render(agent, base_url), encoding="utf-8")
    return path, existed


def stale(repo: Path) -> list[str]:
    """What to say of each skill in ``repo`` that this version would write differently."""
    out = []
    for folder in sorted(set(SKILL_DIRS.values())):
        path = repo / folder / "exuvia" / "SKILL.md"
        try:
            m = _STAMP.search(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError):
            continue
        if m is None:
            continue
        agent, url, version, was = m.groups()
        base_url = None if url == "-" else url
        if agent in SKILL_DIRS and _hash(_body(base_url)) != was:
            again = f"uvx exuvia@latest setup {agent} --cli" + (f" --url {base_url}" if base_url else "")
            out.append(f"{path} was written by exuvia {version} and is out of date: `{again}` rewrites it")
    return out
