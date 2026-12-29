"""The project routes of its views and its timeline: a view's manifest and
files, what its frame reports and logs, the scripts it replays, its npm
modules, and the data and SQL it may read (only the nodes in its ``reads``);
then the posts nodes publish (timeline.py) and the views pinned in them.
Added to ``project_router`` (server.py) by ``view_routes`` and
``timeline_routes``."""

from __future__ import annotations

import asyncio
import os
from typing import Any, Callable

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from . import auth, outputs, timeline
from .arrowstream import MEDIA_TYPE as ARROW_STREAM, wants_arrow
from .dataapi import volatile as volatile_sql
from .http_util import (
    PRIVATE_IMMUTABLE,
    VIEW_CACHE_MB,
    FastJSON,
    ResponseCache,
    arrow_response,
    etag_matches,
    need_partitioned,
    partition_range,
    query_params,
    read_stream_bounded,
    resolve_params,
    weak_etag,
)
from .npm import NpmError
from .outputs import json_limit, output_parts, say_truncated
from .routes_base import Ctx, FileWrite
from .routes_data import QueryExport, QueryReq, SearchReq, _export_format, _export_output, _table_export
from .routes_runs import RunAllReq, start_run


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


class ViewRun(BaseModel):
    nodes: list[str] | None = None  # each one the view reads; None: those missing or stale
    params: dict[str, Any] | None = None
    wait: float | None = None


class ViewExternalLinkReq(BaseModel):
    url: str = Field(min_length=1, max_length=4096)
    node: str | None = None
    column: str | None = None
    params: dict[str, Any] | None = None


def _run_cached(
    cache: ResponseCache,
    key: tuple[Any, ...],
    headers: dict[str, str],
    produce: Callable[[], tuple[bytes | None, str, Any]],
) -> Response:
    """Serve ``key`` from ``cache`` with in-flight coalescing.

    ``produce`` returns ``(body_or_none, media_type, fallback_response)``:
    when ``body`` is bytes, it is stored in ``cache`` (within budget) and
    returned as a ``Response``; when ``body`` is ``None``, ``fallback_response``
    (e.g. a streaming response larger than ``cache.max_entry``) is returned
    directly without caching."""
    hit = cache.get(key)
    if hit is not None:
        return Response(hit[0], media_type=hit[1], headers=headers)
    if cache.budget <= 0:
        body, media_type, fallback = produce()
        return Response(body, media_type=media_type, headers=headers) if body is not None else fallback
    flight, leads = cache.flight(key)
    if not leads:
        flight.done.wait(60.0)
        if flight.answer is not None:
            return Response(flight.answer[0], media_type=flight.answer[1], headers=headers)
        body, media_type, fallback = produce()
        return Response(body, media_type=media_type, headers=headers) if body is not None else fallback
    answer: tuple[bytes, str, str | None] | None = None
    try:
        body, media_type, fallback = produce()
        if body is not None:
            tag = headers.get("ETag")
            cache.put(key, body, media_type, tag)
            answer = (body, media_type, tag)
            return Response(body, media_type=media_type, headers=headers)
        return fallback
    finally:
        cache.land(key, flight, answer)


def view_routes(
    r: APIRouter,
    get_ctx: Callable[..., Any],
    data: Callable[..., Any],
    cache: ResponseCache | Callable[[], ResponseCache] | None = None,
) -> None:
    """Add the views' routes to ``r``. ``data`` is the ``/nodes/{name}/data``
    route's function (routes_data.data_routes), which a view's data answers with."""
    default_cache = cache if isinstance(cache, ResponseCache) else ResponseCache(int(VIEW_CACHE_MB * 2**20))
    get_cache: Callable[[], ResponseCache] = cache if callable(cache) else (lambda: default_cache)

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

    @r.get("/views/{name}", response_model=None)
    def view_get(name: str, request: Request, params: str | None = None, ctx: Ctx = Depends(get_ctx)) -> Any:
        """One view: its entry, the parsed manifest and every file's source."""
        _view_call(ctx.ws.project.view_dir, name)
        resolved = resolve_params(ctx.ws, query_params(params))
        info = _view_call(ctx.ws.view_info, name, resolved)
        tag = weak_etag(
            "view", name, info["hash"], info["state"], info["reason"], info["outputs"], info["live"], info["browser"],
        )
        headers = {"ETag": tag, "Cache-Control": "private, no-cache"}
        if etag_matches(request.headers.get("if-none-match"), tag):
            return Response(status_code=304, headers=headers)
        return FastJSON(_view_call(ctx.ws.read_view, name, resolved), headers=headers)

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

    @r.get("/views/{name}/packages", response_model=None)
    async def view_packages(
        name: str,
        request: Request,
        v: str | None = None,
        ctx: Ctx = Depends(get_ctx),
    ) -> Any:
        """The npm modules a view imports (from the project's package.json),
        for the page to post into the view's frame with its files:
        ``entries`` (import -> module id), ``modules`` (module id -> source),
        ``errors`` (import -> why it could not be fetched) and ``declared``."""
        def _run() -> Response:
            _view_call(ctx.ws.project.view_dir, name)
            info = _view_call(ctx.ws.view_info, name)
            digest = info["hash"]
            tag = weak_etag("view_packages", name, digest)
            cc = PRIVATE_IMMUTABLE if v and v == digest else "private, no-cache"
            headers = {"ETag": tag, "Cache-Control": cc}
            if etag_matches(request.headers.get("if-none-match"), tag):
                return Response(status_code=304, headers=headers)
            key = (id(ctx.ws), "view_packages", name, digest)

            def produce() -> tuple[bytes | None, str, Any]:
                res = _view_call(ctx.ws.view_packages, name)
                resp = FastJSON(res, headers=headers)
                # Don't cache transient CDN fetch errors so a retry can recover.
                if res.get("errors"):
                    return None, "application/json", resp
                return bytes(resp.body), "application/json", resp

            return _run_cached(get_cache(), key, headers, produce)

        try:
            return await asyncio.to_thread(_run)
        except NpmError as e:
            raise HTTPException(400, str(e)) from e

    def _app_scope_for_view(request: Request, name: str) -> dict[str, Any] | None:
        scope = getattr(request.state, "app_reader_scope", None)
        if scope is None:
            return None
        entry = scope.get(name)
        if entry is None:
            raise HTTPException(403, f"you do not have app access to view {name}")
        return entry

    def _resolve_view_policy(
        request: Request,
        name: str,
        ctx: Ctx,
        params: dict[str, Any],
    ) -> tuple[dict[str, Any] | None, Any]:
        """Return ``(app_scope_entry, ResolvedPolicy | None)``.

        - App-scoped readers with a policy attached to ``(project, name)`` get a
          server-evaluated ``ResolvedPolicy`` derived strictly from ``auth.current()``.
        - Anonymous share links (``method == "link"``) and unauthenticated
          requests are refused (403) whenever a data policy is attached to ``name``.
        - Signed-in project members (owner/editor/viewer) keep their project role
          and get ``(None, None)``.
        - Views without a data policy preserve existing behavior untouched.
        """
        from .app_policy import PolicyDeniedError, evaluate_policy

        entry = _app_scope_for_view(request, name)
        pid = ctx.ws.project_id or ctx.ws.project.root.name
        if entry is None:
            hub = getattr(request.app.state, "hub", None)
            app_access = getattr(hub, "app_access", None)
            if app_access is not None and app_access.get_policy(pid, name) is not None:
                ident = auth.current()
                if ident is None or ident.method == "link" or not ident.uid:
                    raise HTTPException(
                        403,
                        "anonymous links cannot access data protected by an app data policy; "
                        "sign in with an authorized account",
                    )
            return None, None
        policy_rec = entry.get("policy")
        if policy_rec is None:
            return entry, None
        try:
            rp = evaluate_policy(
                ctx.ws,
                pid,
                name,
                policy_rec,
                entry["approved_reads"],
                entry["approved_docs"],
                auth.current(),
                entry.get("grant_roles") or frozenset(),
                params,
            )
        except PolicyDeniedError as e:
            raise HTTPException(403, str(e)) from e
        return entry, rp

    @r.get("/views/{name}/bundle", response_model=None)
    async def view_bundle(
        name: str,
        request: Request,
        v: str | None = None,
        ctx: Ctx = Depends(get_ctx),
    ) -> Any:
        """A view compiled in Python with Rolldown (``exuvia/view_bundle.py``):
        ``ok``, ``code`` (CJS), ``css``, ``css_warnings``, ``line_map``,
        ``npm`` (Tier-1 pre-compiled CJS packages) and ``error``."""
        _app_scope_for_view(request, name)

        def _run() -> Response:
            _view_call(ctx.ws.project.view_dir, name)
            info = _view_call(ctx.ws.view_info, name)
            digest = info["hash"]
            tag = weak_etag("view_bundle", name, digest)
            cc = PRIVATE_IMMUTABLE if v and v == digest else "private, no-cache"
            headers = {"ETag": tag, "Cache-Control": cc}
            if etag_matches(request.headers.get("if-none-match"), tag):
                return Response(status_code=304, headers=headers)
            key = (id(ctx.ws), "view_bundle", name, digest)

            def produce() -> tuple[bytes | None, str, Any]:
                res = _view_call(ctx.ws.view_bundle, name)
                transient = res.pop("has_cdn_errors", False)
                resp = FastJSON(res, headers=headers)
                if transient:
                    return None, "application/json", resp
                return bytes(resp.body), "application/json", resp

            return _run_cached(get_cache(), key, headers, produce)

        return await asyncio.to_thread(_run)

    @r.get("/views/{name}/docs/{path:path}")
    def view_doc_get(name: str, path: str, request: Request, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """Read a Markdown document declared in ``view.json``'s ``docs``
        (and approved for app-scoped readers when opening with app-only access)."""
        from .project import doc_name, doc_path

        resolved = resolve_params(ctx.ws, None)
        entry, rp = _resolve_view_policy(request, name, ctx, resolved)
        v = ctx.ws.graph.views.get(name)
        if v is None:
            raise HTTPException(404, f"no view {name}")
        try:
            rel = doc_path(path)
            short = doc_name(rel)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        if short not in v.docs:
            raise HTTPException(403, f"view {name} does not declare document {short} in docs")
        if entry is not None and short not in entry["approved_docs"]:
            raise HTTPException(
                403, f"document {short} of view {name} is not approved for app-scoped readers; ask the project owner to approve it"
            )
        if rp is not None and not rp.allows_doc(short):
            raise HTTPException(
                403, f"document {short} of view {name} is not accessible under this app's data policy"
            )
        try:
            return ctx.ws.read_doc(rel)
        except KeyError as e:
            raise HTTPException(404, f"no document {e.args[0]}") from e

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
        v: str | None = None,
        ctx: Ctx = Depends(get_ctx),
    ) -> Any:
        """``GET /nodes/{node}/data`` for a view: 403 unless the view reads ``node``.
        Answers with an ``ETag`` over the node's content-addressed output (and
        ``304 Not Modified`` on ``If-None-Match``), coalesces concurrent reads
        in memory, and marks the response immutable when ``v`` matches the
        current ``artifact_id`` (or ``private, no-cache`` when governed by a
        per-reader data policy)."""
        from .app_policy import PolicyDeniedError, policy_preview_arrow, policy_preview_json
        from .geojson import MEDIA_TYPE as GEOJSON_MEDIA_TYPE, GeoJSONError, GeoJSONStream, is_geojson_object, wants_geojson
        from .http_util import geojson_response

        resolved = resolve_params(ctx.ws, query_params(params))
        entry, rp = _resolve_view_policy(request, name, ctx, resolved)
        try:
            ctx.ws.view_node(name, node)
        except KeyError as e:
            raise HTTPException(404, f"no view {name}") from e
        except PermissionError as e:
            raise HTTPException(403, str(e)) from e
        if entry is not None and node not in entry["approved_reads"]:
            raise HTTPException(
                403,
                f"output {node} of view {name} is not approved for app-scoped readers; "
                "the project owner must approve new inputs before exposing them",
            )
        rng = partition_range(partitions)
        need_partitioned(ctx.ws, node, rng, None)
        ls = ctx.ws._output_run(node, resolved, None)
        aid = ls.get("artifact_id") if ls else None
        part_ok = True
        if ls and part is not None:
            part_ok = ls.get("kind") == "multi" and any(p["name"] == part for p in output_parts(ls.get("schema")))
        accept = request.headers.get("accept")
        fmt = "arrow" if wants_arrow(accept) else "geojson" if wants_geojson(accept) else "json"

        if rp is not None:
            # Verify access before checking cache or reading any output.
            if part is None and ls and ls.get("kind") == "multi":
                if node not in rp.allowed_nodes():
                    raise HTTPException(403, f"output {node} of view {name} is not accessible under this app's data policy")
            elif rp.rule_for(node, part) is None:
                raise HTTPException(
                    403,
                    f"output {f'{node}.{part}' if part else node} of view {name} is not accessible under this app's data policy",
                )
            rows_limit = json_limit(limit, 200) if fmt == "json" else limit
            tag = weak_etag(
                "view_data_policy", name, node, ls.get("id") if ls else None, aid,
                ls.get("version") if ls else None, part, rng, rows_limit, offset, fmt, rp.fingerprint,
            )
            headers = {"ETag": tag, "Cache-Control": "private, no-cache", "Vary": "Accept, Cookie, Authorization"}
            if etag_matches(request.headers.get("if-none-match"), tag):
                return Response(status_code=304, headers=headers)
            key = (
                id(ctx.ws), "view_data_policy", name, node, ls.get("id") if ls else None, aid,
                ls.get("version") if ls else None, part, rng, rows_limit, offset, fmt, rp.fingerprint,
            )

            def produce_policy() -> tuple[bytes | None, str, Any]:
                try:
                    if fmt == "arrow":
                        stream = policy_preview_arrow(
                            ctx.ws, rp, node, limit=limit, offset=offset, params=resolved, part=part, partitions=rng
                        )
                        if stream is not None:
                            body, rest = read_stream_bounded(stream, get_cache().max_entry)
                            if body is not None:
                                return body, ARROW_STREAM, None
                            return None, ARROW_STREAM, arrow_response(rest, headers)  # type: ignore[arg-type]
                    elif fmt == "geojson":
                        stream = policy_preview_arrow(
                            ctx.ws, rp, node, limit=limit, offset=offset, params=resolved, part=part, partitions=rng
                        )
                        if stream is not None:
                            gstream = GeoJSONStream(stream, geometry_col=None)
                            body, rest = read_stream_bounded(gstream, get_cache().max_entry)
                            if body is not None:
                                return body, GEOJSON_MEDIA_TYPE, None
                            return None, GEOJSON_MEDIA_TYPE, geojson_response(rest, headers)
                    applied = json_limit(limit, 200)
                    res = policy_preview_json(
                        ctx.ws, rp, node, limit=applied, offset=offset, params=resolved, part=part,
                        partitions=rng, raw=True,
                    )
                    if fmt == "geojson" and res.get("kind") == "json" and is_geojson_object(res.get("value")):
                        resp = FastJSON(res["value"], media_type=GEOJSON_MEDIA_TYPE, headers=headers)
                        return bytes(resp.body), GEOJSON_MEDIA_TYPE, resp
                    out_payload = say_truncated(
                        res, limit, applied, offset, f"GET {request.url.path}/export?format=parquet"
                    )
                    resp = FastJSON(out_payload, headers=headers)
                    return bytes(resp.body), "application/json", resp
                except PolicyDeniedError as e:
                    raise HTTPException(403, str(e)) from e
                except KeyError as e:
                    raise HTTPException(404, str(e.args[0])) from e
                except GeoJSONError as e:
                    raise HTTPException(e.status, str(e)) from e

            return _run_cached(get_cache(), key, headers, produce_policy)

        if not ls or not aid or not part_ok:
            return data(
                request, node, limit=limit, offset=offset, params=params, run_id=None, part=part,
                partitions=partitions, ctx=ctx,
            )
        tag = weak_etag("view_data", name, node, ls.get("id"), aid, ls.get("version"), part, rng, limit, offset, fmt)
        cc = PRIVATE_IMMUTABLE if v and v == aid else "private, no-cache"
        headers = {"ETag": tag, "Cache-Control": cc, "Vary": "Accept"}
        if etag_matches(request.headers.get("if-none-match"), tag):
            return Response(status_code=304, headers=headers)
        key = (id(ctx.ws), "view_data", node, ls.get("id"), aid, ls.get("version"), part, rng, limit, offset, fmt)

        def produce() -> tuple[bytes | None, str, Any]:
            if fmt == "arrow":
                try:
                    stream = ctx.ws.preview_arrow(
                        node, limit=limit, offset=offset, params=resolved, run_id=None, part=part, partitions=rng
                    )
                except PermissionError as e:
                    raise HTTPException(403, str(e)) from e
                if stream is not None:
                    body, rest = read_stream_bounded(stream, get_cache().max_entry)
                    if body is not None:
                        return body, ARROW_STREAM, None
                    return None, ARROW_STREAM, arrow_response(rest, headers)  # type: ignore[arg-type]
            elif fmt == "geojson":
                try:
                    stream = ctx.ws.preview_arrow(
                        node, limit=limit, offset=offset, params=resolved, run_id=None, part=part, partitions=rng
                    )
                except PermissionError as e:
                    raise HTTPException(403, str(e)) from e
                if stream is not None:
                    try:
                        gstream = GeoJSONStream(stream, geometry_col=None)
                        body, rest = read_stream_bounded(gstream, get_cache().max_entry)
                    except GeoJSONError as e:
                        raise HTTPException(e.status, str(e)) from e
                    if body is not None:
                        return body, GEOJSON_MEDIA_TYPE, None
                    return None, GEOJSON_MEDIA_TYPE, geojson_response(rest, headers)
            resp = data(
                request, node, limit=limit, offset=offset, params=params, run_id=None, part=part,
                partitions=partitions, ctx=ctx,
            )
            if isinstance(resp, Response):
                for hk, hv in headers.items():
                    resp.headers[hk] = hv
                return bytes(resp.body), resp.media_type or "application/json", resp
            return None, "application/json", resp

        return _run_cached(get_cache(), key, headers, produce)

    def _run_view_query(
        name: str,
        sql: str,
        limit: int | None,
        params: dict[str, Any] | None,
        geometry: str | None,
        v: str | None,
        request: Request,
        ctx: Ctx,
    ) -> Any:
        from .app_policy import PolicyDeniedError, policy_query_arrow, policy_query_json
        from .geojson import MEDIA_TYPE as GEOJSON_MEDIA_TYPE, GeoJSONError, GeoJSONStream, wants_geojson
        from .http_util import geojson_response

        resolved = resolve_params(ctx.ws, params)
        entry, rp = _resolve_view_policy(request, name, ctx, resolved)
        try:
            reads = ctx.ws._view_reads(name)
        except KeyError as e:
            raise HTTPException(404, f"no view {name}") from e
        include_history = True
        if entry is not None:
            reads = [n for n in reads if n in entry["approved_reads"]]
            include_history = False
        if rp is not None:
            if not rp.outputs:
                raise HTTPException(403, f"you do not have access to any outputs in view {name} under its data policy")
            reads = [n for n in reads if n in rp.allowed_nodes()]
            include_history = False
        accept = request.headers.get("accept")
        fmt = "arrow" if wants_arrow(accept) else "geojson" if wants_geojson(accept) else "json"
        rows = limit if fmt in ("arrow", "geojson") else json_limit(limit, 500)
        cacheable = not volatile_sql(sql)

        def execute(headers: dict[str, str] | None) -> tuple[bytes | None, str, Any]:
            try:
                if fmt == "arrow":
                    stream = (
                        policy_query_arrow(ctx.ws, rp, sql, limit=limit, params=resolved)
                        if rp is not None
                        else ctx.ws.view_query_arrow(
                            name, sql, limit=limit, params=resolved,
                            only_reads=reads, include_history=include_history,
                        )
                    )
                    if headers is None:
                        return None, ARROW_STREAM, arrow_response(stream)
                    body, rest = read_stream_bounded(stream, get_cache().max_entry)
                    if body is not None:
                        return body, ARROW_STREAM, None
                    return None, ARROW_STREAM, arrow_response(rest, headers)  # type: ignore[arg-type]
                if fmt == "geojson":
                    stream = (
                        policy_query_arrow(ctx.ws, rp, sql, limit=limit, params=resolved)
                        if rp is not None
                        else ctx.ws.view_query_arrow(
                            name, sql, limit=limit, params=resolved,
                            only_reads=reads, include_history=include_history,
                        )
                    )
                    gstream = GeoJSONStream(stream, geometry_col=geometry)
                    if headers is None:
                        return None, GEOJSON_MEDIA_TYPE, geojson_response(gstream)
                    body, rest = read_stream_bounded(gstream, get_cache().max_entry)
                    if body is not None:
                        return body, GEOJSON_MEDIA_TYPE, None
                    return None, GEOJSON_MEDIA_TYPE, geojson_response(rest, headers)
                raw_out = (
                    policy_query_json(ctx.ws, rp, sql, limit=rows or 0, params=resolved)
                    if rp is not None
                    else ctx.ws.view_query(
                        name, sql, limit=rows or 0, params=resolved,
                        only_reads=reads, include_history=include_history,
                    )
                )
                out = say_truncated(
                    raw_out,
                    limit, rows or 0, 0,
                    f"POST /api/views/{name}/query/export",
                )
                resp = FastJSON(
                    out,
                    headers=headers or {
                        "Cache-Control": "no-store",
                        "Vary": "Accept, Cookie, Authorization" if rp is not None else "Accept",
                    },
                )
                return bytes(resp.body), "application/json", resp
            except PolicyDeniedError as e:
                raise HTTPException(403, str(e)) from e
            except KeyError as e:
                raise HTTPException(404, f"no view {name}") from e
            except GeoJSONError as e:
                raise HTTPException(e.status, str(e)) from e
            except Exception as e:
                raise HTTPException(400, f"{type(e).__name__}: {e}") from e

        if not cacheable:
            body, media_type, fallback = execute(None)
            return fallback if fallback is not None else Response(
                body,
                media_type=media_type,
                headers={
                    "Cache-Control": "no-store",
                    "Vary": "Accept, Cookie, Authorization" if rp is not None else "Accept",
                },
            )
        fp = outputs.outputs_fingerprint(ctx.ws, resolved, only=reads, include_history=include_history)
        policy_fp = rp.fingerprint if rp is not None else None
        tag = weak_etag("view_query", name, fp, sql, rows, fmt, geometry, include_history, tuple(reads), policy_fp)
        if rp is not None:
            cc = "private, no-cache"
            vary = "Accept, Cookie, Authorization"
        else:
            public_cache = os.environ.get("EXUVIA_PUBLIC_VIEW_CACHE", "").lower() in ("1", "true", "yes") and auth.current() is None
            if v and v == fp:
                cc = "public, max-age=31536000, immutable" if public_cache else PRIVATE_IMMUTABLE
            else:
                cc = "public, no-cache" if public_cache else "private, no-cache"
            vary = "Accept"
        headers = {"ETag": tag, "Cache-Control": cc, "Vary": vary}
        if etag_matches(request.headers.get("if-none-match"), tag):
            return Response(status_code=304, headers=headers)
        key = (id(ctx.ws), "view_query", name, fp, sql, rows, fmt, geometry, include_history, tuple(reads), policy_fp)
        return _run_cached(get_cache(), key, headers, lambda: execute(headers))

    @r.post("/views/{name}/query", response_model=None)
    def view_query(name: str, body: QueryReq, request: Request, ctx: Ctx = Depends(get_ctx)) -> Any:
        """``POST /query`` for a view: the SQL sees only the nodes in the
        view's ``reads`` (plus their ``__runs`` history), and the connection
        cannot open any other file, the network or an extension."""
        return _run_view_query(name, body.sql, body.limit, body.params, body.geometry, None, request, ctx)

    @r.get("/views/{name}/query", response_model=None)
    def view_query_get(
        name: str,
        request: Request,
        sql: str = Query(...),
        limit: int | None = Query(None, ge=0),
        params: str | None = None,
        geometry: str | None = None,
        v: str | None = None,
        ctx: Ctx = Depends(get_ctx),
    ) -> Any:
        """``POST /views/{name}/query`` as a GET, so browsers and caches can
        revalidate with ``If-None-Match`` (304 without running DuckDB)."""
        return _run_view_query(name, sql, limit, query_params(params), geometry, v, request, ctx)

    @r.post("/views/{name}/search/{node}", response_model=None)
    def view_search(
        name: str,
        node: str,
        body: SearchReq,
        request: Request,
        ctx: Ctx = Depends(get_ctx),
    ) -> Any:
        """``POST /nodes/{node}/search`` for a view: 403 unless the view reads ``node``,
        with full server-enforced per-reader data policy pre-filtering."""
        from .app_policy import PolicyDeniedError, policy_search_scope
        from .artifacts import ArtifactStoreError
        from .retention import OutputExpiredError
        from .search_index import SearchConfigError

        resolved = resolve_params(ctx.ws, body.params)
        entry, rp = _resolve_view_policy(request, name, ctx, resolved)
        try:
            ctx.ws.view_node(name, node)
        except KeyError as e:
            raise HTTPException(404, f"no view {name}") from e
        except PermissionError as e:
            raise HTTPException(403, str(e)) from e
        if entry is not None and node not in entry["approved_reads"]:
            raise HTTPException(
                403,
                f"output {node} of view {name} is not approved for app-scoped readers; "
                "the project owner must approve new inputs before exposing them",
            )
        if (entry is not None or rp is not None) and body.run_id is not None:
            raise HTTPException(403, "historical run_id search is disabled for app-scoped readers")

        pinned_run_id: str | None = body.run_id if (entry is None and rp is None) else None
        allowed_doc_ids: set[int] | None = None
        allowed_columns: set[str] | None = None
        if rp is not None:
            try:
                pinned_run_id, allowed_doc_ids, allowed_columns = policy_search_scope(
                    ctx.ws, rp, node, resolved, return_run_id=True
                )
            except PolicyDeniedError as e:
                raise HTTPException(403, str(e)) from e

        try:
            out = ctx.ws.search(
                node,
                body.q,
                filters=body.filters,
                phrase=body.phrase,
                limit=body.limit,
                params=resolved,
                run_id=pinned_run_id,
                snippets=body.snippets,
                allowed_doc_ids=allowed_doc_ids,
                allowed_columns=allowed_columns,
            )
        except OutputExpiredError as e:
            raise HTTPException(410, str(e)) from e
        except PermissionError as e:
            raise HTTPException(403, str(e)) from e
        except KeyError as e:
            raise HTTPException(404, str(e.args[0])) from e
        except SearchConfigError as e:
            raise HTTPException(400, str(e)) from e
        except ArtifactStoreError as e:
            raise HTTPException(502, str(e)) from e
        headers = {
            "Cache-Control": "no-store",
            "Vary": "Cookie, Authorization" if rp is not None else "Accept",
        }
        return FastJSON(out, headers=headers)

    @r.post("/views/{name}/refresh")
    async def view_refresh(name: str, body: ViewRefresh, request: Request, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """Re-run the live nodes a view depends on (``live=True`` or
        ``-- live: true``), for one parameter set; the page calls this when
        it opens the view. Returns at once with ``live`` (the view's live
        nodes), ``started`` and ``skipped`` (node -> why: already running,
        or refreshed within its ``live`` seconds). The view keeps showing
        the stored outputs; the runs' events replace them as they land.
        Anyone who can open the view may call it: a live node's author
        asked for it to run when the view is looked at."""
        params = resolve_params(ctx.ws, body.params)
        _resolve_view_policy(request, name, ctx, params)
        try:
            res = ctx.ws.refresh_view(name, params)
        except KeyError as e:
            raise HTTPException(404, f"no view {name}") from e
        # One turn of the loop starts the runs, which registers them, so a
        # project read after this answer already shows them queued.
        await asyncio.sleep(0)
        return res

    @r.post("/views/{name}/run")
    async def view_run(name: str, body: ViewRun, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """Bring ``nodes``, each one the view reads (default: all of them),
        up to date for one parameter set, with what they depend on that is
        out of date; what is fresh does not run again. Answers as ``POST
        /api/run`` does. Only for a view that offers it (``run`` in its
        ``actions``). This is the run a project's viewers may start, where
        its owner lets them (sharing.py)."""
        view = ctx.ws.graph.views.get(name)
        if view is None:
            raise HTTPException(404, f"no view {name}")
        if "run" not in view.actions:
            raise HTTPException(403, f"view {name} offers no runs: its view.json does not list run in actions")
        nodes = list(dict.fromkeys(view.reads if body.nodes is None else body.nodes))
        if other := [n for n in nodes if n not in view.reads]:
            raise HTTPException(403, f"view {name} does not read {', '.join(other)}")
        return await start_run(ctx.ws, RunAllReq(targets=nodes, params=body.params, wait=body.wait))

    @r.get("/views/{name}/data/{node}/export", response_model=None)
    def view_data_export(
        request: Request,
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
        from .app_policy import PolicyDeniedError, policy_preview_arrow, policy_preview_json
        from .exports import file_response, file_stem, json_response, slug
        from .geojson import MEDIA_TYPE as GEOJSON_MEDIA_TYPE, is_geojson_object
        from .http_util import ARTIFACT_MEDIA_TYPES
        from .routes_data import _stream_meta

        resolved = resolve_params(ctx.ws, query_params(params))
        entry, rp = _resolve_view_policy(request, name, ctx, resolved)
        try:
            ctx.ws.view_node(name, node)
        except KeyError as e:
            raise HTTPException(404, f"no view {name}") from e
        except PermissionError as e:
            raise HTTPException(403, str(e)) from e
        if entry is not None and node not in entry["approved_reads"]:
            raise HTTPException(
                403,
                f"output {node} of view {name} is not approved for app-scoped readers; "
                "the project owner must approve new inputs before exposing them",
            )
        rng = partition_range(partitions)
        if rp is not None:
            fmt = _export_format(format, allow_zip=True)
            need_partitioned(ctx.ws, node, rng, None)
            if fmt == "zip":
                ls = ctx.ws._output_run(node, resolved, None)
                if not ls or ls.get("kind") != "multi" or not rp.allows_zip_multi(node, output_parts(ls.get("schema"))):
                    raise HTTPException(
                        403,
                        "zip export is not supported for policy-restricted outputs; export an authorized table part instead",
                    )
                found = ctx.ws.artifact_file(node, ls["artifact_id"]) if ls.get("artifact_id") else None
                if found is None:
                    raise HTTPException(404, f"{node} has no output yet for these parameters")
                stem = filename or file_stem(node, part, ls.get("params"))
                return file_response(found[0], ARTIFACT_MEDIA_TYPES["multi"], f"{slug(stem)}.zip")
            try:
                stream = policy_preview_arrow(ctx.ws, rp, node, params=resolved, part=part, partitions=rng)
            except PolicyDeniedError as e:
                raise HTTPException(403, str(e)) from e
            if stream is not None:
                return _table_export(
                    stream, fmt, filename or file_stem(node, part, _stream_meta(stream).get("run_params")),
                    geometry=geometry,
                )
            try:
                out = policy_preview_json(ctx.ws, rp, node, limit=0, params=resolved, part=part, partitions=rng)
            except PolicyDeniedError as e:
                raise HTTPException(403, str(e)) from e
            except KeyError as e:
                raise HTTPException(404, str(e.args[0])) from e
            kind = out.get("kind")
            stem = filename or file_stem(node, part, out.get("run_params"))
            if kind == "json":
                val = out.get("value")
                if fmt == "geojson" and is_geojson_object(val):
                    return json_response(val, stem, media_type=GEOJSON_MEDIA_TYPE, ext="geojson")
                if fmt != "json":
                    raise HTTPException(400, f"{node}'s output is JSON, not a table: download it as json")
                return json_response(val, stem)
            if kind == "multi":
                names = ", ".join(p["name"] for p in out.get("parts") or [])
                raise HTTPException(400, f"{node} has several outputs ({names}): pick an authorized one with part")
            raise HTTPException(404, f"{node} has no output yet for these parameters")

        return _export_output(
            ctx.ws, node, format, resolved, None, part, filename, rng, geometry=geometry
        )

    @r.post("/views/{name}/query/export", response_model=None)
    def view_query_export(name: str, body: QueryExport, request: Request, ctx: Ctx = Depends(get_ctx)) -> Any:
        """``POST /query/export`` for a view: the SQL sees only the view's ``reads``."""
        from .app_policy import PolicyDeniedError, policy_query_arrow

        resolved = resolve_params(ctx.ws, body.params)
        entry, rp = _resolve_view_policy(request, name, ctx, resolved)
        fmt = _export_format(body.format)
        try:
            reads = ctx.ws._view_reads(name)
        except KeyError as e:
            raise HTTPException(404, f"no view {name}") from e
        include_history = True
        if entry is not None:
            reads = [n for n in reads if n in entry["approved_reads"]]
            include_history = False
        if rp is not None and not rp.outputs:
            raise HTTPException(403, f"you do not have access to any outputs in view {name} under its data policy")
        try:
            stream = (
                policy_query_arrow(ctx.ws, rp, body.sql, params=resolved)
                if rp is not None
                else ctx.ws.view_query_arrow(
                    name, body.sql, params=resolved, only_reads=reads, include_history=include_history
                )
            )
        except PolicyDeniedError as e:
            raise HTTPException(403, str(e)) from e
        except KeyError as e:
            raise HTTPException(404, f"no view {name}") from e
        except Exception as e:
            raise HTTPException(400, f"{type(e).__name__}: {e}") from e
        return _table_export(stream, fmt, body.filename or f"{name}-query", geometry=body.geometry)

    @r.post("/views/{name}/external-link")
    def view_external_link(
        name: str,
        body: ViewExternalLinkReq,
        request: Request,
        ctx: Ctx = Depends(get_ctx),
    ) -> dict[str, Any]:
        """Verify an external HTTPS citation requested by a view (#738).
        Checks hub policy, project owner allowlist, and (when ``node`` is
        given, required by default) verifies that the exact URL appears in a
        current output the view is permitted to read."""
        from .external_links import check_external_link

        resolved = resolve_params(ctx.ws, body.params)
        entry, rp = _resolve_view_policy(request, name, ctx, resolved)
        v = ctx.ws.graph.views.get(name)
        if v is None:
            raise HTTPException(404, f"no view {name}")
        if "openExternal" not in v.actions:
            raise HTTPException(
                403,
                f"view {name} has not declared 'openExternal' in its view.json actions",
            )
        approved = entry["approved_reads"] if entry is not None else None
        res = check_external_link(
            ctx.ws,
            name,
            body.url,
            node=body.node,
            column=body.column,
            params=resolved,
            approved_reads=approved,
            resolved_policy=rp,
        )
        if not res["allowed"]:
            status = 400 if res["host"] is None else 403
            raise HTTPException(status, res["reason"] or "external link denied")
        return res

    # -- view-scoped versioned source files (#737) ---------------------------
    def _resolve_view_sf(request: Request, view_name: str, file_id: str, ctx: Ctx) -> tuple[dict[str, Any], Any]:
        from .source_files import (
            SourceFileExpiredError,
            SourceFileForbiddenError,
            SourceFileNotFoundError,
            resolve_authorized_file,
        )

        # Resolve policy using the source file's run parameters when available.
        sf_rec = ctx.ws.store.source_file(file_id)
        sf_run = ctx.ws.store.run(sf_rec["run_id"]) if sf_rec else None
        sf_params = resolve_params(ctx.ws, (sf_run.get("params") or {}) if sf_run else None)
        entry, rp = _resolve_view_policy(request, view_name, ctx, sf_params)
        approved = entry["approved_reads"] if entry is not None else None
        try:
            return resolve_authorized_file(
                ctx.ws, file_id, view=view_name, approved_reads=approved, resolved_policy=rp
            )
        except SourceFileExpiredError as e:
            raise HTTPException(410, str(e)) from e
        except SourceFileForbiddenError as e:
            raise HTTPException(403, str(e)) from e
        except SourceFileNotFoundError as e:
            raise HTTPException(404, str(e)) from e

    @r.get("/views/{name}/source-files/{file_id}")
    def view_source_file_meta(name: str, file_id: str, request: Request, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        from .source_files import public_meta

        rec, _ = _resolve_view_sf(request, name, file_id, ctx)
        return public_meta(rec)

    @r.get("/views/{name}/source-files/{file_id}/preview")
    def view_source_file_preview(name: str, file_id: str, request: Request, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        from .source_files import extract_preview, public_meta

        rec, local = _resolve_view_sf(request, name, file_id, ctx)
        raw = local.read_bytes()
        return {"file": public_meta(rec), "preview": extract_preview(raw, rec["filename"], rec["media_type"])}

    @r.get("/views/{name}/source-files/{file_id}/download", response_model=None)
    def view_source_file_download(name: str, file_id: str, request: Request, ctx: Ctx = Depends(get_ctx)) -> Response:
        from fastapi.responses import FileResponse
        from .routes_data import _content_disposition

        rec, local = _resolve_view_sf(request, name, file_id, ctx)
        return FileResponse(
            local,
            media_type=rec["media_type"],
            headers={
                "Content-Disposition": _content_disposition(rec["filename"]),
                "X-Content-Type-Options": "nosniff",
                "Cache-Control": "private, no-cache",
            },
        )

    @r.get("/views/{name}/source-files/{file_id}/attachments/{att_id}/preview")
    def view_source_file_attachment_preview(
        name: str, file_id: str, att_id: str, request: Request, ctx: Ctx = Depends(get_ctx)
    ) -> dict[str, Any]:
        from .source_files import SourceFileNotFoundError, extract_attachment, extract_preview

        rec, local = _resolve_view_sf(request, name, file_id, ctx)
        try:
            att_meta, att_bytes = extract_attachment(local.read_bytes(), rec["filename"], rec["media_type"], att_id)
        except SourceFileNotFoundError as e:
            raise HTTPException(404, str(e)) from e
        return {"attachment": att_meta, "preview": extract_preview(att_bytes, att_meta["filename"], att_meta["media_type"])}

    @r.get("/views/{name}/source-files/{file_id}/attachments/{att_id}/download", response_model=None)
    def view_source_file_attachment_download(
        name: str, file_id: str, att_id: str, request: Request, ctx: Ctx = Depends(get_ctx)
    ) -> Response:
        from .routes_data import _content_disposition
        from .source_files import SourceFileNotFoundError, extract_attachment

        rec, local = _resolve_view_sf(request, name, file_id, ctx)
        try:
            att_meta, att_bytes = extract_attachment(local.read_bytes(), rec["filename"], rec["media_type"], att_id)
        except SourceFileNotFoundError as e:
            raise HTTPException(404, str(e)) from e
        return Response(
            att_bytes,
            media_type=att_meta["media_type"],
            headers={
                "Content-Disposition": _content_disposition(att_meta["filename"]),
                "X-Content-Type-Options": "nosniff",
                "Cache-Control": "private, no-cache",
            },
        )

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
        from .routes_data import _deny_link_if_policy_protected

        _deny_link_if_policy_protected(request, ctx, None)
        _post_call(timeline.pinned_runs, ctx.ws, post_id)
        try:
            if wants_arrow(request.headers.get("accept")):
                return arrow_response(ctx.ws.post_query_arrow(post_id, body.sql, limit=body.limit))
            rows = json_limit(body.limit, 500)
            return say_truncated(ctx.ws.post_query(post_id, body.sql, limit=rows), body.limit, rows, 0, None)
        except Exception as e:
            raise HTTPException(400, f"{type(e).__name__}: {e}") from e
