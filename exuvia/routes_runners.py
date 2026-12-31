"""The HTTP side of runners (runners.py): ``_runner_routes`` adds
``/api/runners``, where a runner on someone's machine (desktop.py, ``exuvia
runner``) claims the runs of runs_on nodes, sends their log and output and
says how each ended. Both app shapes (server.py) install it. Kept apart from
runners.py, which workspace.py and desktop.py import, so that they do not
load FastAPI."""

from __future__ import annotations

import asyncio
import os
import tempfile
import time as _time
from contextlib import suppress
from pathlib import Path
from typing import Any, Callable

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from . import auth
from .pushing import max_bytes
from .runners import Broker, RunnerError
from .source_files import MAX_SOURCE_FILE_BYTES


class RunnerClaim(BaseModel):
    labels: list[str] = Field(min_length=1, max_length=20)
    name: str = Field(min_length=1, max_length=100)
    version: str = ""
    wait: float = 25.0  # seconds to hold the request open for a run
    inputs: bool = False  # whether this runner takes runs with inputs (a runner from before them doesn't say)


class RunnerLog(BaseModel):
    token: str
    text: str = ""
    progress: dict[str, Any] | None = None


class RunnerResult(BaseModel):
    token: str
    result: dict[str, Any]


def _runner_routes(
    app: FastAPI,
    broker: Broker,
    can_take: Callable[[str], bool],
    is_admin: Callable[[], bool],
    can_see: Callable[[str], bool] | None = None,
) -> None:
    """``/api/runners``: runners on people's machines take the runs of
    runs_on nodes (runners.py). ``can_take(project)``: whether the request's
    person may take that project's runs (edit access); ``can_see``: whether
    they may see that it has some waiting."""
    from .project import RUNS_ON

    def owner() -> tuple[str, str | None]:
        ident = auth.current()
        if ident is not None and ident.method == "link":
            raise HTTPException(403, "a share link can't run a runner: sign in with your agent token")
        if ident is None:
            return "operator", None
        return ident.id or "someone", ident.uid

    def runner_key() -> str:
        who, uid = owner()
        return f"{uid or who}|"

    def name_of(request: Request) -> str:
        name = request.headers.get("x-exuvia-runner", "")
        if not name:
            raise HTTPException(400, "say which runner this is: the X-Exuvia-Runner header")
        return name

    def fail(e: RunnerError) -> HTTPException:
        return HTTPException(e.status, str(e))

    @app.post("/api/runners/claim")
    async def runner_claim(body: RunnerClaim) -> dict[str, Any]:
        """Wait up to ``wait`` seconds (at most 30) for a run of a node
        with one of ``labels``, in a project the runner's owner can edit,
        and claim it: ``{"job": {...}}``, or ``{"job": null}`` to ask again."""
        bad = [label for label in body.labels if not RUNS_ON.fullmatch(label)]
        if bad:
            raise HTTPException(400, f"not a runner label: {bad[0]!r}")
        who, uid = owner()
        runner = broker.heard(who, uid, body.name.strip(), sorted(set(body.labels)), body.version[:40], body.inputs)
        deadline = _time.monotonic() + min(max(body.wait, 0.0), 30.0)
        while True:
            job = await asyncio.to_thread(broker.try_claim, runner, can_take)
            if job is not None or _time.monotonic() >= deadline:
                broker.heard(who, uid, runner.name, runner.labels)
                return {"job": job}
            await asyncio.sleep(0.5)

    @app.post("/api/runners/jobs/{job_id}/log")
    async def runner_log(job_id: str, body: RunnerLog, request: Request) -> dict[str, Any]:
        """What the run printed, and a heartbeat. 410 once the run is no
        longer the runner's (cancelled, or given up on): stop it."""
        try:
            await asyncio.to_thread(
                broker.log, job_id, body.token, runner_key() + name_of(request), body.text[:1_000_000], body.progress
            )
        except RunnerError as e:
            raise fail(e) from None
        return {"ok": True}

    async def save(request: Request, fd: int, limit: int, what: str, setting: str = "") -> int:
        """Write the request's body to ``fd``, up to ``limit`` bytes; its size."""
        size = 0
        with os.fdopen(fd, "wb") as f:
            async for chunk in request.stream():
                size += len(chunk)
                if size > limit:
                    raise HTTPException(413, f"{what} is bigger than {limit // (1024 * 1024)} MB{setting and f' ({setting})'}")
                f.write(chunk)
        return size

    @app.put("/api/runners/jobs/{job_id}/files/{name}")
    async def runner_file(job_id: str, name: str, request: Request, token: str = Query(...)) -> dict[str, Any]:
        """A file the node attached (exuvia.attach_file) as the body, by its
        stored name; kept only if its bytes hash to that name."""
        runner = runner_key() + name_of(request)
        try:
            folder = await asyncio.to_thread(broker.files_dir, job_id, token, runner, name)
        except RunnerError as e:
            raise fail(e) from None
        fd, tmp = tempfile.mkstemp(dir=folder, prefix="runner-", suffix=".part")
        try:
            size = await save(request, fd, MAX_SOURCE_FILE_BYTES, "the attached file")
            await asyncio.to_thread(broker.attached, job_id, token, runner, name, Path(tmp))
        except RunnerError as e:
            raise fail(e) from None
        finally:
            with suppress(FileNotFoundError):
                os.unlink(tmp)
        return {"ok": True, "bytes": size}

    @app.put("/api/runners/jobs/{job_id}/saved/{name}")
    async def runner_saved(
        job_id: str, name: str, request: Request, token: str = Query(...), sha256: str = Query(...)
    ) -> dict[str, Any]:
        """Rows the node saved as it ran (exuvia.save) as the body, or its
        state at that point; kept only if the bytes hash to ``sha256``."""
        runner = runner_key() + name_of(request)
        try:
            folder = await asyncio.to_thread(broker.saved_dir, job_id, token, runner, name)
        except RunnerError as e:
            raise fail(e) from None
        fd, tmp = tempfile.mkstemp(dir=folder, prefix="runner-", suffix=".part")
        try:
            size = await save(request, fd, max_bytes(), "the saved rows", "EXUVIA_PUSH_MAX_MB")
            await asyncio.to_thread(broker.saved, job_id, token, runner, name, sha256, Path(tmp))
        except RunnerError as e:
            raise fail(e) from None
        finally:
            with suppress(FileNotFoundError):
                os.unlink(tmp)
        return {"ok": True, "bytes": size}

    @app.get("/api/runners/jobs/{job_id}/input-files/{file_id}")
    async def runner_input_file(
        job_id: str, file_id: str, request: Request, token: str = Query(...)
    ) -> FileResponse:
        """Download an upstream source file attached to a claimed job (#852)."""
        runner = runner_key() + name_of(request)
        try:
            path = await asyncio.to_thread(broker.input_file, job_id, token, runner, file_id)
        except RunnerError as e:
            raise fail(e) from None
        return FileResponse(path, media_type="application/octet-stream")

    @app.put("/api/runners/jobs/{job_id}/output")
    async def runner_output(
        job_id: str, request: Request, token: str = Query(...), kind: str = Query(...), artifact_id: str = Query(...)
    ) -> dict[str, Any]:
        """The run's output file as the body; kept only if its bytes hash to ``artifact_id``."""
        runner = runner_key() + name_of(request)
        try:
            out_dir = await asyncio.to_thread(broker.output_dir, job_id, token, runner, kind, artifact_id)
            try:
                fd, tmp = tempfile.mkstemp(dir=out_dir, prefix="runner-", suffix=".part")
            except FileNotFoundError:
                out_dir = await asyncio.to_thread(broker.output_dir, job_id, token, runner, kind, artifact_id)
                fd, tmp = tempfile.mkstemp(dir=out_dir, prefix="runner-", suffix=".part")
        except RunnerError as e:
            raise fail(e) from None
        try:
            size = await save(request, fd, max_bytes(), "the output", "EXUVIA_PUSH_MAX_MB")
            await asyncio.to_thread(
                broker.output, job_id, token, runner, kind, artifact_id, Path(tmp),
                fmt=request.headers.get("x-exuvia-format"),
            )
        except RunnerError as e:
            raise fail(e) from None
        finally:
            with suppress(FileNotFoundError):
                os.unlink(tmp)
        return {"ok": True, "bytes": size}

    @app.post("/api/runners/jobs/{job_id}/result")
    async def runner_result(job_id: str, body: RunnerResult, request: Request) -> dict[str, Any]:
        """How the run ended: the runner's result (ok, error, kind,
        artifact_id, rows, schema)."""
        try:
            await asyncio.to_thread(broker.finish, job_id, body.token, runner_key() + name_of(request), body.result)
        except RunnerError as e:
            raise fail(e) from None
        return {"ok": True}

    @app.get("/api/runners")
    def runner_list() -> dict[str, Any]:
        """Runners (yours; every one for an admin), online or not, and the
        runs waiting for one in projects you can open."""
        admin = is_admin()
        ident = auth.current()
        me = None if ident is not None and ident.method == "link" else runner_key()

        def visible(r: Any) -> bool:
            return admin or r.key.startswith(me or "\0")

        return broker.describe(visible, can_see or can_take)
