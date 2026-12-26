"""The project's timeline: what nodes published with ``exuvia.post``, run by run.

A node calls ``exuvia.post(markdown, view=...)`` while it runs. The runner
hands the posts back with the run's result (``ExecResult.posts``), and the
workspace keeps them only when the run succeeds (``record``), one row per
post in the store's ``posts`` table. So a post belongs to its run: a failed
or cancelled run posts nothing, and a node served from cache, which does not
run, posts nothing new.

A post that names a view keeps a *snapshot* of it: for each node the view
reads, the run whose output was current for the run's parameters when the
run ended, and the content hash of each of the view's files (kept in
``code_blobs`` like every saved version). Opening the post renders the view
from those runs and that code, so it shows what it showed then, however the
outputs and the view change after.

The timeline shows posts newest first. Posts from runs exuvia started on its
own (a schedule, a cascade, a live refresh, a backfill) always show; posts
from runs someone asked for (by hand in the workbench, the agent, ``exuvia
run``, the API) are kept but left out unless asked for, so trying a node out
does not fill the timeline. A cascade goes by the run that set it off
(``as_trigger``): one that follows a run someone asked for posts as that run
did, under its trigger, and is left out with it.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
import uuid
from contextvars import ContextVar
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .workspace import Workspace

# Per run, and per post. Checked in the node (exuvia.post) and again here,
# where what a runner on someone's machine sends is not trusted.
MAX_POSTS = 10
MAX_CHARS = 64 * 1024
# Runs exuvia starts on its own. Posts from any other run (someone asked for
# it) are hidden from the timeline unless asked for.
AUTOMATIC = ("schedule", "cascade", "live", "backfill")
# The trigger of the run a cascade follows, set in the cascade's task by
# Workspace.run (and "push" by Workspace.cascade_from). Unset outside one.
CASCADE_OF: ContextVar[str | None] = ContextVar("exuvia_cascade_of", default=None)
# Runs whose cascade is news like a schedule's: what they set off emails the
# addresses a node names and posts to everyone.
CASCADES_AS_ITS_OWN = ("schedule", "cascade", "cli", "push")
PAGE = 50


def as_trigger(trigger: str) -> str:
    """The trigger a run's emails and posts go by (mail.send_run, record):
    its own, but a cascade that follows a run someone asked for (the
    workbench, the agent, the API), a live refresh or a backfill goes by that
    run's trigger, so trying a node out mails and posts nothing more
    downstream than it does itself. A cascade after a schedule, a push or
    ``exuvia run`` stays a cascade."""
    if trigger != "cascade":
        return trigger
    of = CASCADE_OF.get()
    return of if of and of not in CASCADES_AS_ITS_OWN else trigger


def run_trigger(run: dict[str, Any]) -> str:
    """``as_trigger`` for a run that has ended, outside its task: a
    cascade's goes by the trigger its ``cascade_from`` recorded."""
    trigger = run.get("trigger") or "manual"
    if trigger != "cascade":
        return trigger
    of = (run.get("cascade_from") or {}).get("trigger")
    return of if of and of not in CASCADES_AS_ITS_OWN else trigger


PAGE_MAX = 200

_VIEW_NAME = re.compile(r"^[a-z_][a-z0-9_]*$")


def check_view_name(view: Any) -> str:
    if not isinstance(view, str) or not _VIEW_NAME.match(view):
        raise ValueError(f"exuvia.post: view must be a view's name (snake_case), not {view!r}")
    return view


def clean(raw: Any) -> list[dict[str, Any]]:
    """The posts a run reported, as ``[{markdown, view}]``: at most
    MAX_POSTS, each non-empty text of at most MAX_CHARS with a valid view
    name or none. Anything else is dropped."""
    out: list[dict[str, Any]] = []
    for p in raw if isinstance(raw, list) else []:
        if len(out) >= MAX_POSTS:
            break
        if not isinstance(p, dict):
            continue
        text = p.get("markdown")
        if not isinstance(text, str) or not text.strip():
            continue
        view = p.get("view")
        try:
            view = check_view_name(view) if view is not None else None
        except ValueError:
            view = None
        out.append({"markdown": text[:MAX_CHARS], "view": view})
    return out


def _digest(text: str) -> str:
    # The same hash code revisions record (project._hash), so a pinned
    # file's source is read with Store.code_source.
    from .project import _hash

    return _hash(text)


def snapshot_view(ws: "Workspace", name: str, params: dict[str, Any]) -> dict[str, Any]:
    """View ``name`` as it is now for ``params``: its manifest's title,
    entry and reads, each file's content hash, and for each node it reads
    the run whose output it shows (``run_id``, ``artifact_id``, ``kind``,
    ``parts``, ``state``). ``problem`` says why it can't be shown (no such
    view, a broken manifest)."""
    view = ws.graph.views.get(name)
    if view is None:
        return {"name": name, "problem": f"there is no view named {name}"}
    files: dict[str, str] = {}
    for rel in view.files:
        try:
            text = ws.project.read_view_file(name, rel)
        except (KeyError, OSError, UnicodeDecodeError, ValueError):
            continue
        digest = _digest(text)
        ws.store.keep_blob(digest, text)  # usually there already, as a saved version
        files[rel] = digest
    status = ws.status(params)
    reads = [n for n in view.reads if n in ws.graph.nodes]
    read_keys = {n: ws.node_params(n, params)[1] for n in reads}
    successes = ws.store.last_successes(read_keys.items())
    outputs: dict[str, dict[str, Any]] = {}
    for n in reads:
        ls = successes.get((n, read_keys[n]))
        st = status.get(n) or {}
        out: dict[str, Any] = {
            "run_id": ls["id"] if ls else None,
            "artifact_id": ls["artifact_id"] if ls else None,
            "kind": ls["kind"] if ls else None,
            "state": st.get("state"),
        }
        if ls and ls.get("kind") == "multi":
            from .outputs import output_parts

            out["parts"] = output_parts(ls.get("schema"))
        outputs[n] = out
    return {
        "name": name,
        "title": view.title or name,
        "description": view.description,
        "entry": view.entry,
        "reads": list(view.reads),
        "docs": list(view.docs),
        "actions": list(view.actions),
        "hash": view.hash,
        "files": files,
        "outputs": outputs,
        "params": params,
        "problem": view.parse_error,
    }


def record(ws: "Workspace", run_id: str, raw: Any, params: dict[str, Any]) -> int:
    """Keep what a successful run posted. Never raises: a post that can't
    be kept is noted in the run's log, and the run stays a success."""
    try:
        posts = clean(raw)
        if not posts:
            return 0
        run = ws.store.run(run_id)
        if run is None:
            return 0
        now = time.time()
        snaps: dict[str, dict[str, Any]] = {}
        rows = []
        for seq, p in enumerate(posts):
            view = p["view"]
            if view and view not in snaps:
                snaps[view] = snapshot_view(ws, view, params)
            rows.append({
                "id": uuid.uuid4().hex[:12],
                "run_id": run_id,
                "node": run["node"],
                "seq": seq,
                "trigger": as_trigger(run["trigger"]),
                "params": run.get("params") or {},
                "params_key": run.get("params_key") or "",
                "started_by": run.get("started_by"),
                # Each its own instant (a microsecond apart, the first newest), so
                # a page that ends inside the run goes on from it (``before``).
                "created_at": now - seq * 1e-6,
                "body": p["markdown"],
                "view": snaps[view] if view else None,
            })
        ws.store.add_posts(rows)
        ws.store.append_log(run_id, f"exuvia: posted {len(rows)} to the timeline\n")
        ws.bus.publish({"type": "timeline", "node": run["node"], "run_id": run_id, "posts": len(rows)})
        return len(rows)
    except Exception as e:  # noqa: BLE001 - the run succeeded; its posts are not the run
        try:
            ws.store.append_log(run_id, f"exuvia: the run's posts were not kept: {type(e).__name__}: {e}\n")
        except Exception:  # noqa: BLE001
            pass
        return 0


def public(row: dict[str, Any]) -> dict[str, Any]:
    """A post as the API and the agent see it. The view snapshot keeps its
    summary (name, title, the runs it shows and their state) but not its
    file hashes: ``view_snapshot`` serves the files."""
    view = row.get("view")
    out = {k: row.get(k) for k in ("id", "run_id", "node", "seq", "trigger", "params", "started_by", "created_at")}
    out["markdown"] = row.get("body")
    out["by_hand"] = row.get("trigger") not in AUTOMATIC
    if view:
        outputs = view.get("outputs") or {}
        out["view"] = {
            "name": view.get("name"),
            "title": view.get("title") or view.get("name"),
            "problem": view.get("problem"),
            "outputs": {n: {"run_id": o.get("run_id"), "state": o.get("state")} for n, o in outputs.items()},
            "not_fresh": sorted(n for n, o in outputs.items() if o.get("state") not in ("fresh", None) or not o.get("run_id")),
        }
    else:
        out["view"] = None
    return out


def listing(
    ws: "Workspace",
    *,
    nodes: list[str] | None = None,
    stage: str | None = None,
    by_hand: bool = False,
    before: float | None = None,
    since: float | None = None,
    limit: int = PAGE,
) -> dict[str, Any]:
    """Posts newest first, ``limit`` at a time (``before``: older than that
    time, for the next page), filtered to ``nodes`` or a ``stage``'s nodes,
    and without posts from runs started by hand unless ``by_hand``.
    ``counts`` says how many posts each node has and how many are hidden
    for having been started by hand, for the filters."""
    if stage is not None:
        st = ws.graph.stages.get(stage)
        if st is None:
            raise KeyError(stage)
        nodes = [*(nodes or []), *st.nodes]
    limit = max(1, min(int(limit), PAGE_MAX))
    rows = ws.store.posts(
        nodes=nodes, triggers=None if by_hand else AUTOMATIC, before=before, since=since, limit=limit + 1
    )
    more = len(rows) > limit
    rows = rows[:limit]
    counts = ws.store.post_counts(AUTOMATIC)
    stage_of = {n: s.name for s in ws.graph.stages.values() for n in s.nodes if n in ws.graph.nodes}
    return {
        "posts": [{**public(r), "stage": stage_of.get(r["node"])} for r in rows],
        "more": more,
        "counts": counts,
    }


def latest_per_node(ws: "Workspace") -> dict[str, dict[str, Any]]:
    """Each node's newest post from a run exuvia started (``AUTOMATIC``):
    when, and how many it has, for the canvas's node cards."""
    return ws.store.latest_posts(AUTOMATIC)


def post(ws: "Workspace", post_id: str) -> dict[str, Any]:
    row = ws.store.post(post_id)
    if row is None:
        raise KeyError(post_id)
    return row


def view_snapshot(ws: "Workspace", post_id: str) -> dict[str, Any]:
    """What the page needs to render a post's view as it was: the view's
    files at their pinned versions (``sources``), and per node it reads the
    pinned run (``outputs``, shaped like a view's ``outputs`` in
    ``GET /project``), and the run's parameters."""
    row = post(ws, post_id)
    snap = row.get("view")
    if not snap:
        raise KeyError(f"post {post_id} has no view")
    return {"post": row["id"], **render_snapshot(ws, snap), "created_at": row.get("created_at")}


def render_snapshot(ws: "Workspace", snap: dict[str, Any]) -> dict[str, Any]:
    """What the page needs to render a view ``snapshot_view`` kept (a post's,
    or one shown in a chat, shown.py): its files and compiled code, the
    outputs it shows and its parameters."""
    if snap.get("problem") and not snap.get("files"):
        raise ValueError(snap["problem"])
    sources = []
    for rel, digest in sorted((snap.get("files") or {}).items()):
        text = ws.store.code_source(digest)
        if text is not None:
            sources.append({"path": rel, "source": text})
    outputs = []
    for n in snap.get("reads") or []:
        o = (snap.get("outputs") or {}).get(n)
        if o is None:
            continue
        entry = {
            "node": n, "state": o.get("state"), "artifact_id": o.get("artifact_id"), "kind": o.get("kind"),
            "run_id": o.get("run_id"),
        }
        if o.get("parts") is not None:
            entry["parts"] = o["parts"]
        outputs.append(entry)
    hashed = hashlib.sha256(json.dumps(snap.get("files") or {}, sort_keys=True).encode()).hexdigest()[:16]
    bundle: dict[str, Any] | None = None
    entry_file = snap.get("entry")
    if entry_file and sources:
        from .npm import NpmError, bare_imports
        from .project import is_asset
        from .view_bundle import bundle_view_sources

        files_map = {s["path"]: s["source"] for s in sources}
        code_map = {p: s for p, s in files_map.items() if not is_asset(p)}
        try:
            pkgs = ws.npm.modules(bare_imports(code_map))
        except NpmError as e:
            pkgs = {"declared": [], "entries": {}, "modules": {}, "errors": {}, "error": str(e)}
        bundle = bundle_view_sources(entry_file, files_map, packages=pkgs, npm=ws.npm)
    return {
        "name": snap.get("name"),
        "title": snap.get("title") or snap.get("name"),
        "description": snap.get("description") or "",
        "entry": entry_file,
        "reads": snap.get("reads") or [],
        "docs": snap.get("docs") or [],
        "actions": snap.get("actions") or [],
        "hash": hashed,
        "outputs": outputs,
        "params": snap.get("params") or {},
        "sources": sources,
        "bundle": bundle,
        "problem": snap.get("problem"),
    }


def pinned_run(ws: "Workspace", post_id: str, node: str) -> str:
    """The run whose output a post's view shows for ``node``. Raises
    KeyError (no such post, or a post without a view) and PermissionError
    (the view does not read ``node``), LookupError (no output then)."""
    row = post(ws, post_id)
    snap = row.get("view") or {}
    if not snap:
        raise KeyError(f"post {post_id} has no view")
    if node not in (snap.get("reads") or []):
        raise PermissionError(f"view {snap.get('name')} does not read {node}")
    run_id = ((snap.get("outputs") or {}).get(node) or {}).get("run_id")
    if not run_id:
        raise LookupError(f"{node} had no output when this was posted")
    return run_id


def pinned_runs(ws: "Workspace", post_id: str) -> tuple[dict[str, dict[str, Any]], float]:
    """Per node a post's view reads, its pinned run (as the store has it),
    and when the post was made: what ``outputs.outputs_db`` reads instead
    of each node's current output, and where its history ends."""
    row = post(ws, post_id)
    snap = row.get("view") or {}
    if not snap:
        raise KeyError(f"post {post_id} has no view")
    runs: dict[str, dict[str, Any]] = {}
    for n in snap.get("reads") or []:
        run_id = ((snap.get("outputs") or {}).get(n) or {}).get("run_id")
        run = ws.store.run(run_id) if run_id else None
        if run is not None and run.get("status") == "success":
            run.pop("log", None)
            runs[n] = run
    return runs, float(row.get("created_at") or 0)
