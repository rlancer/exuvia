"""The exuvia agent: Claude with tools over the live graph.

The agent edits the same node files a human edits, runs nodes through the same
executor, and inspects real outputs before answering. Every tool call is
streamed to the UI so the analyst sees exactly what changed.
"""

from __future__ import annotations

import asyncio
import base64
import contextvars
import difflib
import html
import inspect
import json
import math
import re
import struct
import time
import uuid
from datetime import UTC, datetime
from importlib import metadata
from pathlib import Path
from typing import Any, AsyncIterator

from . import auth, docs, feedback, timeline
from .agent_mcp import McpServers, Toolbox
from .agent_mcp import enabled as mcp_enabled
from .llm import OpenAICompatProvider, Provider, resolve_provider
from .envvars import EnvError
from .npm import NpmError
from .npm import declared as npm_declared
from .packages import PackagesError, agent_mode, missing_package
from .project import (
    NODE_NAME, NODE_SUFFIXES, README, VIEW_DIR, _hash, asset_note, coerce_param, doc_path, doc_summary, is_asset,
)
from .report import log_tail, node_report
from .locks import LOCKED_TOOLS
from .workspace import VIEW_STEP_ACTIONS, Workspace, acting_as, check_view_steps

MAX_TURNS = 30

# A conversation with an OpenAI-compatible provider (OpenRouter, Portkey, ...)
# whose history passes this many characters of JSON has all of it replaced by
# a summary (_compact). Only the whole of it: a part left behind could be a
# tool result without its call, or a call without the reasoning sent with it.
# The person's message of the turn, and the round of tool results the model
# has not read yet, are kept as they are after the summary, so they do not
# count towards this: either, longer than this on its own, would otherwise
# ask for a summary on every round (#449).
COMPACT_CHARS = 300_000
COMPACT_TOOL_TEXT = 3000  # characters of each tool call and result the summary is written from
COMPACT_SAID_TEXT = 30_000  # characters of each message the summary is written from
COMPACT_SYSTEM = (
    "You write the summary that replaces a long conversation between a user and an AI agent working on an "
    "exuvia data project (nodes, views, documents, runs) through tools. The agent continues from your summary "
    "alone, so leave out nothing it needs: what the user asked for and wants, in their words where it matters; "
    "what has been done (files, nodes and views written or changed, runs and their outcomes); facts learned "
    "(names, columns, numbers, errors and their causes, decisions and why); what is in progress and what is "
    "still to do. Be specific and concise. Write only the summary."
)
COMPACT_NOTE = (
    "(This conversation grew long, so its earlier messages were replaced by this summary of them. What you read "
    "before it is not in front of you any more: read a file again before you change it.)\n\n<summary>\n{summary}\n</summary>"
)

# Every tool of the agent, one entry each: its schema, whether it changes
# nothing in the project (``read_only``: all a viewer of a shared hub project
# may call, sharing.py; every other tool needs an editor), and the Agent
# method that answers it (``handler``, called with name, args, origin).
# TOOLS, READ_TOOLS, VIEW_TOOLS and the dispatch all derive from this list.
TOOL_SPECS: list[dict[str, Any]] = [
    {
        "name": "list_nodes",
        "read_only": True,
        "handler": "_tool_list_nodes",
        "description": (
            "List the nodes in the graph, by name, with their kind, upstream deps, stage, description, schedule "
            "(its next fire in UTC), `cascade: false` when it has that, freshness state, and output schema "
            "(columns + dtypes) and row count when it has run. `brief: true` gives only name, kind, stage and "
            "deps. The answer is a JSON array of every node when they all fit; with `limit` or `after`, or when "
            "they do not all fit, it is `{\"nodes\": [...], \"total\": N, \"next\": name | null}`: call again "
            "with `after` set to `next` for the rest, until `next` is null."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "brief": {"type": "boolean", "description": "only name, kind, stage and deps of each node"},
                "after": {"type": "string", "description": "list the nodes whose names sort after this one"},
                "limit": {"type": "integer", "description": "at most this many nodes"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "read_node",
        "read_only": True,
        "handler": "_tool_read_node",
        "description": "Return the full source code of one node file.",
        "input_schema": {
            "type": "object",
            "properties": {"name": {"type": "string"}},
            "required": ["name"],
            "additionalProperties": False,
        },
    },
    {
        "name": "write_node",
        "read_only": False,
        "handler": "_tool_write_node",
        "description": (
            "Create or overwrite a node file. `source` is the complete file contents. "
            "Returns the parsed deps or a parse error. Writing does not run the node; call run_node after. "
            "Refused when the file was saved since you last read it."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "snake_case node name; also the file name"},
                "kind": {"type": "string", "enum": ["python", "sql"]},
                "source": {"type": "string"},
            },
            "required": ["name", "kind", "source"],
            "additionalProperties": False,
        },
    },
    {
        "name": "edit_node",
        "read_only": False,
        "handler": "_tool_edit_node",
        "description": (
            "Change part of a node file by exact string replacement, instead of resending the whole file with "
            "write_node. `old_string` must appear in the file exactly once (add surrounding lines to make it "
            "unique) unless `replace_all` is set. Returns the parsed deps or a parse error, and a unified diff "
            "of the change. Editing does not run the node; call run_node after."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "the node's name"},
                "old_string": {
                    "type": "string",
                    "description": "Text to replace, copied exactly from the file (indentation included)",
                },
                "new_string": {"type": "string", "minLength": 0, "description": "What replaces it; empty deletes it"},
                "replace_all": {
                    "type": "boolean",
                    "description": "Replace every occurrence; otherwise `old_string` must appear exactly once",
                },
            },
            "required": ["name", "old_string", "new_string"],
            "additionalProperties": False,
        },
    },
    {
        "name": "delete_node",
        "read_only": False,
        "handler": "_tool_delete_node",
        "description": "Delete a node file. Only do this when the user asked for it.",
        "input_schema": {
            "type": "object",
            "properties": {"name": {"type": "string"}},
            "required": ["name"],
            "additionalProperties": False,
        },
    },
    {
        "name": "list_files",
        "read_only": True,
        "handler": "_tool_list_files",
        "description": (
            "List the project's shared helper modules (`lib/**/*.py`) with their size and the nodes that import each."
        ),
        "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "read_file",
        "read_only": True,
        "handler": "_file_tool",
        "description": "Return the source of one helper module, e.g. `lib/stats.py`, and the nodes that import it.",
        "input_schema": {
            "type": "object",
            "properties": {"path": {"type": "string", "description": "lib/<name>.py or lib/<package>/<name>.py"}},
            "required": ["path"],
            "additionalProperties": False,
        },
    },
    {
        "name": "write_file",
        "read_only": False,
        "handler": "_file_tool",
        "description": (
            "Create or overwrite a helper module under `lib/` (Python only; nodes import it as "
            "`from lib.stats import weighted_corr`). `source` is the complete file. Returns the nodes that "
            "import it: they are now stale, so re-run them. Use helpers for code several nodes share "
            "instead of copying it into each node."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "lib/<name>.py or lib/<package>/<name>.py"},
                "source": {"type": "string"},
            },
            "required": ["path", "source"],
            "additionalProperties": False,
        },
    },
    {
        "name": "edit_file",
        "read_only": False,
        "handler": "_file_tool",
        "description": (
            "Change part of a helper module under `lib/` by exact string replacement, instead of resending it "
            "with write_file. `old_string` must appear exactly once unless `replace_all` is set. Returns the "
            "nodes that import it (now stale when the code changed: re-run them) and a unified diff of the change."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "lib/<name>.py or lib/<package>/<name>.py"},
                "old_string": {
                    "type": "string",
                    "description": "Text to replace, copied exactly from the file (indentation included)",
                },
                "new_string": {"type": "string", "minLength": 0, "description": "What replaces it; empty deletes it"},
                "replace_all": {
                    "type": "boolean",
                    "description": "Replace every occurrence; otherwise `old_string` must appear exactly once",
                },
            },
            "required": ["path", "old_string", "new_string"],
            "additionalProperties": False,
        },
    },
    {
        "name": "delete_file",
        "read_only": False,
        "handler": "_file_tool",
        "description": "Delete a helper module under `lib/`. Only when the user asked for it or no node imports it any more.",
        "input_schema": {
            "type": "object",
            "properties": {"path": {"type": "string"}},
            "required": ["path"],
            "additionalProperties": False,
        },
    },
    {
        "name": "read_timeline",
        "read_only": True,
        "handler": "_tool_read_timeline",
        "description": (
            "What nodes published to the project's timeline with `exuvia.post`, newest first: each post's "
            "Markdown, node, run, trigger and time (UTC), and the view it shows (pinned to the runs current "
            "when it was posted; `not_fresh` lists read nodes that were out of date then). The project's "
            "record of what its analysis said, run by run: read it before answering what changed or what the "
            "project reported. Posts from runs someone asked for (by hand, the agent, the API) are left out "
            "unless `by_hand`. `more: true` means older posts follow: pass `next_before` as `before` for them."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "node": {"type": "string", "description": "only this node's posts"},
                "stage": {"type": "string", "description": "only posts of this stage's nodes"},
                "since": {"type": "string", "description": "only posts from this time on: an ISO date or date and time (UTC)"},
                "by_hand": {"type": "boolean", "description": "include posts from runs someone asked for"},
                "before": {
                    "type": "string",
                    "description": "only posts older than this: the `next_before` of the answer before, to read the next page",
                },
                "limit": {"type": "integer", "description": "how many posts, default 20, at most 100"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "list_docs",
        "read_only": True,
        "handler": "_doc_tool",
        "description": (
            "List the project's documents: its `README.md` (what the project is for, who owns it, where to start) "
            "and the Markdown files under `docs/` (the working plan, the decision log, open caveats), with each "
            "one's title and size. Read the README and the plan before changing a project that has them."
        ),
        "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "read_doc",
        "read_only": True,
        "handler": "_doc_tool",
        "description": "Return the Markdown of one project document, e.g. `README.md` or `docs/plan.md` (`plan` for short).",
        "input_schema": {
            "type": "object",
            "properties": {"path": {"type": "string", "description": "README.md, or a document under docs/: `docs/plan.md`, or just `plan`"}},
            "required": ["path"],
            "additionalProperties": False,
        },
    },
    {
        "name": "write_doc",
        "read_only": False,
        "handler": "_doc_tool",
        "description": (
            "Create or overwrite a project document: `README.md` at the root, or a Markdown file under `docs/` "
            "(`docs/plan.md`, `docs/decisions.md`). `source` is the whole document. Teammates read it in the "
            "workbench, rendered with the same Markdown and maths as node docstrings; every save is a revision. "
            "Link to the graph with `[[node:<name>]]`, `[[view:<name>]]` and `[[doc:<name>]]`; the result lists "
            "`broken_links` that name nothing yet. To change part of a document, use edit_doc."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "README.md, or a document under docs/: `docs/plan.md`, or just `plan`"},
                "source": {"type": "string"},
            },
            "required": ["path", "source"],
            "additionalProperties": False,
        },
    },
    {
        "name": "edit_doc",
        "read_only": False,
        "handler": "_doc_tool",
        "description": (
            "Change part of a project document by exact string replacement, instead of resending it with "
            "write_doc (e.g. tick off a step of the plan, or add an entry to the decision log). `old_string` must "
            "appear exactly once unless `replace_all` is set. Returns a unified diff of the change."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "README.md, or a document under docs/: `docs/plan.md`, or just `plan`"},
                "old_string": {"type": "string", "description": "Text to replace, copied exactly from the document"},
                "new_string": {"type": "string", "minLength": 0, "description": "What replaces it; empty deletes it"},
                "replace_all": {
                    "type": "boolean",
                    "description": "Replace every occurrence; otherwise `old_string` must appear exactly once",
                },
            },
            "required": ["path", "old_string", "new_string"],
            "additionalProperties": False,
        },
    },
    {
        "name": "delete_doc",
        "read_only": False,
        "handler": "_doc_tool",
        "description": "Delete a project document. Only when the user asked for it.",
        "input_schema": {
            "type": "object",
            "properties": {"path": {"type": "string"}},
            "required": ["path"],
            "additionalProperties": False,
        },
    },
    {
        "name": "restore_doc",
        "read_only": False,
        "handler": "_doc_tool",
        "description": (
            "Make a saved version of a project document current again (also brings back a deleted one), by the "
            "hash list_revisions with `path` gave. The restore is itself saved as a new version."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"path": {"type": "string"}, "hash": {"type": "string"}},
            "required": ["path", "hash"],
            "additionalProperties": False,
        },
    },
    {
        "name": "list_revisions",
        "read_only": True,
        "handler": "_tool_list_revisions",
        "description": (
            "List the saved versions of one node's code (`name`), or of every file of one view (`view`), newest "
            "first: path, hash, who saved it (agent, api, file, template, restore, ...), when, and whether it is "
            "the current code. Read an old version with read_revision; bring it back with restore_node or "
            "restore_view_file. A name for the whole project's code at one point is a tag (list_tags, "
            "create_tag). The whole project's history as git commits, on GitHub or any git remote, is the "
            "`exuvia mirror` command the user runs (see docs)."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "a node name"},
                "view": {"type": "string", "description": "a view name, instead of `name`"},
                "path": {"type": "string", "description": "one file, e.g. a document (`docs/plan.md`), instead of `name`"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "read_revision",
        "read_only": True,
        "handler": "_tool_read_revision",
        "description": "Return the full source of a saved version, by the hash list_revisions gave.",
        "input_schema": {
            "type": "object",
            "properties": {"hash": {"type": "string"}},
            "required": ["hash"],
            "additionalProperties": False,
        },
    },
    {
        "name": "restore_node",
        "read_only": False,
        "handler": "_tool_restore_node",
        "description": (
            "Make a saved version of a node its current code again (also brings back a deleted node). "
            "The restore is itself saved as a new version, so it can be undone the same way."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"name": {"type": "string"}, "hash": {"type": "string"}},
            "required": ["name", "hash"],
            "additionalProperties": False,
        },
    },
    {
        "name": "list_tags",
        "read_only": True,
        "handler": "_tag_tool",
        "description": (
            "List the project's tags, newest first: each names the whole project's code (every node, view, lib/ "
            "file and config file) as it was at one save, like a git tag. Each gives its name, message, who made "
            "it and when, how many files it holds and how many differ from the code now. read_tag shows one."
        ),
        "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "read_tag",
        "read_only": True,
        "handler": "_tag_tool",
        "description": (
            "Without `path`: every file tag `name` holds beside the file now, with `status` same, changed, "
            "deleted (gone since the tag) or added (new since), and the `hash` of its version at the tag "
            "(restore_node or restore_view_file take it to bring that version back). With `path` (e.g. "
            "nodes/prices.py): that file's full source as the tag holds it."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "the tag"},
                "path": {"type": "string", "description": "a project-relative file path"},
            },
            "required": ["name"],
            "additionalProperties": False,
        },
    },
    {
        "name": "create_tag",
        "read_only": False,
        "handler": "_tag_tool",
        "description": (
            "Tag the whole project's code as it is now (or as of `revision`, an id from list_revisions), so this "
            "version can be found, compared and mirrored to git by name later: e.g. before a big change, or for "
            "the version behind numbers someone was shown. Only when the user asked for it. Names are short: "
            "letters, digits, '.', '_' and '-', e.g. v1, v1.2.0, q3-review. A name is never moved: to point it "
            "elsewhere, delete_tag then create_tag."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "message": {"type": "string", "description": "what this version is, in a sentence"},
                "revision": {"type": "string", "description": "a revision id; the code now when left out"},
            },
            "required": ["name"],
            "additionalProperties": False,
        },
    },
    {
        "name": "delete_tag",
        "read_only": False,
        "handler": "_tag_tool",
        "description": "Remove a tag. The code it named stays in the history. Only when the user asked for it.",
        "input_schema": {
            "type": "object",
            "properties": {"name": {"type": "string"}},
            "required": ["name"],
            "additionalProperties": False,
        },
    },
    {
        "name": "list_views",
        "read_only": True,
        "handler": "_view_tool",
        "description": (
            "List the project's views (custom UI under `views/<name>/`) with their title, the nodes each reads, "
            "its files, and its state for the default parameters: ready, missing (a read node has no output), "
            "stale (one is out of date) or error (with the reason)."
        ),
        "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "read_view",
        "read_only": True,
        "handler": "_view_tool",
        "description": (
            "Return one view's state, what a browser saw rendering it (rendered, or a compile or runtime error, "
            "and how many warnings and errors its console holds: read_view_log shows them), and the full source "
            "of each of its files, view.json first (a picture or font by its type and size)."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"name": {"type": "string"}},
            "required": ["name"],
            "additionalProperties": False,
        },
    },
    {
        "name": "write_view",
        "read_only": False,
        "handler": "_view_tool",
        "description": (
            "Create a view or replace its manifest (`views/<name>/view.json`). `reads` lists the nodes whose "
            "outputs the view may read, and nothing else is readable from it. The entry file (default App.tsx) "
            "is written separately with write_view_file. Returns the view's state."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "snake_case view name; also the folder name"},
                "title": {"type": "string"},
                "description": {"type": "string"},
                "reads": {"type": "array", "items": {"type": "string"}, "description": "node names"},
                "docs": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "project documents the view shows the text of with useDoc (README, plan, research/notes)",
                },
                "actions": {
                    "type": "array",
                    "items": {"type": "string", "enum": ["copyLink", "share", "run"]},
                    "description": "what the view's buttons may ask the page to do: copyLink, share (the Share dialog), run (read nodes, after the person confirms)",
                },
                "entry": {"type": "string", "description": "the component file, default App.tsx"},
                "runtime": {"type": "string", "enum": ["react"]},
                "canvas": {
                    "description": (
                        "pin the view on the graph's canvas, rendered live: true, or "
                        '{"width": 560, "height": 360} in pixels; false unpins it'
                    ),
                },
                "card": {
                    "type": "string",
                    "description": (
                        "the picture a link to the view shows in chat apps once it is published with `exuvia "
                        "publish-view`: a .png or .jpg among the view's files, 1200x630. Kept when left out; \"\" for none"
                    ),
                },
            },
            "required": ["name"],
            "additionalProperties": False,
        },
    },
    {
        "name": "write_view_file",
        "read_only": False,
        "handler": "_view_tool",
        "description": (
            "Create or overwrite one file of a view, e.g. `App.tsx` or `components/Chart.tsx` (paths are "
            "relative to the view folder; .tsx .ts .jsx .js .css .json .html .md .svg, at most 512 KB). A picture, "
            "font, sound or 3D model (.png .jpg .jpeg .webp .avif .gif .woff2 .mp3 .glb, at most 5 MB, and 20 MB "
            "for the view's together) is written from its bytes as a base64 `data:` URL in `source`. "
            "`source` is the complete file: to change part of a file that is there, use edit_view_file. The "
            "result's `browser` says what an open workbench saw rendering this version: a compile or runtime "
            "error, with its message, file and line, is a broken view to fix before you say it is done. "
            "`console` holds the warnings and errors it wrote to the console (read_view_log for all of it)."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "the view"},
                "path": {"type": "string"},
                "source": {"type": "string"},
            },
            "required": ["name", "path", "source"],
            "additionalProperties": False,
        },
    },
    {
        "name": "edit_view_file",
        "read_only": False,
        "handler": "_view_tool",
        "description": (
            "Change part of one file of a view by exact string replacement, instead of resending it with "
            "write_view_file. `old_string` must appear exactly once unless `replace_all` is set. Returns what "
            "write_view_file returns (the view's state, `browser`, `console`) and a unified diff of the change."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "the view"},
                "path": {"type": "string", "description": "relative to the view folder, e.g. App.tsx or view.json"},
                "old_string": {
                    "type": "string",
                    "description": "Text to replace, copied exactly from the file (indentation included)",
                },
                "new_string": {"type": "string", "minLength": 0, "description": "What replaces it; empty deletes it"},
                "replace_all": {
                    "type": "boolean",
                    "description": "Replace every occurrence; otherwise `old_string` must appear exactly once",
                },
            },
            "required": ["name", "path", "old_string", "new_string"],
            "additionalProperties": False,
        },
    },
    {
        "name": "read_view_log",
        "read_only": True,
        "handler": "_view_tool",
        "description": (
            "Return what the current version of a view wrote to the browser's console when an open workbench "
            "rendered it, and every error it threw, in order: each line has the seconds since the view loaded, "
            "the level (debug, log, info, warn, error), the file and line it came from when known, and the "
            "text. Chart libraries warn here about what they could not draw (Vega: an unknown field, an "
            "infinite extent, a dropped encoding), so read it before saying a view that rendered is right. A "
            "`console.log` in the view's code shows up here too, for a value you need to see. `level` keeps "
            "only that level and those above it (`warn`: warnings and errors)."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "the view"},
                "level": {"type": "string", "enum": ["debug", "log", "info", "warn", "error"]},
            },
            "required": ["name"],
            "additionalProperties": False,
        },
    },
    {
        "name": "interact_view",
        "read_only": False,
        "handler": "_view_tool",
        "description": (
            "Try a view as a person would, and see what happens: an open workbench loads the view's current "
            "version in a frame of its own, out of sight, replays `steps` in it in order, and returns what each "
            "step did, the requests the view made meanwhile (its queries, with their SQL), and what it wrote to "
            "the console. Use it after writing anything a person operates (a brush, a filter, a tab, a button, "
            "a sortable table): rendering without an error does not show that a control does anything. "
            "A step is one of: "
            '{"click": sel} (`at`: [x, y] within the element, default its middle); {"hover": sel}; '
            '{"fill": sel, "value": text} (an input, a textarea, or a select by option value or label); '
            '{"press": "Enter", "on": sel} (`on` left out: whatever has the focus; `Shift+Tab` for a chord); '
            '{"drag": sel, "from": [x, y], "to": [x, y]} (a brush or a slider; `moves`: how many steps the '
            "pointer takes, default 8); "
            '{"wait_for": sel} (until it is there, `timeout` ms, default 5000); {"wait_ms": 300}; '
            '{"read": sel} (its text, box, value and how many match); '
            '{"eval": "expression"} (JavaScript in the view\'s frame, awaited, answered as JSON: '
            "`document.querySelectorAll('tr').length`, or `charts[0].view.signal('brush')` for a Vega signal: "
            "`charts` holds each Vega chart on the page as {el, view, spec, vgSpec}). "
            "A selector is CSS (`.overview canvas`, `[data-testid=period]`), or `text=Run` for the innermost "
            'element that says so. A place is pixels from the element\'s left and top, or a share of it: '
            '["20%", "50%"]. A step waits up to 3 seconds for its element; the first step that fails ends the '
            "script, and a script that takes over 40 seconds in all comes back with no step results. The steps change nothing in the project: they cannot run nodes, and the view's own actions "
            "(copyLink, share, run) need a real click. Needs a workbench open on the project in a browser."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "the view"},
                "steps": {
                    "type": "array",
                    "minItems": 1,
                    "items": {"type": "object"},
                    "description": 'e.g. [{"drag": ".overview canvas", "from": ["20%", "50%"], "to": ["60%", "50%"]}, {"read": ".period"}]',
                },
                "width": {"type": "integer", "description": "the frame's width in pixels, default 1024 (try 390 for a phone)"},
                "height": {"type": "integer", "description": "the frame's height in pixels, default 720"},
                "dark": {"type": "boolean", "description": "dark mode or light; left out: as the open workbench is"},
            },
            "required": ["name", "steps"],
            "additionalProperties": False,
        },
    },
    {
        "name": "screenshot_view",
        "read_only": True,
        "handler": "_view_tool",
        "description": (
            "See a view: a picture of its current version, as a person opening it would see it, taken by the "
            "headless browser the server draws email pictures with (EXUVIA_RENDER_URL). Use it once a view "
            "renders, to see what rendering without an error does not show: an empty chart, overlapping labels, "
            "a table cut off, colors that vanish in dark mode, a layout that breaks at a phone's width. The "
            "whole view, as tall as it is (up to 2000 px), unless `height` asks for just the first screen. "
            "`params` sets the view's run parameters (as its link does). The picture comes back as an image "
            "(`images` over HTTP); a model that takes no images gets only the text. Without a browser set up on "
            "the server it says so: then interact_view and read_view_log are how to check the view."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "the view"},
                "width": {"type": "integer", "description": "CSS pixels, default 1024 (try 390 for a phone)"},
                "height": {"type": "integer", "description": "just the first screen, this tall; left out: the whole view"},
                "dark": {"type": "boolean", "description": "dark mode; default light"},
                "params": {"type": "object", "description": "run parameters for the view, e.g. {\"as_of\": \"2026-03-02\"}"},
            },
            "required": ["name"],
            "additionalProperties": False,
        },
    },
    {
        "name": "delete_view_file",
        "read_only": False,
        "handler": "_view_tool",
        "description": "Delete one file of a view.",
        "input_schema": {
            "type": "object",
            "properties": {"name": {"type": "string"}, "path": {"type": "string"}},
            "required": ["name", "path"],
            "additionalProperties": False,
        },
    },
    {
        "name": "delete_view",
        "read_only": False,
        "handler": "_view_tool",
        "description": "Delete a whole view folder. Only when the user asked for it.",
        "input_schema": {
            "type": "object",
            "properties": {"name": {"type": "string"}},
            "required": ["name"],
            "additionalProperties": False,
        },
    },
    {
        "name": "restore_view_file",
        "read_only": False,
        "handler": "_view_tool",
        "description": (
            "Make a saved version of one view file its current content again (also brings back a deleted file "
            "or view). `path` is relative to the view folder; the hash comes from list_revisions with `view`."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"name": {"type": "string"}, "path": {"type": "string"}, "hash": {"type": "string"}},
            "required": ["name", "path", "hash"],
            "additionalProperties": False,
        },
    },
    {
        "name": "run_node",
        "read_only": False,
        "handler": "_tool_run_node",
        "description": (
            "Run a node (and any stale upstream nodes). Returns the error and log tail on failure; on success "
            "the output schema, row count and first rows (`parts`, by name, for several outputs), and `emails`: "
            "what became of each `exuvia.email`, as read_run says. `params` "
            "overrides run parameters for this run (e.g. {\"as_of\": \"2026-03-02\"} to replay a past date). "
            "`full_refresh` (partitioned nodes only) rebuilds the output from empty. It waits up to "
            "`wait_seconds` (default 240, at most 900; 0 returns at once); a run still going then comes back as "
            "status `running` with its run_id and log so far: follow it with read_run (which can wait too) or "
            "stop it with cancel_run. Calling run_node again would queue another run."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "params": {"type": "object"},
                "full_refresh": {"type": "boolean"},
                "wait_seconds": {
                    "type": "integer", "minimum": 0, "maximum": 900,
                    "description": "how long to wait for the run to end, default 240",
                },
            },
            "required": ["name"],
            "additionalProperties": False,
        },
    },
    {
        "name": "backfill",
        "read_only": False,
        "handler": "_tool_backfill",
        "description": (
            "Replay the graph once per value of one run parameter, one value after another: a date range of "
            "`as_of` (`start`, `end`, weekdays only unless `weekdays` is false) or a list of `values`. Each value "
            "runs what is not already fresh for it (all of it with `force`); `targets` limits it to those nodes "
            "and what they need. Only when the user asked for a replay or backfill of past values: it can start "
            "hundreds of runs. Returns at once with the backfill's progress; `action` \"status\" reads it again "
            "and \"cancel\" stops it after the value it is on. One backfill at a time per project."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["start", "status", "cancel"], "description": "default start"},
                "param": {"type": "string", "description": "the parameter to replay, e.g. as_of"},
                "start": {"type": "string", "description": "first date, YYYY-MM-DD (a date parameter)"},
                "end": {"type": "string", "description": "last date, included"},
                "weekdays": {"type": "boolean", "description": "Monday to Friday only (default true)"},
                "values": {"type": "array", "items": {}, "description": "explicit values instead of a range"},
                "targets": {"type": "array", "items": {"type": "string"}},
                "params": {"type": "object", "description": "other parameters' values for every run"},
                "force": {"type": "boolean"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "query_data",
        "read_only": True,
        "handler": "_tool_query_data",
        "description": (
            "Run read-only DuckDB SQL over the current outputs of all table nodes; each node is a view "
            "named after the node, and each table of a node with several outputs is `<node>.<name>` (or `\"<node>.<name>\"`, one quoted name). Use it to inspect data before writing or after running nodes. Max 50 rows returned. "
            "`params` picks which parameter set the views show (defaults otherwise). For nodes that depend on "
            "parameters, `<node>__runs` unions every parameter set that has run, with a `_<param>` column each — "
            "use it to compare runs across dates. It reads node outputs only: no other file and no network "
            "(read a file in a node instead). A result cut at 50 rows says so at the end."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"sql": {"type": "string"}, "params": {"type": "object"}},
            "required": ["sql"],
            "additionalProperties": False,
        },
    },
    {
        "name": "define_param",
        "read_only": False,
        "handler": "_tool_define_param",
        "description": (
            "Declare or change a project run parameter (stored in exuvia.json). Nodes that list it in `params` "
            "get one output per value. Use a `date` parameter named `as_of` with default `today` when results "
            "should be reproducible as of a past date."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "snake_case parameter name"},
                "type": {"type": "string", "enum": ["date", "string", "number", "boolean"]},
                "default": {"description": "default value; for a date, `today` means the run date"},
                "description": {"type": "string"},
            },
            "required": ["name", "type"],
            "additionalProperties": False,
        },
    },
    {
        "name": "set_stage",
        "read_only": False,
        "handler": "_stage_tool",
        "description": (
            "Create or change a stage: one step of the graph (ingest, features, reports, ...), a labelled region "
            "on the canvas and a section of the Notebook layout. Stored in exuvia.json, so nothing goes stale. "
            "`nodes` is the stage's whole list of nodes (a node moves out of any other stage)."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "snake_case stage name, e.g. ingest"},
                "nodes": {"type": "array", "items": {"type": "string"}, "description": "node names, in reading order: the Notebook layout lists the stage's nodes in this order (after what each reads)"},
                "title": {"type": "string", "description": "the label on the canvas; default the name"},
                "description": {"type": "string", "description": "what the stage does, one sentence"},
            },
            "required": ["name", "nodes"],
            "additionalProperties": False,
        },
    },
    {
        "name": "delete_stage",
        "read_only": False,
        "handler": "_stage_tool",
        "description": "Remove a stage from the canvas. Its nodes stay; they are just no longer in a stage.",
        "input_schema": {
            "type": "object",
            "properties": {"name": {"type": "string"}},
            "required": ["name"],
            "additionalProperties": False,
        },
    },
    {
        "name": "delete_param",
        "read_only": False,
        "handler": "_tool_delete_param",
        "description": (
            "Remove a project run parameter from exuvia.json. Only when the user asked for it: nodes that still "
            "read it fail until they stop declaring it."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"name": {"type": "string"}},
            "required": ["name"],
            "additionalProperties": False,
        },
    },
    {
        "name": "rename_project",
        "read_only": False,
        "handler": "_tool_rename_project",
        "description": (
            "Change the project's display name, as lists and the workbench show it. Only when the user asked "
            "for it. The project's id (its folder and URL) does not change, so links, sharing and outputs stay "
            "as they are. An empty name shows the id instead."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"name": {"type": "string", "minLength": 0, "description": "the new name: one line, at most 100 characters"}},
            "required": ["name"],
            "additionalProperties": False,
        },
    },
    {
        "name": "list_runs",
        "read_only": True,
        "handler": "_tool_list_runs",
        "description": (
            "Recent runs, newest first: of one node (`name`) or of every node. Each has its id, node, status "
            "(queued, running, success, cached, failed, skipped; a stopped run is failed with error `cancelled`), trigger (schedule, cascade, agent, mcp, api, "
            "...), who started it, when it was queued, started and finished (UTC), its parameter values, rows and "
            "error. Use it to see whether scheduled runs succeeded and to find a failed one; read_run gives its log."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "a node name; omit for every node"},
                "limit": {"type": "integer", "description": "how many runs, default 20, at most 100"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "read_run",
        "read_only": True,
        "handler": "_tool_read_run",
        "description": (
            "One run, by the id list_runs or run_node gave: status, trigger, timing, parameter values, the "
            "output ids of the inputs it read, rows and schema, the error, and the end of its log (`log_lines`, "
            "default 200), stdout and stderr in the order printed. A run still queued or running shows its log so "
            "far; `wait_seconds` (at most 900) waits that long for it to end first. When a long traceback pushes "
            "what the node printed out of the tail, `printed` has the lines just before it. When the node's code "
            "has changed since, `source` is the code that run executed. `emails` says what became of each "
            "exuvia.email it sent: queued, accepted by the relay, failed (with `error`) or not_sent."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "run_id": {"type": "string"},
                "log_lines": {"type": "integer", "description": "how many lines from the end of the log, default 200"},
                "wait_seconds": {
                    "type": "integer", "minimum": 0, "maximum": 900,
                    "description": "wait up to this long for a queued or running run to end, default 0",
                },
            },
            "required": ["run_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "cancel_run",
        "read_only": False,
        "handler": "_tool_cancel_run",
        "description": (
            "Stop a run that is queued or running, by the id run_node or list_runs gave: a running attempt is "
            "killed, a queued run (waiting for its upstream nodes or behind another run of the same node) ends "
            "at once, and it is not retried. It ends failed with error `cancelled`; runs downstream of it in the "
            "same batch are skipped. Use it for a run that hangs or that runs code you have since fixed."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"run_id": {"type": "string"}},
            "required": ["run_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "list_packages",
        "read_only": True,
        "handler": "_tool_list_packages",
        "description": (
            "The packages this project lists in its pyproject.toml, each with the version installed and whether "
            "it comes from the project or from exuvia itself, plus the install status (installing, ready, failed "
            "with uv's error) and any requests still waiting for approval. With `environment: true`, also "
            "`environment`: every package installed where nodes import from (exuvia's own environment and the "
            "project's install), name to version. Check it before asking for a package. `view_packages` lists "
            "the npm packages the project's views may import (its package.json)."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "environment": {"type": "boolean", "description": "also list every installed package"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "list_env",
        "read_only": True,
        "handler": "_tool_list_env",
        "description": (
            "The project's environment variables, which every node gets in os.environ: each one's name, whether "
            "it is secret, and a plain variable's value. A secret's value is never shown, and it appears as *** "
            "in run logs. `readable: false` marks a secret this server cannot decrypt, which nodes do not get "
            "until a person enters it again. `source` says where each comes from: `project` (the project's own), "
            "`group` (inherited from the hub group the project is in, named in `group`) or `hub` (set by the "
            "hub's admins for every project on it, or granted to this project); a project variable wins over its "
            "group's of the same name (`overrides_group`), and both over the hub's (`overrides_hub`). People set "
            "them in the workbench's Settings tab (Environment), on the group's page or (admins) on the hub's "
            "page; you cannot set them (request_secret asks for a secret, request_env proposes a new value for a "
            "plain one). Check here for the name of an API key or setting before writing a node "
            "that reads one. When configured on the hub, also includes `integrations` (each with `id`, `name`, "
            "`description`, `mode`, `env_var`, `connected`, `has_spec` when an API descriptor is available, and when "
            "connected: `account`, `auto_refreshes`, `expired`, `refresh_error`, `needs_reconnect`; connected ones "
            "populate `os.environ[<env_var>]`, call `describe_integration` for endpoints/schemas when `has_spec` is "
            "true, and unconnected or expired ones are connected by a project editor in Data → Connections & OAuth) "
            "and `run_identity_audiences` (for `exuvia.identity_token(audience)`). For hub-managed database "
            "connections and restricted secrets (including ones not yet granted to this project), call list_resources."
        ),
        "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "describe_integration",
        "read_only": True,
        "handler": "_tool_describe_integration",
        "description": (
            "Return a hub integration's API descriptor / OpenAPI spec (endpoints, query parameters, response schemas, "
            "and usage notes) along with its connection status for this project. Call this before writing code against "
            "a hub integration listed in guide or list_env (especially when `has_spec: true`). Never returns tokens or secrets."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "id": {
                    "type": "string",
                    "description": "Integration id from guide or list_env (e.g. 'acme').",
                },
            },
            "required": ["id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "list_catalogs",
        "read_only": True,
        "handler": "_tool_list_catalogs",
        "description": (
            "List available data catalog plugins (public S3/HTTPS datasets, Hugging Face Datasets, "
            "BigQuery Public Data, Iceberg REST, and any host or project-local `catalogs/*.json` plugins) "
            "with auth readiness, missing variables, and SQL `-- attach:` usage. Call this when looking for "
            "public datasets or external catalogs to query in SQL nodes."
        ),
        "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "describe_catalog",
        "read_only": True,
        "handler": "_tool_describe_catalog",
        "description": (
            "Return full details for a data catalog plugin: its tables, parameterized templates, sample tables, "
            "required/optional environment variables, setup notes, and an example SQL node header. "
            "Never returns secrets."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "id": {
                    "type": "string",
                    "description": "Catalog id from list_catalogs (e.g. 'public_s3', 'huggingface', 'bigquery_public').",
                },
            },
            "required": ["id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "browse_catalog",
        "read_only": True,
        "handler": "_tool_browse_catalog",
        "description": (
            "Browse a data catalog plugin live: omit `schema` to list schemas/datasets, pass `schema` to list "
            "tables, or pass both `schema` and `table` to inspect column types and a bounded sample of rows "
            "plus ready-to-use `-- attach:` / `-- store: view` SQL. Never returns secrets."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "id": {"type": "string", "description": "Catalog id from list_catalogs (e.g. 'public_s3', 'huggingface', 'bigquery_public')."},
                "schema": {"type": "string", "description": "Optional schema, dataset, or Hugging Face repo (e.g. 'nyc_taxi', 'stanfordnlp/imdb')."},
                "table": {"type": "string", "description": "Optional table, template name, or Hugging Face file path to preview."},
                "limit": {"type": "integer", "description": "Max sample rows to return (1–100, default 20)."},
            },
            "required": ["id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "request_secret",
        "read_only": False,
        "handler": "_tool_request_secret",
        "description": (
            "Ask the user to set a project API key, token or other secret a node needs, without it passing through "
            "you: give only the variable's name and why. They enter the value themselves (the workbench's "
            "Settings tab, or `exuvia env set` in their own terminal) and it is stored encrypted. The result says "
            "whether it is set, and otherwise how they set it (a link, a command): pass that on. Never ask for the "
            "value, write one into a file or command, or run `exuvia env set` yourself. list_env shows when it "
            "is set; then run the node. Prefer `exuvia.identity_token(audience)` for configured run-identity "
            "audiences, or Data → Connections & OAuth for an admin-configured hub integration, instead of asking the "
            "user to paste a personal credential. To request access to an existing hub secret or database "
            "connection from a hub admin instead, check list_resources and call request_resource."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "the variable's name, e.g. FRED_API_KEY"},
                "reason": {"type": "string", "description": "one line for the user: what needs it"},
            },
            "required": ["name", "reason"],
            "additionalProperties": False,
        },
    },
    {
        "name": "request_env",
        "read_only": False,
        "handler": "_tool_request_env",
        "description": (
            "Propose a new value for a plain (non-secret) project variable, such as a feature flag or setting a "
            "node reads (`AUTO_PUBLISH_ENABLED` from `false` to `true`), for the user to approve: nothing changes "
            "until they do, in the workbench's Settings tab (Environment). Such variables are often safety "
            "gates, so never get around this by writing the value elsewhere. Give the name, the new value and "
            "why. The result's `status`: `pending` (waiting for the user, with the value now as `current`: pass "
            "on the link or command the result gives), `approved` or `set` (it has the value: run the node), or "
            "`declined` (the user turned it down: don't ask again unless they tell you to). Call it again with "
            "the same value to see where it stands. A variable locked against agent requests in Settings → "
            "Environment is refused: a person has to change it by hand. For a secret (an API key, a token) call "
            "request_secret instead: a value given here is shown to the user and kept in the clear."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "the variable's name, e.g. AUTO_PUBLISH_ENABLED"},
                "value": {"type": "string", "description": "the new value to propose, e.g. true"},
                "reason": {"type": "string", "description": "one line for the user: why it should change"},
            },
            "required": ["name", "value", "reason"],
            "additionalProperties": False,
        },
    },
    {
        "name": "list_resources",
        "read_only": True,
        "editor_only": True,
        "handler": "_tool_list_resources",
        "description": (
            "The hub's restricted secrets and PostgreSQL/Oracle database connections for this project: each "
            "resource's `id`, `name`, `kind` (`secret`, `postgres`, `oracle`) and access `status` (`granted`, "
            "`pending` or null when not yet requested). Never returns secret values, connection strings or "
            "other projects' requests. Project editors only. Call request_resource to ask a hub admin for "
            "access to one that is not granted yet."
        ),
        "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "request_resource",
        "read_only": False,
        "handler": "_tool_request_resource",
        "description": (
            "Request access for this project to a hub secret or database connection listed by list_resources. "
            "A hub admin approves or dismisses the request in Admin → Secrets and databases; editors can view "
            "pending and granted states in Settings → Environment (the returned `workbench` link). Idempotent "
            "when a request is already pending or access is already granted. Project editors only."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "the hub resource's name (or id), as list_resources shows it"},
            },
            "required": ["name"],
            "additionalProperties": False,
        },
    },
    {
        "name": "withdraw_resource_request",
        "read_only": False,
        "handler": "_tool_withdraw_resource_request",
        "description": (
            "Withdraw a pending access request for a hub secret or database connection on this project. "
            "Never revokes an existing grant (only a hub admin can revoke access). Project editors only."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "the hub resource's name (or id), as list_resources shows it"},
            },
            "required": ["name"],
            "additionalProperties": False,
        },
    },
    {
        "name": "request_packages",
        "read_only": False,
        "handler": "_tool_request_packages",
        "description": (
            "Ask for packages to be added to the project's pyproject.toml and installed, for nodes that import "
            "something not available. Give PyPI requirement strings (`scikit-learn`, `scipy>=1.14`); one without "
            "a version is pinned to the version installed. Depending on the server, the request either waits for "
            "a person to approve it in the workbench or is installed right away; the result says which. Ask only "
            "for packages the task needs, and check the package name: never guess at names."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "packages": {"type": "array", "items": {"type": "string"}, "minItems": 1},
                "reason": {"type": "string", "description": "one line for the person approving: what needs it"},
            },
            "required": ["packages", "reason"],
            "additionalProperties": False,
        },
    },
    {
        "name": "add_view_packages",
        "read_only": False,
        "handler": "_tool_add_view_packages",
        "description": (
            "Add npm packages for views to import (charting, tables, dates, markdown...) to the project's "
            "package.json: `recharts`, `date-fns@^4`, `@tanstack/react-table`. One without a version is pinned to "
            "the newest release. Each one is checked on the CDN exuvia serves them from and added right away; a view "
            "then imports it by name (`import { LineChart } from \"recharts\"`), and a subpath "
            "(`lodash-es/debounce`, `leaflet/dist/leaflet.css`) works too. Views run with no network, so a package "
            "that fetches anything (map tiles, web fonts, an API) will not work there. Never add react, react-dom, "
            "apache-arrow or vega-embed: views have them already."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "packages": {"type": "array", "items": {"type": "string"}, "minItems": 1},
            },
            "required": ["packages"],
            "additionalProperties": False,
        },
    },
    {
        "name": "docs",
        "read_only": True,
        "handler": "_tool_docs",
        "description": (
            "exuvia's documentation (the README of the installed version, read locally), for what the guide does "
            "not cover: the `exuvia` command line, updating, deploying a server or hub, auth and tokens, package "
            "indexes, executors, the HTTP API, MCP setup, views in depth, the code's history in git (`exuvia "
            "mirror`). No input: the table of contents. `topic`: one section by its heading. `query`: the "
            "passages that best match some words."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "topic": {"type": "string", "description": "a heading from the table of contents, e.g. `Kerberos` or `Deploying`"},
                "query": {"type": "string", "description": "words to search for, e.g. `postgres records`"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "version",
        "read_only": True,
        "handler": "_tool_version",
        "description": (
            "Which exuvia this is and how to update it: the running `version`, how it was `install`ed (`uvx`, "
            "`uv-tool`, `pipx`, `pip`, `source`, or `deployed` from the image), the `latest` release, `update` "
            "(`available`, `current`, `off`, `dev` or `error`) and `upgrade`: the command that updates this "
            "install (null when deployed: whoever runs it deploys the new `image`). Through `exuvia mcp --url` it "
            "answers for the server and for this machine's exuvia, which can differ. An update takes effect on "
            "restart. Never update exuvia unless the user asks."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "refresh": {"type": "boolean", "description": "ask PyPI again rather than use the answer cached for a few hours"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "report_issue",
        "read_only": True,
        "handler": "_tool_report_issue",
        "description": (
            "Tell the exuvia maintainers something is wrong or missing in exuvia itself (a bug, a tool that fails "
            "on valid input, wrong or confusing instructions, a missing feature, feedback), not in the user's own "
            "code or data. Sends nothing: returns a draft GitHub issue and a link that opens it prefilled, for the "
            "user to submit. Give what you did, what happened (the exact error) and what you expected; never "
            "secrets or the user's data."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "one line, specific: the symptom, not 'it broke'"},
                "details": {
                    "type": "string",
                    "description": (
                        "Markdown: what you were doing, what happened (exact error), what you expected, and "
                        "the smallest steps that reproduce it"
                    ),
                },
                "kind": {"type": "string", "enum": ["bug", "idea", "feedback"], "description": "default bug"},
            },
            "required": ["title", "details"],
            "additionalProperties": False,
        },
    },
]


# A README up to this many characters goes into the guide whole; a longer one by its first paragraph.
README_IN_GUIDE = 6000

_SPECS = {t["name"]: t for t in TOOL_SPECS}
# What a model and an MCP client see of each tool.
TOOLS: list[dict[str, Any]] = [{k: t[k] for k in ("name", "description", "input_schema")} for t in TOOL_SPECS]
READ_TOOLS = frozenset(t["name"] for t in TOOL_SPECS if t["read_only"])
# Read-only tools a project viewer may call (excludes editor-only reads like list_resources).
VIEWER_TOOLS = frozenset(t["name"] for t in TOOL_SPECS if t["read_only"] and not t.get("editor_only"))
RESOURCE_TOOLS = frozenset({"list_resources", "request_resource", "withdraw_resource_request"})
# The tools that ask for packages: with EXUVIA_AGENT_PACKAGES=off they can only
# be refused, so they are not offered (switched_off).
PACKAGE_REQUEST_TOOLS = frozenset({"request_packages", "add_view_packages"})


def switched_off() -> frozenset[str]:
    """The tools this server's settings turn off. They are left out of the
    tool list (Agent.tools, the MCP endpoints) rather than offered and then
    refused, so neither the model nor an MCP client spends a call on one."""
    return PACKAGE_REQUEST_TOOLS if agent_mode() == "off" else frozenset()
VIEW_TOOLS = frozenset(t["name"] for t in TOOL_SPECS if t["handler"] == "_view_tool")

RUNS_LIMIT = 100
SHOT_WIDTH = 1024  # screenshot_view's default width, CSS pixels
# The most screenshot_view takes for either side: the model API refuses a
# request with more than 20 images when one is larger, and the pictures stay
# in a conversation's history (the client never takes them out: changing an
# earlier turn would undo the prompt cache and the model's kept thinking;
# with Claude the API clears old ones on the server, llm.AnthropicProvider).
SHOT_MAX = 2000
SHOT_BYTES = 3_750_000  # and the largest PNG: 5 MB as base64, the API's limit for one image
RUN_LOG_LINES = 200
RUN_WAIT_DEFAULT = 240  # seconds run_node waits: under the ~300 s idle timeout of common MCP clients
RUN_WAIT_MAX = 900  # the stdio relay's own timeout (mcp_server.REMOTE_TIMEOUT)
RUNNING_LOG_LINES = 20
RUN_TEXT_MAX = 20000  # characters of a read_run answer
RUN_SOURCE_MAX = 8000
ANSWER_MAX = 12000  # characters of a run_node or query_data answer


def _leading_rows(rows: list[dict[str, Any]], budget: int) -> list[dict[str, Any]]:
    """As many of ``rows``, from the first, as fit in ``budget`` characters of JSON."""
    kept, used = [], 2
    for r in rows:
        used += len(json.dumps(r, default=str)) + 2
        if used > budget:
            break
        kept.append(r)
    return kept


# Longest JSON answer of any tool, in characters (run_node and query_data
# keep to ANSWER_MAX); a longer one is cut by _fit to whole items.
TOOL_ANSWER_MAX = 40000
# How to get what a cut answer left out, by tool.
CUT_HINTS = {
    "run_node": "query_data reads the output, read_run the whole log",
    "list_runs": "ask for a smaller `limit`, or one node's runs with `name`",
    "read_run": "a smaller `log_lines` shows less of the log",
    "read_timeline": "ask for a smaller `limit`, or one node or stage, and page back with `before`",
    "list_nodes": "page on with `after`, or ask for `brief: true`",
    "list_revisions": "read_revision shows one version",
    "list_packages": "leave out `environment`",
    "read_tag": "read_tag with `path` shows one file",
}
LOG_KEYS = ("log_tail", "log", "printed")  # strings whose end matters more than their start


def _largest(holder: dict[str, Any], whole: dict[int, Any]) -> list[Any]:
    """[size, parent, key, path] of the largest list (not in ``whole``) or
    long string in ``holder["answer"]``, by its length as JSON; [] if none."""
    best: list[Any] = []

    def walk(parent: Any, key: Any, path: str) -> None:
        v = parent[key]
        if isinstance(v, dict):
            for k in v:
                walk(v, k, f"{path}.{k}" if path else str(k))
            return
        if isinstance(v, list):
            for i in range(len(v)):
                walk(v, i, f"{path}[{i}]")
            if not v or id(v) in whole:
                return
        elif not isinstance(v, str) or len(v) <= 100:
            return
        size = len(json.dumps(v))
        if not best or size > best[0]:
            best[:] = [size, parent, key, path]

    walk(holder, "answer", "")
    return best


def _fit(value: Any, limit: int, more: str = "") -> str:
    """``value`` as JSON within ``limit`` characters. One that is longer is cut
    where it is largest, a list to its first items and a string to its start
    (a log to its end), until it fits; the JSON stays whole, and a line after
    it says what was cut and ``more``: how to get the rest. A model never reads
    JSON that stops mid-value."""
    text = json.dumps(value, default=str)
    if len(text) <= limit:
        return text
    holder = {"answer": json.loads(text)}  # a copy to cut, of plain values
    room = limit - 400  # for the note
    cut: dict[str, list[Any]] = {}  # path -> [kept, of] or [kept, of, "first" | "last"] for a string
    whole: dict[int, Any] = {}  # lists down to one item too large itself (kept, so ids stay theirs): cut inside it
    for _ in range(200):
        excess = len(json.dumps(holder["answer"])) - room
        best = _largest(holder, whole) if excess > 0 else []
        if not best:
            break
        _, parent, key, path = best
        path = path or "the answer"
        v = parent[key]
        if isinstance(v, list):
            keep, dropped = len(v), 0
            while keep > 1 and dropped < excess:
                keep -= 1
                dropped += len(json.dumps(v[keep])) + 2
            if keep == len(v):  # one item, too large itself: cut inside it
                whole[id(v)] = v
                continue
            parent[key] = v[:keep]
            if keep == 1:
                whole[id(parent[key])] = parent[key]
            cut.setdefault(path, [0, len(v)])[0] = keep
        else:
            tail = key in LOG_KEYS
            if path in cut:  # cut before: without its mark
                v = v[1:] if tail else v[:-1]
            encoded = len(json.dumps(v))  # escapes make it longer than the string
            keep = max(int((encoded - excess - 20) * len(v) / encoded), 0)
            parent[key] = ("…" + v[len(v) - keep:]) if tail else (v[:keep] + "…")
            cut.setdefault(path, [0, len(v), "last" if tail else "first"])[0] = keep
    said = [
        f"`{path}` to its {how[0]} {kept} of {of} characters" if how else f"`{path}` to its first {kept} of {of} items"
        for path, (kept, of, *how) in cut.items()
    ]
    more = f". For the rest, {more}" if more else ""
    return json.dumps(holder["answer"]) + f"\n(cut to fit {limit} characters: {'; '.join(said)}{more})"


def _report_text(report: dict[str, Any]) -> str:
    """run_node's answer as JSON within ANSWER_MAX characters: first rows
    too wide to fit are cut to those that do, and it says how many it shows."""
    text = json.dumps(report, default=str)
    if len(text) <= ANSWER_MAX:
        return text
    report = json.loads(text)  # a copy to cut
    holders = [h for h in (report, *(report.get("parts") or {}).values()) if isinstance(h, dict) and h.get("head")]
    if holders:
        rest = sum(len(json.dumps({**h, "head": [], "parts": None}, default=str)) for h in holders) + 200
        if all(h is not report for h in holders):
            rest += len(json.dumps({**report, "parts": None}, default=str))
        budget = max(ANSWER_MAX - rest, 0) // len(holders)
        for h in holders:
            shown = _leading_rows(h["head"], budget)
            if len(shown) < len(h["head"]):
                h["head_note"] = f"the first {len(shown)} of {len(h['head'])} rows: they are wide; query_data reads more"
                h["head"] = shown
    return _fit(report, ANSWER_MAX, CUT_HINTS["run_node"])


def _utc(ts: Any) -> str | None:
    """A stored epoch time as ISO 8601 UTC, for a model to read."""
    if not isinstance(ts, (int, float)):
        return None
    return datetime.fromtimestamp(ts, UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _cursor(ts: float) -> str:
    """A post's time as ISO 8601 UTC with nine decimals: read_timeline's
    ``before`` for the page after the post, which ``_instant`` reads back as
    exactly the stored time. (A run's posts are a microsecond apart and a
    stored time is not a whole number of them, so a time rounded to
    microseconds skips a post or gives one twice.)"""
    whole = math.floor(ts)
    return f"{datetime.fromtimestamp(whole, UTC):%Y-%m-%dT%H:%M:%S}{f'{ts - whole:.9f}'[1:]}Z"


_DECIMALS = re.compile(r"(.*T\d\d:\d\d:\d\d)(\.\d+)(.*)")


def _instant(text: str) -> float:
    """An ISO date or date and time (UTC unless it says) as epoch seconds,
    with every decimal it was written with: ``fromisoformat`` stops at six."""
    text = text.strip().replace("Z", "+00:00")
    cut = _DECIMALS.fullmatch(text)
    when = datetime.fromisoformat(cut[1] + cut[3] if cut else text)
    whole = (when if when.tzinfo else when.replace(tzinfo=UTC)).timestamp()
    return whole + float("0" + cut[2]) if cut else whole


def _run_summary(run: dict[str, Any]) -> dict[str, Any]:
    out = {k: v for k, v in run.items() if k not in ("queued_at", "started_at", "finished_at") and v not in (None, "", {}, [])}
    for k in ("queued_at", "started_at", "finished_at"):
        if run.get(k) is not None:
            out[k.removesuffix("_at")] = _utc(run[k])
    return out


async def _wait_for_run(ws: Workspace, run_id: str, seconds: float) -> dict[str, Any] | None:
    """The run once it has ended, or as it is after ``seconds``."""
    deadline = time.monotonic() + seconds
    while True:
        run = ws.store.run(run_id)
        if run is None or run["status"] not in ("queued", "running") or time.monotonic() >= deadline:
            return run
        await asyncio.sleep(min(1.0, max(deadline - time.monotonic(), 0.05)))


def _running_report(ws: Workspace, target: str, queued: dict[str, str]) -> dict[str, Any]:
    """What run_node says about a run still going when it stops waiting: each
    queued run's status, and the log so far of the one running."""
    runs = {n: ws.store.run(rid) or {} for n, rid in queued.items()}
    out: dict[str, Any] = {
        "status": "running",
        "run_id": queued.get(target),
        "runs": {n: r.get("status") for n, r in runs.items()},
        "next": (
            "The run goes on. read_run with this run_id shows its log so far (wait_seconds waits for it to end); "
            "cancel_run stops it. Calling run_node again would queue another run."
        ),
    }
    going = next((n for n, r in runs.items() if r.get("status") == "running"), None)
    if going:
        log = (runs[going].get("log") or "").splitlines()
        if going != target:
            out["running_now"] = {"node": going, "run_id": queued[going]}
        out["log_tail"] = "\n".join(log[-RUNNING_LOG_LINES:])
    return out


def _available_packages(root: Path | None = None) -> str:
    """The data packages exuvia's environment has, plus the ones the project
    declares in its pyproject.toml (installed before a node runs)."""
    from .packages import PackagesError, declared

    try:
        extra = declared(root) if root else []
    except PackagesError:
        extra = []
    wanted = [
        "pandas", "numpy", "duckdb", "pyarrow", "polars", "scipy", "statsmodels",
        "scikit-learn", "requests", "httpx", "yfinance", "matplotlib",
    ]
    have = []
    for pkg in wanted:
        try:
            have.append(f"{pkg} {metadata.version(pkg)}")
        except metadata.PackageNotFoundError:
            pass
    out = ", ".join(have)
    if extra:
        out += "; and from the project's pyproject.toml: " + ", ".join(extra)
    return out


def _view_packages(root: Path) -> str:
    """The npm packages the project's views may import, for the prompt."""
    try:
        deps = npm_declared(root)
    except NpmError as e:
        return f"which does not parse ({e})"
    return "now: " + ", ".join(f"`{n}` {v}" for n, v in sorted(deps.items())) if deps else "none yet"


def _packages_how() -> str:
    mode = agent_mode()
    if mode == "off":
        return "ask the user to add a package you need; you cannot install packages on this server."
    if mode == "install":
        return "request_packages adds and installs packages directly on this server; ask only for what the task needs."
    return (
        "ask for a package with request_packages. A person approves the request in the workbench, so tell the "
        "user it is waiting for them, and re-run the node once list_packages shows it installed."
    )


SYSTEM = """You are the agent inside exuvia, a DAG workbench for analysts and data scientists. You build and maintain data pipelines by editing node files and running them.

## How exuvia works
- A project is a folder of node files in `nodes/`. One file = one node. File name (snake_case) = node name.
- Python node: a module with exactly one function decorated `@exuvia.node(...)`. Its parameter names ARE its upstream dependencies; each gets that node's output (a table arrives as a pandas DataFrame by default). For large tables, annotate the parameter as `duckdb.DuckDBPyRelation` (lazy `read_parquet` on DuckDB's default connection — query multiple inputs directly with `duckdb.sql("SELECT ... FROM a JOIN b ...")` without loading pandas), or `pyarrow.dataset.Dataset`, `pyarrow.RecordBatchReader`, `pyarrow.Table`, `polars.LazyFrame` or `polars.DataFrame`. Return a table: a pandas DataFrame, DuckDB relation (streamed directly to Parquet via `COPY`), pyarrow `Table` or `RecordBatchReader` (streamed batch-by-batch), polars `DataFrame` or `LazyFrame` (streamed with `sink_parquet`), or anything else that exports Arrow, kept with its Arrow types; a dict/list/scalar (stored as JSON; numpy values, dates, dataclasses and pydantic models are converted, NaN or ±Infinity becomes null); or None. Any other object (a fitted model, a custom class) fails the run: return the numbers you need from it. A DataFrame's index is stored as a column (`index` when unnamed) unless it is the default one: after a filter, sort or dropna end with `.reset_index(drop=True)`, or `.reset_index()` when the index is data (a date, a group key).
- A node's description is its function docstring (it wins over a module docstring; a SQL node: its first `--` lines), Markdown rendered in the notebook. Open with a one-sentence summary paragraph (canvas cards show only that, as plain text; keep maths out of it), then paragraphs, `-` lists or GFM tables; not `Args:` sections, whose indented lines render as code. Maths is KaTeX: `$...$` inline, `$$...$$` on lines of their own; a docstring with any backslash must be a raw string (`r\"\"\"...\"\"\"`), or `\\frac`, `\\beta` arrive as escape characters. Changing only a description never makes a node stale.
- Several outputs from one node: when one step yields several results of different shapes (a fit's predictions, coefficients and metrics; an API call that returns two tables), return a dict, dataclass or pydantic model of them, e.g. `return {"preds": preds_df, "coefs": coefs_df, "metrics": {"r2": r2}}`: lowercase identifier names, each table a table output and anything else JSON. SQL reads one as `<node>.<name>` (`select * from fit.coefs`); a Python parameter `fit` gets a dict of them, or the dataclass / pydantic model itself when annotated with it (`def report(fit: FitResult)`, the class in a `lib/` helper; table fields annotated with `duckdb.DuckDBPyRelation` / `pyarrow.dataset.Dataset` / `polars.LazyFrame` stay lazy; a JSON output can be typed the same way). Prefer separate nodes when the results do not come from one expensive step.
- Decorator keywords (literals only): `schedule="<cron>"` (local time) · `cascade=False` (don't re-run when an upstream output changes; default True) · `chart={...}` (a Vega-Lite spec WITHOUT `data`: the UI supplies the output rows) · `tags=[...]` · `retries=N` (0-10, for flaky sources such as APIs) with `retry_delay=<seconds>` (default 30, doubling) · `overlap="skip"` (drop a scheduled fire while the node is still running; default "queue": run it after) · `timeout=<seconds>` (an attempt that takes longer fails, then retries; default the server's EXUVIA_RUN_TIMEOUT, 1800; set it on nodes reading something that can hang, such as an external database) · `live=True` or `live=<seconds>` (re-run whenever a view reading it opens, or only when its output is older than that; the view shows the last output meanwhile; for data worth fetching whenever someone looks, such as quotes) · `partition_by="<column>"` (for data that grows each run, such as daily prices: a run returns rows for one or many values of the column, they replace those partitions and the rest are kept; `exuvia.partitions()` lists the values stored, [] on a first run or full refresh, so fetch only what is new; downstream reads the whole history; as_of doesn't split its output, but it is stale for an as_of it never ran for, so a past day or a backfill fills those days; rebuild it with run_node full_refresh) · `key=["date", "ticker"]` (the columns that identify a row: a null or a repeated key fails the run and the previous output stays; declare it on every table with a natural key; on a partitioned node it holds across all partitions) · `on_duplicate="last"` (with key: keep the last of a repeated key instead of failing, only for sources known to resend rows) · `merge=True` (partitioned, with key, for sources that send part of a day at a time: rows update or insert by key and stored rows stay; nothing is ever removed, so deletes and re-dated rows need full_refresh) · `push=True` (the output is uploaded from another machine that alone has the data, with `exuvia push`, or `exuvia.push_many` for several related push nodes, then one cascade; no upstream nodes, no schedule, never runs here: run_node refuses it) · `publish="<destination>:<table>"` (after each new output, write it to that table in a lake or warehouse; the destination is set up by name in exuvia.json `destinations` or by the server, with its credentials: never put them in a node; a partitioned node sends only the partitions whose rows changed, any other node replaces the whole table; a node whose output is split by run parameters can't publish unless it is partitioned) · `runs_on="<label>"` (runs on a person's own machine, such as a desktop logged in to a licensed data terminal, through `exuvia runner --label <label>`; no upstream nodes, not live, only the variables its code names; a new or changed one fails with "exuvia runner approve" until that person approves its code there: tell the user).
- SQL node (`.sql`): DuckDB SQL reading upstream nodes by name as tables — lazy, streaming straight from and to Parquet with no pandas in memory (prefer SQL nodes for joins, filters and aggregations over large tables). The first `--` lines are its description; settings are header lines: `-- schedule: <cron>`, `-- cascade: false`, `-- chart: {json}`, `-- retries: 2`, `-- retry_delay: 60`, `-- overlap: skip`, `-- timeout: 300`, `-- live: true` (or seconds), `-- partition_by: date` (then `$last_partition` is the newest stored value, or NULL), `-- key: date, ticker`, `-- on_duplicate: last`, `-- merge: true`, `-- runs_on: desk`, `-- publish: lake:options.ohlc`, `-- store: view` (bypass full Parquet storage for large catalog reads: saves only a 200-row preview sample + schema while downstream nodes query live with filter/column pushdown). `-- attach: crm = postgres:dbname=crm host=db password=${CRM_PASSWORD}` (repeatable) attaches anything DuckDB can attach, read-only, under that name before the SQL runs: a path or URL (`.duckdb`, `.db`, `s3://...`), `postgres:`, `mysql:`, `sqlite:`, `ducklake:` or `md:` strings, or `'<target>' (TYPE iceberg, ENDPOINT '...')` with ATTACH's options; or a connector / data catalog plugin by name (`open = public_s3`, `hf = huggingface`, `bq = bigquery_public`, `lake = lobster`, or `lib.<module>` defining CONNECTOR). Call `list_catalogs`, `describe_catalog`, and `browse_catalog` to discover schemas, tables, column types, and sample rows from public S3, Hugging Face, BigQuery, Iceberg REST, and project catalogs. `${NAME}` is a project variable or secret, filled in at run time: never write a password into the node. Read its tables as `<name>.<schema>.<table>`; they are never mistaken for nodes. Use it for data in another database instead of copying it in a Python node.
- For a PostgreSQL or Oracle connection granted by a hub admin, start a SQL source node with `-- connection: warehouse` (use the granted name). The hub sends one SELECT or WITH query in the database's dialect. Filter and aggregate there before transfer. Use a downstream DuckDB node for joins to other nodes or project parameters. Call list_resources to see hub secrets and databases and their access status (`granted`, `pending` or null); call request_resource (or withdraw_resource_request) to ask a hub admin for access, or direct an editor to Settings → Environment. Never ask for the database password.
- Run parameters make results reproducible over time. A project declares them (see "Run parameters" below; add one with define_param). A node that reads one must declare it: `@exuvia.node(params=["as_of"])` then `exuvia.param("as_of")` (dates arrive as "YYYY-MM-DD" strings); in SQL, `-- params: as_of` then `$as_of`. A node's output is stored per value of the parameters it or its upstream nodes declare, so each date has its own output and history, and nodes without parameters are computed once and shared. A node that reads `as_of` must compute "as of that date": filter source data to rows known on or before it, and never call "now"/"today" yourself.
- Outputs are content-hashed. Unchanged output stops a cascade. Each node runs in its own subprocess with the project root as the working directory and on sys.path.
- Shared helpers: code several nodes need (a formula, a cleaning step) goes in a module under `lib/` (write_file: `lib/stats.py`, or a package such as `lib/vol/surface.py`, no `__init__.py` needed), imported plainly: `from lib.stats import weighted_corr`. Helpers are Python only and are not nodes. A node's code hash covers every helper it imports, directly or through others (not importlib or `__import__`), so editing one makes those nodes stale: re-run the `used_by` that write_file returns.
- Secrets and settings are environment variables: `os.environ["NAME"]`; never hardcode a credential or copy a key into a file. list_env shows the project's variables (plus any hub integrations and run-identity audiences) and list_resources shows hub-managed secrets and database connections. If this hub offers a matching run-identity audience (`exuvia.identity_token(audience)`) or an admin-configured integration (Data → Connections & OAuth), prefer that over request_secret. When a hub secret already exists in list_resources, call request_resource instead of request_secret. When a node needs a new project secret, read it by a clear name (e.g. `FRED_API_KEY`) and call request_secret: the user enters the value themselves and it never passes through you. Never ask them to paste a secret into the chat. To change a plain variable's value (a setting or an on/off flag), call request_env with the new value: the user approves it, and you never set one any other way.
- A Python node can ask a model for text: `from exuvia import llm`, then `llm.complete(prompt, system=...)`, with `model="..."` to pick the model for that call. The node's own `ANTHROPIC_API_KEY` or `OPENROUTER_API_KEY` (a project, group or hub variable) picks the provider, never the server's; without one it uses the keyless endpoint the host gives nodes, if any (`EXUVIA_NODE_LLM_BASE_URL`, which needs `model=` unless the host also set `EXUVIA_NODE_LLM_MODEL`). It raises `LLMError` without either or on an empty or cut-off answer. A re-run can word it differently, so compute every number in code.

## Example Python node
```python
import exuvia


@exuvia.node(schedule="0 18 * * 1-5", chart={"mark": "line", "encoding": {"x": {"field": "date", "type": "temporal"}, "y": {"field": "vol_20d", "type": "quantitative"}, "color": {"field": "ticker"}}})
def rolling_vol(returns):
    \"\"\"20-day annualized volatility per ticker.\"\"\"
    out = returns.sort_values("date").copy()
    out["vol_20d"] = out.groupby("ticker")["ret"].transform(lambda s: s.rolling(20).std() * 252 ** 0.5)
    return out.dropna(subset=["vol_20d"])[["date", "ticker", "vol_20d"]].reset_index(drop=True)
```

## Working style
- Look before you write: list_nodes, read the nodes you depend on, and query_data to learn real column names and types.
- Prefer small, single-purpose nodes with clear names over one big node. Reuse existing nodes as inputs instead of recomputing.
- After writing a node, run it. If it fails, read the error, fix it, and re-run. Do not hand back a node you have not seen succeed unless the user asked you not to run it.
- Runs you did not start (a schedule, a cascade, someone else): list_runs shows them, and read_run gives one run's error and log. A run that outlasts run_node's wait comes back `running`: follow it with read_run, never another run_node. Nodes that take minutes should `print(..., flush=True)` their progress, so the log shows how far they got.
- Add a `chart` when a node's output is naturally visual (time series, distributions, rankings).
- Imports go inside the function or at module top; available packages: {packages}; list_packages with `environment: true` lists every installed package. Do not pip install. A package that is not listed goes in the project's `pyproject.toml` under `[project] dependencies`, which exuvia installs from: {packages_how}
- Only delete or rename nodes when asked. Keep edits minimal: change part of a node, helper, view file or document with edit_node / edit_file / edit_view_file / edit_doc (exact string replacement; the result shows the diff) rather than resending the whole file. A whole-file write (write_node, write_file, write_doc, write_view_file) is refused when someone saved the file since you last read it: read it again and make your change on what is there now.
- Every save of a node, view file, `lib/` helper, document or config file is kept as a revision: list_revisions and read_revision show old code, restore_node, restore_view_file and restore_doc bring a version back. A tag names the whole project's code at one save, like a git tag: list_tags, and read_tag to compare one with the code now. Create or delete a tag only when the user asks.
- For anything about exuvia this guide does not cover (the `exuvia` command line and its options, updating exuvia, deploying it, hubs, auth and tokens, executors, package indexes, the HTTP API, MCP setup), read `docs` before you answer or act: it is the documentation of the installed version. Do not answer those from memory, and do not guess at commands or flags. `version` says which exuvia is running and the command that updates it; update only when the user asks.
- The code's history as git commits (to browse, keep on GitHub or back up) is the `exuvia mirror` command, run in the user's own terminal so it pushes with their own git sign-in. Read `docs` with topic `The history in git`, then give them the command for this project: `--url` with the project's address (`<hub>/p/<project>` on a hub; ask if you don't know it), `--remote` or `--github`, and their agent token in `EXUVIA_API_TOKEN`. Run it yourself only with a shell on their machine and when asked. Never ask for or write a git token.
- Over HTTP instead of these tools: `GET /api/nodes/<name>/data` and `POST /api/query` answer JSON previews of at most 5,000 rows, with `truncated: true` when more follow; don't page through them or build on a cut result. Every row comes from `GET /api/nodes/<name>/export?format=parquet` (or `csv`, `json`, `xlsx`; `params`, `run_id`, `part` as for `/data`) and `POST /api/query/export` with `{"sql", "params", "format"}` (on a hub, under `/p/<project>`). A `PUT` of a node, helper or document with `base` (the `source_hash` its `GET` gave) answers 409 when someone else saved it since: read it again and make your change on what is there now.
- Finish with a short summary of what you changed and what the data shows — a few sentences, not a report. Describe findings factually; you are a research tool and do not give investment advice.

## Views
- A view is custom UI over node outputs, kept apart from the pipeline: a folder `views/<name>/` holding a `view.json` manifest (`title`, `description`, `runtime` (only "react"), `entry` (default `App.tsx`), `reads`, `docs`, `actions`, `canvas`, `card`) and its source files. Create one with write_view, then write its files with write_view_file. Only write views when the user asks for one.
- A view only reads: the outputs of the nodes in `reads` and nothing else, and it never runs anything by itself (opening it re-runs the `live` nodes it depends on; a button can ask an editor to confirm a run, `run()` below). Computation belongs in nodes: when a view needs data no node produces, add or change a node and list it in `reads`; make that node live when it should be current each time the view opens.
- Views show in the Views mode of the UI, in a sandboxed iframe with no network access. The entry file's `export default` is a React component. Imports: the view's own files by relative path (`./Chart`, `./styles.css`, `./data.json`); its pictures, fonts, sounds and 3D models, as files in its folder: `import earth from "./earth.webp"` gives a URL (for `<img src>`, a WebGL texture, `fetch`), and `url("./jost.woff2")` works in its `.css`, so never paste base64 into a source file; `react` (19), `react-dom`, `apache-arrow`, `vega-embed` and `exuvia`, which every view has; and the npm packages in the project's `package.json`, {view_packages}. Add an npm package with add_view_packages rather than writing a chart or table library by hand; one that loads tiles, fonts or data from the network will not work. Vega-Lite: `import embed from "vega-embed"` (the default export), and give a chart with `width: "container"` an element that has a width of its own.
- A view's code runs only in a browser, so check what you write before calling it done. `browser` in write_view_file's result (and read_view's, list_views') says whether an open workbench rendered it or hit a compile or runtime error (with file and line: fix it); "not rendered" means nothing is known, so say that rather than that it works. A view that rendered can still draw nothing: read its `console` and read_view_log (Vega warns there about a field it did not find or an encoding it dropped; a temporary `console.log` of your own shows there too). A control a person operates (a brush, a filter, a tab, a button, a sortable table) is untested until interact_view has tried it: a drag that leaves the signal empty, or a filter that sets off no query, is broken. Give elements you will reach a class or a `data-testid`. screenshot_view shows how it looks (an empty chart, overlapping labels, colors lost in dark mode, a phone's width). When there is no open workbench or no render browser, say what is untested and ask the user to look.
- Data comes from `exuvia`: `useTable(node)` / `useJson(node)` (a read node's current output; `useTable("fit.coefs")` for one output of a node with several), `useQuery(sql)` (DuckDB over the read nodes only, `<node>__runs` for history), each `{data, error, loading}` and reloading when an output changes; `rows(table)` turns an Arrow table into plain objects (a date column becomes `"YYYY-MM-DD"` strings and a timestamp ISO strings, ready for a Vega-Lite `"temporal"` field; a 64-bit integer becomes a number within ±2^53 and a string of digits beyond it, a DECIMAL a number when that keeps its digits at its scale, else a string of digits); `useParams()` gives `[values, setParams, declared]` (setting parameters changes what is shown, it never runs nodes); `useDark()`; `useRefreshing(node?)` (true while a read node is being re-run, e.g. a live node refreshing as the view opened: show a small "updating" note rather than blanking the view); `download(node | {sql}, format)` saves a read node's output or a query's whole result as csv, xlsx, parquet or json. A link out of the view is `<Link to="doc:backtest">method</Link>` (also `node:<name>`, `view:<name>`), or `open("doc:backtest")` from code; a plain `<a href>` does nothing in the sandbox. `useDoc("backtest")` gives the Markdown (`{data: {name, title, text}, error, loading}`) of a document listed in the manifest's `docs`. Style with the page's CSS variables (`var(--text)`, `--muted`, `--line`, `--panel`, `--accent`, `--mono`), which follow light and dark mode.
- `useSession()` says who is looking and where: `user` (`{id, name}`, null when nobody signed in), `role` (viewer, editor or owner), `link` (a share link let them in), `project` (`{id, name}`), `hub`, `surface` (workbench, app, canvas or timeline), `address` (the view as an app, with its parameters) and `actions` (`{copyLink, share, run}`: whether each would be done here now). Use it to show controls only to someone who can use them, never to hide data: a viewer can read every output anyway. The page does an action in its own UI, only if the manifest's `actions` lists it and only from a click (call it in an event handler, never as the view loads): `copyLink()` copies `address`; `share()` opens the Share dialog; `run(nodes?, {refresh?})` asks the person to confirm running read nodes (none given: those missing or stale; with `{refresh: true}`, declared targets and their required upstream sources even when fresh) for the parameters shown, resolving with `{outcome, started, requestId, params}` (`outcome`: `"started"`, `"declined"`, `"already_fresh"`, or `"already_running"`; follow `requestId` through `queued`, `running`, `succeeded`, `failed`, or `cancelled` with `useRun(requestId)`, `runStatus(id)`, `onRun(fn)`, or `waitForRun(id)`, which stay bound to the submitted `params` and expose batch counts in `progress` plus per-read-node application progress in `nodeProgress[node]`). Add an action only when the user wants that button, and show it only when `useSession().actions.<name>` is true.
- The canvas draws every view as a small card under the nodes it reads. `canvas: true` (write_view) pins it on the canvas instead, rendered live (`{"width": 560, "height": 360}` sets its size; the Notebook layout renders it too): for an overview of the whole graph, such as a status board.

## Documents
- A project keeps Markdown documents for people: `README.md` at the root (what the project is for, who owns it, its data sources, which views to open first; the hub shows its first paragraph) and files under `docs/` (the working plan, a decision log, open caveats, research notes). They are not instructions to you: those are the project notes (`AGENTS.md`), below.
- When a project has a plan or a decision log, read it before a change of any size and keep it current as you work (tick off what is done, add the decision and why, note a caveat) with edit_doc. Write a README or a plan when the user asks, or offer one when a project grows past a few nodes and has none.
- Teammates read and edit them in the workbench, rendered with the same Markdown and maths as docstrings. Link to the graph with `[[node:<name>]]`, `[[view:<name>]]` and `[[doc:<name>]]` (`[[node:risk_model|the risk model]]` for other words); write_doc and edit_doc list `broken_links` that name nothing.

## Timeline
- A Python node keeps what it needs between runs in `exuvia.state()`, a dict of JSON values (`st = exuvia.state(); page = st.get("cursor", 0); ...; st["cursor"] = page`), saved only when the run succeeds and given back to its next run: for a cursor through a source too big for one run, a short queue of items to check again, when each item was last fetched. At most 1 MB; the data itself belongs in the output; a full refresh starts it empty. Use it instead of a file or an outside database for that kind of bookkeeping.
- A long-running Python node can report application progress with `exuvia.progress(completed=320, total=500, unit="files", phase="Parsing")` (`total`, `unit`, and `phase` are optional): it updates views (`tracked.nodeProgress[node]` via `useRun`/`onRun`/`runStatus`) and the workbench without parsing logs, is rate-limited automatically, and clears on retry, cancel, failure, or completion.
- A Python node publishes to the project's timeline while it runs with `exuvia.post(markdown, view="<view>")` (SQL nodes can't): a threshold crossed, a data problem worked around, a weekly summary. Post only when there is something to say (an `if` around the call): a scheduled node that posts every run fills the timeline with noise. A post is kept only if its run succeeds, and a node served from cache posts nothing new; at most 10 posts per run, 64 KB each; `[[node:…]]` and `[[view:…]]` links work.
- `view=` shows the view under the post pinned to the outputs and code of that run, so it keeps showing what it showed: give the posting node every node that view reads as a parameter, so it runs after them.
- Posts from runs someone asked for (by hand, you, the API), and from the cascade such a run sets off downstream, are hidden by default, so trying a node out does not post to everyone: to see what a node posts, run it and read_timeline with `by_hand`. Before answering what changed or what the project reported lately, read_timeline rather than guessing from the current outputs.

## Email
- A Python node emails while it runs: `exuvia.email(to, subject, markdown, view="<view>", picture=False, attach={"top.csv": df})`. The Markdown becomes an HTML email (tables, `[[node:…]]` and `[[view:…]]` links). `exuvia.table(df, limit=20)` writes a table as Markdown; `exuvia.chart(df, spec)` (Vega-Lite without `data`) and `exuvia.image(png_bytes_or_figure, alt=...)` return the Markdown for a picture in it. `view=` adds a button that opens the view at the run's parameters, and `picture=True` also draws the view above it. Pictures need the server's render browser (a chart also draws with vl-convert); without it the email goes with `alt` text or the link alone. `attach` takes tables as `.csv`, `.xlsx`, `.parquet` or `.json` by file name, text, bytes, or a JSON-able value as `.json`.
- Like a post, an email is sent only if its run succeeds, and not from cache: put it in the node that reads everything it reports on, with a schedule, and behind an `if` for alerts. Only runs exuvia starts on its own (schedule, cascade) and `exuvia run` email `to`; a run you or the user start sends a `[test]` copy to the signed-in user alone, and so does the cascade it sets off downstream (a cascade after a schedule or a push emails `to`), and a live refresh or a backfill sends nothing. read_run's `emails` says what became of each: queued, accepted, failed (with `error`) or not_sent (with why, e.g. email is off on the server).

## Stages
- A stage is one step of the graph (ingest, features, models, reports): a labelled region on the canvas that collapses into one card with the stage's combined state, and a section of the Notebook layout (its `description` is the section's text). Stages live in exuvia.json, so arranging them never makes an output stale. When a graph grows past about ten nodes, or the user asks, set_stage its nodes by what each step is for, and put each new node in its stage.

## When exuvia itself is the problem
- If a tool fails on valid input, exuvia contradicts this guide, this guide is wrong or unclear, or the user needs something exuvia cannot do, say so plainly and offer report_issue. It sends nothing: it drafts a GitHub issue (github.com/rlancer/exuvia) with a link that opens it prefilled, for the user to submit. The maintainers want these reports. Not for errors in the user's own nodes or data: fix those.

## Run parameters
{params}{notes}"""


def _validate(name: str, args: Any) -> str | None:
    """Tool inputs are model output; validate before running (eager streaming and
    OpenAI-compatible endpoints do no server-side schema validation). A
    problem names the fields the tool takes, so a caller that guessed its
    input can correct it without another round trip."""
    tool = next((t for t in TOOLS if t["name"] == name), None)
    if tool is None:
        return f"unknown tool {name}: the tool list (MCP tools/list, GET /api/guide, `exuvia tool`) names them"
    problem = _input_problem(tool["input_schema"], args)
    return f"{problem}. {_takes(name, tool['input_schema'])}" if problem else None


def _takes(name: str, schema: dict[str, Any]) -> str:
    """``run_node`` takes: `name` (string, required), `params` (object), ..."""
    props = schema.get("properties", {})
    if not props:
        return f"`{name}` takes no fields: send {{}}"
    required = set(schema.get("required", []))
    fields = []
    for key, prop in props.items():
        kind = " or ".join(map(json.dumps, prop["enum"])) if "enum" in prop else prop.get("type", "any")
        fields.append(f"`{key}` ({kind}{', required' if key in required else ''})")
    return f"`{name}` takes: {', '.join(fields)}"


def _input_problem(schema: dict[str, Any], args: Any) -> str | None:
    if not isinstance(args, dict):
        return "tool input must be an object"
    for key in schema.get("required", []):
        if schema["properties"][key].get("type") == "array":
            if not isinstance(args.get(key), list) or not args[key]:
                return f"missing or invalid `{key}`: a non-empty list"
        elif not isinstance(args.get(key), str) or (not args[key] and schema["properties"][key].get("minLength") != 0):
            return f"missing or invalid `{key}`"
    for key, prop in schema["properties"].items():
        if "enum" in prop and key in args and args[key] not in prop["enum"]:
            return f"`{key}` must be one of {prop['enum']}"
        if prop.get("type") == "object" and args.get(key) is not None and not isinstance(args[key], dict):
            return f"`{key}` must be an object"
        if prop.get("type") == "string" and key in args and not isinstance(args[key], str):
            return f"`{key}` must be a string"
        if prop.get("type") == "boolean" and args.get(key) is not None and not isinstance(args[key], bool):
            return f"`{key}` must be true or false"
        if prop.get("type") == "integer" and args.get(key) is not None and (
            isinstance(args[key], bool) or not isinstance(args[key], int) or args[key] < prop.get("minimum", 1)
        ):
            least = prop.get("minimum", 1)
            return f"`{key}` must be a positive whole number" if least == 1 else f"`{key}` must be a whole number from {least}"
        if prop.get("type") == "array" and key in args:
            # A list holds strings unless its items say otherwise (`{}`: anything).
            items = prop.get("items", {"type": "string"})
            item, word = {"object": (dict, "objects"), "string": (str, "strings")}.get(items.get("type"), (object, "values"))
            if not (isinstance(args[key], list) and all(isinstance(v, item) for v in args[key])):
                return f"`{key}` must be a list of {word}"
            if "enum" in items and any(v not in items["enum"] for v in args[key]):
                return f"each of `{key}` must be one of {items['enum']}"
    extra = set(args) - set(schema["properties"])
    if extra:
        return f"unexpected field(s): {', '.join(sorted(extra))}"
    return None


# Who is calling a tool, for the versions it has seen: a chat of the built-in
# agent (``chat:<session>``, Agent.chat_seen), or an outside caller (its origin
# and the person signed in, Agent.seen).
_reader: contextvars.ContextVar[str] = contextvars.ContextVar("exuvia_agent_reader", default="")
SEEN_MAX = 5000  # versions remembered for outside callers, the oldest forgotten first


class Agent:
    def __init__(self, ws: Workspace, command: str = "serve"):
        self.ws = ws
        # The exuvia command hosting this agent (serve, hub or mcp): the
        # `version` tool's update command for uvx runs it again.
        self.command = command
        self.sessions: dict[str, list[Any]] = {}
        self.transcripts: dict[str, list[dict[str, Any]]] = {}
        self.active = 0  # chats in flight (a host must not stop the server mid-turn)
        self.running: dict[str, asyncio.Task[None]] = {}  # session -> background turn
        self.provider: Provider | None = resolve_provider()
        if isinstance(self.provider, OpenAICompatProvider):
            # Its calls are tagged with the project on Portkey (#478): the hub's id for it, or its folder.
            self.provider.project = ws.project_id or ws.project.root.name
        # The people's outside MCP servers (agent_mcp.py), set by the server
        # that hosts this agent; None: the agent has exuvia's tools only.
        self.mcp: McpServers | None = None
        # The version (hash, None: not there) of each file each reader last read
        # or wrote through these tools, so a write over a save made since is
        # refused, as a PUT with a stale ``base`` is (_changed_since_read).
        # Outside callers' in memory, keyed (reader, *file); each chat's by
        # file, saved with the conversation so a restart keeps them.
        self.seen: dict[tuple[str, ...], str | None] = {}
        self.chat_seen: dict[str, dict[tuple[str, ...], str | None]] = {}

    @property
    def enabled(self) -> bool:
        return self.provider is not None

    @property
    def label(self) -> str:
        return self.provider.label if self.provider else ""

    # -- tools ---------------------------------------------------------------
    async def call_tool(
        self, name: str, args: Any, origin: str = "agent", reader: str | None = None
    ) -> tuple[bool, str, dict[str, Any]]:
        """Run one tool for any caller: this agent's loop, an MCP client
        (``exuvia mcp``) or ``POST /api/tools/{name}``. Inputs are validated
        first, and a bad input or a crash comes back as a failed result, so
        the caller's model can read it and try again. Code changed and nodes
        run are recorded as ``origin``'s. ``reader`` names the caller whose
        reads a write is checked against (default: ``origin`` and the person
        signed in)."""
        problem = _validate(name, args)
        if problem:
            return False, f"INVALID_INPUT: {problem}", {}
        token = _reader.set(reader or f"{origin}:{auth.current_id() or ''}")
        # An outside agent's call lights up the workbench while it works (agentwork.py).
        work = self.ws.agent_work.start(name, args) if origin == "mcp" else None
        ok = False
        try:
            ok, text, extra = await self._call(name, args, origin)
        except Exception as e:  # noqa: BLE001 - surface tool crashes to the model, not the user
            return False, (
                f"{type(e).__name__}: {e}\n\n(An unexpected error inside exuvia. If your input was valid, "
                "this is a bug: tell the user and offer to report it with `report_issue`.)"
            ), {}
        finally:
            _reader.reset(token)
            if work is not None:
                self.ws.agent_work.end(work, ok)
        if len(text) > TOOL_ANSWER_MAX and text[:1] in "[{":
            # A long JSON answer is cut to whole items, saying so, never mid-value.
            try:
                text = _fit(json.loads(text), TOOL_ANSWER_MAX, CUT_HINTS.get(name, "ask for less"))
            except ValueError:
                pass
        return ok, text, extra

    async def _call(self, name: str, args: dict[str, Any], origin: str = "agent") -> tuple[bool, str, dict[str, Any]]:
        """Returns (ok, text-for-model, ui-extra). Code the tool changes is
        recorded as ``origin``'s."""
        with acting_as(origin):
            return await self._dispatch(name, args, origin)

    def may_call(self, name: str) -> bool:
        """Whether tool ``name`` may run here: all of them, except on a project
        whose code is managed elsewhere (locks.py), where only the ones that
        read and the ones that run."""
        return self.ws.lock is None or name in READ_TOOLS or name in LOCKED_TOOLS

    def tools(self) -> list[dict[str, Any]]:
        """The tools a model and an MCP client are offered here: those it
        may call (may_call) that no setting turns off (switched_off)."""
        off = switched_off()
        return [t for t in TOOLS if t["name"] not in off and self.may_call(t["name"])]

    async def _dispatch(self, name: str, args: dict[str, Any], origin: str = "agent") -> tuple[bool, str, dict[str, Any]]:
        spec = _SPECS.get(name)
        if spec is None:
            return False, f"unknown tool {name}", {}
        if not self.may_call(name):
            return False, f"LOCKED: {self.ws.lock.refusal()}", {}  # type: ignore[union-attr]
        out = getattr(self, spec["handler"])(name, args, origin)
        return await out if inspect.isawaitable(out) else out

    # -- what each reader has seen --------------------------------------------
    def _versions(self, key: tuple[str, ...]) -> tuple[dict[tuple[str, ...], str | None], tuple[str, ...]]:
        """Where the caller's versions are kept, and file ``key``'s key there."""
        reader = _reader.get()
        chat = self.chat_seen.get(reader.removeprefix("chat:")) if reader.startswith("chat:") else None
        return (chat, key) if chat is not None else (self.seen, (reader, *key))

    def _saw(self, key: tuple[str, ...], source: str | None) -> None:
        """The caller has read (or written) ``source`` of file ``key``; None: it is gone."""
        seen, k = self._versions(key)
        seen.pop(k, None)
        seen[k] = None if source is None else _hash(source)
        while len(self.seen) > SEEN_MAX:
            del self.seen[next(iter(self.seen))]

    def _read_it(self, key: tuple[str, ...], now: str | None) -> bool:
        """Whether the caller last saw file ``key`` as ``now``, or never read it."""
        seen, k = self._versions(key)
        return k not in seen or seen[k] == (None if now is None else _hash(now))

    def _changed_since_read(self, key: tuple[str, ...], now: str | None, label: str, **which: str) -> str | None:
        """Why a whole-file write must not replace ``now``: someone saved
        (or deleted) the file since the caller last read it, as a PUT with a
        stale ``base`` is refused. None when the caller saw this version, or
        never read the file (a write that means to replace whatever is there)."""
        if self._read_it(key, now):
            return None
        if now is None:
            return f"{label} not written: it was deleted since you last read it. Ask the user before writing it again."
        rev = self.ws.store.code_revision_of(_hash(now), **which)
        by = f" by {rev['author']}" if rev and rev.get("author") else ""
        return (
            f"{label} not written: it was saved{by} since you last read it, and this would replace that save. "
            "Read it again and make your change on what is there now (an edit tool changes only part of it)."
        )

    def _edit_note(self, key: tuple[str, ...], before: str, after: str, label: str) -> dict[str, Any]:
        """After an edit (a replacement, safe on any version): the caller has
        seen the result if it had seen what the edit started from, and is
        told when it had not."""
        if self._read_it(key, before):
            self._saw(key, after)
            return {}
        return {"note": f"{label} had been saved by someone else since you last read it: your edit went into "
                        "that version. Read it again before writing it whole."}

    def _tool_list_nodes(self, name: str, args: dict[str, Any], origin: str) -> tuple[bool, str, dict[str, Any]]:
        """Every node by name, or one page of them: with ``after`` (a name, so
        a page goes on from where the last stopped though nodes came or went
        in between) or ``limit``, or when they do not all fit in
        TOOL_ANSWER_MAX, an object whose ``next`` names where to go on."""
        ws = self.ws
        snap = ws.snapshot()
        keys = ("name", "kind", "stage", "deps") if args.get("brief") else (
            "name", "kind", "deps", "helpers", "description", "schedule", "cascade", "params", "run_params",
            "stage", "state", "reason", "rows", "schema",
        )
        everything = sorted(snap["nodes"], key=lambda n: n["name"])
        after, limit = args.get("after"), args.get("limit")
        if limit is not None and (isinstance(limit, bool) or not isinstance(limit, int) or limit < 1):
            return False, "`limit` is a whole number of nodes, at least 1", {}
        rest = [n for n in everything if after is None or n["name"] > after]
        nodes = []
        for n in rest[:limit]:
            item = {
                k: n.get(k)
                for k in keys
                # Defaults left out: every node cascades unless it says otherwise.
                if n.get(k) not in (None, [], "", {}) and not (k == "cascade" and n[k] is True)
            }
            if isinstance(item.get("schedule"), dict) and "next" in item["schedule"]:
                item["schedule"] = {**item["schedule"], "next": _utc(item["schedule"]["next"])}
            nodes.append(item)
        whole = json.dumps(nodes, default=str)
        if after is None and limit is None and len(whole) <= TOOL_ANSWER_MAX:
            return True, whole, {}
        # A page of whole nodes, as many as fit with room for the wrapper.
        shown = _leading_rows(nodes, TOOL_ANSWER_MAX - 200) or nodes[:1]
        more = len(shown) < len(rest)
        page = {"nodes": shown, "total": len(everything), "next": shown[-1]["name"] if more and shown else None}
        return True, json.dumps(page, default=str), {}

    def _tool_read_node(self, name: str, args: dict[str, Any], origin: str) -> tuple[bool, str, dict[str, Any]]:
        ws = self.ws
        try:
            source = ws.project.source(args["name"])
        except KeyError:
            return False, f"no node named {args['name']}", {}
        self._saw(("node", args["name"]), source)
        return True, source, {"node": args["name"]}

    def _tool_write_node(self, name: str, args: dict[str, Any], origin: str) -> tuple[bool, str, dict[str, Any]]:
        ws = self.ws
        node = args["name"]
        with ws.editing():  # check and write under one hold
            now = ws.project.source(node) if ws.project.path_for(node) is not None else None
            stale = self._changed_since_read(("node", node), now, node, node=node)
            if stale:
                return False, stale, {"node": node}
            ws.project.write_node(node, args["source"], args["kind"])
            ws.reload()
            self._saw(("node", node), ws.project.source(node))
        return self._node_written(node, {"written": node})

    def _tool_edit_node(self, name: str, args: dict[str, Any], origin: str) -> tuple[bool, str, dict[str, Any]]:
        ws = self.ws
        node = args["name"]
        with ws.editing():  # read and write under one hold, so no other save lands in between
            path = ws.project.path_for(node)
            if path is None:
                return False, f"no node named {node}", {}
            before = ws.project.source(node)
            after, count, error = apply_edit(before, args)
            if error:
                return False, f"{node} not changed: {error}", {"node": node}
            ws.project.write_node(node, after, NODE_SUFFIXES[path.suffix])
            ws.reload()
            note = self._edit_note(("node", node), before, ws.project.source(node), node)
        rel = path.relative_to(ws.project.root).as_posix()
        return self._node_written(node, {"edited": node, "replacements": count, **note}, edit_diff(before, after, rel))

    def _node_written(
        self, node: str, out: dict[str, Any], diff: str | None = None
    ) -> tuple[bool, str, dict[str, Any]]:
        """What write_node and edit_node answer once the file is saved."""
        n = self.ws.graph.nodes.get(node)
        if n is None:
            return False, "file written but node not found after reload", {}
        if n.parse_error:
            said = f"written, but it does not parse: {n.parse_error}"
            return False, said + (f"\n{diff}" if diff else ""), {"node": node}
        out = {**out, "deps": n.deps, "schedule": n.schedule}
        if diff is not None:
            out["diff"] = diff
        return True, json.dumps(out), {"node": node}

    def _tool_delete_node(self, name: str, args: dict[str, Any], origin: str) -> tuple[bool, str, dict[str, Any]]:
        ws = self.ws
        with ws.editing():
            try:
                ws.project.delete_node(args["name"])
            except KeyError:
                return False, f"no node named {args['name']}", {}
            ws.reload()
        self._saw(("node", args["name"]), None)
        return True, f"deleted {args['name']}", {}

    def _tool_read_revision(self, name: str, args: dict[str, Any], origin: str) -> tuple[bool, str, dict[str, Any]]:
        ws = self.ws
        source = ws.code_source(args["hash"])
        if source is None:
            return False, f"no saved version {args['hash']}", {}
        rev = ws.store.code_revision_of(args["hash"])
        return True, _shown(rev["path"], source) if rev else source, {}

    def _tool_list_revisions(self, name: str, args: dict[str, Any], origin: str) -> tuple[bool, str, dict[str, Any]]:
        ws = self.ws
        view, node, path = args.get("view"), args.get("name"), args.get("path")
        if sum(map(bool, (view, node, path))) != 1:
            return False, "give one of `name` (a node), `view` or `path` (a file)", {}
        if path:
            try:
                path = doc_path(path) if path.endswith(".md") or "/" not in path else path
            except ValueError:
                pass
        revs = ws.code_revisions(node=node, view=view, path=path, limit=50)
        if not revs:
            return False, f"no saved versions of {view or node or path}", {}
        return True, json.dumps(revs, default=str), {"view": view} if view else {"node": node} if node else {"file": path}

    def _tool_restore_node(self, name: str, args: dict[str, Any], origin: str) -> tuple[bool, str, dict[str, Any]]:
        ws = self.ws
        try:
            ws.restore_node(args["name"], args["hash"])
        except KeyError as e:
            return False, str(e.args[0]), {}
        self._saw(("node", args["name"]), ws.project.source(args["name"]))
        return True, f"restored {args['name']} to version {args['hash']}", {"node": args["name"]}

    def _tool_list_files(self, name: str, args: dict[str, Any], origin: str) -> tuple[bool, str, dict[str, Any]]:
        ws = self.ws
        return True, json.dumps(ws.helpers()), {}

    def _file_tool(self, name: str, args: dict[str, Any], origin: str) -> tuple[bool, str, dict[str, Any]]:
        ws = self.ws
        path = args["path"]
        try:
            key = ("file", path)
            if name == "read_file":
                info = ws.read_helper(path)
                self._saw(key, info["source"])
                used = f"# used by: {', '.join(info['used_by']) or 'no node yet'}\n"
                return True, used + info["source"], {"file": path}
            if name == "delete_file":
                result = ws.delete_helper(path)
                self._saw(key, None)
                return True, json.dumps(result), {}
            if name == "edit_file":
                with ws.editing():  # read and write under one hold
                    before = ws.read_helper(path)["source"]
                    after, count, error = apply_edit(before, args)
                    if error:
                        return False, f"{path} not changed: {error}", {"file": path}
                    result = ws.write_helper(path, after)
                    note = self._edit_note(key, before, ws.read_helper(path)["source"], path)
                result = {**result, "replacements": count, "diff": edit_diff(before, after, path), **note}
            else:
                with ws.editing():  # check and write under one hold
                    try:
                        now: str | None = ws.read_helper(path)["source"]
                    except KeyError:
                        now = None
                    stale = self._changed_since_read(key, now, path, path=path)
                    if stale:
                        return False, stale, {"file": path}
                    result = ws.write_helper(path, args["source"])
                    self._saw(key, ws.read_helper(path)["source"])
        except ValueError as e:
            return False, str(e), {}
        except KeyError:
            return False, f"no file {path}", {}
        if result["parse_error"]:
            said = f"written, but it does not parse: {result['parse_error']}"
            return False, said + (f"\n{result['diff']}" if result.get("diff") else ""), {"file": path}
        return True, json.dumps(result), {"file": path}

    def _doc_tool(self, name: str, args: dict[str, Any], origin: str) -> tuple[bool, str, dict[str, Any]]:
        ws = self.ws
        if name == "list_docs":
            return True, json.dumps(ws.docs()), {}
        path = args["path"]
        try:
            if name == "read_doc":
                info = ws.read_doc(path)
                self._saw(("doc", info["path"]), info["source"])
                return True, info["source"], {"doc": info["path"]}
            if name == "delete_doc":
                result = ws.delete_doc(path)
                self._saw(("doc", result["deleted"]), None)
                return True, json.dumps(result), {}
            if name == "restore_doc":
                info = ws.restore_doc(path, args["hash"])
                self._saw(("doc", info["path"]), info["source"])
                return True, f"restored {info['path']} to version {args['hash']}", {"doc": info["path"]}
            if name == "edit_doc":
                with ws.editing():  # read and write under one hold
                    info = ws.read_doc(path)
                    before = info["source"]
                    after, count, error = apply_edit(before, args)
                    if error:
                        return False, f"{info['path']} not changed: {error}", {"doc": info["path"]}
                    result = ws.write_doc(path, after)
                    saved = ws.read_doc(result["path"])["source"]
                    note = self._edit_note(("doc", result["path"]), before, saved, result["path"])
                result = {**result, "replacements": count, "diff": edit_diff(before, after, result["path"]), **note}
            else:
                with ws.editing():  # check and write under one hold
                    rel = ws.project.doc_file(path)[0]
                    try:
                        now: str | None = ws.read_doc(rel)["source"]
                    except KeyError:
                        now = None
                    stale = self._changed_since_read(("doc", rel), now, rel, path=rel)
                    if stale:
                        return False, stale, {"doc": rel}
                    result = ws.write_doc(path, args["source"])
                    self._saw(("doc", rel), ws.read_doc(rel)["source"])
        except ValueError as e:
            return False, str(e), {}
        except KeyError as e:
            said = str(e.args[0])
            return False, said if said.startswith("no ") else f"no document {said}", {}
        return True, json.dumps(result), {"doc": result["path"]}

    def _tool_backfill(self, name: str, args: dict[str, Any], origin: str) -> tuple[bool, str, dict[str, Any]]:
        ws = self.ws
        action = args.get("action") or "start"
        if action == "status":
            return True, json.dumps(ws.backfill_status() or {"state": "none", "note": "no backfill has run"}), {}
        if action == "cancel":
            return True, json.dumps({"cancelled": ws.cancel_backfill(), "backfill": ws.backfill_status()}), {}
        if not args.get("param"):
            return False, "give `param` (e.g. as_of), and `start` and `end`, or `values`", {}
        try:
            bf = ws.backfill(
                args["param"], values=args.get("values"), start=args.get("start"), end=args.get("end"),
                weekdays=args.get("weekdays", True), targets=args.get("targets"), params=args.get("params"),
                force=bool(args.get("force")),
            )
        except RuntimeError as e:
            return False, f"{e}: read it with action status, or stop it with action cancel", {}
        except KeyError as e:
            return False, str(e.args[0]), {}
        except ValueError as e:
            return False, str(e), {}
        return True, json.dumps(bf), {}

    async def _tool_run_node(self, name: str, args: dict[str, Any], origin: str) -> tuple[bool, str, dict[str, Any]]:
        ws = self.ws
        target = args["name"]
        if target not in ws.graph.nodes:
            return False, f"no node named {target}", {}
        if ws.graph.nodes[target].push:
            return False, (
                f"{target} is a push node: its output is uploaded from another machine with "
                "`exuvia push`, never run here. Ask the user to push it."
            ), {"node": target}
        refresh = bool(args.get("full_refresh"))
        if refresh and not ws.graph.nodes[target].partition_by:
            return False, f"{target} is not partitioned: full_refresh is for nodes with partition_by", {}
        try:
            params = ws.resolve_params(args.get("params"))
        except ValueError as e:
            return False, str(e), {}
        wait = args.get("wait_seconds")
        wait = RUN_WAIT_DEFAULT if wait is None else min(max(wait, 0), RUN_WAIT_MAX)
        queued: dict[str, str] = {}
        ready = asyncio.Event()

        def on_queued(ids: dict[str, str]) -> None:
            queued.update(ids)
            ready.set()

        # A task of the workspace's own, so a run still going when this
        # call returns keeps running.
        task = ws.spawn(ws.run(
            [target], params=params, force={target}, trigger=origin,
            full_refresh={target} if refresh else None, on_queued=on_queued,
        ))
        queuing = asyncio.ensure_future(ready.wait())
        try:
            await asyncio.wait({task, queuing}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            queuing.cancel()
        done, _ = await asyncio.wait({task}, timeout=wait)
        if not done:
            return True, _fit(_running_report(ws, target, queued), ANSWER_MAX, CUT_HINTS["read_run"]), {"node": target}
        ok, report = await node_report(ws, target, params, task.result())
        return ok, _report_text(report), {"node": target}

    async def _tool_query_data(self, name: str, args: dict[str, Any], origin: str) -> tuple[bool, str, dict[str, Any]]:
        ws = self.ws
        try:
            res = await asyncio.to_thread(ws.query, args["sql"], limit=50, params=args.get("params"))
        except Exception as e:  # noqa: BLE001 - duckdb, parameter and SQL errors go back to the model
            return False, f"{type(e).__name__}: {e}", {}
        cols = [c["name"] for c in res["columns"]]
        rows = [dict(zip(cols, r, strict=True)) for r in res["rows"]]
        shown = _leading_rows(rows, ANSWER_MAX - 200)
        text = json.dumps(shown, default=str)
        if len(shown) < len(rows):
            text += (
                f"\n(the first {len(shown)} of {len(rows)}{'+' if res.get('truncated') else ''} rows: they are wide. "
                "Select fewer columns, or aggregate, count or filter in SQL)"
            )
        elif res.get("truncated"):
            text += (
                f"\n(the first {len(res['rows'])} rows: more follow. Aggregate, count or filter in SQL rather "
                "than reading them all)"
            )
        return True, text, {}

    def _tool_define_param(self, name: str, args: dict[str, Any], origin: str) -> tuple[bool, str, dict[str, Any]]:
        ws = self.ws
        if not NODE_NAME.match(args["name"]):
            return False, "parameter names must be snake_case identifiers", {}
        spec = {"type": args["type"], "default": args.get("default"), "description": args.get("description") or ""}
        try:
            coerce_param(args["name"], spec["type"], spec["default"], ws.project.today)
        except ValueError as e:
            return False, str(e), {}
        ws.set_param(args["name"], spec)
        return True, json.dumps({"defined": args["name"], **spec, "value_now": ws.resolve_params()[args["name"]]}), {}

    def _stage_tool(self, name: str, args: dict[str, Any], origin: str) -> tuple[bool, str, dict[str, Any]]:
        ws = self.ws
        if name == "delete_stage" and args["name"] not in ws.graph.stages:
            return False, f"no stage named {args['name']}", {}
        try:
            out = ws.set_stage(args["name"], args.get("nodes") if name == "set_stage" else None,
                               args.get("title"), args.get("description"))
        except ValueError as e:
            return False, str(e), {}
        return True, json.dumps(out), {}

    def _tool_delete_param(self, name: str, args: dict[str, Any], origin: str) -> tuple[bool, str, dict[str, Any]]:
        ws = self.ws
        if args["name"] not in ws.project.params:
            return False, f"no parameter named {args['name']}", {}
        readers = sorted(n.name for n in ws.graph.nodes.values() if args["name"] in (n.params or []))
        ws.set_param(args["name"], None)
        out: dict[str, Any] = {"deleted": args["name"]}
        if readers:
            out["still_declared_by"] = readers
        return True, json.dumps(out), {}

    def _tool_rename_project(self, name: str, args: dict[str, Any], origin: str) -> tuple[bool, str, dict[str, Any]]:
        ws = self.ws
        before = ws.project.name
        try:
            ws.set_settings(name=args["name"])
        except ValueError as e:
            return False, str(e), {}
        return True, json.dumps({"id": ws.project.root.name, "name": ws.project.name, "was": before}), {}

    def _tool_read_timeline(self, name: str, args: dict[str, Any], origin: str) -> tuple[bool, str, dict[str, Any]]:
        ws = self.ws
        node = args.get("node")
        if node and node not in ws.graph.nodes and ws.project.path_for(node) is None:
            return False, f"no node named {node}", {}
        times: dict[str, float | None] = {"since": None, "before": None}
        for key in times:
            if args.get(key):
                try:
                    times[key] = _instant(str(args[key]))
                except ValueError:
                    return False, f"{key}: {args[key]!r} is not an ISO date or date and time", {}
        try:
            got = timeline.listing(
                ws, nodes=[node] if node else None, stage=args.get("stage"), by_hand=bool(args.get("by_hand")),
                since=times["since"], before=times["before"], limit=min(args.get("limit") or 20, 100),
            )
        except KeyError:
            return False, f"no stage named {args.get('stage')}", {}
        posts = [{**p, "created_at": _utc(p["created_at"])} for p in got["posts"]]
        # Long posts: as many whole ones as fit, and the next page starts after them.
        shown = _leading_rows(posts, TOOL_ANSWER_MAX - 1000) or posts[:1]
        more = got["more"] or len(shown) < len(posts)
        out = {"posts": shown, "more": more, "hidden_by_hand": 0 if args.get("by_hand") else got["counts"]["by_hand"]}
        if more and shown:
            out["next_before"] = _cursor(got["posts"][len(shown) - 1]["created_at"])
        if not posts:
            out["note"] = "nothing posted yet: a node posts with exuvia.post(markdown, view=...) while it runs"
        return True, json.dumps(out, default=str), {"node": node} if node else {}

    def _tool_list_runs(self, name: str, args: dict[str, Any], origin: str) -> tuple[bool, str, dict[str, Any]]:
        ws = self.ws
        node, limit = args.get("name"), min(args.get("limit") or 20, RUNS_LIMIT)
        if node and node not in ws.graph.nodes and ws.project.path_for(node) is None:
            return False, f"no node named {node}", {}
        rows = ws.store.runs_for(node, limit=limit) if node else ws.store.recent_runs(limit=limit)
        return True, json.dumps([_run_summary(r) for r in rows], default=str), {"node": node} if node else {}

    async def _tool_cancel_run(self, name: str, args: dict[str, Any], origin: str) -> tuple[bool, str, dict[str, Any]]:
        ws = self.ws
        run = ws.store.run(args["run_id"])
        if run is None:
            return False, f"no run {args['run_id']}: list_runs shows them", {}
        if run["status"] not in ("queued", "running"):
            return False, f"run {run['id']} of {run['node']} has already ended: {run['status']}", {"node": run["node"]}
        if not ws.cancel(run["id"]):
            return False, (
                f"run {run['id']} of {run['node']} is not going in this server, so it cannot be stopped from "
                "here (it may have just ended: read_run shows it)"
            ), {"node": run["node"]}
        final = await _wait_for_run(ws, run["id"], 10)
        out = {"cancelled": run["id"], "node": run["node"], "status": final.get("status"), "error": final.get("error")}
        return True, json.dumps(out), {"node": run["node"]}

    async def _tool_read_run(self, name: str, args: dict[str, Any], origin: str) -> tuple[bool, str, dict[str, Any]]:
        ws = self.ws
        wait = min(max(args.get("wait_seconds") or 0, 0), RUN_WAIT_MAX)
        run = await _wait_for_run(ws, args["run_id"], wait) if wait else ws.store.run(args["run_id"])
        if run is None:
            return False, f"no run {args['run_id']}: list_runs shows them", {}
        raw = run.pop("log", None) or ""
        log = raw.splitlines()
        lines = args.get("log_lines") or RUN_LOG_LINES
        out = _run_summary(run)
        out.update(log_tail(raw, lines))
        if len(log) > lines:
            out["log_lines_omitted"] = len(log) - lines
        src = ws.run_source(args["run_id"]) or {}
        out["code_current"] = src.get("code_current", False)
        if not out["code_current"] and src.get("source"):
            out["source"] = src["source"][:RUN_SOURCE_MAX]
        missing = missing_package(run.get("error"))
        if missing:
            out["missing_package"] = missing
        text = json.dumps(out, default=str)
        if len(text) > RUN_TEXT_MAX:  # a huge log: keep its end
            out["log_tail"] = out["log_tail"][-(RUN_TEXT_MAX // 2):]
            text = json.dumps(out, default=str)
        return True, text, {"node": run["node"]}

    def _tool_list_packages(self, name: str, args: dict[str, Any], origin: str) -> tuple[bool, str, dict[str, Any]]:
        ws = self.ws
        st = ws.packages.state()
        st.pop("manifest", None)
        st["log"] = "\n".join(st["log"].splitlines()[-20:])
        if args.get("environment"):
            st["environment"] = ws.packages.environment()
            if not ws.packages.local:
                st["environment_note"] = (
                    "nodes run on a remote executor: this is the server's environment, which may differ "
                    "from the executor's"
                )
        st["view_packages"] = ws.npm.state()["packages"]
        return True, json.dumps(st, default=str), {}

    async def _tool_add_view_packages(self, name: str, args: dict[str, Any], origin: str) -> tuple[bool, str, dict[str, Any]]:
        ws = self.ws
        if agent_mode() == "off":
            return False, "changing packages from the agent is turned off on this server (EXUVIA_AGENT_PACKAGES=off)", {}
        try:
            st = await asyncio.to_thread(ws.npm.add, args.get("packages") or [])
        except NpmError as e:
            return False, str(e)[-3000:], {}
        listed = ", ".join(f"{p['name']}@{p['version']}" for p in st["packages"])
        return True, f"package.json now lists {listed}. Views import them by name.", {}

    def _tool_list_env(self, name: str, args: dict[str, Any], origin: str) -> tuple[bool, str, dict[str, Any]]:
        ws = self.ws
        def shown(r: dict[str, Any]) -> dict[str, Any]:
            out = {k: v for k, v in r.items() if k in ("name", "secret", "value", "source") or (k == "readable" and not v)}
            if r["source"] == "group":
                out["group"] = r["group"]["name"]
            if r.get("integration"):
                out["integration"] = r["integration"]
            if r.get("expired"):
                out["expired"] = True
            if r.get("locked"):
                out["locked"] = True
            if r.get("overrides"):
                out["overrides_group"] = r["overrides"]["name"]
            if r.get("overrides_hub"):
                out["overrides_hub"] = True
            return out

        payload: dict[str, Any] = {"variables": [shown(r) for r in ws.effective_env()]}
        if ws.run_identity is not None:
            payload["run_identity_audiences"] = list(ws.run_identity.audiences)
        if ws.integrations is not None and ws.project_id:
            integs = ws.integrations.project_list(ws.project_id)
            if integs:
                payload["integrations"] = [
                    {
                        "id": it["id"],
                        "name": it["name"],
                        **({"description": it["description"]} if it.get("description") else {}),
                        "mode": it["mode"],
                        "env_var": it["env_var"],
                        **({"env": it["env"]} if it.get("env") else {}),
                        "connected": it["connected"],
                        **({"has_spec": True} if it.get("has_spec") else {}),
                        **({"account": it["account"]} if it.get("account") else {}),
                        **({"auto_refreshes": True} if it["connected"] and it.get("has_refresh_token") else {}),
                        **({"expired": True} if it.get("expired") else {}),
                        **({"refresh_error": it["refresh_error"]} if it.get("refresh_error") else {}),
                        **({"needs_reconnect": True} if it.get("needs_reconnect") else {}),
                    }
                    for it in integs
                ]
        return True, json.dumps(payload), {}

    async def _tool_describe_integration(
        self, name: str, args: dict[str, Any], origin: str
    ) -> tuple[bool, str, dict[str, Any]]:
        ws = self.ws
        if ws.integrations is None or not ws.project_id:
            return False, "No hub integrations are configured on this server.", {}
        try:
            payload = await ws.integrations.describe_integration(str(args.get("id") or ""), ws.project_id)
        except (KeyError, ValueError) as e:
            return False, str(e.args[0] if e.args else e), {}
        return True, json.dumps(payload), {}

    def _tool_list_catalogs(self, name: str, args: dict[str, Any], origin: str) -> tuple[bool, str, dict[str, Any]]:
        from . import catalogs

        rows = [
            {
                "id": c["id"],
                "name": c["name"],
                "description": c.get("description", ""),
                "kind": c["kind"],
                "auth": c["auth"],
                "ready": c["ready"],
                "missing_env": c["missing_env"],
                "table_count": c["table_count"],
                "attach_line": c["attach_line"],
                "source": c.get("source", "bundled"),
            }
            for c in catalogs.workspace_catalogs(self.ws)
        ]
        payload: dict[str, Any] = {"catalogs": rows}
        invalid = catalogs.invalid_project_catalogs(self.ws.project.root)
        if invalid:  # the project's manifests that are not valid, and why
            payload["invalid"] = invalid
        return True, json.dumps(payload), {}

    def _tool_describe_catalog(self, name: str, args: dict[str, Any], origin: str) -> tuple[bool, str, dict[str, Any]]:
        from . import catalogs

        try:
            payload = catalogs.workspace_catalog(self.ws, str(args.get("id") or ""))
        except (KeyError, ValueError) as e:
            return False, str(e.args[0] if e.args else e), {}
        return True, json.dumps(payload), {}

    async def _tool_browse_catalog(self, name: str, args: dict[str, Any], origin: str) -> tuple[bool, str, dict[str, Any]]:
        from . import catalogs

        try:
            payload = await asyncio.to_thread(
                catalogs.browse_catalog,
                self.ws,
                str(args.get("id") or ""),
                schema=args.get("schema"),
                table=args.get("table"),
                limit=int(args.get("limit") or 20),
            )
        except (KeyError, ValueError) as e:
            return False, str(e.args[0] if e.args else e), {}
        except Exception as e:  # noqa: BLE001 - surface catalog connectivity errors cleanly to the agent
            return False, f"Could not browse catalog: {e}", {}
        return True, json.dumps(payload), {}

    def _tool_request_secret(self, name: str, args: dict[str, Any], origin: str) -> tuple[bool, str, dict[str, Any]]:
        ws = self.ws
        try:
            res = ws.request_env_var(args["name"], args.get("reason") or "", origin)
        except EnvError as e:
            return False, str(e), {}
        if res["status"] == "set":
            res["message"] = f"{res['name']} is already set: nodes read it with os.environ[{res['name']!r}]."
        else:
            res["message"] = (
                f"Asked the user to set {res['name']}. It waits for them in the workbench's Settings tab, under Environment, "
                f"where they enter the value (it is stored encrypted and never shown to you). From a terminal "
                f"they can run `exuvia env set {res['name']}` instead. Tell them, without asking for the value; "
                "call list_env to see when it is set, then run the node."
            )
            if ws.integrations is not None and ws.project_id:
                match = next(
                    (it for it in ws.integrations.project_list(ws.project_id) if it["env_var"] == res["name"]),
                    None,
                )
                if match is not None:
                    res["integration"] = match["id"]
                    res["message"] += (
                        f" Note: hub integration `{match['id']}` ({match['name']}) populates `{res['name']}` — "
                        "a project editor can connect it in Data → Connections & OAuth instead of pasting a raw token."
                    )
        return True, json.dumps(res), {}

    def _tool_request_env(self, name: str, args: dict[str, Any], origin: str) -> tuple[bool, str, dict[str, Any]]:
        ws = self.ws
        try:
            res = ws.propose_env_change(args["name"], str(args.get("value") or ""), args.get("reason") or "", origin)
        except EnvError as e:
            return False, str(e), {}
        var, was = res["name"], res["current"]
        shown = "not set" if was is None else repr(was)
        if res.get("source") in ("group", "hub"):
            shown += f", from the {res['source']}; the project's own value would replace it"
        if res["status"] == "set":
            res["message"] = f"{var} is already {res['value']!r}: nodes read it with os.environ[{var!r}]."
        elif res["status"] == "approved":
            res["message"] = f"The user approved it: {var} is now {res['value']!r}. Runs started from now on get it."
        elif res["status"] == "declined":
            res["message"] = (
                f"The user declined changing {var} to {res['value']!r}; it stays {shown}. "
                "Don't ask again unless they tell you to."
            )
        else:
            res["message"] = (
                f"Proposed changing {var} ({shown}) to {res['value']!r}. Nothing changes until the user approves "
                "it in the workbench's Settings tab, under Environment. Tell them; call request_env again with "
                "the same value to see whether they approved it, then run the node."
            )
        return True, json.dumps(res), {}

    @staticmethod
    def _resource_usage(item: dict[str, Any]) -> str:
        if item["kind"] == "secret":
            return f"Nodes read it with os.environ[{item['name']!r}]."
        return f"Start a SQL source node with `-- connection: {item['name']}`."

    def _resource_row(self, target: str) -> tuple[dict[str, Any] | None, str | None]:
        ws = self.ws
        if ws.resources is None or not ws.project_id:
            return None, "Hub secrets and databases are only available on a hub."
        needle = target.strip()
        if not needle:
            return None, "INVALID_INPUT: `name` is required"
        rows = ws.resources.catalog(ws.project_id)
        row = next((r for r in rows if r["name"] == needle), None) or next((r for r in rows if r["id"] == needle), None)
        if row is None:
            return None, f"no hub resource named {needle}: list_resources shows them"
        return {k: row[k] for k in ("id", "name", "kind", "status")}, None

    def _tool_list_resources(self, name: str, args: dict[str, Any], origin: str) -> tuple[bool, str, dict[str, Any]]:
        ws = self.ws
        if ws.resources is None or not ws.project_id:
            return True, json.dumps({"resources": [], "message": "Hub secrets and databases are only available on a hub."}), {}
        rows = [{k: r[k] for k in ("id", "name", "kind", "status")} for r in ws.resources.catalog(ws.project_id)]
        return True, json.dumps({"resources": rows}), {}

    def _tool_request_resource(self, name: str, args: dict[str, Any], origin: str) -> tuple[bool, str, dict[str, Any]]:
        from . import auth

        ws = self.ws
        row, err = self._resource_row(args["name"])
        if err or row is None:
            return False, err or "no such hub resource", {}
        if row["status"] == "granted":
            msg = f"This project already has access to {row['name']} ({row['kind']}). {self._resource_usage(row)}"
            return True, json.dumps({**row, "message": msg}), {}
        if row["status"] == "pending":
            msg = (
                f"Access to {row['name']} ({row['kind']}) is already pending approval by a hub admin. "
                "Track it in Settings → Environment."
            )
            return True, json.dumps({**row, "already_pending": True, "message": msg}), {}
        try:
            ws.resources.access(row["id"], ws.project_id, "pending", auth.current_id())
        except ValueError as e:
            return False, str(e), {}
        after, err = self._resource_row(row["id"])
        if err or after is None:
            return False, err or "no such hub resource", {}
        if after["status"] == "granted":
            msg = f"This project already has access to {after['name']} ({after['kind']}). {self._resource_usage(after)}"
        else:
            msg = (
                f"Requested access to {after['name']} ({after['kind']}). A hub admin approves it in "
                "Admin → Secrets and databases; editors can track it in Settings → Environment."
            )
        return True, json.dumps({**after, "message": msg}), {}

    def _tool_withdraw_resource_request(self, name: str, args: dict[str, Any], origin: str) -> tuple[bool, str, dict[str, Any]]:
        ws = self.ws
        row, err = self._resource_row(args["name"])
        if err or row is None:
            return False, err or "no such hub resource", {}
        before = row["status"]
        ws.resources.remove(row["id"], ws.project_id, "pending")
        after, err = self._resource_row(row["id"])
        if err or after is None:
            return False, err or "no such hub resource", {}
        if after["status"] == "granted":
            msg = (
                f"Access to {after['name']} is already granted; the grant was not changed "
                "(only a hub admin can revoke access)."
            )
            return True, json.dumps({**after, "withdrawn": False, "message": msg}), {}
        if before == "pending":
            msg = f"Withdrew the pending access request for {after['name']}."
            return True, json.dumps({**after, "withdrawn": True, "message": msg}), {}
        msg = f"There is no pending access request for {after['name']}."
        return True, json.dumps({**after, "withdrawn": False, "message": msg}), {}

    async def _tool_request_packages(self, name: str, args: dict[str, Any], origin: str) -> tuple[bool, str, dict[str, Any]]:
        ws = self.ws
        try:
            res = await asyncio.to_thread(
                ws.packages.request, args.get("packages") or [], args.get("reason") or "", origin
            )
        except PackagesError as e:
            return False, str(e)[-3000:], {}
        if res["status"] == "requested":
            text = (
                f"Requested {', '.join(res['packages'])}. A person approves it in the workbench's Settings tab, under Packages; "
                "tell the user it is waiting for them, and re-run the node once list_packages shows it installed."
            )
        else:
            text = (
                f"Added {', '.join(res['packages'])} to pyproject.toml. They install in the background; running "
                "a node waits for the install to finish."
            )
        return True, text, {}

    def _tool_docs(self, name: str, args: dict[str, Any], origin: str) -> tuple[bool, str, dict[str, Any]]:
        ok, text = docs.tool(args)
        return ok, text, {}

    async def _tool_version(self, name: str, args: dict[str, Any], origin: str) -> tuple[bool, str, dict[str, Any]]:
        from . import about

        return True, json.dumps(await about.about(args.get("refresh") is True, self.command)), {}

    def _tool_report_issue(self, name: str, args: dict[str, Any], origin: str) -> tuple[bool, str, dict[str, Any]]:
        return True, json.dumps(feedback.draft(args["title"], args["details"], args.get("kind") or "bug", origin)), {}

    def _tag_tool(self, name: str, args: dict[str, Any], origin: str) -> tuple[bool, str, dict[str, Any]]:
        ws = self.ws

        def when(t: dict[str, Any]) -> dict[str, Any]:
            out = {k: v for k, v in t.items() if k not in ("created_at", "saved_at", "author_user") and v is not None}
            out["created"] = _utc(t.get("created_at"))
            return out

        try:
            if name == "list_tags":
                tags = ws.code_tags()
                if not tags:
                    return True, "no tags yet: create_tag names the code as it is now", {}
                return True, json.dumps([when(t) for t in tags]), {}
            if name == "read_tag":
                if args.get("path"):
                    return True, _shown(args["path"], ws.tag_source(args["name"], args["path"])), {}
                tag = ws.code_tag(args["name"])
                files = [{k: v for k, v in f.items() if k != "saved_at" and v is not None} for f in tag.pop("files")]
                return True, json.dumps({**when(tag), "files": files}), {}
            if name == "create_tag":
                return True, json.dumps(when(ws.create_tag(args["name"], args.get("message"), args.get("revision")))), {}
            ws.delete_tag(args["name"])  # delete_tag
            return True, f"deleted tag {args['name']}", {}
        except KeyError as e:
            return False, str(e.args[0]), {}
        except ValueError as e:
            return False, str(e), {}

    async def _screenshot_view(self, view: str, args: dict[str, Any]) -> tuple[bool, str, dict[str, Any]]:
        """screenshot_view: the picture as ``images`` in the extra, which each
        caller hands on as an image (llm.py, mcp_server.py) or as base64
        (POST /api/tools)."""
        from . import mail, render

        ws = self.ws
        extra: dict[str, Any] = {"view": view}
        if view not in ws.graph.views:
            return False, f"no view named {view}: list_views shows them", extra
        source = render.source_url()
        if not render.available() or not source:
            return False, (
                "no picture: this server has no browser to draw views with. It takes EXUVIA_RENDER_URL (a headless "
                "Chrome's DevTools address) and the address that browser opens this server at "
                "(EXUVIA_RENDER_SOURCE_URL or EXUVIA_PUBLIC_URL); the README's \"Pictures of views\" says how. "
                "Until then, check the view with interact_view (its controls, `read` and `eval` steps) and "
                "read_view_log, and ask the user to look at it."
            ), extra
        width = min(max(args.get("width") or SHOT_WIDTH, 320), SHOT_MAX)  # whole numbers: _validate checks
        height = min(max(args["height"], 200), SHOT_MAX) if args.get("height") else None
        dark = bool(args.get("dark"))
        params = args.get("params") or {}
        try:
            ws.resolve_params(params or None)  # names and values the project declares
        except ValueError as e:
            return False, str(e), extra
        url = mail.view_link(f"{source}{ws.api_prefix.removesuffix('api')}", view, params)
        assert url is not None
        headers, done = mail.render_access(ws)
        try:
            # At one pixel per CSS pixel: what a model reads, at a quarter of the size.
            png = await asyncio.to_thread(
                render.render_view, url, headers, width, SHOT_MAX, height=height, dark=dark, scale=1
            )
        except Exception as e:  # noqa: BLE001 - a picture that fails is the tool's answer, not a crash
            return False, f"no picture of {view}: {type(e).__name__}: {e}", extra
        finally:
            try:
                done()
            except Exception:  # noqa: BLE001
                pass
        w, h = struct.unpack(">II", png[16:24]) if png[:8] == b"\x89PNG\r\n\x1a\n" else (width, height or 0)
        if len(png) > SHOT_BYTES:
            return False, (
                f"no picture of {view}: at {w}x{h} px it is {len(png) / 1e6:.1f} MB, more than a model takes "
                f"({SHOT_BYTES / 1e6:.2f} MB). Take a narrower `width` or a shorter `height`."
            ), extra
        mode = "dark" if dark else "light"
        shown = ", ".join(f"{k}={v}" for k, v in sorted(params.items()))
        text = (
            f"A picture of view {view} ({w}x{h} px, {mode} mode{', ' + shown if shown else ''}), its current version "
            "as a browser draws it. The image is attached."
        )
        extra["images"] = [{"type": "image/png", "data": base64.b64encode(png).decode()}]
        return True, text, extra

    async def _view_tool(self, name: str, args: dict[str, Any], origin: str) -> tuple[bool, str, dict[str, Any]]:
        ws = self.ws
        if name == "list_views":
            keys = ("name", "title", "description", "reads", "files", "state", "reason")
            return True, json.dumps([{**{k: v[k] for k in keys}, "browser": _browser_note(v)} for v in ws.views()]), {}
        view = args["name"]
        extra = {"view": view}
        edited: dict[str, Any] = {}  # edit_view_file: how many replacements, and the diff
        try:
            if name == "read_view_log":
                return True, _view_log_text(ws.view_log(view), args.get("level")), extra
            if name == "screenshot_view":
                return await self._screenshot_view(view, args)
            if name == "interact_view":
                steps = check_view_steps(args.get("steps"))
                got = await ws.run_view_script(view, steps, args.get("width"), args.get("height"), args.get("dark"))
                return "error" not in got and all(s["ok"] for s in got["steps"]), _interaction_text(got, steps), extra
            if name == "read_view":
                info = ws.read_view(view)
                head = f"view {view}: {info['state']}" + (f" ({info['reason']})" if info["reason"] else "")
                head += f"\nin the browser: {_browser_note(info)}"
                counts = _console_counts(ws.view_log(view)["entries"])
                if counts:
                    head += f"\nin its console: {counts} (read_view_log shows them)"
                order = sorted(info["sources"], key=lambda f: (f["path"] != "view.json", f["path"]))
                for f in order:
                    self._saw(("view", view, f["path"]), f["source"])
                return True, "\n\n".join([head, *(f"--- {f['path']} ---\n{_shown(f['path'], f['source'])}" for f in order)]), extra
            if name == "delete_view":
                return True, json.dumps(ws.delete_view(view)), {}
            if name == "write_view":
                keys = ("title", "description", "reads", "docs", "actions", "entry", "runtime", "canvas", "card")
                manifest = {k: args[k] for k in keys if k in args}
                # What only a published view uses stays when the call says nothing of it.
                now = ws.graph.views.get(view)
                if now and "card" not in args and now.card:
                    manifest["card"] = now.card
                if now and now.publish:
                    manifest["publish"] = now.publish
                manifest["card"] = manifest.get("card") or None
                # A title is plain text: a model that escaped it as HTML (`Sign-ups &amp; Queue`) meant `&`.
                for k in ("title", "description"):
                    if isinstance(manifest.get(k), str):
                        manifest[k] = html.unescape(manifest[k])
                info = ws.write_view_manifest(view, manifest)
            elif name == "write_view_file":
                path, key = args["path"], ("view", view, args["path"])
                with ws.editing():  # check and write under one hold
                    try:
                        now: str | None = ws.project.read_view_file(view, path)
                    except KeyError:
                        now = None
                    rel = f"{VIEW_DIR}/{view}/{path}"
                    stale = self._changed_since_read(key, now, rel, path=rel)
                    if stale:
                        return False, stale, extra
                    info = ws.write_view_file(view, path, args["source"])
                    self._saw(key, ws.project.read_view_file(view, path))
            elif name == "edit_view_file":
                path = args["path"]
                if is_asset(path):
                    return False, f"{path} is not text: write_view_file replaces it whole, from a data: URL", extra
                with ws.editing():  # read and write under one hold
                    before = ws.project.read_view_file(view, path)
                    after, count, error = apply_edit(before, args)
                    if error:
                        return False, f"{path} not changed: {error}", extra
                    info = ws.write_view_file(view, path, after)
                    saved = ws.project.read_view_file(view, path)
                    note = self._edit_note(("view", view, path), before, saved, f"{VIEW_DIR}/{view}/{path}")
                edited = {"replacements": count, "diff": edit_diff(before, after, f"views/{view}/{path}"), **note}
            elif name == "delete_view_file":
                info = ws.delete_view_file(view, args["path"])
                self._saw(("view", view, args["path"]), None)
            else:  # restore_view_file
                info = ws.restore_view_file(view, args["path"], args["hash"])
                self._saw(("view", view, args["path"]), ws.project.read_view_file(view, args["path"]))
        except ValueError as e:
            return False, str(e), {}
        except KeyError as e:
            return False, f"not found: {e.args[0]}", {}
        info = await self._rendered(view, info)
        # A view is often written in pieces (manifest, then entry), so a view
        # that is not complete yet is reported, not treated as a failure.
        summary = {k: info[k] for k in ("name", "reads", "files", "state", "reason")}
        summary["browser"] = _browser_note(info)
        try:
            said = _console_lines(ws.view_log(view)["entries"])
        except KeyError:
            said = []
        if said:
            summary["console"] = said
        return True, json.dumps({**summary, **edited}), extra

    async def _rendered(self, view: str, info: dict[str, Any]) -> dict[str, Any]:
        """``info`` once a browser has rendered the version just written,
        when one is about to: an open workbench renders each new version of
        a view in the background and reports what it saw (Workspace.report_view).
        A view that rendered is watched a few seconds more, since an error
        often comes only once its data has loaded. Gives up after a while,
        and waits not at all when no workbench has reported lately."""
        ws = self.ws
        if info.get("state") == "error" or not ws.views_watched():
            return info
        deadline = time.monotonic() + VIEW_RENDER_WAIT
        while time.monotonic() < deadline:
            seen = info.get("browser")
            if seen and (seen["phase"] != "rendered" or time.time() - seen["at"] >= VIEW_SETTLE):
                break
            await asyncio.sleep(0.25)
            try:
                info = ws.view_info(view)
            except KeyError:
                break
        return info

    # -- loop ----------------------------------------------------------------
    async def chat(self, session_id: str | None, message: str, selected: str | None) -> AsyncIterator[dict[str, Any]]:
        assert self.provider is not None
        provider = self.provider
        session_id = session_id or uuid.uuid4().hex[:12]
        history, transcript = self._load(session_id)
        # Who asked: the request's sign-in, which the background turn inherits.
        by, by_user = auth.current_id(), auth.current_uid()
        yield {"type": "session", "session_id": session_id}
        transcript.append({"type": "user", "text": message, "at": time.time()})
        self.active += 1
        toolbox: Toolbox | None = None
        try:
            toolbox = await self._toolbox()
            async for ev in self._loop(provider, history, message, selected, toolbox, f"chat:{session_id}"):
                _record(transcript, ev)
                yield ev
        finally:
            self.active -= 1
            if toolbox is not None:
                await toolbox.close()
            # Conversations are part of the project: they survive restarts.
            seen = [[list(k), v] for k, v in self.chat_seen.get(session_id, {}).items()]
            self.ws.store.save_agent_session(session_id, history, transcript, by, by_user, seen)
            self.ws.bus.publish({"type": "agent", "session_id": session_id})
        yield {"type": "done"}

    def start(
        self, session_id: str | None, message: str, selected: str | None
    ) -> tuple[str, "asyncio.Queue[dict[str, Any] | None]"]:
        """Run a turn in the background and return a queue of its events
        (``None`` marks the end). The turn keeps going if the caller stops
        listening, and every event is also published on the workspace bus as
        ``agent_event`` so any client can follow or re-attach to it."""
        session_id = session_id or uuid.uuid4().hex[:12]
        if session_id in self.running:
            raise RuntimeError("the agent is already working in this conversation")
        queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()

        async def work() -> None:
            try:
                async for ev in self.chat(session_id, message, selected):
                    self.ws.bus.publish({"type": "agent_event", "session_id": session_id, "event": ev})
                    queue.put_nowait(ev)
            except asyncio.CancelledError:
                stopped = {"type": "error", "error": "Stopped."}
                self.ws.bus.publish({"type": "agent_event", "session_id": session_id, "event": stopped})
                queue.put_nowait(stopped)
            except Exception as e:  # noqa: BLE001 - never leave a listener hanging
                failed = {"type": "error", "error": f"{type(e).__name__}: {e}"}
                self.ws.bus.publish({"type": "agent_event", "session_id": session_id, "event": failed})
                queue.put_nowait(failed)
            finally:
                self.running.pop(session_id, None)
                done = {"type": "done"}
                self.ws.bus.publish({"type": "agent_event", "session_id": session_id, "event": done})
                queue.put_nowait(None)

        self.running[session_id] = asyncio.create_task(work())
        return session_id, queue

    async def _toolbox(self) -> "Toolbox | None":
        """This turn's outside MCP tools: the servers on the list of whoever
        asked (agent_mcp.py), connected now. None when they have none."""
        store = self.mcp
        if store is None or not mcp_enabled():
            return None
        owner = store.owner()
        if owner is None:
            return None
        servers = await asyncio.to_thread(store.active, owner)
        if not servers:
            return None
        box = Toolbox(servers, allow_private=store.allow_private)
        await box.start({t["name"] for t in TOOLS})
        return box

    def cancel(self, session_id: str) -> bool:
        task = self.running.get(session_id)
        if task is None:
            return False
        task.cancel()
        return True

    def _load(self, session_id: str) -> tuple[list[Any], list[dict[str, Any]]]:
        if session_id not in self.sessions:
            saved = self.ws.store.agent_session(session_id)
            self.sessions[session_id] = saved["history"] if saved else []
            self.transcripts[session_id] = saved["events"] if saved else []
            self.chat_seen[session_id] = {tuple(k): v for k, v in saved["seen"]} if saved else {}
        return self.sessions[session_id], self.transcripts[session_id]

    def conversations(self, *, user: str | None = None, name: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        """The saved conversations, the latest first (all, or one person's:
        by user id or by name), each with whether a turn is running in it now."""
        rows = self.ws.store.agent_sessions(started_by_user=user, started_by=name, limit=limit)
        return [{**r, "running": r["id"] in self.running} for r in rows]

    def transcript(self, session_id: str) -> list[dict[str, Any]]:
        """What the UI showed for this conversation, for replay after a reload."""
        return list(self._load(session_id)[1])

    def instructions(self) -> str:
        """The system prompt: how exuvia works, this project's parameters and its
        notes. Also served at `GET /guide` for agents that drive exuvia over HTTP."""
        ws = self.ws
        specs = ws.project.params
        if specs:
            now = ws.resolve_params()
            lines = [
                f"- `{n}` ({s['type']}, default {s['default']!r}, currently {now.get(n)!r})"
                + (f": {s['description']}" if s["description"] else "")
                for n, s in specs.items()
            ]
            params = "This project declares:\n" + "\n".join(lines)
        else:
            params = "This project declares none yet."
        notes = ws.project.instructions()
        return (
            SYSTEM.replace("{packages}", _available_packages(ws.project.root))
            .replace("{packages_how}", _packages_how())
            .replace("{view_packages}", _view_packages(ws.project.root))
            .replace("{params}", params)
            .replace("{notes}", f"\n\n## Project notes\n{notes}" if notes else "")
            + self._run_identity_note()
            + self._integrations_note()
            + self._docs_note()
            + self._lock_note()
        )

    def _run_identity_note(self) -> str:
        """Configured run-identity audiences and how nodes call verified
        external services (#580). Empty when run identity is disabled."""
        issuer = self.ws.run_identity
        if issuer is None:
            return ""
        desc = issuer.describe()
        auds = ", ".join(f"`{a}`" for a in desc["audiences"])
        return (
            "\n\n## Verified external service identity\n"
            f"- This hub issues short-lived signed run-identity assertions (`ES256` JWTs, TTL {desc['ttl']} s, "
            f"issuer `{desc['issuer']}`, public JWKS at `{desc['jwks_path']}`) for configured audiences: {auds}.\n"
            "- When a Python node calls one of these verified external services, prefer "
            "`tok = exuvia.identity_token(audience)` (for example `Authorization: Bearer <tok>`) instead of storing "
            "personal credentials in project secrets (`request_secret`). Each run attempt mints a fresh token for the "
            "person who triggered it; never put it in `os.environ`, print it, or return it in node outputs.\n"
            "- Scheduled nodes that call `exuvia.identity_token(audience)` require explicit per-user schedule "
            "authorization: tell the user to authorize the node under **Settings → Schedule** (and re-authorize if "
            "its code or dependencies change). Live refreshes and downstream cascades do not mint identity tokens."
        )

    def _integrations_note(self) -> str:
        """Admin-configured external integrations available on this hub (#580).
        Empty when the hub has no configured integrations."""
        store = self.ws.integrations
        if store is None or not self.ws.project_id:
            return ""
        items = store.project_list(self.ws.project_id)
        if not items:
            return ""
        lines = []
        for it in items:
            if it["connected"]:
                if it.get("expired"):
                    err = f": {it['refresh_error']}" if it.get("refresh_error") else ""
                    status = f"connected (expired{err} — reconnect in **Data → Connections & OAuth**)"
                elif it.get("refresh_error"):
                    status = f"connected (refresh failed: {it['refresh_error']} — reconnect in **Data → Connections & OAuth**)"
                else:
                    acct = f" as {it['account']}" if it.get("account") else ""
                    refresh = ", auto-refreshes" if it.get("has_refresh_token") else ""
                    status = f"connected{acct}{refresh}"
            else:
                status = "not connected"
            desc = f" — {it['description']}" if it.get("description") else ""
            spec_hint = f" (call `describe_integration(id={it['id']!r})` for API endpoints and schemas)" if it.get("has_spec") else ""
            extra = it.get("env") or {}
            extra_hint = (
                " plus " + ", ".join(f"`{k}={v!r}`" for k, v in sorted(extra.items()))
                if extra
                else ""
            )
            lines.append(
                f"- `{it['id']}` ({it['name']}, {it['mode']}): populates `os.environ[{it['env_var']!r}]`{extra_hint} ({status}){desc}{spec_hint}"
            )
        return (
            "\n\n## Hub integrations\n"
            "This hub provides admin-configured external integrations for this project:\n"
            + "\n".join(lines)
            + "\n- Connected integrations automatically populate `os.environ[<env_var>]` for node runs (and refresh "
            "OAuth tokens when a refresh token is stored). For an unconnected or expired hub integration, tell a "
            "project editor to connect it in **Data → Connections & OAuth** instead of calling `request_secret` to paste "
            "a raw secret."
        )

    def _lock_note(self) -> str:
        """On a project whose code is managed elsewhere (locks.py): say so,
        so the agent reads, runs and explains instead of trying to edit."""
        lock = self.ws.lock
        if lock is None:
            return ""
        return (
            "\n\n## This project's code is locked\n"
            f"Its code is managed outside this hub ({lock.source}), so nothing here can change it: no tool "
            "that writes code, views, documents, parameters, packages or settings is available. You can read "
            "everything, run nodes, cancel runs and query outputs. When a change is asked for, say where the "
            "code comes from and describe the change to make there."
        )

    def _docs_note(self) -> str:
        """The project's README and the list of its documents, for the end of
        the guide: an agent learns what the project is for before it changes it."""
        ws = self.ws
        docs = ws.docs()
        if not docs:
            return ""
        out = "\n\n## Project documents"
        readme = next((d for d in docs if d["path"] == README), None)
        if readme:
            text = ws.read_doc(README)["source"].strip()
            if len(text) <= README_IN_GUIDE:
                out += f"\nThe project's README.md:\n\n<readme>\n{text}\n</readme>\n"
            else:
                out += f"\nThe project's README.md begins: {doc_summary(text)} (read_doc README.md for the rest)\n"
        others = [d for d in docs if d["path"] != README]
        if others:
            out += "\nIn docs/ (read_doc before changing what they describe):\n" + "\n".join(
                f"- `{d['path']}`: {d['title']} ({max(1, round(d['bytes'] / 1024))} KB)" for d in others
            )
        return out

    async def _loop(
        self, provider: Provider, history: list[Any], message: str, selected: str | None,
        toolbox: Toolbox | None = None, reader: str | None = None,
    ) -> AsyncIterator[dict[str, Any]]:

        context = ""
        if selected and selected in self.ws.graph.nodes:
            st = self.ws.status().get(selected, {})
            context = f"\n\n<ui_context>The user has node `{selected}` selected (state: {st.get('state')}"
            if st.get("reason") and st.get("state") in ("failed", "error"):
                context += f"; error: {st['reason']}"
            context += ").</ui_context>"
        # The model history as it was before this turn: a turn that fails
        # (#443) is taken back out of it, so the next message does not follow
        # an unanswered one. What the chat shows keeps the message and the error.
        before = list(history)
        provider.add_user(history, message + context)
        system = self.instructions()
        tools = self.tools()
        if toolbox is not None:
            system += toolbox.instructions()
            tools = [*tools, *toolbox.tools]

        summarize = isinstance(provider, OpenAICompatProvider)
        calls: list[Any] = []  # the calls of the round being run, until their results are in the history
        results: list[Any] = []
        answered = False  # the model has answered in this turn: a stopped turn keeps what it did
        try:
            for round_ in range(MAX_TURNS):
                if summarize and _summarizable(history, message + context) > COMPACT_CHARS:
                    yield {"type": "thinking"}
                    # One summary that cannot be had is enough for a turn: the
                    # next round would ask again, for the same answer.
                    summarize = await _compact(provider, history, message + context, begun=round_ > 0)
                turn = None
                async for ev in provider.turn(system, tools, history):
                    if ev["type"] == "turn_end":
                        turn = ev["turn"]
                    else:
                        yield ev
                if turn is None or turn.status == "fatal":
                    history[:] = before
                    break
                answered = True
                if turn.status == "end":
                    break
                if turn.status == "retry":
                    continue

                calls, results = list(turn.calls), []
                for call in turn.calls:
                    args = call.args or {}
                    yield {"type": "tool", "id": call.id, "name": call.name, "input": _ui_input(call.name, args)}
                    if call.parse_error:
                        ok, text, extra = False, f"INVALID_INPUT: {call.parse_error}", {}
                    elif toolbox is not None and call.name in toolbox:
                        ok, text = await toolbox.call(call.name, call.args)
                        extra = {"mcp": toolbox.server_of(call.name)}
                    else:
                        ok, text, extra = await self.call_tool(call.name, call.args, reader=reader)
                    # Pictures go to the model, not into the transcript the workbench keeps.
                    images = extra.pop("images", None) if isinstance(extra, dict) else None
                    if images:
                        extra = {**extra, "pictures": len(images)}
                    yield {"type": "tool_result", "id": call.id, "name": call.name, "ok": ok, "summary": text[:400], **extra}
                    results.append((call.id, text, not ok, images) if images else (call.id, text, not ok))
                provider.add_tool_results(history, results)
                calls = []
            else:  # never a turn without tool calls: say why it stopped, or it looks finished
                yield {
                    "type": "error",
                    "error": f"Stopped after {MAX_TURNS} rounds of tool calls in one message. Send another message to let it go on.",
                }
        except (asyncio.CancelledError, GeneratorExit):
            _stopped(provider, history, before if not answered else None, calls, results)
            raise
        except BaseException:
            history[:] = before
            raise

    def reset(self, session_id: str) -> None:
        self.sessions.pop(session_id, None)
        self.transcripts.pop(session_id, None)
        self.chat_seen.pop(session_id, None)
        self.ws.store.delete_agent_session(session_id)


STOPPED_NOTE = "(The user stopped this turn here.)"
NOT_RUN = "Not run: the user stopped the turn before this call."


def _stopped(provider: Provider, history: list[Any], before: list[Any] | None, calls: list[Any], results: list[Any]) -> None:
    """The model history of a turn the person stopped (#443). Before the
    model answered anything the message is taken back out, as for a turn that
    failed. Once it has, what was done is kept, since a stopped turn's tool
    calls may have changed the project: the calls of the round cut short get
    their results (those that ran, and NOT_RUN for the rest), so no call is
    left without one, and a closing note says the turn stopped there.
    ``before``: the history before the turn, when the model had not answered."""
    if before is not None:
        history[:] = before
        return
    if calls:
        done = {r[0] for r in results}
        provider.add_tool_results(history, [*results, *((c.id, NOT_RUN, True) for c in calls if c.id not in done)])
    history.append({"role": "assistant", "content": STOPPED_NOTE})


def _unread(history: list[Any]) -> int:
    """Where the round the model has not answered yet starts: its call
    message and the tool results after it, which a summary keeps as they
    are (the model has not read them; summarized, a large result would be
    gone before it was ever seen, and fetched again for the same end).
    ``len(history)`` when the history does not end with tool results."""
    if not history or history[-1].get("role") != "tool":
        return len(history)
    i = len(history) - 1
    while i > 0 and history[i].get("role") == "tool":
        i -= 1
    return i if history[i].get("role") == "assistant" else len(history)


def _summarizable(history: list[Any], request: str) -> int:
    """Characters of ``history`` (as JSON) that a summary would take out: all
    but the person's message of this turn and the round not yet answered,
    which are kept as they are (_compact). Measured on this rather than on
    the whole, a message or a round of results longer than COMPACT_CHARS on
    its own does not ask for a summary on every round (#449)."""
    unread = history[_unread(history):]
    return (len(json.dumps(history, default=str)) - len(json.dumps(request))
            - (len(json.dumps(unread, default=str)) if unread else 0))


def _clip(text: Any, limit: int = COMPACT_TOOL_TEXT) -> str:
    text = text if isinstance(text, str) else json.dumps(text, default=str)
    return text if len(text) <= limit else text[:limit] + f"… ({len(text) - limit} more characters)"


def _history_text(history: list[Any]) -> str:
    """An OpenAI-compatible history as plain text to summarize: what was said
    to its first COMPACT_SAID_TEXT characters (in full, but for pasted data),
    each tool call and result to its first COMPACT_TOOL_TEXT."""
    out = []
    for m in history:
        role, content = m.get("role"), m.get("content")
        if role == "tool":
            out.append(f"TOOL RESULT: {_clip(content)}")
            continue
        if content:
            said = _clip(content, COMPACT_SAID_TEXT) if isinstance(content, str) else _clip(content)
            out.append(f"{str(role).upper()}: {said}")
        for call in m.get("tool_calls") or []:
            fn = call.get("function", {})
            out.append(f"ASSISTANT CALLED {fn.get('name')}: {_clip(fn.get('arguments'))}")
    return "\n\n".join(out)


async def _compact(provider: OpenAICompatProvider, history: list[Any], request: str, begun: bool) -> bool:
    """Replace the whole of ``history`` with a summary of it, written by the
    same model, followed by the person's message of this turn (``request``)
    word for word, so no summary of a summary loses what was asked; ``begun``:
    the turn's tool calls have started, and the summary covers them, but for
    the round the model has not answered yet (_unread), kept after the
    request with its call. The transcript the workbench shows is kept apart
    and is not changed. If no summary can be had, the history stays as it
    was and this returns False."""
    cut = _unread(history) if begun else len(history) - 1  # before the tool calls, the last message is the request
    told, unread = history[:cut], history[cut:] if begun else []
    try:
        response = await provider.client.chat.completions.create(
            model=provider.model,
            messages=[
                {"role": "system", "content": COMPACT_SYSTEM},
                {"role": "user", "content": f"<conversation>\n{_history_text(told)}\n</conversation>\n\n"
                                            "Write the summary of the conversation above."},
            ],
            max_tokens=4000,
            **provider.call_options(),
        )
        choice = response.choices[0] if response.choices else None
        summary = (choice.message.content or "").strip() if choice else ""
    except Exception:  # noqa: BLE001 - the turn goes on without a summary, as it would have before
        return False
    if choice is None or not summary or choice.finish_reason == "length":  # none, or cut off before its end
        return False
    if begun:
        request += "\n\n(You have begun on this: the summary says how far you got. Carry on from there.)"
    history[:] = [
        {"role": "user", "content": COMPACT_NOTE.format(summary=summary)},
        {"role": "assistant", "content": "Understood."},
        {"role": "user", "content": request},
        *unread,
    ]
    return True


def _record(transcript: list[dict[str, Any]], ev: dict[str, Any]) -> None:
    """Append a UI event to the saved transcript, merging streamed text."""
    kind = ev.get("type")
    if kind == "text":
        if transcript and transcript[-1].get("type") == "text":
            transcript[-1]["text"] += ev.get("text", "")
        else:
            transcript.append({"type": "text", "text": ev.get("text", "")})
    elif kind in ("tool", "tool_result", "error"):
        transcript.append(dict(ev))


# Longest diff edit_node and edit_file return, in characters.
EDIT_DIFF_MAX = 8000


def apply_edit(source: str, args: dict[str, Any]) -> tuple[str, int, str | None]:
    """``source`` with ``args["old_string"]`` replaced by ``args["new_string"]``
    (every occurrence with ``replace_all``), how many were replaced, and why
    nothing could be when it couldn't."""
    old, new = args["old_string"], args["new_string"]
    if not old:
        return source, 0, "`old_string` is empty: copy the text to replace from the file"
    if old == new:
        return source, 0, "`old_string` and `new_string` are the same"
    count = source.count(old)
    if count == 0:
        return source, 0, (
            "`old_string` is not in the file. Read it again and copy the text exactly, indentation included"
        )
    if count > 1 and not args.get("replace_all"):
        return source, 0, (
            f"`old_string` appears {count} times. Add surrounding lines to make it unique, or set `replace_all`"
        )
    return source.replace(old, new), count, None


def edit_diff(before: str, after: str, path: str) -> str:
    """A unified diff of one edit, cut to ``EDIT_DIFF_MAX`` characters."""
    lines = difflib.unified_diff(
        before.splitlines(keepends=True), after.splitlines(keepends=True), f"a/{path}", f"b/{path}", n=2
    )
    # A file's last line may have no newline: it still gets a line of its own
    # in the diff, marked the way git marks it.
    diff = "".join(line if line.endswith("\n") else f"{line}\n\\ No newline at end of file\n" for line in lines)
    if len(diff) > EDIT_DIFF_MAX:
        diff = diff[:EDIT_DIFF_MAX] + "\n… (diff cut short)\n"
    return diff


# How long a view tool waits for an open workbench to render what it wrote,
# and how long a view that rendered is watched for an error that comes later.
VIEW_RENDER_WAIT = 15.0
VIEW_SETTLE = 3.0


def _shown(path: str, source: str) -> str:
    """A code file for a model to read: its text, or what a picture or font is."""
    return asset_note(path, source) if is_asset(path) else source


def _browser_note(info: dict[str, Any]) -> str:
    """What a browser saw of a view's current version, for the agent."""
    if info.get("state") == "error":
        return "not rendered: fix the error in its state first"
    seen = info.get("browser")
    if seen is None:
        return (
            "not rendered in a browser since this version was written: nothing is known about whether it compiles "
            "or draws; say so instead of calling it done, or ask the user to open it in Views"
        )
    if seen["phase"] == "rendered":
        return "rendered without an error (that is not proof it draws what was asked: check the data and sizes)"
    at = _where(seen)
    where = f" in {at}" if at else ""
    error = str(seen["error"]).rstrip().rstrip(".")  # a compile error ends in a full stop of its own
    return f"FAILED with a {seen['phase']} error{where}: {error}. Fix it and write the file again"


# The levels of a view's console, least to most serious (Workspace.log_view).
VIEW_LOG_ORDER = ("debug", "log", "info", "warn", "error")
# How many console lines a write's result carries: the rest is read_view_log's.
CONSOLE_LINES = 8


def _where(e: dict[str, Any]) -> str:
    """`App.tsx:42` for what has a file and a line, `App.tsx` for a file alone."""
    if not e.get("file"):
        return ""
    return f"{e['file']}:{e['line']}" if e.get("line") else str(e["file"])


def _console_line(e: dict[str, Any], ms: bool = False) -> str:
    """One entry of a view's console as the agent reads it."""
    head = [f"+{e['ms'] / 1000:.1f}s"] if ms and e.get("ms") is not None else []
    head.append(f"{e['level']} (thrown, {e['phase']})" if e.get("phase") else e["level"])
    if _where(e):
        head.append(_where(e))
    times = f" (x{e['count']})" if e.get("count", 1) > 1 else ""
    return f"{' '.join(head)}: {e['text']}{times}"


def _console_counts(entries: list[dict[str, Any]]) -> str:
    """`2 errors, 1 warning` for a console's entries; empty when it holds neither."""
    out = []
    for level, word in (("error", "error"), ("warn", "warning")):
        n = sum(e.get("count", 1) for e in entries if e["level"] == level)
        if n:
            out.append(f"{n} {word}{'' if n == 1 else 's'}")
    return ", ".join(out)


def _console_lines(entries: list[dict[str, Any]]) -> list[str]:
    """The warnings and errors of a console, for the result of a write: the
    first few, then how many more read_view_log has."""
    loud = [e for e in entries if e["level"] in ("warn", "error")]
    out = [_console_line(e) for e in loud[:CONSOLE_LINES]]
    if len(loud) > CONSOLE_LINES:
        out.append(f"... and {len(loud) - CONSOLE_LINES} more: read_view_log")
    return out


def _step_text(step: dict[str, Any]) -> str:
    """A step of a view script in a few words: `drag .overview from 20%,50% to 60%,50%`."""
    action = next(a for a in VIEW_STEP_ACTIONS if a in step)
    what = step[action]
    said = f"{action} {what}" if action != "wait_ms" else f"wait {what} ms"
    if action == "eval" and len(said) > 200:
        said = said[:200] + "…"

    def place(p: list[Any]) -> str:
        return ",".join(str(c) for c in p)

    if "at" in step:
        said += f" at {place(step['at'])}"
    if action == "fill":
        said += f" with {json.dumps(step['value'])}"
    if "on" in step:
        said += f" on {step['on']}"
    if action == "drag":
        said += f" from {place(step['from'])} to {place(step['to'])}"
    return said


def _interaction_text(got: dict[str, Any], steps: list[dict[str, Any]]) -> str:
    """What replaying a script in a view did (Workspace.run_view_script), as interact_view returns it."""
    size = f"{got['width']}x{got['height']}"
    if not got["claimed"]:
        return (
            f"view {got['view']}: not tried. No workbench is open on this project in a browser (for someone who "
            "can edit it), and a view runs only there: ask the user to open the project, then call interact_view "
            "again. Until then nothing is known about whether its controls work: say so instead of calling it done"
        )
    theme = f", {'dark' if got['dark'] else 'light'}" if "dark" in got else ""
    lines = []
    if "error" in got:
        lines.append(f"view {got['view']} ({size}{theme}): no step was run. {got['error']}")
    else:
        done = got["steps"]
        failed = bool(done) and not done[-1]["ok"]
        ran = f"all {len(steps)} steps ran" if len(done) == len(steps) and not failed else f"step {len(done)} of {len(steps)} FAILED"
        lines.append(f"view {got['view']} ({size}{theme}): rendered, then {ran}")
        for i, step in enumerate(steps, 1):
            head = f"{i}. {_step_text(step)}"
            if i > len(done):
                lines.append(f"{head}: not run")
                continue
            res = done[i - 1]
            when = f" at +{res['ms'] / 1000:.1f}s" if res.get("ms") is not None else ""
            if not res["ok"]:
                lines.append(f"{head}{when}: FAILED: {res.get('error') or 'no reason given'}")
            elif res.get("value") is not None:
                lines.append(f"{head}{when}: {res['value']}")
            else:
                lines.append(f"{head}{when}: {res.get('said') or 'done'}")
        asked = got.get("requests") or []
        if asked:
            lines.append(f"requests the view made once the steps began ({len(asked)}):")
            for r in asked:
                when = f"+{r['ms'] / 1000:.1f}s " if r.get("ms") is not None else ""
                failed_why = f" -> refused: {r['error']}" if r.get("error") else ""
                lines.append(f"{when}{r['method']}: {r['what']}{failed_why}")
        else:
            lines.append("requests the view made once the steps began: none (no query, no table read, no parameter set)")
    entries = got.get("console") or []
    if entries:
        lines.append(f"console of that frame ({len(entries)} entr{'y' if len(entries) == 1 else 'ies'}, seconds since it loaded):")
        lines += [_console_line({"count": 1, **e}, ms=True) for e in entries]
    else:
        lines.append("console of that frame: nothing was written to it, and nothing was thrown")
    return "\n".join(lines)


def _view_log_text(log: dict[str, Any], level: str | None = None) -> str:
    """A view's console (Workspace.view_log) as read_view_log returns it."""
    head = f"view {log['name']}: {_browser_note(log)}"
    if log["browser"] is None:
        return head
    entries = log["entries"]
    if not entries:
        return f"{head}\nconsole: nothing was written to it, and nothing was thrown"
    floor = VIEW_LOG_ORDER.index(level) if level in VIEW_LOG_ORDER else 0
    shown = [e for e in entries if VIEW_LOG_ORDER.index(e["level"]) >= floor]
    n = len(entries)
    said = f"console ({n} entr{'y' if n == 1 else 'ies'}"
    if len(shown) != n:
        said += f", {len(shown)} at {level} or above"
    said += ", seconds since the view loaded):"
    lines = [head, said, *(_console_line(e, ms=True) for e in shown)]
    if log["more"]:
        lines.append(f"... and {log['more']} more that were not kept (a view's console holds {n})")
    return "\n".join(lines)


def _ui_input(name: str, args: dict[str, Any]) -> dict[str, Any]:
    if name == "write_node":
        src = args.get("source") or ""
        return {"name": args.get("name"), "kind": args.get("kind"), "lines": src.count("\n") + 1}
    if name == "write_file":
        src = args.get("source") or ""
        return {"path": args.get("path"), "lines": src.count("\n") + 1}
    if name == "write_doc":
        src = args.get("source") or ""
        return {"path": args.get("path"), "lines": src.count("\n") + 1}
    if name in ("edit_node", "edit_file", "edit_doc", "edit_view_file"):  # not the strings: a transcript keeps what the change was, not its text
        return {k: args[k] for k in ("name", "path") if k in args}
    if name == "interact_view":
        steps = args.get("steps")
        return {"name": args.get("name"), "steps": len(steps) if isinstance(steps, list) else 0}
    if name == "write_view_file":
        src = args.get("source") or ""
        return {"name": args.get("name"), "path": args.get("path"), "lines": src.count("\n") + 1}
    return args
