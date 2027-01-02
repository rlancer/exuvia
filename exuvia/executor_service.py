"""``exuvia executor``: run nodes as a stateless HTTP service.

This is the "container part". It holds no project state: each run ships the
project version (a hash-verified, cached zip), the upstream artifacts it
needs, and gets the artifact back. Point a control plane at it with
``EXUVIA_EXECUTOR_URL``. Protocol: see ``RemoteExecutor`` in ``executor.py``.

Env:
    EXUVIA_EXECUTOR_TOKEN  required bearer token (strongly recommended off-box)
    EXUVIA_EXECUTOR_POOL   the isolated worker pool this is in (isolation.py), if
                           any: it takes only that pool's runs, and needs a token
    EXUVIA_EXECUTOR_DIR    scratch dir for bundles/runs (default: system temp)
    EXUVIA_MAX_PARALLEL    concurrent node runs (default 4)
    EXUVIA_CHUNK_TTL_DAYS  days a cached input chunk is kept unused (default 7)

Security: requests can run arbitrary code (that is the point). Only expose
this to a trusted control plane, and always set a token when it is reachable
over a network.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import io
import json
import os
import re
import shutil
import tempfile
import threading
import time
import zipfile
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse

from . import __version__, envvars, saved_rows
from .envvars import EnvError
from .executor import POOL_HEADER, CappedLog, ExecRequest, ExecResult, LocalExecutor, bundle_hash_of_zip, pack_manifest_bundle
from .project import NODE_NAME, RUN_LIMITS
from .source_files import STORED_NAME, upload_max_bytes

RUN_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
BUNDLE_ID = re.compile(r"^[0-9a-f]{24}$")
CHUNK_ID = re.compile(r"^[0-9a-f]{16}$")
FILE_ID = re.compile(r"^exf_[0-9a-f]{16}$")
RUN_TTL_S = 2 * 3600
FILE_WAIT_S = 600.0  # for a source file to come from the hub


def _limit(spec: dict[str, Any], name: str) -> float | None:
    """A run's ``timeout``, ``memory_mb`` or ``cpu_seconds`` from the control
    plane, or None for this executor's own (EXUVIA_RUN_TIMEOUT, limits.py)."""
    value = spec.get(name)
    unit, least, most = RUN_LIMITS[name]
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not least <= value <= most:
        raise HTTPException(400, f"bad {name}: {unit} from {least} to {most}")
    return float(value)


def create_executor_app() -> FastAPI:
    token = os.environ.get("EXUVIA_EXECUTOR_TOKEN")
    pool = os.environ.get("EXUVIA_EXECUTOR_POOL", "").strip() or None
    if pool and not token:
        raise SystemExit("EXUVIA_EXECUTOR_POOL needs EXUVIA_EXECUTOR_TOKEN: only the hub may use an isolated pool")
    workers = int(os.environ.get("EXUVIA_MAX_PARALLEL", "4"))
    base = Path(os.environ.get("EXUVIA_EXECUTOR_DIR") or Path(tempfile.gettempdir()) / "exuvia-executor")
    bundles, runs, chunks = base / "bundles", base / "runs", base / "chunks"
    for d in (bundles, runs, chunks):
        d.mkdir(parents=True, exist_ok=True)
    chunk_ttl_s = float(os.environ.get("EXUVIA_CHUNK_TTL_DAYS", "7")) * 86400
    last_chunk_sweep = [0.0]
    local = LocalExecutor(base, workers, packages_dir=base / "packages")
    slots = asyncio.Semaphore(workers)
    results: dict[str, dict[str, Any]] = {}
    not_had: dict[tuple[str, str], str] = {}  # (run, source file): why the hub could not send it

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        local.start()
        yield
        local.close()

    app = FastAPI(title="exuvia executor", lifespan=lifespan)

    def auth(request: Request) -> None:
        if token:
            got = request.headers.get("authorization", "")
            if not hmac.compare_digest(got.encode(), f"Bearer {token}".encode()):
                raise HTTPException(401, "bad or missing bearer token")
        if request.headers.get(POOL_HEADER) != pool:
            raise HTTPException(409, f"this executor is in {f'the pool {pool}' if pool else 'no pool'}: not for this run")

    runs_base = runs.resolve()
    chunks_base = chunks.resolve()

    def run_dir(run_id: str) -> Path:
        if not RUN_ID.match(run_id):
            raise HTTPException(400, "bad run id")
        d = (runs_base / run_id).resolve()
        if not d.is_relative_to(runs_base):
            raise HTTPException(400, "bad run id")
        return d

    def sweep() -> None:
        cutoff = time.time() - RUN_TTL_S
        for d in runs.iterdir():
            try:
                stale = d.is_dir() and d.stat().st_mtime < cutoff
            except OSError:
                continue
            if stale:
                shutil.rmtree(d, ignore_errors=True)
                results.pop(d.name, None)
        # Chunks stay while runs use them (each use touches the file); the
        # rest go after EXUVIA_CHUNK_TTL_DAYS, checked at most once an hour.
        now = time.time()
        if now - last_chunk_sweep[0] > 3600:
            last_chunk_sweep[0] = now
            for f in chunks.glob("*.parquet"):
                try:
                    if f.stat().st_mtime < now - chunk_ttl_s:
                        f.unlink()
                except OSError:
                    pass

    def chunk_file(chunk: Any) -> Path:
        if not isinstance(chunk, str) or not CHUNK_ID.match(chunk):
            raise HTTPException(400, "bad chunk id")
        f = (chunks_base / f"{chunk}.parquet").resolve()
        if not f.is_relative_to(chunks_base):
            raise HTTPException(400, "bad chunk id")
        return f

    @app.get("/healthz")
    def healthz() -> dict[str, Any]:
        return {"ok": True, "version": __version__, "workers": workers, "auth": bool(token), "chunks": True, "files_on_ask": True, "pool": pool}

    @app.post("/v1/chunks/missing", dependencies=[Depends(auth)])
    async def missing_chunks(request: Request) -> dict[str, Any]:
        """Which of these chunks (a partitioned output's Parquet files, by
        content hash) this executor doesn't have. The ones it has are
        touched, so they are kept a while longer."""
        body = await request.json()
        ids = body.get("chunks") if isinstance(body, dict) else None
        if not isinstance(ids, list) or len(ids) > 100_000:
            raise HTTPException(400, "chunks must be a list")
        missing = []
        for c in ids:
            f = chunk_file(c)
            try:
                os.utime(f)
            except OSError:
                missing.append(c)
        return {"missing": missing}

    @app.put("/v1/chunks/{chunk}", dependencies=[Depends(auth)])
    async def put_chunk(chunk: str, request: Request) -> dict[str, Any]:
        f = chunk_file(chunk)
        if not f.is_relative_to(chunks_base):
            raise HTTPException(400, "bad chunk id")
        fd, tmp = tempfile.mkstemp(dir=chunks_base, prefix=".incoming-")
        h = hashlib.sha256()
        try:
            with os.fdopen(fd, "wb") as out:
                async for part in request.stream():
                    if part:
                        h.update(part)
                        out.write(part)
            if h.hexdigest()[:16] != chunk:
                os.unlink(tmp)
                raise HTTPException(400, "chunk content does not match its hash")
            if f.exists():
                os.unlink(tmp)
            else:
                os.replace(tmp, f)
        except BaseException:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise
        return {"ok": True}

    @app.head("/v1/bundles/{digest}", dependencies=[Depends(auth)])
    @app.get("/v1/bundles/{digest}", dependencies=[Depends(auth)])
    def has_bundle(digest: str) -> dict[str, Any]:
        if not BUNDLE_ID.match(digest) or not (bundles / digest / ".complete").exists():
            raise HTTPException(404, "unknown bundle")
        return {"ok": True}

    @app.put("/v1/bundles/{digest}", dependencies=[Depends(auth)])
    async def put_bundle(digest: str, request: Request) -> dict[str, Any]:
        if not BUNDLE_ID.match(digest):
            raise HTTPException(400, "bad bundle id")
        blob = await request.body()
        try:
            actual = bundle_hash_of_zip(blob)
        except zipfile.BadZipFile:
            raise HTTPException(400, "bad bundle zip") from None
        if actual != digest:
            raise HTTPException(400, "bundle content does not match its hash")
        target = bundles / digest
        if (target / ".complete").exists():
            return {"ok": True}
        tmp = Path(tempfile.mkdtemp(dir=bundles, prefix=".incoming-"))
        moved = False
        try:
            with zipfile.ZipFile(io.BytesIO(blob)) as z:
                for name in z.namelist():
                    dest = (tmp / name).resolve()
                    if not dest.is_relative_to(tmp.resolve()):
                        raise HTTPException(400, f"unsafe path in bundle: {name}")
                z.extractall(tmp)
            (tmp / ".complete").touch()
            try:
                tmp.rename(target)
                moved = True
            except OSError:  # a concurrent upload of the same bundle won
                pass
        except zipfile.BadZipFile:
            raise HTTPException(400, "bad bundle zip") from None
        finally:
            if not moved:
                shutil.rmtree(tmp, ignore_errors=True)
        return {"ok": True}

    @app.put("/v1/runs/{run_id}/inputs/{dep}", dependencies=[Depends(auth)])
    async def put_input(run_id: str, dep: str, request: Request) -> dict[str, Any]:
        if not NODE_NAME.match(dep):
            raise HTTPException(400, "bad input name")
        d = (run_dir(run_id) / "inputs").resolve()
        if not d.is_relative_to(runs_base):
            raise HTTPException(400, "bad run id")
        target = (d / dep).resolve()
        if not target.is_relative_to(d):
            raise HTTPException(400, "bad input name")
        d.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=d, prefix=".incoming-")
        try:
            with os.fdopen(fd, "wb") as out:
                async for part in request.stream():
                    if part:
                        out.write(part)
            os.replace(tmp, target)
        except BaseException:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise
        return {"ok": True}

    @app.put("/v1/runs/{run_id}/input-files/{file_id}", dependencies=[Depends(auth)])
    async def put_input_file(run_id: str, file_id: str, request: Request) -> dict[str, Any]:
        if not FILE_ID.fullmatch(file_id):
            raise HTTPException(400, "bad input file id")
        d = (run_dir(run_id) / "input_files").resolve()
        if not d.is_relative_to(runs_base):
            raise HTTPException(400, "bad run id")
        target = (d / file_id).resolve()
        if not target.is_relative_to(d):
            raise HTTPException(400, "bad input file id")
        d.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=d, prefix=".incoming-")
        size, limit = 0, upload_max_bytes()
        try:
            with os.fdopen(fd, "wb") as out:
                async for part in request.stream():
                    if part:
                        size += len(part)
                        if size > limit:
                            raise HTTPException(413, f"input file exceeds maximum size ({limit // (1 << 20)} MB)")
                        out.write(part)
            os.replace(tmp, target)
        except BaseException:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise
        return {"ok": True}

    @app.post("/v1/runs/{run_id}/input-files/{file_id}/failed", dependencies=[Depends(auth)])
    async def input_file_failed(run_id: str, file_id: str, request: Request) -> dict[str, Any]:
        """A file the node asked for can't be had: why."""
        if not RUN_ID.fullmatch(run_id):
            raise HTTPException(400, "bad run id")
        body = await request.json()
        if FILE_ID.fullmatch(file_id) and isinstance(body, dict):
            not_had[(run_id, file_id)] = str(body.get("error") or "it is not available")[:300]
        return {"ok": True}

    @app.post("/v1/runs/{run_id}", dependencies=[Depends(auth)])
    async def start_run(run_id: str, request: Request) -> StreamingResponse:
        rd = run_dir(run_id)
        spec = await request.json()
        sweep()
        digest = spec.get("bundle", "")
        root = bundles / digest
        if not BUNDLE_ID.match(digest) or not (root / ".complete").exists():
            raise HTTPException(409, "bundle not uploaded")
        if not NODE_NAME.match(spec.get("node", "")) or spec.get("kind") not in ("python", "sql"):
            raise HTTPException(400, "bad node spec")
        node_path = (root / spec["path"]).resolve()
        if not node_path.is_relative_to(root.resolve()) or not node_path.is_file():
            raise HTTPException(400, "node path not in bundle")
        inputs = {}
        for dep, meta in (spec.get("inputs") or {}).items():
            if not NODE_NAME.match(dep):
                raise HTTPException(400, "bad input name")
            if meta.get("chunks") is not None:  # a partitioned output: its files, cached here by hash
                if not isinstance(meta["chunks"], list):
                    raise HTTPException(400, "bad chunks")
                paths = [chunk_file(c) for c in meta["chunks"]]
                gone = [p.stem for p in paths if not p.is_file()]
                if gone:
                    raise HTTPException(409, f"input {dep} chunks not uploaded: {', '.join(gone[:5])}")
                inputs[dep] = {
                    "path": None,
                    "paths": [str(p) for p in paths],
                    "kind": meta.get("kind"),
                    **({"view": meta["view"]} if "view" in meta else {}),
                    **({"transitive": True} if meta.get("transitive") else {}),
                }
                continue
            f = rd / "inputs" / dep
            if meta.get("has_file") and not f.is_file():
                raise HTTPException(409, f"input {dep} not uploaded")
            inputs[dep] = {
                "path": str(f) if meta.get("has_file") else None,
                "kind": meta.get("kind"),
                **({"view": meta["view"]} if "view" in meta else {}),
                **({"transitive": True} if meta.get("transitive") else {}),
            }
        raw_input_files = spec.get("input_files") or {}
        if not isinstance(raw_input_files, dict):
            raise HTTPException(400, "bad input_files")
        input_files: dict[str, dict[str, Any]] = {}
        input_files_dir = (rd / "input_files").resolve()
        for fid, meta in raw_input_files.items():
            if not isinstance(fid, str) or not FILE_ID.fullmatch(fid) or not isinstance(meta, dict):
                raise HTTPException(400, "bad input file spec")
            f = os.path.realpath(os.path.join(input_files_dir, fid))
            if not f.startswith(f"{input_files_dir}{os.sep}"):
                raise HTTPException(400, "bad input file spec")
            here = os.path.isfile(f)
            if not here and not meta.get("on_ask"):
                raise HTTPException(409, f"input file {fid} not uploaded")
            input_files[fid] = {
                **{k: v for k, v in meta.items() if k not in ("path", "on_ask")},
                "path": f if here else None,
            }
        params = spec.get("params") or {}
        if not isinstance(params, dict) or not all(NODE_NAME.match(str(k)) for k in params):
            raise HTTPException(400, "bad params")
        env = spec.get("env") or {}
        try:
            if not isinstance(env, dict):
                raise EnvError("not an object")
            env = {envvars.check_name(str(k)): envvars.check_value(v) for k, v in env.items()}
        except EnvError as e:
            raise HTTPException(400, f"bad env: {e}") from e
        run_identity = spec.get("run_identity")
        if run_identity is not None and not isinstance(run_identity, dict):
            raise HTTPException(400, "bad run_identity")
        rd.mkdir(parents=True, exist_ok=True)
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[str | None] = asyncio.Queue()

        def sink(text: str) -> None:
            loop.call_soon_threadsafe(queue.put_nowait, json.dumps({"type": "log", "text": text}) + "\n")

        def on_progress(progress: dict[str, Any]) -> None:
            loop.call_soon_threadsafe(queue.put_nowait, json.dumps({"type": "progress", "progress": progress}) + "\n")

        over = threading.Event()

        def fetch_file(fid: str) -> str:
            """Ask the hub, which reads this run's stream, for a file the node opened."""
            f = input_files_dir / fid
            loop.call_soon_threadsafe(queue.put_nowait, json.dumps({"type": "file", "id": fid}) + "\n")
            until = time.monotonic() + FILE_WAIT_S
            while not f.is_file():
                if (why := not_had.pop((run_id, fid), None)) is not None:
                    raise FileNotFoundError(why)
                if over.wait(0.05) or time.monotonic() > until:
                    raise FileNotFoundError(f"source file {fid} did not arrive from the hub")
            return str(f)

        req = ExecRequest(
            run_id=run_id,
            node=spec["node"],
            kind=spec["kind"],
            path=spec["path"],
            root=root,
            out_dir=rd / "out",
            inputs=inputs,
            input_files=input_files,
            fetch_file=fetch_file,
            code=spec.get("code") if isinstance(spec.get("code"), str) else None,
            params=params,
            env=env,
            partition_by=spec.get("partition_by") if isinstance(spec.get("partition_by"), str) else None,
            merge=spec.get("merge") is True,
            partitions=[str(v) for v in spec.get("partitions") or []],
            state=spec.get("state") if isinstance(spec.get("state"), dict) else {},
            run_identity=run_identity,
            timeout=_limit(spec, "timeout"),
            memory_mb=_limit(spec, "memory_mb"),
            cpu_seconds=_limit(spec, "cpu_seconds"),
            on_progress=on_progress,
        )

        # Capped here too, so a runaway node does not stream megabytes to the
        # control plane only for it to drop them.
        log = CappedLog(sink)

        def execute() -> ExecResult:
            try:
                return local.execute(req, log)
            finally:
                over.set()
                log.close()  # on this thread, so the tail is queued before the result

        async def work() -> None:
            async with slots:
                res = await asyncio.to_thread(execute)
            results[run_id] = {"path": res.artifact_path, "out": req.out_dir, "files": res.source_files or [], "saved": res.saved}
            out = {k: v for k, v in res.__dict__.items() if k != "artifact_path"}
            await queue.put(json.dumps({"type": "result", "result": out}) + "\n")
            await queue.put(None)

        task = asyncio.create_task(work())

        async def stream():
            while True:
                item = await queue.get()
                if item is None:
                    break
                yield item
            await task

        return StreamingResponse(stream(), media_type="application/x-ndjson")

    @app.get("/v1/runs/{run_id}/output", dependencies=[Depends(auth)])
    def output(run_id: str) -> FileResponse:
        run_dir(run_id)
        path = (results.get(run_id) or {}).get("path")
        if not path or not Path(path).is_file():
            raise HTTPException(404, "no output for this run")
        from .runner import is_manifest

        if is_manifest(path):
            mpath = Path(path).resolve()
            bundle = mpath.parent / "output.bundle.zip"
            if not bundle.is_file():
                pack_manifest_bundle(mpath, bundle)
            return FileResponse(
                bundle,
                media_type="application/octet-stream",
                headers={"X-Exuvia-Format": "manifest-bundle"},
            )
        return FileResponse(path, media_type="application/octet-stream")

    @app.get("/v1/runs/{run_id}/files/{name}", dependencies=[Depends(auth)])
    def attached(run_id: str, name: str) -> FileResponse:
        """A file the node attached (exuvia.attach_file), by its ``local_name``."""
        run_dir(run_id)
        ran = results.get(run_id) or {"files": []}
        names = [sf.get("local_name") for sf in ran["files"] if isinstance(sf, dict)]
        kept = next((n for n in names if n == name and STORED_NAME.fullmatch(n)), None)
        path = ran["out"] / "files" / kept if kept else None
        if path is None or not path.is_file():
            raise HTTPException(404, "no such file for this run")
        return FileResponse(path, media_type="application/octet-stream")

    @app.get("/v1/runs/{run_id}/saved/{name}", dependencies=[Depends(auth)])
    def saved(run_id: str, name: str) -> FileResponse:
        """Rows the node saved as it ran (exuvia.save), or its state then."""
        ran = results.get(run_id) or {"saved": []}
        kept = next((n for n in ran["saved"] if n == name), None)
        path = ran["out"] / saved_rows.FOLDER / kept if kept else None
        if path is None or not path.is_file():
            raise HTTPException(404, "no such saved rows for this run")
        return FileResponse(path, media_type="application/octet-stream")

    @app.post("/v1/runs/{run_id}/cancel", dependencies=[Depends(auth)])
    def cancel(run_id: str) -> dict[str, Any]:
        run_dir(run_id)
        return {"ok": local.cancel(run_id)}

    @app.delete("/v1/runs/{run_id}", dependencies=[Depends(auth)])
    def delete(run_id: str) -> dict[str, Any]:
        shutil.rmtree(run_dir(run_id), ignore_errors=True)
        results.pop(run_id, None)
        return {"ok": True}

    return app
