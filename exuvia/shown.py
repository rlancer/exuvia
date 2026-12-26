"""What the agent shows in its chat: a table (SQL), or a chart (SQL and a
Vega-Lite spec, as a node's ``chart`` is).

The conversation keeps how a block was made, not its rows: the SQL, the spec,
and the runs whose outputs it read, as a timeline post keeps a view's
(timeline.py). Read again (``GET /api/agent/{session}/shown/{id}``), it gives
the figures the answer was about, says which nodes have a newer output, and
gives the current figures when asked for those.
"""

from __future__ import annotations

import json
import re
import time
import uuid
from typing import TYPE_CHECKING, Any

from .outputs import JSON_MAX

if TYPE_CHECKING:
    from .workspace import Workspace

# The tool, offered in the built-in agent's chat only: an MCP client's answers are drawn by that client.
SHOW_TOOL: dict[str, Any] = {
    "name": "show",
    "description": (
        "Show the user a chart or a table in this chat, drawn from read-only DuckDB SQL over node outputs (as `query_data`). "
        "With `chart`, a Vega-Lite spec without `data`, over the query's columns: a chart; without, a table. Up to "
        f"{JSON_MAX:,} rows, so aggregate in SQL. Changes nothing in the project."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "title": {"type": "string", "description": "what it shows, with units, e.g. `Revenue by month (EUR)`"},
            "sql": {"type": "string"},
            "chart": {"type": "object", "description": "e.g. {\"mark\": \"line\", \"encoding\": {...}}; no data, size or colours of its own"},
            "params": {"type": "object", "description": "run parameters"},
        },
        "required": ["title", "sql"],
        "additionalProperties": False,
    },
}

# What the built-in agent is told beside the tool.
SHOW_NOTE = """

## Showing figures in the chat
- When the answer is figures, show them with `show`: a chart for a trend, a comparison or a distribution, a table for rows to read or look up. Then say in a sentence or two what they mean; don't write the same rows out again as a Markdown table. One figure needs only a sentence.
- The chat is narrow (about 350px): few series, few columns, short names (`as` in SQL); horizontal bars for long labels, `"title": null` on an axis whose labels say what they are. The chart's `title` is the tool's `title`: leave it out of the spec.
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
    block = {
        "id": uuid.uuid4().hex[:12],
        "title": args["title"],
        "sql": sql,
        "chart": chart,
        "asked": args.get("params") or None,  # the parameters given, for the current figures
        "params": params,  # and all of them as they were
        "runs": {n: r["id"] for n, r in runs.items()},
        "at": time.time(),
    }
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


def find(events: list[dict[str, Any]], block_id: str) -> dict[str, Any] | None:
    """The block ``block_id`` of a conversation's saved events."""
    for ev in events:
        shown = ev.get("shown") if ev.get("type") == "tool_result" else None
        if isinstance(shown, dict) and shown.get("id") == block_id:
            return shown
    return None


def read(ws: "Workspace", block: dict[str, Any], current: bool = False) -> dict[str, Any]:
    """A block's rows (``columns``, ``rows``, ``truncated``), from the runs it
    was shown from or, with ``current``, from the outputs there are now.
    ``changed``: the nodes it reads whose output is another one since.
    ``gone``: the nodes whose output it was drawn from is not kept any more;
    then there are no rows, but the current ones can be asked for."""
    now = _runs(ws, list(block["runs"]), ws.resolve_params(block.get("asked")))
    pinned: dict[str, dict[str, Any]] = {}
    for n, run_id in block["runs"].items():
        run = ws.store.run(run_id) if n in ws.graph.nodes else None
        if run is not None and run.get("status") == "success" and run.get("expired_at") is None:
            run.pop("log", None)
            pinned[n] = run
    gone = [n for n in block["runs"] if n not in pinned]
    changed = [n for n in block["runs"] if n in gone or not _same(pinned[n], now.get(n))]
    out: dict[str, Any] = {"changed": changed, "gone": gone}
    if current:
        return {**out, **ws.query(block["sql"], limit=JSON_MAX, params=block.get("asked"))}
    if gone:
        return {**out, "columns": [], "rows": [], "truncated": False}
    return {**out, **ws.pinned_query(block["sql"], pinned, block["at"], block["params"], key=block["id"], limit=JSON_MAX)}
