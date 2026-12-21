"""The project routes of its views and its timeline: a view's manifest and
files, what its frame reports and logs, the scripts it replays, its npm
modules, and the data and SQL it may read (only the nodes in its ``reads``);
then the posts nodes publish (timeline.py) and the views pinned in them.
Added to ``project_router`` (server.py) by ``view_routes`` and
``timeline_routes``."""

from __future__ import annotations

import asyncio
from typing import Any, Callable

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from . import timeline
from .arrowstream import wants_arrow
from .http_util import arrow_response, partition_range, query_params, resolve_params
from .npm import NpmError
from .outputs import json_limit, say_truncated
from .routes_base import Ctx, FileWrite
from .routes_data import QueryExport, QueryReq, _export_format, _export_output, _table_export


class ViewRestore(BaseModel):
    path: str  # relative to the view folder, e.g. App.tsx
    hash: str


class ViewReport(BaseModel):
    hash: str = Field(max_length=128)  # the version rendered: the view's `hash`
    phase: str  # rendered, compile or runtime
    error: str | None = Field(None, max_length=20000)
    file: str | None = Field(None, max_length=512)
    line: int | None = Field(None, ge=1)


class ViewLogEntry(BaseModel):
    level: str  # debug, log, info, warn or error
    text: str = Field("", max_length=20000)
    file: str | None = Field(None, max_length=512)
    line: int | None = Field(None, ge=1)
    ms: float | None = None  # since the frame loaded
    phase: str | None = None  # compile or runtime: an error thrown, not logged


class ViewLog(BaseModel):
    hash: str = Field(max_length=128)  # the version rendered: the view's `hash`
    render: str = Field(min_length=1, max_length=64)  # the frame: an id the page makes up
    entries: list[ViewLogEntry] = Field(max_length=200)


class ViewTaskResult(BaseModel):
    error: str | None = Field(None, max_length=20000)
    steps: list[dict[str, Any]] | None = Field(None, max_length=100)
    requests: list[dict[str, Any]] | None = Field(None, max_length=400)
    console: list[ViewLogEntry] = Field(default_factory=list, max_length=600)
    dark: bool = False


class ViewRefresh(BaseModel):
    params: dict[str, Any] | None = None


def view_routes(r: APIRouter, get_ctx: Callable[..., Any], data: Callable[..., Any]) -> None:
    """Add the views' routes to ``r``. ``data`` is the ``/nodes/{name}/data``
    route's function (routes_data.data_routes), which a view's data answers with."""
    # -- views (views/<name>/: a manifest + UI source files) -----------------------
    def _view_call(fn: Callable[..., Any], *args: Any) -> Any:
        """Bad names and paths are 400, a view or file that is not there 404."""
        try:
            return fn(*args)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        except KeyError as e:
            raise HTTPException(404, f"not found: {e.args[0]}") from e

    @r.get("/views")
    def views_list(params: str | None = None, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """Every view with its state for one parameter set (the same entries
        as ``views`` in ``GET /project``)."""
        return {"views": ctx.ws.views(resolve_params(ctx.ws, query_params(params)))}

    @r.get("/views/{name}")
    def view_get(name: str, params: str | None = None, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """One view: its entry, the parsed manifest and every file's source."""
        return _view_call(ctx.ws.read_view, name, resolve_params(ctx.ws, query_params(params)))

    @r.put("/views/{name}")
    def view_put(name: str, body: dict[str, Any] = Body(...), ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """Create a view or replace its manifest (``view.json``)."""
        return _view_call(ctx.ws.write_view_manifest, name, body)

    @r.delete("/views/{name}")
    def view_delete(name: str, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        return _view_call(ctx.ws.delete_view, name)

    @r.get("/views/{name}/files/{path:path}")
    def view_file_get(name: str, path: str, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        return {"view": name, "path": path, "source": _view_call(ctx.ws.project.read_view_file, name, path)}

    @r.put("/views/{name}/files/{path:path}")
    def view_file_put(name: str, path: str, body: FileWrite, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        return _view_call(ctx.ws.write_view_file, name, path, body.source)

    @r.delete("/views/{name}/files/{path:path}")
    def view_file_delete(name: str, path: str, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        return _view_call(ctx.ws.delete_view_file, name, path)

    @r.post("/views/{name}/restore")
    def view_restore(name: str, body: ViewRestore, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """Make a saved version (``{path, hash}``) of one of the view's files
        current again; brings back a deleted file or view."""
        return _view_call(ctx.ws.restore_view_file, name, body.path, body.hash)

    @r.post("/views/{name}/report")
    def view_report(name: str, body: ViewReport, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """What the page saw rendering a view's frame: ``{hash, phase, error,
        file}``, ``phase`` being ``rendered``, ``compile`` or ``runtime``. A
        view's code runs only in the browser: this is how its errors reach
        the server, and ``browser`` in the view's entry (what the agent's
        view tools read)."""
        _view_call(ctx.ws.report_view, name, body.hash, body.phase, body.error, body.file, body.line)
        return {"ok": True}

    @r.post("/views/{name}/log")
    def view_log_add(name: str, body: ViewLog, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """What a view's frame wrote to its console, and the errors it threw,
        in order: ``{hash, render, entries: [{level, text, file, line, ms,
        phase}]}``, sent a batch at a time by the page that rendered it."""
        _view_call(ctx.ws.log_view, name, body.hash, body.render, [e.model_dump() for e in body.entries])
        return {"ok": True}

    @r.post("/views/{name}/tasks/{task_id}/claim")
    def view_task_claim(name: str, task_id: str, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """Take a script the server wants replayed in the view (a ``view_task``
        event named it): ``{id, view, steps, width, height, dark}`` for the
        first page to ask, 409 for the others, 404 once nobody waits for it."""
        try:
            return ctx.ws.claim_view_task(name, task_id)
        except ValueError as e:
            raise HTTPException(409, str(e)) from e
        except KeyError as e:
            raise HTTPException(404, f"not found: {e.args[0]}") from e

    @r.post("/views/{name}/tasks/{task_id}/result")
    def view_task_result(name: str, task_id: str, body: ViewTaskResult, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """What the page that claimed a script made of it: ``{steps,
        requests}`` or ``{error}``, with ``console`` and ``dark``."""
        _view_call(ctx.ws.finish_view_task, name, task_id, body.model_dump())
        return {"ok": True}

    @r.get("/views/{name}/log")
    def view_log_get(name: str, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """The console of the view's current version, from the frame heard
        from last: what the agent's ``read_view_log`` reads."""
        return _view_call(ctx.ws.view_log, name)

    @r.get("/views/{name}/packages")
    async def view_packages(name: str, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """The npm modules a view imports (from the project's package.json),
        for the page to post into the view's frame with its files:
        ``entries`` (import -> module id), ``modules`` (module id -> source),
        ``errors`` (import -> why it could not be fetched) and ``declared``."""
        try:
            return await asyncio.to_thread(_view_call, ctx.ws.view_packages, name)
        except NpmError as e:
            raise HTTPException(400, str(e)) from e

    # What a view's iframe may read: only the nodes in its manifest's `reads`.
    @r.get("/views/{name}/data/{node}", response_model=None)
    def view_data(
        request: Request,
        name: str,
        node: str,
        limit: int | None = Query(None, ge=0),
        offset: int = Query(0, ge=0),
        params: str | None = None,
        part: str | None = None,
        partitions: str | None = None,
        ctx: Ctx = Depends(get_ctx),
    ) -> Any:
        """``GET /nodes/{node}/data`` for a view: 403 unless the view reads ``node``."""
        try:
            ctx.ws.view_node(name, node)
        except KeyError as e:
            raise HTTPException(404, f"no view {name}") from e
        except PermissionError as e:
            raise HTTPException(403, str(e)) from e
        return data(
            request, node, limit=limit, offset=offset, params=params, run_id=None, part=part,
            partitions=partitions, ctx=ctx,
        )

    @r.post("/views/{name}/query", response_model=None)
    def view_query(name: str, body: QueryReq, request: Request, ctx: Ctx = Depends(get_ctx)) -> Any:
        """``POST /query`` for a view: the SQL sees only the nodes in the
        view's ``reads`` (plus their ``__runs`` history), and the connection
        cannot open any other file, the network or an extension."""
        from .geojson import GeoJSONError, GeoJSONStream, wants_geojson
        from .http_util import geojson_response

        try:
            accept = request.headers.get("accept")
            if wants_arrow(accept):
                return arrow_response(ctx.ws.view_query_arrow(name, body.sql, limit=body.limit, params=body.params))
            if wants_geojson(accept):
                stream = ctx.ws.view_query_arrow(name, body.sql, limit=body.limit, params=body.params)
                return geojson_response(GeoJSONStream(stream, geometry_col=body.geometry))
            rows = json_limit(body.limit, 500)
            return say_truncated(
                ctx.ws.view_query(name, body.sql, limit=rows, params=body.params), body.limit, rows, 0,
                f"POST /api/views/{name}/query/export",
            )
        except KeyError as e:
            raise HTTPException(404, f"no view {name}") from e
        except GeoJSONError as e:
            raise HTTPException(e.status, str(e)) from e
        except Exception as e:
            raise HTTPException(400, f"{type(e).__name__}: {e}") from e

    @r.post("/views/{name}/refresh")
    async def view_refresh(name: str, body: ViewRefresh, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """Re-run the live nodes a view depends on (``live=True`` or
        ``-- live: true``), for one parameter set; the page calls this when
        it opens the view. Returns at once with ``live`` (the view's live
        nodes), ``started`` and ``skipped`` (node -> why: already running,
        or refreshed within its ``live`` seconds). The view keeps showing
        the stored outputs; the runs' events replace them as they land.
        Anyone who can open the view may call it: a live node's author
        asked for it to run when the view is looked at."""
        params = resolve_params(ctx.ws, body.params)
        try:
            res = ctx.ws.refresh_view(name, params)
        except KeyError as e:
            raise HTTPException(404, f"no view {name}") from e
        # One turn of the loop starts the runs, which registers them, so a
        # project read after this answer already shows them queued.
        await asyncio.sleep(0)
        return res

    @r.get("/views/{name}/data/{node}/export", response_model=None)
    def view_data_export(
        name: str,
        node: str,
        format: str = "csv",
        params: str | None = None,
        part: str | None = None,
        filename: str | None = None,
        partitions: str | None = None,
        geometry: str | None = None,
        ctx: Ctx = Depends(get_ctx),
    ) -> Any:
        """``GET /nodes/{node}/export`` for a view: 403 unless the view reads ``node``."""
        try:
            ctx.ws.view_node(name, node)
        except KeyError as e:
            raise HTTPException(404, f"no view {name}") from e
        except PermissionError as e:
            raise HTTPException(403, str(e)) from e
        resolved = resolve_params(ctx.ws, query_params(params))
        return _export_output(
            ctx.ws, node, format, resolved, None, part, filename, partition_range(partitions), geometry=geometry
        )

    @r.post("/views/{name}/query/export", response_model=None)
    def view_query_export(name: str, body: QueryExport, ctx: Ctx = Depends(get_ctx)) -> Any:
        """``POST /query/export`` for a view: the SQL sees only the view's ``reads``."""
        fmt = _export_format(body.format)
        try:
            stream = ctx.ws.view_query_arrow(name, body.sql, params=body.params)
        except KeyError as e:
            raise HTTPException(404, f"no view {name}") from e
        except Exception as e:
            raise HTTPException(400, f"{type(e).__name__}: {e}") from e
        return _table_export(stream, fmt, body.filename or f"{name}-query", geometry=body.geometry)

def timeline_routes(r: APIRouter, get_ctx: Callable[..., Any], data: Callable[..., Any]) -> None:
    """Add the timeline's routes to ``r``. ``data`` as for ``view_routes``."""
    # -- timeline (timeline.py) -------------------------------------------------
    @r.get("/timeline")
    def timeline_list(
        node: list[str] | None = Query(None),
        stage: str | None = None,
        run: str | None = None,
        by_hand: bool = False,
        before: float | None = None,
        since: float | None = None,
        limit: int = Query(timeline.PAGE, ge=1, le=timeline.PAGE_MAX),
        ctx: Ctx = Depends(get_ctx),
    ) -> dict[str, Any]:
        """What nodes published with ``exuvia.post``, newest first, ``limit``
        at a time (``before``: the ``created_at`` of the last post of the
        page before, while ``more`` is true). ``node`` (repeatable) or
        ``stage`` filters by node; posts from runs someone asked for (any
        trigger but schedule, cascade, live and backfill) are left out
        unless ``by_hand``. ``run``: the
        posts of one run, by hand or not. ``counts`` has each node's number
        of posts and how many are hidden for being by hand."""
        if run is not None:
            rows = ctx.ws.store.posts(run_id=run, limit=timeline.MAX_POSTS)
            return {"posts": [timeline.public(r) for r in rows], "more": False, "counts": None}
        try:
            return timeline.listing(
                ctx.ws, nodes=node, stage=stage, by_hand=by_hand, before=before, since=since, limit=limit
            )
        except KeyError as e:
            raise HTTPException(404, f"no stage named {e.args[0]}") from e

    def _post_call(fn: Callable[..., Any], *args: Any) -> Any:
        try:
            return fn(*args)
        except KeyError as e:
            raise HTTPException(404, f"not found: {e.args[0]}") from e
        except PermissionError as e:
            raise HTTPException(403, str(e)) from e
        except (ValueError, LookupError) as e:
            raise HTTPException(404 if isinstance(e, LookupError) else 400, str(e)) from e

    @r.get("/timeline/{post_id}")
    def timeline_post(post_id: str, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        return timeline.public(_post_call(timeline.post, ctx.ws, post_id))

    @r.get("/timeline/{post_id}/view")
    def timeline_view(post_id: str, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """A post's view as it was posted: its files at their pinned
        versions (``sources``) and, per node it reads, the pinned run
        (``outputs``), for the page to render it with."""
        return _post_call(timeline.view_snapshot, ctx.ws, post_id)

    @r.get("/timeline/{post_id}/data/{node}", response_model=None)
    def timeline_data(
        request: Request,
        post_id: str,
        node: str,
        limit: int | None = Query(None, ge=0),
        offset: int = Query(0, ge=0),
        part: str | None = None,
        partitions: str | None = None,
        ctx: Ctx = Depends(get_ctx),
    ) -> Any:
        """``GET /nodes/{node}/data`` for a post's view, at the run it pinned:
        403 unless the view reads ``node``."""
        run_id = _post_call(timeline.pinned_run, ctx.ws, post_id, node)
        return data(
            request, node, limit=limit, offset=offset, params=None, run_id=run_id, part=part,
            partitions=partitions, ctx=ctx,
        )

    @r.post("/timeline/{post_id}/query", response_model=None)
    def timeline_query(post_id: str, body: QueryReq, request: Request, ctx: Ctx = Depends(get_ctx)) -> Any:
        """``POST /views/{name}/query`` for a post's view: the nodes it
        reads at the runs it pinned, and their ``__runs`` up to the post."""
        _post_call(timeline.pinned_runs, ctx.ws, post_id)
        try:
            if wants_arrow(request.headers.get("accept")):
                return arrow_response(ctx.ws.post_query_arrow(post_id, body.sql, limit=body.limit))
            rows = json_limit(body.limit, 500)
            return say_truncated(ctx.ws.post_query(post_id, body.sql, limit=rows), body.limit, rows, 0, None)
        except Exception as e:
            raise HTTPException(400, f"{type(e).__name__}: {e}") from e
