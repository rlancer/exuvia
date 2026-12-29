"""HTTP helpers the workbench's API (server.py, routes_*.py) and the hub's data API
(dataapi.py) share: request parsing for run parameters and partition
ranges, the two ways a data answer goes out (FastJSON, an Arrow stream),
which file of the built UI a path names (static_file), and how the built
UI's files go out (UIAssets: cached for good and gzipped)."""

from __future__ import annotations

import functools
import gzip
import hashlib
import json
import os
import threading
from collections import OrderedDict
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import anyio
from fastapi import HTTPException
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.datastructures import Headers
from starlette.types import Scope

from . import __version__
from .arrowstream import MEDIA_TYPE as ARROW_STREAM, ArrowStream
from .geojson import MEDIA_TYPE as GEOJSON_MEDIA_TYPE
from .outputs import encode_json
from .workspace import Workspace


# A stored output's file, by its extension: ``<artifact_id>.parquet`` and so on.
ARTIFACT_KINDS = {"parquet": "table", "json": "json", "zip": "multi"}
ARTIFACT_EXTENSIONS = {kind: ext for ext, kind in ARTIFACT_KINDS.items()}
ARTIFACT_MEDIA_TYPES = {"table": "application/vnd.apache.parquet", "json": "application/json", "multi": "application/zip"}

# In-memory cache for view data, query, and package answers (MiB; 0 disables).
VIEW_CACHE_MB = float(os.environ.get("EXUVIA_VIEW_CACHE_MB") or 64)
VIEW_CACHE_MAX_BYTES = 4 * 2**20


def weak_etag(*parts: Any) -> str:
    """A weak ETag over ``parts`` (includes exuvia's version so format changes bust caches)."""
    raw = json.dumps([__version__, *parts], default=str, sort_keys=True, separators=(",", ":"))
    return f'W/"{hashlib.blake2b(raw.encode(), digest_size=16).hexdigest()}"'


def etag_matches(if_none_match: str | None, tag: str | None) -> bool:
    """Whether an ``If-None-Match`` header matches ``tag`` (weak comparison)."""
    if not if_none_match or not tag:
        return False
    if if_none_match.strip() == "*":
        return True
    bare = tag.removeprefix("W/")
    return any(t.strip().removeprefix("W/") == bare for t in if_none_match.split(","))


class _Flight:
    def __init__(self) -> None:
        self.done = threading.Event()
        self.answer: tuple[bytes, str, str | None] | None = None


class ResponseCache:
    """Bounded LRU cache of encoded HTTP responses with in-flight request
    coalescing. Keys must be content-addressed (include view hash, artifact id
    or outputs fingerprint) so entries never go stale."""

    def __init__(self, budget: int, max_entry: int = VIEW_CACHE_MAX_BYTES) -> None:
        self.budget = max(0, budget)
        self.max_entry = max(0, max_entry)
        self._lock = threading.Lock()
        self._entries: OrderedDict[tuple[Any, ...], tuple[bytes, str, str | None]] = OrderedDict()
        self._flights: dict[tuple[Any, ...], _Flight] = {}
        self.bytes = 0
        self.hits = self.misses = self.coalesced = self.stored = self.evictions = self.skipped = 0

    def get(self, key: tuple[Any, ...]) -> tuple[bytes, str, str | None] | None:
        if self.budget <= 0:
            return None
        with self._lock:
            hit = self._entries.get(key)
            if hit is not None:
                self._entries.move_to_end(key)
                self.hits += 1
                return hit
        return None

    def put(self, key: tuple[Any, ...], body: bytes, media_type: str, tag: str | None) -> None:
        size = len(body)
        if self.budget <= 0 or size > min(self.max_entry, self.budget):
            with self._lock:
                self.skipped += 1
            return
        with self._lock:
            if key in self._entries:
                self._drop(key)
            self._entries[key] = (body, media_type, tag)
            self.bytes += size
            self.stored += 1
            while self.bytes > self.budget:
                old = next(iter(self._entries))
                self._drop(old)
                self.evictions += 1

    def _drop(self, key: tuple[Any, ...]) -> None:
        body = self._entries.pop(key)[0]
        self.bytes -= len(body)

    def flight(self, key: tuple[Any, ...]) -> tuple[_Flight, bool]:
        """Return ``(flight, is_leader)``. Followers wait for the leader's result."""
        with self._lock:
            f = self._flights.get(key)
            if f is not None:
                self.coalesced += 1
                return f, False
            self.misses += 1
            f = self._flights[key] = _Flight()
            return f, True

    def land(self, key: tuple[Any, ...], f: _Flight, answer: tuple[bytes, str, str | None] | None) -> None:
        with self._lock:
            if self._flights.get(key) is f:
                del self._flights[key]
        f.answer = answer
        f.done.set()

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self.bytes = 0

    def stats(self) -> dict[str, int]:
        with self._lock:
            return {
                "entries": len(self._entries),
                "bytes": self.bytes,
                "budget": self.budget,
                "hits": self.hits,
                "misses": self.misses,
                "coalesced": self.coalesced,
                "stored": self.stored,
                "evictions": self.evictions,
                "skipped": self.skipped,
            }


def read_stream_bounded(stream: Any, limit: int) -> tuple[bytes | None, Iterator[bytes] | None]:
    """Read ``stream`` up to ``limit`` bytes. If it finishes within ``limit``,
    return ``(body, None)``; if it exceeds ``limit``, return ``(None, rest)``
    where ``rest`` yields every already-read chunk followed by the rest of
    ``stream`` without buffering the whole response."""
    it = iter(stream)
    chunks: list[bytes] = []
    total = 0
    if limit <= 0:
        return None, it
    try:
        for chunk in it:
            chunks.append(chunk)
            total += len(chunk)
            if total > limit:
                def _rest() -> Iterator[bytes]:
                    yield from chunks
                    yield from it
                return None, _rest()
    except BaseException:
        close = getattr(it, "close", None)
        if callable(close):
            close()
        raise
    return b"".join(chunks), None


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
# Versioned / content-addressed assets scoped to an authenticated session.
PRIVATE_IMMUTABLE = "private, max-age=31536000, immutable"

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
    Populates ``ETag`` / ``Last-Modified`` and answers ``304 Not Modified``
    when ``If-None-Match`` matches, so direct ``FileResponse`` routes (such as
    ``/api/view-runtime/runtime.js``) do not re-send unchanged files.
    Anything else (a 304, a range request, a font) is returned as it was."""
    if not isinstance(response, FileResponse) or response.status_code != 200 or "range" in request_headers:
        return response
    if not (response.media_type or "").startswith(_COMPRESSIBLE):
        return response
    st = response.stat_result or await anyio.to_thread.run_sync(os.stat, response.path)
    if "etag" not in response.headers:
        response.set_stat_headers(st)
    response.headers["vary"] = "Accept-Encoding"
    if etag_matches(request_headers.get("if-none-match"), response.headers.get("etag")):
        keep = {k: v for k, v in response.headers.items() if k.lower() in ("cache-control", "etag", "last-modified", "vary")}
        return Response(status_code=304, headers=keep)
    if not _accepts_gzip(request_headers):
        return response
    body = await anyio.to_thread.run_sync(_gzipped, str(response.path), st.st_mtime_ns, st.st_size)
    headers = {k: v for k, v in response.headers.items() if k.lower() not in ("content-length", "accept-ranges")}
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
        if response.status_code == 200 and isinstance(response, FileResponse) and path.lower().endswith((".js", ".mjs")):
            # Windows' registry often maps .js to application/javascript (or text/plain);
            # RFC 9239 standardizes text/javascript for ES modules (#947).
            response.media_type = "text/javascript"
            response.headers["content-type"] = "text/javascript; charset=utf-8"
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
