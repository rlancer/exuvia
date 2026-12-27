"""The project routes that read outputs: a node's data, statistics,
partitions and downloads, the stored artifact files, and SQL over every
output (``/query``, the SQL editors' catalog, a query's download and a
filter written from a prompt). Added to ``project_router`` (server.py) by
``data_routes`` and ``query_routes``; the export helpers here are shared
with the views' routes (routes_views.py)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

from . import llm, rowfilter, sqlcatalog
from .arrowstream import ArrowStream, wants_arrow
from .exports import ExportError, check_format, file_response, file_stem, json_response, slug, table_response
from .geojson import (
    MEDIA_TYPE as GEOJSON_MEDIA_TYPE,
    GeoJSONError,
    GeoJSONStream,
    is_geojson_object,
    wants_geojson,
)
from .http_util import (
    ARTIFACT_KINDS, ARTIFACT_MEDIA_TYPES, FastJSON, arrow_response, geojson_response, need_partitioned,
    partition_range, query_params, resolve_params,
)
from .outputs import json_limit, say_truncated
from .retention import OutputExpiredError
from .routes_base import Ctx, _need
from .workspace import Workspace


def _content_disposition(filename: str) -> str:
    ascii_name = "".join(c if 32 <= ord(c) < 127 and c not in ('"', "\\") else "_" for c in filename) or "file"
    utf8_name = quote(filename, safe="")
    return f'attachment; filename="{ascii_name}"; filename*=UTF-8\'\'{utf8_name}'


class QueryReq(BaseModel):
    sql: str
    limit: int | None = Field(None, ge=0)
    offset: int = Field(0, ge=0)
    params: dict[str, Any] | None = None
    geometry: str | None = None


class FilterReq(BaseModel):
    prompt: str = Field(min_length=1, max_length=rowfilter.PROMPT_MAX)  # the rows wanted, in words
    part: str | None = None  # one output of a node with several
    params: dict[str, Any] | None = None


class QueryExport(BaseModel):
    sql: str
    params: dict[str, Any] | None = None
    format: str = "csv"  # csv | xlsx | parquet | json | geojson
    filename: str | None = None  # without the extension; default "query"
    geometry: str | None = None


class SearchReq(BaseModel):
    q: str = ""
    filters: dict[str, Any] | None = None
    phrase: bool = False
    limit: int = Field(20, ge=1, le=200)
    params: dict[str, Any] | None = None
    run_id: str | None = None
    snippets: bool = True


def _export_format(fmt: str, allow_zip: bool = False) -> str:
    if allow_zip and (fmt or "").lower() == "zip":
        return "zip"
    try:
        return check_format(fmt)
    except ExportError as e:
        raise HTTPException(e.status, str(e)) from e


def _table_export(stream: ArrowStream, fmt: str, stem: str, *, geometry: str | None = None) -> Any:
    try:
        return table_response(stream, fmt, stem, geometry=geometry)
    except ExportError as e:
        raise HTTPException(e.status, str(e)) from e


def _stream_meta(stream: ArrowStream) -> dict[str, Any]:
    """What ``preview_arrow`` put in the stream's metadata (run id, parameters, ...)."""
    raw = (stream.schema.metadata or {}).get(b"exuvia")
    return json.loads(raw) if raw else {}


def _export_output(
    ws: Workspace,
    name: str,
    fmt: str,
    params: dict[str, Any],
    run_id: str | None,
    part: str | None,
    filename: str | None = None,
    partitions: tuple[str | None, str | None] | None = None,
    geometry: str | None = None,
) -> Any:
    """A node's output as a download: a table in ``fmt``; a JSON output as
    .json (or .geojson when it is already a GeoJSON object); a node with
    several outputs as the stored zip of all of them (``fmt`` zip) or, with
    ``part``, one of them like an output of its own. ``partitions`` keeps a
    range of a partitioned output's partitions."""
    fmt = _export_format(fmt, allow_zip=True)
    need_partitioned(ws, name, partitions, run_id)
    try:
        stream = (
            None if fmt == "zip"
            else ws.preview_arrow(name, params=params, run_id=run_id, part=part, partitions=partitions)
        )
    except OutputExpiredError as e:
        raise HTTPException(410, str(e)) from e
    except PermissionError as e:
        raise HTTPException(403, str(e)) from e
    if stream is not None:
        return _table_export(
            stream, fmt, filename or file_stem(name, part, _stream_meta(stream).get("run_params")), geometry=geometry
        )
    try:
        out = ws.preview(name, limit=0, params=params, run_id=run_id, part=part, partitions=partitions)
    except OutputExpiredError as e:
        raise HTTPException(410, str(e)) from e
    except KeyError as e:
        raise HTTPException(404, str(e.args[0])) from e
    except PermissionError as e:
        raise HTTPException(403, str(e)) from e
    kind = out.get("kind")
    if kind == "table" and out.get("partition_by") and fmt != "zip":
        raise HTTPException(404, f"{name}'s output has no rows{' in those partitions' if partitions else ''} yet")
    stem = filename or file_stem(name, part, out.get("run_params"))
    if kind == "json":
        val = out.get("value")
        if fmt == "geojson" and is_geojson_object(val):
            return json_response(val, stem, media_type=GEOJSON_MEDIA_TYPE, ext="geojson")
        if fmt != "json":
            raise HTTPException(400, f"{name}'s output is JSON, not a table: download it as json")
        return json_response(val, stem)
    if kind == "multi":
        run = ws.store.run(out["run_id"]) if out.get("run_id") else None
        try:
            found = ws.artifact_file(name, run["artifact_id"]) if run and run.get("artifact_id") else None
        except OutputExpiredError as e:
            raise HTTPException(410, str(e)) from e
        except PermissionError as e:
            raise HTTPException(403, str(e)) from e
        if fmt == "zip" and found is not None:
            return file_response(found[0], ARTIFACT_MEDIA_TYPES["multi"], f"{slug(stem)}.zip")
        names = ", ".join(p["name"] for p in out.get("parts") or [])
        raise HTTPException(400, f"{name} has several outputs ({names}): pick one with part, or download them all as zip")
    if kind == "table" and fmt == "zip":
        raise HTTPException(400, "zip is for a node with several outputs: pick csv, xlsx, parquet, json or geojson")
    raise HTTPException(404, f"{name} has no output yet for these parameters")


def _deny_link_if_policy_protected(request: Request, ctx: Ctx, node: str | None = None) -> None:
    """Anonymous share links (``method == 'link'``) never receive data protected
    by an active app data policy (or private entitlement/role tables) (#778)."""
    from . import auth

    ident = auth.current()
    if ident is None or ident.method != "link":
        return
    hub = getattr(request.app.state, "hub", None)
    app_access = getattr(hub, "app_access", None)
    if app_access is None:
        return
    pid = ctx.ws.project_id or ctx.ws.project.root.name
    protected = app_access.protected_nodes(pid)
    if not protected:
        return
    if node is None:
        raise HTTPException(
            403,
            "anonymous share links cannot query projects with data-policy-protected outputs; "
            "sign in with an authorized account",
        )
    if node in protected:
        raise HTTPException(
            403,
            f"anonymous share links cannot access policy-protected output {node}; "
            "sign in with an authorized account",
        )


def data_routes(r: APIRouter, get_ctx: Callable[..., Any]) -> Callable[..., Any]:
    """Add the routes that read a node's output to ``r``. Returns the
    ``/nodes/{name}/data`` route's function, which the views' and the
    timeline's data routes answer with."""
    @r.get("/nodes/{name}/data", response_model=None)
    def data(
        request: Request,
        name: str,
        limit: int | None = Query(None, ge=0),
        offset: int = Query(0, ge=0),
        params: str | None = None,
        run_id: str | None = None,
        part: str | None = None,
        partitions: str | None = None,
        format: str | None = None,
        geometry: str | None = None,
        ctx: Ctx = Depends(get_ctx),
    ) -> Any:
        """A node's output. JSON: the first ``limit`` rows (200 unless given,
        5000 at most), with ``limit``, ``truncated`` (more rows follow) and,
        when it is, a ``note`` naming ``/export``, which has every row; a
        ``format`` (csv, xlsx, parquet, json, geojson) answers as ``/export`` does.
        With ``Accept: application/vnd.apache.arrow.stream`` a table output is
        an Arrow stream of every row, or of ``limit`` rows when given; with
        ``Accept: application/geo+json`` a table with geometry or lon/lat
        columns streams as an RFC 7946 GeoJSON FeatureCollection.
        A node with several outputs answers ``kind: multi`` and its
        ``parts``; ``part`` picks one, which is then answered like an output
        of its own. For a partitioned output, ``partitions`` (``lo..hi``,
        either end optional, or one value) keeps those partitions and reads
        only the files that hold them."""
        _deny_link_if_policy_protected(request, ctx, name)
        _need(ctx.ws, name)
        resolved = resolve_params(ctx.ws, query_params(params))
        rng = partition_range(partitions)
        if format is not None:
            # A guess at the whole output (`/data?format=parquet`) gets it, not 200 rows of JSON.
            return _export_output(ctx.ws, name, format, resolved, run_id, part, None, rng, geometry=geometry)
        need_partitioned(ctx.ws, name, rng, run_id)
        accept = request.headers.get("accept")
        if wants_arrow(accept):
            try:
                stream = ctx.ws.preview_arrow(
                    name, limit=limit, offset=offset, params=resolved, run_id=run_id, part=part, partitions=rng
                )
            except OutputExpiredError as e:
                raise HTTPException(410, str(e)) from e
            except PermissionError as e:
                raise HTTPException(403, str(e)) from e
            if stream is not None:
                return arrow_response(stream)
        if wants_geojson(accept):
            try:
                stream = ctx.ws.preview_arrow(
                    name, limit=limit, offset=offset, params=resolved, run_id=run_id, part=part, partitions=rng
                )
            except OutputExpiredError as e:
                raise HTTPException(410, str(e)) from e
            except PermissionError as e:
                raise HTTPException(403, str(e)) from e
            if stream is not None:
                try:
                    return geojson_response(GeoJSONStream(stream, geometry_col=geometry))
                except GeoJSONError as e:
                    raise HTTPException(e.status, str(e)) from e
        rows = json_limit(limit, 200)
        try:
            res = ctx.ws.preview(
                name, limit=rows, offset=offset, params=resolved, run_id=run_id, part=part, partitions=rng, raw=True
            )
        except OutputExpiredError as e:
            raise HTTPException(410, str(e)) from e
        except KeyError as e:
            raise HTTPException(404, str(e.args[0])) from e
        except PermissionError as e:
            raise HTTPException(403, str(e)) from e
        if wants_geojson(accept) and res.get("kind") == "json" and is_geojson_object(res.get("value")):
            return FastJSON(res["value"], media_type=GEOJSON_MEDIA_TYPE)
        return FastJSON(say_truncated(res, limit, rows, offset, _export_route(request.url.path)))

    def _export_route(data_path: str) -> str | None:
        """The download route beside ``data_path``, a node's or a view's
        ``/data`` route, which has every row; None for a timeline post's and
        a view's shown in a chat, which have none."""
        if "/timeline/" in data_path or "/api/agent/" in data_path:
            return None
        export = data_path[: -len("/data")] if data_path.endswith("/data") else data_path
        return f"GET {export}/export?format=parquet"

    @r.get("/nodes/{name}/stats")
    def node_stats(
        request: Request,
        name: str,
        params: str | None = None,
        run_id: str | None = None,
        part: str | None = None,
        ctx: Ctx = Depends(get_ctx),
    ) -> dict[str, Any]:
        """A table output's overview, from its Parquet footers alone (no row
        is read): ``rows``, ``files``, ``row_groups``, ``bytes`` on disk,
        ``uncompressed_bytes``, ``compression``, ``created_by``, and
        ``columns``, each with its ``type``, ``nulls``, ``min``, ``max`` and
        ``bytes``. A figure the writer did not record is null. ``part`` picks
        one output of a node with several. 404 when it is not a table."""
        _deny_link_if_policy_protected(request, ctx, name)
        _need(ctx.ws, name)
        try:
            out = ctx.ws.table_stats(name, resolve_params(ctx.ws, query_params(params)), run_id, part)
        except OutputExpiredError as e:
            raise HTTPException(410, str(e)) from e
        except PermissionError as e:
            raise HTTPException(403, str(e)) from e
        if out is None:
            raise HTTPException(404, f"{name} has no table output{f' {part!r}' if part else ''} for these parameters")
        return out

    @r.post("/nodes/{name}/search", response_model=None)
    def search_node(
        name: str,
        body: SearchReq,
        request: Request,
        ctx: Ctx = Depends(get_ctx),
    ) -> Any:
        """Search a node's table output using its declared ``search=...`` index."""
        from .artifacts import ArtifactStoreError
        from .search_index import SearchConfigError

        _deny_link_if_policy_protected(request, ctx, name)
        _need(ctx.ws, name)
        resolved = resolve_params(ctx.ws, body.params)
        try:
            out = ctx.ws.search(
                name,
                body.q,
                filters=body.filters,
                phrase=body.phrase,
                limit=body.limit,
                params=resolved,
                run_id=body.run_id,
                snippets=body.snippets,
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
        return FastJSON(out)

    @r.get("/nodes/{name}/partitions")
    def partitions_of(
        request: Request,
        name: str, params: str | None = None, run_id: str | None = None, ctx: Ctx = Depends(get_ctx)
    ) -> dict[str, Any]:
        """A partitioned output's manifest: ``partitions`` (each value with
        the digest of its rows and its row count) and ``files``, the Parquet
        chunks that hold them, each readable at
        ``/artifacts/{name}/{artifact_id}.parquet``. ``artifact_id`` is the
        output's id, which changes only when its data does. 404 for an
        output that isn't partitioned."""
        _deny_link_if_policy_protected(request, ctx, name)
        _need(ctx.ws, name)
        try:
            out = ctx.ws.partitions_of(name, resolve_params(ctx.ws, query_params(params)), run_id)
        except OutputExpiredError as e:
            raise HTTPException(410, str(e)) from e
        except PermissionError as e:
            raise HTTPException(403, str(e)) from e
        if out is None:
            raise HTTPException(404, f"{name} has no partitioned output for these parameters")
        return out

    @r.get("/nodes/{name}/export", response_model=None)
    def export_node(
        request: Request,
        name: str,
        format: str = "csv",
        params: str | None = None,
        run_id: str | None = None,
        part: str | None = None,
        filename: str | None = None,
        partitions: str | None = None,
        geometry: str | None = None,
        ctx: Ctx = Depends(get_ctx),
    ) -> Any:
        """A node's whole output as a file to save: ``format`` csv, xlsx,
        parquet, json or geojson for a table (json or geojson for a JSON
        output), or zip for every output of a node with several. ``params``,
        ``run_id`` and ``part`` pick the output as for ``GET /nodes/{name}/data``.
        ``filename`` (no extension) names the download; the default is the
        node's name and the run's parameter values. Excel takes at most one
        sheet's 1,048,575 rows: a bigger table is a 413."""
        _deny_link_if_policy_protected(request, ctx, name)
        _need(ctx.ws, name)
        return _export_output(
            ctx.ws, name, format, resolve_params(ctx.ws, query_params(params)), run_id, part, filename,
            partition_range(partitions), geometry=geometry,
        )

    # HEAD as a route of its own: FastAPI names a route of two methods after
    # one picked from a set, so its operation id changed from start to start.
    @r.head("/artifacts/{node}/{filename}", response_model=None)
    @r.get("/artifacts/{node}/{filename}", response_model=None)
    def artifact(request: Request, node: str, filename: str, ctx: Ctx = Depends(get_ctx)) -> FileResponse:
        """The stored file of one output, ``<artifact_id>.parquet``,
        ``<artifact_id>.json`` or ``<artifact_id>.zip`` (several outputs),
        or one chunk of a partitioned output (``GET /nodes/{node}/partitions``
        lists them), byte for byte. An artifact id names its
        content, so the answer never changes and can be cached for good;
        ``Range`` requests are honoured, which lets a client read part of a
        Parquet file."""
        _deny_link_if_policy_protected(request, ctx, node)
        artifact_id, _, ext = filename.rpartition(".")
        kind = ARTIFACT_KINDS.get(ext)
        try:
            found = ctx.ws.artifact_file(node, artifact_id) if kind and artifact_id else None
        except OutputExpiredError as e:
            raise HTTPException(410, str(e)) from e
        except PermissionError as e:
            raise HTTPException(403, str(e)) from e
        if found is None or found[1] != kind:
            raise HTTPException(404, f"no output {filename} of {node}")
        return FileResponse(
            found[0],
            media_type=ARTIFACT_MEDIA_TYPES[kind],
            headers={"Cache-Control": "private, max-age=31536000, immutable", "ETag": f'"{artifact_id}"'},
        )

    @r.head("/artifacts/{node}/{artifact_id}/{filename}", response_model=None)
    @r.get("/artifacts/{node}/{artifact_id}/{filename}", response_model=None)
    def artifact_part(request: Request, node: str, artifact_id: str, filename: str, ctx: Ctx = Depends(get_ctx)) -> FileResponse:
        """One part of an output with several (``<artifact_id>.zip``), as a
        file of its own: ``<part>.parquet`` or ``<part>.json``. Cached like
        the whole artifact, since the id names the content of every part."""
        _deny_link_if_policy_protected(request, ctx, node)
        part, _, ext = filename.rpartition(".")
        kind = ARTIFACT_KINDS.get(ext)
        try:
            found = ctx.ws.artifact_file(node, artifact_id, part=part) if kind in ("table", "json") and part else None
        except OutputExpiredError as e:
            raise HTTPException(410, str(e)) from e
        except PermissionError as e:
            raise HTTPException(403, str(e)) from e
        if found is None or found[1] != kind:
            raise HTTPException(404, f"no output {artifact_id}/{filename} of {node}")
        return FileResponse(
            found[0],
            media_type=ARTIFACT_MEDIA_TYPES[kind],
            headers={"Cache-Control": "private, max-age=31536000, immutable", "ETag": f'"{artifact_id}/{part}"'},
        )

    # -- versioned source files (#737) ---------------------------------------
    def _resolve_sf(request: Request, ctx: Ctx, file_id: str) -> tuple[dict[str, Any], Path]:
        from .source_files import (
            SourceFileExpiredError,
            SourceFileForbiddenError,
            SourceFileNotFoundError,
            resolve_authorized_file,
        )

        rec_hint = ctx.ws.store.source_file(file_id)
        if rec_hint is not None:
            _deny_link_if_policy_protected(request, ctx, rec_hint.get("node"))
        try:
            return resolve_authorized_file(ctx.ws, file_id)
        except SourceFileExpiredError as e:
            raise HTTPException(410, str(e)) from e
        except SourceFileForbiddenError as e:
            raise HTTPException(403, str(e)) from e
        except SourceFileNotFoundError as e:
            raise HTTPException(404, str(e)) from e

    @r.get("/source-files/{file_id}")
    def source_file_meta(request: Request, file_id: str, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        from .source_files import public_meta

        rec, _ = _resolve_sf(request, ctx, file_id)
        return public_meta(rec)

    @r.get("/source-files/{file_id}/preview")
    def source_file_preview(request: Request, file_id: str, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        from .source_files import extract_preview, public_meta

        rec, local = _resolve_sf(request, ctx, file_id)
        raw = local.read_bytes()
        return {"file": public_meta(rec), "preview": extract_preview(raw, rec["filename"], rec["media_type"])}

    @r.get("/source-files/{file_id}/download", response_model=None)
    def source_file_download(request: Request, file_id: str, ctx: Ctx = Depends(get_ctx)) -> FileResponse:
        rec, local = _resolve_sf(request, ctx, file_id)
        disp = _content_disposition(rec["filename"])
        return FileResponse(
            local,
            media_type=rec["media_type"],
            headers={
                "Content-Disposition": disp,
                "X-Content-Type-Options": "nosniff",
                "Cache-Control": "private, no-cache",
            },
        )

    @r.get("/source-files/{file_id}/attachments/{att_id}/preview")
    def source_file_attachment_preview(request: Request, file_id: str, att_id: str, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        from .source_files import SourceFileNotFoundError, extract_attachment, extract_preview

        rec, local = _resolve_sf(request, ctx, file_id)
        try:
            att_meta, att_bytes = extract_attachment(local.read_bytes(), rec["filename"], rec["media_type"], att_id)
        except SourceFileNotFoundError as e:
            raise HTTPException(404, str(e)) from e
        return {"attachment": att_meta, "preview": extract_preview(att_bytes, att_meta["filename"], att_meta["media_type"])}

    @r.get("/source-files/{file_id}/attachments/{att_id}/download", response_model=None)
    def source_file_attachment_download(request: Request, file_id: str, att_id: str, ctx: Ctx = Depends(get_ctx)) -> Response:
        from .source_files import SourceFileNotFoundError, extract_attachment

        rec, local = _resolve_sf(request, ctx, file_id)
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

    return data


def query_routes(r: APIRouter, get_ctx: Callable[..., Any]) -> None:
    """Add the SQL routes to ``r``."""
    @r.post("/query", response_model=None)
    def query(body: QueryReq, request: Request, ctx: Ctx = Depends(get_ctx)) -> Any:
        """DuckDB SQL over every node's output. JSON: the first ``limit`` rows
        (500 unless given, 5000 at most). With
        ``Accept: application/vnd.apache.arrow.stream``: an Arrow stream of
        every row, or of ``limit`` rows when given. With
        ``Accept: application/geo+json``: an RFC 7946 GeoJSON FeatureCollection
        (auto-detecting a ``GEOMETRY`` column, a GeoJSON text column, or
        ``lon``/``lat`` columns). ``offset`` skips rows first, to read a result
        a page at a time: each page runs the query again, so pages only agree
        when its order is fixed (an ORDER BY that leaves no ties, or none at
        all over one table)."""
        _deny_link_if_policy_protected(request, ctx, None)
        try:
            accept = request.headers.get("accept")
            if wants_arrow(accept):
                return arrow_response(
                    ctx.ws.query_arrow(body.sql, limit=body.limit, params=body.params, offset=body.offset)
                )
            if wants_geojson(accept):
                stream = ctx.ws.query_arrow(body.sql, limit=body.limit, params=body.params, offset=body.offset)
                return geojson_response(GeoJSONStream(stream, geometry_col=body.geometry))
            rows = json_limit(body.limit, 500)
            res = ctx.ws.query(body.sql, limit=rows, params=body.params, offset=body.offset, raw=True)
            return FastJSON(say_truncated(res, body.limit, rows, body.offset, "POST /api/query/export"))
        except PermissionError as e:
            raise HTTPException(403, str(e)) from e
        except GeoJSONError as e:
            raise HTTPException(e.status, str(e)) from e
        except Exception as e:
            raise HTTPException(400, f"{type(e).__name__}: {e}") from e

    @r.get("/sql/tables")
    def sql_tables(request: Request, params: str | None = None, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """The tables ``POST /query`` can read for ``params`` (JSON), with
        their columns: ``{"tables": [{schema, name, columns: [{name,
        type}]}]}``, for the SQL editors to complete."""
        _deny_link_if_policy_protected(request, ctx, None)
        try:
            return {"tables": ctx.ws.sql_tables(query_params(params))}
        except Exception as e:
            raise HTTPException(400, f"{type(e).__name__}: {e}") from e

    @r.get("/sql/dictionary")
    def sql_dictionary(ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """DuckDB's functions (with their signatures and documentation),
        keywords and type names, for the SQL editors to complete. The same
        for every project of this server."""
        return sqlcatalog.dictionary()

    @r.post("/query/export", response_model=None)
    def query_export(request: Request, body: QueryExport, ctx: Ctx = Depends(get_ctx)) -> Any:
        """``POST /query``'s whole result as a file to save, in ``format``
        csv, xlsx, parquet, json or geojson; ``filename`` (no extension) names it."""
        _deny_link_if_policy_protected(request, ctx, None)
        fmt = _export_format(body.format)
        try:
            stream = ctx.ws.query_arrow(body.sql, params=body.params)
        except PermissionError as e:
            raise HTTPException(403, str(e)) from e
        except Exception as e:
            raise HTTPException(400, f"{type(e).__name__}: {e}") from e
        return _table_export(stream, fmt, body.filename or "query", geometry=body.geometry)

    @r.post("/nodes/{name}/filter")
    def filter_from_words(name: str, body: FilterReq, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """The SQL condition that keeps the rows ``prompt`` describes of
        ``name``'s table output (``part`` picks one output of a node with
        several): ``{"where": ...}``, written by the model the agent uses
        (rowfilter.py) and checked against the table, to filter by in
        ``POST /query``. The model is sent the table's columns, its first
        rows and the values of the text columns that have few. 400 with no
        model configured or no such table, 422 when the request is not a
        filter or the model's condition does not run, 502 when the model
        cannot be reached. For editors, as the agent is: it spends the
        model's budget."""
        _need(ctx.ws, name)
        if not ctx.agent.enabled:
            raise HTTPException(400, "No model is configured: set ANTHROPIC_API_KEY or OPENROUTER_API_KEY (or PORTKEY_API_KEY with EXUVIA_MODEL) to filter with a prompt.")
        if not body.prompt.strip():
            raise HTTPException(422, "say which rows to keep")
        try:
            where = rowfilter.condition(ctx.ws, name, body.prompt, body.part, body.params)
        except PermissionError as e:
            raise HTTPException(403, str(e)) from e
        except rowfilter.FilterError as e:
            raise HTTPException(422, str(e)) from e
        except llm.LLMError as e:
            raise HTTPException(502, str(e)) from e
        except Exception as e:
            raise HTTPException(400, f"{type(e).__name__}: {e}") from e
        return {"where": where}
