"""What the agent shows in its chat: a table (SQL), a chart (SQL and a
Vega-Lite spec, as a node's ``chart`` is), or a view of the project.

The conversation keeps how a block was made, not its rows: the SQL, the spec
and the runs whose outputs it read; a view's files too, as a timeline post
keeps one (timeline.snapshot_view). Read again (``GET /api/agent/{session}/shown/{id}``), it gives
the figures the answer was about, says which nodes have a newer output, and
gives the current figures when asked for those.
"""

from __future__ import annotations

import json
import re
import time
import uuid
from typing import TYPE_CHECKING, Any

from . import timeline
from .outputs import JSON_MAX

if TYPE_CHECKING:
    from .workspace import Workspace

# The tool, offered in the built-in agent's chat only: an MCP client's answers are drawn by that client.
SHOW_TOOL: dict[str, Any] = {
    "name": "show",
    "description": (
        "Show the user a chart, a table or a view in this chat. With `sql`, read-only DuckDB SQL over node outputs (as "
        "`query_data`): a table, or with `chart`, a Vega-Lite spec without `data` over the query's columns, a chart. Up to "
        f"{JSON_MAX:,} rows, so aggregate in SQL. With `view` instead, that view of the project, working. "
        "Changes nothing in the project."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "title": {"type": "string", "description": "what it shows, e.g. `Revenue by month`; a unit or currency only where the project says which. A view has its own"},
            "sql": {"type": "string"},
            "chart": {"type": "object", "description": "e.g. {\"mark\": \"line\", \"encoding\": {...}}; no data, size or colours of its own"},
            "view": {"type": "string", "description": "a view's name, instead of `sql`"},
            "params": {"type": "object", "description": "the project's run parameters; what is picked inside a view is not one"},
        },
        "required": [],
        "additionalProperties": False,
    },
}

# The same in a chat that is part of a view (`useAgent`, ui/src/views/sdk.ts), which draws figures and not other views.
SHOW_FIGURE_TOOL: dict[str, Any] = {
    "name": "show",
    "description": (
        "Show the user a chart or a table in your answer: `sql`, read-only DuckDB SQL over node outputs (as `query_data`), "
        "and for a chart `chart`, a Vega-Lite spec without `data` over the query's columns. Up to "
        f"{JSON_MAX:,} rows, so aggregate in SQL. Changes nothing in the project."
    ),
    "input_schema": {
        **SHOW_TOOL["input_schema"],
        "properties": {k: v for k, v in SHOW_TOOL["input_schema"]["properties"].items() if k != "view"},
    },
}

# What the built-in agent is told beside the tool.
SHOW_NOTE = """

## Showing figures in the chat
- When the answer is figures, show them with `show`: a chart for a trend, a comparison or a distribution, a table for rows to read or look up. Then say in a sentence or two what they mean; don't write the same rows out again as a Markdown table. One figure needs only a sentence.
- The chat is narrow (about 350px): few series, few columns, short names (`as` in SQL); horizontal bars for long labels, `"title": null` on an axis whose labels say what they are. Bars over dates are hairlines without a `timeUnit` (`yearmonth`, `yearmonthdate`) on that axis: give it one, and `"title": null`. The chart's `title` is the tool's `title`: leave it out of the spec.
- Asked why a figure moved, find what moved it before you answer: break it down by the other columns of the nodes it comes from, those upstream of a view's too (which product, how many, at what price). A cause the data does not show (a season, a campaign) is a guess: leave it out, or say the data can't tell.
- Asked about a view or a dashboard, or to see one, show it (`view`), with the `params` it was asked for; and after you build or change one here. Where it has an error, show it all the same and say so: fix it only when asked to. Don't build a view to answer a question: a chart does.
- Give a node a `chart` only when asked to change the node: `show` is for answering."""

SEEN_ROWS = 100  # rows of a block the model is given, to write about
SEEN_TEXT = 6000  # and their characters

_WORD = re.compile(r"[^\W\d]\w*")
_VIEWS = ("mark", "layer", "facet", "hconcat", "vconcat", "concat", "repeat", "spec")
# What the page sets, so a chart fits the chat and the theme, and draws the query's rows.
_OURS = ("$schema", "data", "datasets", "width", "autosize", "background", "title")


def _nodes_in(ws: "Workspace", sql: str) -> list[str]:
    """The nodes whose outputs ``sql`` reads. Where DuckDB cannot say (it
    binds some statements to learn their tables), every node the SQL has as a
    word: one too many is only one more run remembered."""
    import duckdb

    try:
        with duckdb.connect() as con:
            tables = con.get_table_names(sql, qualified=True)
    except duckdb.Error:
        tables = {sql}
    words = {w.lower().removesuffix("__runs") for t in tables for w in _WORD.findall(t)}
    return [n for n in ws.graph.nodes if n.lower() in words]


def _runs(ws: "Workspace", nodes: list[str], params: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """The run whose output each node shows now for ``params``."""
    keys = {n: ws.node_params(n, params)[1] for n in nodes if n in ws.graph.nodes}
    found = ws.store.last_successes(keys.items())
    return {n: found[(n, k)] for n, k in keys.items() if (n, k) in found}


def _same(a: dict[str, Any], b: dict[str, Any] | None) -> bool:
    """Whether two runs of a node have the same output: another run of unchanged data is not news."""
    return b is not None and (a["id"] == b["id"] or (a["artifact_id"], a.get("version")) == (b["artifact_id"], b.get("version")))


def _fields(spec: Any) -> set[str]:
    """The columns the encodings anywhere in a Vega-Lite spec name."""
    out: set[str] = set()
    if isinstance(spec, list):
        for item in spec:
            out |= _fields(item)
    elif isinstance(spec, dict):
        for key, value in spec.items():
            if key == "encoding" and isinstance(value, dict):
                for channel in value.values():
                    for one in channel if isinstance(channel, list) else [channel]:
                        if isinstance(one, dict) and isinstance(one.get("field"), str):
                            out.add(one["field"])
            else:
                out |= _fields(value)
    return out


def _chart_problem(chart: dict[str, Any], columns: list[str]) -> str | None:
    """What would leave the chart empty or undrawn, as far as the spec says."""
    if not any(k in chart for k in _VIEWS):
        return "`chart` is not a Vega-Lite spec: it needs a `mark` and an `encoding` (or `layer`, `facet`, ...)"
    if '"transform"' in json.dumps(chart):  # it makes columns of its own
        return None
    unknown = sorted(f for f in _fields(chart) if f not in columns and re.split(r"[.\[]", f)[0] not in columns)
    if unknown:
        return f"`chart` names {', '.join(f'`{f}`' for f in unknown)}, not among the query's columns: {', '.join(f'`{c}`' for c in columns)}"
    return None


def make(ws: "Workspace", args: dict[str, Any]) -> tuple[bool, str, dict[str, Any]]:
    """The ``show`` tool: (whether it could be shown, what the model reads,
    ``{"shown": block}`` for the chat and its transcript). Blocking."""
    if args.get("view"):
        if args.get("sql") or args.get("chart"):
            return False, "INVALID_INPUT: `view` shows a view as it is: leave out `sql` and `chart`, or leave out `view`.", {}
        return _make_view(ws, args)
    if not (args.get("sql") or "").strip():
        return False, "INVALID_INPUT: `show` takes `sql` (a table, or a chart with `chart`) or `view` (a view's name)", {}
    if not (args.get("title") or "").strip():
        return False, "INVALID_INPUT: a chart or a table needs a `title`: what it shows", {}
    sql, chart = args["sql"].strip(), args.get("chart") or None
    try:
        params = ws.resolve_params(args.get("params"))
        runs = _runs(ws, _nodes_in(ws, sql), params)
        res = ws.query(sql, limit=JSON_MAX, params=params)
    except Exception as e:  # noqa: BLE001 - duckdb, parameter and SQL errors go back to the model
        return False, f"{type(e).__name__}: {e}", {}
    columns, rows = [c["name"] for c in res["columns"]], res["rows"]
    if not rows:
        return False, "The query has no rows, so nothing was shown. Check its filters, or tell the user there is nothing to show.", {}
    if chart is not None:
        if problem := _chart_problem(chart, columns):
            return False, problem, {}
        if res["truncated"]:
            return False, f"The query has more than {JSON_MAX:,} rows, the most a chart here draws: aggregate or filter in SQL.", {}
        chart = {k: v for k, v in chart.items() if k not in _OURS and not (k == "height" and not isinstance(v, dict))}
    block = _block(args, params, {n: r["id"] for n, r in runs.items()}, sql=sql, chart=chart)
    seen: list[Any] = []
    room = SEEN_TEXT
    for row in rows[:SEEN_ROWS]:
        room -= len(json.dumps(row, default=str))
        if room < 0:
            break
        seen.append(row)
    what, whole = "chart" if chart else "table", len(seen) == len(rows)
    note = f"The user sees this {what} above your answer: say what it means, without listing its rows again."
    if not whole:
        note += f" You see only its first {len(seen)} rows: `query_data` for any figure you state from the others."
    said = {
        "shown": what,
        "rows": f"{len(rows)}{'+' if res['truncated'] else ''}",
        "columns": res["columns"],
        "data" if whole else f"first_{len(seen)}_rows": seen,
        "note": note,
    }
    return True, json.dumps(said, default=str, separators=(",", ":")), {"shown": block}


def _block(args: dict[str, Any], params: dict[str, Any], runs: dict[str, str], **what: Any) -> dict[str, Any]:
    return {
        "id": uuid.uuid4().hex[:12],
        "title": args["title"],
        **what,
        "asked": args.get("params") or None,  # the parameters given, for the current figures
        "params": params,  # and all of them as they were
        "runs": runs,
        "at": time.time(),
    }


def _make_view(ws: "Workspace", args: dict[str, Any]) -> tuple[bool, str, dict[str, Any]]:
    """``make`` for a view of the project: as it is now, its files and the runs it reads."""
    name = args["view"]
    if name not in ws.graph.views:
        have = ", ".join(f"`{v}`" for v in sorted(ws.graph.views)) or "none"
        return False, f"There is no view named {name}. The project's views: {have}", {}
    # In a project with no run parameters, one asked for is a choice made inside the view (a region
    # picked with its buttons): the view is shown, and the model told what it opens on.
    meant = args.get("params") if not ws.project.params else None
    if meant:
        args = {k: v for k, v in args.items() if k != "params"}
    try:
        params = ws.resolve_params(args.get("params"))
        info = ws.view_info(name, params)
    except ValueError as e:
        return False, str(e), {}
    if info["parse_error"]:
        return False, f"{name} cannot be shown: {info['parse_error']}", {}
    snap = timeline.snapshot_view(ws, name, params)
    runs = {n: o["run_id"] for n, o in snap["outputs"].items() if o["run_id"]}
    if snap["outputs"] and not runs:
        return False, f"{name} has nothing to show for these parameters: run {', '.join(snap['outputs'])} first.", {}
    bundle = timeline.render_snapshot(ws, snap)["bundle"]
    if bundle is None or not bundle["ok"]:
        return False, f"{name} does not compile: {json.dumps((bundle or {}).get('error'))}", {}
    said = {"shown": "view", "view": name, "title": info["title"] or name, "reads": info["reads"], "state": info["state"]}
    if info["reason"]:
        said["reason"] = info["reason"]
    if (seen := info["browser"]) and seen["error"]:
        said["error_in_the_browser"] = seen["error"]
    said["note"] = (
        "The user sees the view above your answer: their browser draws it now, so don't tell them to open it or that it has not "
        "been rendered yet. You have not seen what is in it: say in a sentence what it is for, and state no figure you did not get from "
        "`query_data` over the nodes it reads. It opens on its own first choice, not on what was picked in it before; the user picks "
        "in it here."
    )
    if meant:
        said["not_applied"] = f"{', '.join(map(str, meant))}: not a run parameter, the project has none"
        said["note"] += f" So it is not set to {json.dumps(meant, default=str)}: don't say it is."
    return True, json.dumps(said, default=str, separators=(",", ":")), {
        "shown": _block({"title": info["title"] or name, **{k: v for k, v in args.items() if v}}, params, runs, view=snap)
    }


def find(events: list[dict[str, Any]], block_id: str) -> dict[str, Any] | None:
    """The block ``block_id`` of a conversation's saved events."""
    for ev in events:
        shown = ev.get("shown") if ev.get("type") == "tool_result" else None
        if isinstance(shown, dict) and shown.get("id") == block_id:
            return shown
    return None


def pinned_runs(ws: "Workspace", block: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Per node a block reads, the run it was shown from, where that run's output is still kept."""
    pinned: dict[str, dict[str, Any]] = {}
    for n, run_id in block["runs"].items():
        run = ws.store.run(run_id) if n in ws.graph.nodes else None
        if run is not None and run.get("status") == "success" and run.get("expired_at") is None:
            run.pop("log", None)
            pinned[n] = run
    return pinned


def read(ws: "Workspace", block: dict[str, Any], current: bool = False) -> dict[str, Any]:
    """A block's rows (``columns``, ``rows``, ``truncated``), from the runs it
    was shown from or, with ``current``, from the outputs there are now.
    ``changed``: the nodes it reads whose output is another one since.
    ``gone``: the nodes whose output it was drawn from is not kept any more;
    then there are no rows, but the current ones can be asked for.

    A view has ``view`` in their place, what the page renders it with
    (timeline.render_snapshot; null when an output is gone), and ``edited``:
    whether its files are other ones since."""
    now = _runs(ws, list(block["runs"]), ws.resolve_params(block.get("asked")))
    pinned = pinned_runs(ws, block)
    gone = [n for n in block["runs"] if n not in pinned]
    changed = [n for n in block["runs"] if n in gone or not _same(pinned[n], now.get(n))]
    out: dict[str, Any] = {"changed": changed, "gone": gone}
    if snap := block.get("view"):
        latest = timeline.snapshot_view(ws, snap["name"], ws.resolve_params(block.get("asked")))
        out["edited"] = latest.get("files") != snap["files"]
        if current:
            snap = latest
        return {**out, "view": None if gone and not current else timeline.render_snapshot(ws, snap)}
    if current:
        return {**out, **ws.query(block["sql"], limit=JSON_MAX, params=block.get("asked"))}
    if gone:
        return {**out, "columns": [], "rows": [], "truncated": False}
    return {**out, **ws.pinned_query(block["sql"], pinned, block["at"], block["params"], key=block["id"], limit=JSON_MAX)}
