"""HTTP helpers the workbench's API (server.py, routes_*.py) and the hub's data API
(dataapi.py) share: request parsing for run parameters and partition
ranges, the two ways a data answer goes out (FastJSON, an Arrow stream),
which file of the built UI a path names (static_file), and how the built
UI's files go out (UIAssets: cached for good and gzipped)."""

from __future__ import annotations

import functools
import gzip
import json
import os
from pathlib import Path
from typing import Any

import anyio
from fastapi import HTTPException
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.datastructures import Headers
from starlette.types import Scope

from .arrowstream import MEDIA_TYPE as ARROW_STREAM, ArrowStream
from .geojson import MEDIA_TYPE as GEOJSON_MEDIA_TYPE
from .outputs import encode_json
from .workspace import Workspace


# A stored output's file, by its extension: ``<artifact_id>.parquet`` and so on.
ARTIFACT_KINDS = {"parquet": "table", "json": "json", "zip": "multi"}
ARTIFACT_EXTENSIONS = {kind: ext for ext, kind in ARTIFACT_KINDS.items()}
ARTIFACT_MEDIA_TYPES = {"table": "application/vnd.apache.parquet", "json": "application/json", "multi": "application/zip"}


class FastJSON(JSONResponse):
    """JSON written straight from an answer, skipping FastAPI's
    ``jsonable_encoder``, which walks every value again and took over half
    of a large answer's time. Its rows can be ``raw``, as DuckDB fetched
    them: ``outputs.encode_json`` writes them in native code, the same JSON
    as ``outputs.jsonable`` and a plain JSONResponse."""

    media_type = "application/json"

    def render(self, content: Any) -> bytes:
        return encode_json(content)


def static_file(root: Path, path: str) -> Path | None:
    """The file of the built UI a request path names, or None: the app's own
    page then answers, as for any address the UI routes itself. Only a file
    under ``root``: a path that climbs out of it (``..``, however it is
    written) names nothing. The route that serves these answers without a
    token, so it must never reach a file outside the UI's folder."""
    if not path:
        return None
    base = root.resolve()
    f = (base / path).resolve()
    return f if f.is_relative_to(base) and f.is_file() else None


# The UI's page and its unhashed scripts: kept, but asked about again before each use.
NO_CACHE = {"Cache-Control": "no-cache"}

# What is worth gzipping among the built UI's files: text. Fonts (woff2) and
# images are compressed already.
_COMPRESSIBLE = ("text/", "application/javascript", "application/json", "image/svg+xml", "font/ttf", "application/x-font-ttf")


@functools.lru_cache(maxsize=256)
def _gzipped(path: str, mtime_ns: int, size: int) -> bytes:
    """A file's gzip, once per version of it (``mtime_ns`` and ``size`` key the cache)."""
    return gzip.compress(Path(path).read_bytes(), compresslevel=6, mtime=0)


def _accepts_gzip(headers: Headers) -> bool:
    return any(part.split(";")[0].strip() in ("gzip", "*") for part in headers.get("accept-encoding", "").split(","))


async def gzip_file(response: Response, request_headers: Headers) -> Response:
    """``response``, a 200 FileResponse of a text file, gzipped when the
    browser takes gzip (the UI's main script is 3 MB, about 1 MB gzipped).
    Anything else (a 304, a range request, a font) is returned as it was."""
    if not isinstance(response, FileResponse) or response.status_code != 200 or "range" in request_headers:
        return response
    if not (response.media_type or "").startswith(_COMPRESSIBLE):
        return response
    response.headers["vary"] = "Accept-Encoding"
    if not _accepts_gzip(request_headers):
        return response
    st = response.stat_result or await anyio.to_thread.run_sync(os.stat, response.path)
    body = await anyio.to_thread.run_sync(_gzipped, str(response.path), st.st_mtime_ns, st.st_size)
    headers = {k: v for k, v in response.headers.items() if k not in ("content-length", "accept-ranges")}
    headers["content-encoding"] = "gzip"
    return Response(body, media_type=response.media_type, headers=headers)


class UIAssets(StaticFiles):
    """The built UI's ``/assets``: every file is named by a hash of its
    content (Vite), so a browser may keep it for a year without asking
    again; text goes out gzipped. A deploy writes new names, and the page
    (served ``no-cache``) names the new files."""

    async def get_response(self, path: str, scope: Scope) -> Response:
        response = await super().get_response(path, scope)
        if response.status_code in (200, 304):
            response.headers["cache-control"] = "public, max-age=31536000, immutable"
        return await gzip_file(response, Headers(scope=scope))


def arrow_response(stream: ArrowStream, headers: dict[str, str] | None = None) -> StreamingResponse:
    """An Arrow stream. The workbench's are never stored (``no-store``):
    ``headers`` replaces that (the data API sends its ETag and caching)."""
    return StreamingResponse(stream, media_type=ARROW_STREAM, headers=headers or {"Cache-Control": "no-store"})


def geojson_response(stream: Any, headers: dict[str, str] | None = None) -> StreamingResponse:
    """A streaming RFC 7946 GeoJSON ``FeatureCollection`` response."""
    return StreamingResponse(stream, media_type=GEOJSON_MEDIA_TYPE, headers=headers or {"Cache-Control": "no-store"})


def query_params(raw: str | None) -> dict[str, Any] | None:
    """GET routes take run parameters as a JSON object in ``?params=``."""
    if not raw:
        return None
    try:
        value = json.loads(raw)
    except json.JSONDecodeError as e:
        raise HTTPException(400, "`params` must be a JSON object") from e
    if not isinstance(value, dict):
        raise HTTPException(400, "`params` must be a JSON object")
    return value


def resolve_params(ws: Workspace, params: dict[str, Any] | None) -> dict[str, Any]:
    """The run parameters ``params`` name, with defaults; 400 when they are bad."""
    try:
        return ws.resolve_params(params)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


def partition_range(raw: str | None) -> tuple[str | None, str | None] | None:
    """``?partitions=`` on a partitioned output's data and export routes:
    ``lo..hi`` (either end may be left out) or a single value."""
    if raw is None or raw == "":
        return None
    lo, sep, hi = raw.partition("..")
    return (lo or None, hi or None) if sep else (raw, raw)


def need_partitioned(ws: Workspace, name: str, partitions: Any, run_id: str | None) -> None:
    """``?partitions=`` only means something for a partitioned node: say so
    rather than answer with every row."""
    node = ws.graph.nodes.get(name)
    if partitions is not None and run_id is None and node is not None and not node.partition_by:
        raise HTTPException(400, f"{name} is not partitioned: leave out partitions")
