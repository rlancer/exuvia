"""The project routes that run nodes and keep their history: running a
node or the graph, pushing a push node's output, cascades, backfills,
schedules and storage; then past runs, the code each ran, code revisions,
tags, the code as a .zip and restoring a node's code. Added to
``project_router`` (server.py) by ``run_routes`` and ``history_routes``."""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
from contextlib import suppress
from pathlib import Path
from typing import Any, Callable

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel

from . import auth
from .exports import code_archive, zip_response
from .http_util import resolve_params
from .pushing import format_of, max_bytes
from .report import graph_report, node_report
from .routes_base import Ctx, _need

RUN_WAIT_MAX = 300.0


async def _await_run(task: "asyncio.Task[dict[str, Any]]", wait: float) -> dict[str, Any] | None:
    """The run's finals, or None when it is still going after ``wait`` seconds
    (it keeps running: the wait is shielded)."""
    try:
        return await asyncio.wait_for(asyncio.shield(task), timeout=min(max(wait, 0.0), RUN_WAIT_MAX))
    except asyncio.TimeoutError:
        return None


class NodeRestore(BaseModel):
    hash: str


class TagCreate(BaseModel):
    name: str
    message: str | None = None
    revision: str | None = None  # a revision id; the code now when left out


class RunReq(BaseModel):
    force: bool = True
    params: dict[str, Any] | None = None
    # A partitioned node: rebuild it from an empty output, so what the run
    # returns becomes the whole output.
    full_refresh: bool = False
    # Seconds to wait for the run to finish and report on it (see report.py);
    # unset returns as soon as the run starts. The run continues past the wait.
    wait: float | None = None


class RunAllReq(BaseModel):
    targets: list[str] | None = None
    force: bool = False
    # Re-run required non-push upstream ancestors of targets too, even when fresh.
    force_upstream: bool = False
    params: dict[str, Any] | None = None
    wait: float | None = None


class CascadeReq(BaseModel):
    nodes: list[str]
    params: dict[str, Any] | None = None
    wait: float | None = None


class RetractReq(BaseModel):
    keys: list[dict[str, Any]]
    upsert_parquet_b64: str | None = None
    drop_partitions: list[Any] | None = None
    params: dict[str, Any] | None = None
    note: str | None = None
    cascade: bool = True


class PushBatchCreateReq(BaseModel):
    nodes: list[str]
    params: dict[str, Any] | None = None
    note: str | None = None
    idempotency_key: str | None = None


class PushBatchCommitReq(BaseModel):
    cascade: bool = True
    wait: float | None = None


class RetentionPolicyReq(BaseModel):
    default: dict[str, Any] | None = None
    nodes: dict[str, dict[str, Any] | None] = {}


class RetentionRunReq(BaseModel):
    node: str | None = None
    policy: dict[str, Any] | None = None


class BackfillReq(BaseModel):
    param: str
    values: list[Any] | None = None
    # Date parameters: an inclusive range instead of explicit values.
    start: str | None = None
    end: str | None = None
    weekdays: bool = True
    targets: list[str] | None = None
    params: dict[str, Any] | None = None
    force: bool = False


class PublishReq(BaseModel):
    params: dict[str, Any] | None = None
    # Forget what was published and send the whole output again (after the
    # table was emptied or rebuilt outside exuvia, say).
    full: bool = False


class StateReq(BaseModel):
    state: dict[str, Any]


class ScheduleReq(BaseModel):
    paused: bool | None = None
    cron: str | None = None  # "" turns the schedule off; null drops the override


class ScheduleAuthReq(BaseModel):
    code_hash: str | None = None  # optional optimistic check against the code hash reviewed by the user


def _node(ctx: Ctx, name: str) -> Any:
    _need(ctx.ws, name)
    node = ctx.ws.graph.nodes.get(name)
    if node is None:
        raise HTTPException(404, f"no node named {name}")
    return node


def run_routes(r: APIRouter, get_ctx: Callable[..., Any]) -> None:
    """Add the routes that run nodes, and the schedule's, to ``r``."""
    @r.post("/nodes/{name}/run")
    async def run_node(name: str, body: RunReq, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        _need(ctx.ws, name)
        node = ctx.ws.graph.nodes.get(name)
        if node is not None and node.editable:
            raise HTTPException(400, f"{name} is an editable table: its rows are entered in the workbench, not computed here")
        if node is not None and node.push:
            raise HTTPException(400, f"{name} is a push node: its output is uploaded with `exuvia push`, not run here")
        if body.full_refresh and node is not None and not node.partition_by:
            raise HTTPException(400, f"{name} is not partitioned: a full refresh is for nodes with partition_by")
        params = resolve_params(ctx.ws, body.params)
        task = asyncio.create_task(
            ctx.ws.run(
                [name], params=params, force={name} if body.force else set(),
                full_refresh={name} if body.full_refresh else None,
            )
        )
        if body.wait is None:
            return {"ok": True, "params": params}
        finals = await _await_run(task, body.wait)
        if finals is None:
            return {"ok": True, "params": params, "running": True}
        ok, report = await node_report(ctx.ws, name, params, finals)
        return {"ok": ok, "params": params, "running": False, **report}

    @r.get("/nodes/{name}/publish")
    def publish_status(name: str, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """Where the node publishes its output (its ``publish``), the
        destination's kind and where it is set up (never its settings), and
        how each publish of it last went: ``status``, one entry per
        parameter set and table, with ``ok``, ``error``, ``commit_id`` and
        how many ``partitions`` the table holds from it."""
        node = _node(ctx, name)
        return ctx.ws.publish_status(node.name)

    @r.post("/nodes/{name}/publish")
    async def publish_node(name: str, body: PublishReq, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """Publish the node's current output now: what its table lacks, or
        with ``full`` all of it. For a publish that failed after its run, or
        a table that was emptied. Answers ``{ok, written, dropped,
        commit_id}`` or ``{ok: false, error}``."""
        node = _node(ctx, name)
        if not node.publish:
            raise HTTPException(400, f'{name} publishes nowhere: give it publish="<destination>:<table>"')
        params = resolve_params(ctx.ws, body.params)
        _, key = ctx.ws.node_params(name, params)
        return await ctx.ws.publish_now(name, key, full=body.full)

    @r.get("/nodes/{name}/state")
    def node_state(name: str, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """What the node keeps between its runs (``exuvia.state()``): ``state``,
        and the run that last saved it (``run_id``; null when it was set
        here) and when."""
        _need(ctx.ws, name)
        st = ctx.ws.store.node_state(name) or {"data": {}, "run_id": None, "updated_at": None, "updated_by": None}
        return {"node": name, "state": st["data"], "run_id": st["run_id"], "updated_at": st["updated_at"],
                "updated_by": st["updated_by"]}

    @r.put("/nodes/{name}/state")
    def set_node_state(name: str, body: StateReq, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """Replace what the node keeps between its runs, e.g. ``{"state": {}}``
        to start a sweep over, or a cursor set back. Its next run gets it."""
        _need(ctx.ws, name)
        import exuvia

        text = json.dumps(body.state, sort_keys=True)
        if len(text.encode()) > exuvia.STATE_MAX_BYTES:
            raise HTTPException(413, f"a node's state is at most {exuvia.STATE_MAX_BYTES / 1e6:g} MB of JSON")
        ctx.ws.store.set_node_state(name, body.state, updated_by=auth.current_id())
        return node_state(name, ctx)

    def _require_push_nodes(request: Request, nodes: list[str]) -> None:
        allowed = getattr(request.state, "publisher_nodes", None)
        if allowed is None:
            return
        denied = [n for n in nodes if n not in allowed]
        if denied:
            raise HTTPException(
                403, f"you do not have permission to push to node(s): {', '.join(denied)}"
            )

    @r.post("/nodes/{name}/push")
    async def push_node(
        name: str,
        request: Request,
        format: str | None = None,  # shadows the builtin: it is the query parameter's name
        params: str | None = None,
        note: str | None = None,
        cascade: bool = True,
        retract: str | None = None,
        drop_partitions: str | None = None,
        attach_files: str | None = None,
        ctx: Ctx = Depends(get_ctx),
    ) -> dict[str, Any]:
        """Upload a push node's output (pushing.py): the body is a parquet
        file or a JSON value (or empty when ``drop_partitions`` is given),
        ``params`` a JSON object of run parameters, ``note`` a line for the
        run's log, optional ``retract`` a JSON array of ``{partition_col,
        key_col}`` objects on a keyed merge node, and optional
        ``drop_partitions`` a JSON array of partition values to drop."""
        ws = ctx.ws
        _require_push_nodes(request, [name])
        _need(ws, name)
        # A page on another site can POST a form or a no-cors fetch here
        # without asking first; only those can't send another content type.
        ct = (request.headers.get("content-type") or "").split(";")[0].strip().lower()
        if ct in ("", "text/plain", "application/x-www-form-urlencoded", "multipart/form-data"):
            raise HTTPException(
                415, "send the data with Content-Type: application/vnd.apache.parquet or application/json "
                "(or application/octet-stream and ?format=parquet|json)",
            )
        try:
            values = json.loads(params) if params else None
        except ValueError as e:
            raise HTTPException(400, "params must be a JSON object, e.g. {\"as_of\": \"2026-11-20\"}") from e
        if values is not None and not isinstance(values, dict):
            raise HTTPException(400, "params must be a JSON object, e.g. {\"as_of\": \"2026-11-20\"}")
        retract_keys: list[dict[str, Any]] | None = None
        if retract is not None:
            try:
                parsed_retract = json.loads(retract)
            except ValueError as e:
                raise HTTPException(400, f"retract must be a JSON list of key objects: {e}") from e
            if not isinstance(parsed_retract, list):
                raise HTTPException(400, "retract must be a JSON list of key objects")
            retract_keys = parsed_retract
        drop_parts: list[Any] | None = None
        if drop_partitions is not None:
            try:
                parsed_drop = json.loads(drop_partitions)
            except ValueError as e:
                raise HTTPException(400, f"drop_partitions must be a JSON list of partition values: {e}") from e
            if not isinstance(parsed_drop, list):
                raise HTTPException(400, "drop_partitions must be a JSON list of partition values")
            drop_parts = parsed_drop
        fmt: str | None = None
        if drop_parts is None:
            try:
                fmt = format_of(format, request.headers.get("content-type"))
            except ValueError as e:
                raise HTTPException(400, str(e)) from e
        attached = [fid.strip() for fid in (attach_files or "").split(",") if fid.strip()] or None
        limit = max_bytes()
        fd, tmp = tempfile.mkstemp(dir=ws.project.state_dir, prefix="push-", suffix=f".{fmt or 'dat'}")
        try:
            size = 0
            with os.fdopen(fd, "wb") as f:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > limit:
                        raise HTTPException(413, f"the upload is over {limit // (1024 * 1024)} MB (EXUVIA_PUSH_MAX_MB)")
                    f.write(chunk)
            if not size:
                if drop_parts is None:
                    raise HTTPException(400, "nothing was sent: the body is the data to push")
                data_path: Path | None = None
                data_fmt: str | None = None
            else:
                if fmt is None:
                    try:
                        fmt = format_of(format, request.headers.get("content-type"))
                    except ValueError as e:
                        raise HTTPException(400, str(e)) from e
                data_path, data_fmt = Path(tmp), fmt
            try:
                run = await ws.push(
                    name, data_path, data_fmt, params=values, note=(note or "")[:500] or None,
                    cascade=cascade, retract=retract_keys, drop_partitions=drop_parts, attach_files=attached,
                )
            except KeyError as e:
                raise HTTPException(404, str(e.args[0])) from e
            except ValueError as e:
                raise HTTPException(400, str(e)) from e
        finally:
            with suppress(OSError):
                os.unlink(tmp)
        if run.get("status") != "success":
            raise HTTPException(422, f"the pushed data could not be read: {run.get('error')} (run {run.get('id')})")
        run.pop("log", None)
        receipt = run.get("receipt")
        return {
            "ok": True, "run": run, "receipt": receipt, "cascade": run.pop("cascade", []),
            "up_to_date": run.pop("up_to_date", []), "already_running": run.pop("already_running", {}),
        }

    @r.post("/nodes/{name}/files", status_code=201)
    async def push_node_file(
        name: str,
        request: Request,
        filename: str = Query(..., min_length=1, max_length=240),
        media_type: str | None = None,
        source_key: str | None = None,
        params: str | None = None,
        note: str | None = None,
        run_id: str | None = None,
        stage: bool = False,
        cascade: bool = True,
        ctx: Ctx = Depends(get_ctx),
    ) -> dict[str, Any]:
        """Upload raw versioned source file bytes of any type for push node
        ``name`` (#737). Preserves exact bytes, filename and media type."""
        from .source_files import MAX_SOURCE_FILE_BYTES, SourceFileError

        ws = ctx.ws
        _require_push_nodes(request, [name])
        _need(ws, name)
        try:
            values = json.loads(params) if params else None
        except ValueError as e:
            raise HTTPException(400, "params must be a JSON object") from e
        if values is not None and not isinstance(values, dict):
            raise HTTPException(400, "params must be a JSON object")
        buf = bytearray()
        async for chunk in request.stream():
            buf.extend(chunk)
            if len(buf) > MAX_SOURCE_FILE_BYTES:
                raise HTTPException(413, f"file exceeds maximum size ({MAX_SOURCE_FILE_BYTES // (1 << 20)} MB)")
        ct = media_type or (request.headers.get("content-type") or "").split(";")[0].strip() or None
        try:
            return await ws.push_file(
                name,
                bytes(buf),
                filename=filename,
                media_type=ct,
                source_key=source_key,
                params=values,
                note=(note or "")[:500] or None,
                run_id=run_id,
                stage=stage,
                cascade=cascade,
            )
        except KeyError as e:
            raise HTTPException(404, str(e.args[0])) from e
        except (ValueError, SourceFileError) as e:
            raise HTTPException(400, str(e)) from e

    @r.post("/nodes/{name}/retract")
    async def retract_node(
        name: str,
        body: RetractReq,
        request: Request,
        ctx: Ctx = Depends(get_ctx),
    ) -> dict[str, Any]:
        """Explicitly retract keyed rows (optionally combined with a Parquet
        upsert or ``drop_partitions``) on a keyed ``merge=True`` push node (#741)."""
        import base64

        ws = ctx.ws
        _require_push_nodes(request, [name])
        _need(ws, name)
        tmp: str | None = None
        try:
            data_path: Path | None = None
            fmt: str | None = None
            if body.upsert_parquet_b64 is not None:
                try:
                    raw = base64.b64decode(body.upsert_parquet_b64, validate=True)
                except ValueError as e:
                    raise HTTPException(400, f"invalid base64 upsert_parquet_b64: {e}") from e
                if len(raw) > max_bytes():
                    raise HTTPException(413, f"the upload is over {max_bytes() // (1024 * 1024)} MB (EXUVIA_PUSH_MAX_MB)")
                fd, tmp = tempfile.mkstemp(dir=ws.project.state_dir, prefix="push-retract-", suffix=".parquet")
                with os.fdopen(fd, "wb") as f:
                    f.write(raw)
                data_path, fmt = Path(tmp), "parquet"
            try:
                run = await ws.push(
                    name, data_path, fmt, params=body.params,
                    note=(body.note or "")[:500] or None,
                    cascade=body.cascade, retract=body.keys, drop_partitions=body.drop_partitions,
                )
            except KeyError as e:
                raise HTTPException(404, str(e.args[0])) from e
            except ValueError as e:
                raise HTTPException(400, str(e)) from e
        finally:
            if tmp is not None:
                with suppress(OSError):
                    os.unlink(tmp)
        if run.get("status") != "success":
            raise HTTPException(422, f"retraction failed: {run.get('error')} (run {run.get('id')})")
        run.pop("log", None)
        receipt = run.get("receipt")
        return {
            "ok": True, "run": run, "receipt": receipt, "cascade": run.pop("cascade", []),
            "up_to_date": run.pop("up_to_date", []), "already_running": run.pop("already_running", {}),
        }

    @r.post("/push-batches", status_code=201)
    def push_batch_create(
        body: PushBatchCreateReq,
        request: Request,
        ctx: Ctx = Depends(get_ctx),
    ) -> dict[str, Any]:
        """Start an opt-in atomic multi-node push batch (#743), validating all
        targets and publisher permissions before staging any upload."""
        ws = ctx.ws
        nodes = list(dict.fromkeys(body.nodes))
        if not nodes:
            raise HTTPException(400, "name at least one push node for the batch")
        _require_push_nodes(request, nodes)
        for n in nodes:
            _need(ws, n)
        try:
            return ws.create_push_batch(
                nodes,
                params=body.params,
                note=(body.note or "")[:500] or None,
                idempotency_key=body.idempotency_key,
            )
        except KeyError as e:
            raise HTTPException(404, str(e.args[0])) from e
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

    @r.post("/push-batches/{batch_id}/nodes/{name}")
    async def push_batch_stage(
        batch_id: str,
        name: str,
        request: Request,
        format: str | None = None,
        retract: str | None = None,
        drop_partitions: str | None = None,
        ctx: Ctx = Depends(get_ctx),
    ) -> dict[str, Any]:
        """Stage one node's upload into an open atomic push batch (#743)."""
        from .keys import KeyViolation
        from .partitioned import PartitionError
        from .pushing import SchemaViolation, UnreadablePush

        ws = ctx.ws
        batch = ws.store.push_batch(batch_id)
        if batch is None:
            raise HTTPException(404, f"no push batch {batch_id}")
        _require_push_nodes(request, list(dict.fromkeys([*batch["nodes"], name])))
        _need(ws, name)
        ct = (request.headers.get("content-type") or "").split(";")[0].strip().lower()
        if ct in ("", "text/plain", "application/x-www-form-urlencoded", "multipart/form-data"):
            raise HTTPException(
                415, "send the data with Content-Type: application/vnd.apache.parquet or application/json "
                "(or application/octet-stream and ?format=parquet|json)",
            )
        retract_keys: list[dict[str, Any]] | None = None
        if retract is not None:
            try:
                parsed_retract = json.loads(retract)
            except ValueError as e:
                raise HTTPException(400, f"retract must be a JSON list of key objects: {e}") from e
            if not isinstance(parsed_retract, list):
                raise HTTPException(400, "retract must be a JSON list of key objects")
            retract_keys = parsed_retract
        drop_parts: list[Any] | None = None
        if drop_partitions is not None:
            try:
                parsed_drop = json.loads(drop_partitions)
            except ValueError as e:
                raise HTTPException(400, f"drop_partitions must be a JSON list of partition values: {e}") from e
            if not isinstance(parsed_drop, list):
                raise HTTPException(400, "drop_partitions must be a JSON list of partition values")
            drop_parts = parsed_drop
        fmt: str | None = None
        if drop_parts is None:
            try:
                fmt = format_of(format, request.headers.get("content-type"))
            except ValueError as e:
                raise HTTPException(400, str(e)) from e
        limit = max_bytes()
        tmp_suffix = ".parquet" if fmt == "parquet" else ".json" if fmt == "json" else ".dat"
        fd, tmp = tempfile.mkstemp(dir=ws.project.state_dir, prefix="push-stage-", suffix=tmp_suffix)
        try:
            size = 0
            with os.fdopen(fd, "wb") as f:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > limit:
                        raise HTTPException(413, f"the upload is over {limit // (1024 * 1024)} MB (EXUVIA_PUSH_MAX_MB)")
                    f.write(chunk)
            if not size:
                if drop_parts is None:
                    raise HTTPException(400, "nothing was sent: the body is the data to stage")
                stage_path: Path | None = None
                stage_fmt: str | None = None
            else:
                if fmt is None:
                    try:
                        fmt = format_of(format, request.headers.get("content-type"))
                    except ValueError as e:
                        raise HTTPException(400, str(e)) from e
                stage_path, stage_fmt = Path(tmp), fmt
            try:
                return await ws.stage_push_batch_node(
                    batch_id, name, stage_path, stage_fmt, retract=retract_keys, drop_partitions=drop_parts
                )
            except KeyError as e:
                raise HTTPException(404, str(e.args[0])) from e
            except RuntimeError as e:
                raise HTTPException(409, str(e)) from e
            except (UnreadablePush, SchemaViolation, PartitionError, KeyViolation) as e:
                raise HTTPException(422, f"the staged data for {name} could not be accepted: {e}") from e
            except ValueError as e:
                raise HTTPException(400, str(e)) from e
        finally:
            with suppress(OSError):
                os.unlink(tmp)

    @r.post("/push-batches/{batch_id}/commit")
    async def push_batch_commit(
        batch_id: str,
        body: PushBatchCommitReq,
        request: Request,
        ctx: Ctx = Depends(get_ctx),
    ) -> dict[str, Any]:
        """Atomically publish every staged node in ``batch_id`` together (#743)."""
        from .keys import KeyViolation
        from .partitioned import PartitionError
        from .pushing import SchemaViolation

        ws = ctx.ws
        batch = ws.store.push_batch(batch_id)
        if batch is None:
            raise HTTPException(404, f"no push batch {batch_id}")
        _require_push_nodes(request, list(batch["nodes"]))
        try:
            return await ws.commit_push_batch(batch_id, cascade=body.cascade)
        except KeyError as e:
            raise HTTPException(404, str(e.args[0])) from e
        except RuntimeError as e:
            raise HTTPException(409, str(e)) from e
        except (PartitionError, KeyViolation, SchemaViolation) as e:
            raise HTTPException(422, f"batch commit failed: {e}") from e
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

    @r.delete("/push-batches/{batch_id}")
    def push_batch_abort(
        batch_id: str,
        request: Request,
        ctx: Ctx = Depends(get_ctx),
    ) -> dict[str, Any]:
        """Abort a staged push batch and clean up its temporary files (#743)."""
        ws = ctx.ws
        batch = ws.store.push_batch(batch_id)
        if batch is None:
            raise HTTPException(404, f"no push batch {batch_id}")
        _require_push_nodes(request, list(batch["nodes"]))
        try:
            return ws.abort_push_batch(batch_id)
        except KeyError as e:
            raise HTTPException(404, str(e.args[0])) from e

    @r.post("/cascade")
    async def cascade_from(body: CascadeReq, request: Request, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """Run what is downstream of all of ``nodes`` at once, as their own
        new outputs would have: one cascade after several related pushes
        made with ``cascade=false``. ``cascade`` lists the nodes it started,
        ``up_to_date`` those downstream that were fresh, and
        ``already_running`` those a run already going brings up to date
        ({node: that run's id}): both are left alone.
        ``wait`` (seconds) waits for it and reports as ``POST /api/run``
        does."""
        ws = ctx.ws
        nodes = list(dict.fromkeys(body.nodes))
        if not nodes:
            raise HTTPException(400, "name the nodes to cascade from")
        _require_push_nodes(request, nodes)
        for n in nodes:
            _need(ws, n)
        params = resolve_params(ws, body.params)
        try:
            targets, task, up_to_date, running = ws.cascade_from(nodes, params)
        except KeyError as e:
            raise HTTPException(404, str(e.args[0])) from e
        out: dict[str, Any] = {
            "ok": True, "nodes": nodes, "cascade": targets, "up_to_date": up_to_date,
            "already_running": running, "params": params,
        }
        if body.wait is None or task is None:
            return out
        finals = await _await_run(task, body.wait)
        if finals is None:
            return {**out, "running": True}
        ok, report = graph_report(ws, finals)
        return {**out, "ok": ok, "running": False, **report}

    @r.post("/run")
    async def run_all(body: RunAllReq, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """Bring the graph (or ``targets``) up to date for one parameter set.
        Only stale nodes run unless ``force`` or ``force_upstream``."""
        ws = ctx.ws
        params = resolve_params(ws, body.params)
        if body.targets is None:
            st = ws.status(params)
            targets = (
                list(st)
                if (body.force or body.force_upstream)
                else [n for n, s in st.items() if s["state"] in ("stale", "new", "failed")]
            )
        else:
            targets = body.targets
            for t in targets:
                _need(ws, t)
        if not targets:
            return {"ok": True, "targets": targets, "params": params, "batch_id": None, "run_ids": {}, "started": []}
        queued: dict[str, str] = {}
        ready = asyncio.Event()

        def _on_queued(ids: dict[str, str]) -> None:
            queued.update(ids)
            ready.set()

        task = ws.spawn(
            ws.run(
                targets,
                params=params,
                force=set(targets) if (body.force or body.force_upstream) else set(),
                force_upstream=body.force_upstream,
                on_queued=_on_queued,
            )
        )
        task.add_done_callback(lambda _: ready.set())
        await ready.wait()
        if task.done() and not task.cancelled():
            exc = task.exception()
            if exc is not None:
                if isinstance(exc, KeyError):
                    raise HTTPException(404, str(exc.args[0])) from exc
                if isinstance(exc, ValueError):
                    raise HTTPException(400, str(exc)) from exc
                raise exc
        first = ws.store.run(next(iter(queued.values()))) if queued else None
        batch_id = first["batch_id"] if first else None
        out: dict[str, Any] = {
            "ok": True,
            "targets": targets,
            "params": params,
            "batch_id": batch_id,
            "run_ids": queued,
            "started": list(queued),
        }
        if body.wait is None:
            return out
        finals = await _await_run(task, body.wait)
        if finals is None:
            return {**out, "running": True}
        ok, report = graph_report(ws, finals)
        return {**out, "ok": ok, "running": False, **report}

    @r.post("/run-stale")
    async def run_stale(ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        return await run_all(RunAllReq(), ctx)

    @r.post("/backfill")
    async def backfill_start(body: BackfillReq, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """Replay the graph for a list (or date range) of one parameter's values."""
        try:
            return ctx.ws.backfill(
                body.param, values=body.values, start=body.start, end=body.end, weekdays=body.weekdays,
                targets=body.targets, params=body.params, force=body.force,
            )
        except RuntimeError as e:
            raise HTTPException(409, str(e)) from e
        except KeyError as e:
            raise HTTPException(404, str(e.args[0])) from e
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

    @r.get("/backfill")
    def backfill_get(ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        return {"backfill": ctx.ws.backfill_status()}

    @r.delete("/backfill")
    def backfill_cancel(ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        return {"ok": ctx.ws.cancel_backfill()}

    @r.get("/schedule")
    def schedule_overview(ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """Every scheduled node, soonest first, with its next fire times, its
        last scheduled run and what it cascades to; and the live nodes (see
        ``Workspace.schedule``)."""
        return ctx.ws.schedule()

    def _can_manage_retention(request: Request, ctx: Ctx) -> bool:
        from .sharing import at_least

        ident = auth.current()
        if ident is not None and ident.role == "admin":
            return True
        hub = getattr(request.app.state, "hub", None)
        if hub is not None and getattr(hub, "sharing", None) is not None:
            role = hub.sharing.current_role(ctx.ws.project_id or ctx.ws.project.root.name)
            return at_least(role, "owner")
        return True

    def _require_retention_owner(request: Request, ctx: Ctx) -> None:
        if not _can_manage_retention(request, ctx):
            raise HTTPException(
                403, "only the project owner or a hub administrator can manage or apply output retention"
            )

    @r.get("/storage")
    def storage(request: Request, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """What the project keeps on S3 and on disk: durable remote outputs,
        upload status, local output cache, other local files, in-memory caches,
        Parquet compression, partitioned compaction and records (storage.py)."""
        from .sharing import at_least
        from .storage import report

        hub = getattr(request.app.state, "hub", None)
        can_verify = True
        if hub is not None and getattr(hub, "sharing", None) is not None:
            role = hub.sharing.current_role(ctx.ws.project_id or ctx.ws.project.root.name)
            can_verify = at_least(role, "editor")
        can_manage_retention = _can_manage_retention(request, ctx)
        return report(ctx.ws, can_verify=can_verify, can_manage_retention=can_manage_retention)

    @r.post("/storage/verify")
    def storage_verify(ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """Explicit S3 HEAD metadata verification for recorded uploaded outputs
        of this project. Never scans the bucket on page load; requires editor
        role on a hub."""
        from .storage import verify_s3

        return verify_s3(ctx.ws)

    @r.get("/storage/retention")
    def storage_retention_get(request: Request, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """Current output retention policy and recent audit records (#742)."""
        from .retention import BACKUP_LIMITS_NOTE, policy_of

        return {
            "can_manage": _can_manage_retention(request, ctx),
            "policy": policy_of(ctx.ws.project.config),
            "audits": ctx.ws.store.retention_audits(limit=50),
            "limits": BACKUP_LIMITS_NOTE,
        }

    @r.put("/storage/retention")
    def storage_retention_put(
        body: RetentionPolicyReq, request: Request, ctx: Ctx = Depends(get_ctx)
    ) -> dict[str, Any]:
        """Save the project's output retention policy in ``exuvia.json`` (#742).
        Owner or hub administrator only."""
        from .retention import BACKUP_LIMITS_NOTE, normalize_policy

        _require_retention_owner(request, ctx)
        try:
            clean = normalize_policy({"default": body.default, "nodes": body.nodes})
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        def _set_retention(cfg: dict[str, Any]) -> None:
            if clean["default"] is None and not clean["nodes"]:
                cfg.pop("retention", None)
            else:
                cfg["retention"] = clean

        with ctx.ws.editing():
            ctx.ws.project.update_config(_set_retention)
            ctx.ws.reload()
        return {
            "ok": True,
            "policy": clean,
            "audits": ctx.ws.store.retention_audits(limit=50),
            "limits": BACKUP_LIMITS_NOTE,
        }

    @r.post("/storage/retention/preview")
    def storage_retention_preview(
        body: RetentionRunReq | None = None,
        request: Request = None,  # type: ignore[assignment]
        ctx: Ctx = Depends(get_ctx),
    ) -> dict[str, Any]:
        """Preview which superseded runs and artifacts a retention policy would
        expire, and which references would remain protected and why (#742)."""
        from .retention import preview_retention

        _require_retention_owner(request, ctx)
        req = body or RetentionRunReq()
        try:
            return preview_retention(ctx.ws, policy=req.policy, node=req.node)
        except KeyError as e:
            raise HTTPException(404, str(e.args[0])) from e
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

    @r.post("/storage/retention/apply")
    async def storage_retention_apply(
        body: RetentionRunReq | None = None,
        request: Request = None,  # type: ignore[assignment]
        ctx: Ctx = Depends(get_ctx),
    ) -> dict[str, Any]:
        """Apply output retention, expiring superseded outputs, reclaiming
        unreferenced local and object-store artifacts, clearing caches, and
        recording an audit entry without retaining expired payloads (#742)."""
        from .retention import apply_retention

        _require_retention_owner(request, ctx)
        req = body or RetentionRunReq()
        view_cache = getattr(request.app.state, "view_cache", None)
        try:
            return await asyncio.to_thread(
                apply_retention, ctx.ws, policy=req.policy, node=req.node, view_cache=view_cache
            )
        except KeyError as e:
            raise HTTPException(404, str(e.args[0])) from e
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        except RuntimeError as e:
            raise HTTPException(409, str(e)) from e

    @r.post("/nodes/{name}/schedule")
    def schedule(name: str, body: ScheduleReq, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """Pause/resume a schedule, and/or set its cron from outside the code."""
        ws = ctx.ws
        _need(ws, name)
        if "cron" in body.model_fields_set:
            try:
                ws.set_schedule(name, body.cron)
            except ValueError as e:
                raise HTTPException(400, str(e)) from e
        if body.paused is not None:
            ws.set_paused(name, body.paused)
        return {"ok": True, "schedule": ws.status().get(name, {}).get("schedule")}

    @r.get("/nodes/{name}/schedule/authorization")
    def schedule_authorization_get(name: str, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """Delegated schedule authorization status for ``name`` (#576): who
        authorized it, covered files, any pause reason and who can see saved
        outputs (with a warning when shared)."""
        try:
            return ctx.ws.schedule_authorization(name)
        except KeyError as e:
            raise HTTPException(404, str(e.args[0])) from e

    @r.post("/nodes/{name}/schedule/authorization")
    def schedule_authorization_set(
        name: str, body: ScheduleAuthReq | None = None, ctx: Ctx = Depends(get_ctx)
    ) -> dict[str, Any]:
        """Explicitly authorize scheduled node ``name`` to run with the
        signed-in editor's identity, including after edits by other editors."""
        req = body or ScheduleAuthReq()
        try:
            return ctx.ws.authorize_schedule(name, code_hash=req.code_hash)
        except KeyError as e:
            raise HTTPException(404, str(e.args[0])) from e
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        except PermissionError as e:
            raise HTTPException(403, str(e)) from e
        except RuntimeError as e:
            raise HTTPException(409, str(e)) from e

    @r.delete("/nodes/{name}/schedule/authorization")
    def schedule_authorization_revoke(name: str, clear: bool = False, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """Revoke delegated schedule authorization for ``name``. Keeps a paused
        record by default so the UI and logs explain how to reauthorize; pass
        ``?clear=true`` to remove delegation and return to an ordinary schedule."""
        try:
            return ctx.ws.revoke_schedule_authorization(name, clear=clear)
        except KeyError as e:
            raise HTTPException(404, str(e.args[0])) from e

    @r.post("/delegation/clear-outputs")
    async def clear_delegated_outputs(ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """Clear all private delegated runs, unreferenced artifacts, derived
        ``node_state``, and timeline posts so the project can be shared under
        ``EXUVIA_DELEGATED_OUTPUT_POLICY=private`` (#588)."""
        try:
            return await asyncio.to_thread(ctx.ws.clear_restricted_outputs)
        except RuntimeError as e:
            raise HTTPException(409, str(e)) from e


def history_routes(r: APIRouter, get_ctx: Callable[..., Any]) -> None:
    """Add the routes for past runs and the code's history to ``r``."""
    @r.get("/nodes/{name}/runs")
    def runs(name: str, ctx: Ctx = Depends(get_ctx)) -> list[dict[str, Any]]:
        return [ctx.ws.progress.enrich_run(r) for r in ctx.ws.store.runs_for(name)]

    @r.get("/nodes/{name}/history")
    def history(name: str, ctx: Ctx = Depends(get_ctx)) -> list[dict[str, Any]]:
        """The node's output for every parameter set it has run with."""
        _need(ctx.ws, name)
        return ctx.ws.history(name)

    @r.get("/runs/{run_id}/source")
    def run_source(run_id: str, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """The code this run executed (``source`` is null when that version
        was never recorded: runs from before code revisions existed)."""
        out = ctx.ws.run_source(run_id)
        if out is None:
            raise HTTPException(404, "no such run")
        return out

    # -- code revisions --------------------------------------------------------
    @r.get("/code/revisions")
    def code_revisions(
        node: str | None = None,
        view: str | None = None,
        limit: int = 200,
        after: str | None = None,
        path: str | None = None,
        ctx: Ctx = Depends(get_ctx),
    ) -> list[dict[str, Any]]:
        """Saved versions of the project's code, newest first; ``node``
        narrows to one node, ``view`` to one view's files (deleted ones
        included), ``path`` to one file.
        ``after`` (a revision id, or empty for the first) instead pages
        through every revision oldest first, from the one after it."""
        limit = min(max(limit, 1), 1000)
        if after is not None:
            if node or view or path:
                raise HTTPException(400, "after pages through every revision: give it without node, view or path")
            try:
                return ctx.ws.store.code_revisions_after(after or None, limit)
            except KeyError:
                raise HTTPException(404, f"no revision {after}") from None
        return ctx.ws.code_revisions(node=node, view=view, path=path, limit=limit)

    @r.get("/code/blobs/{digest}")
    def code_blob(digest: str, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        source = ctx.ws.code_source(digest)
        if source is None:
            raise HTTPException(404, "no saved version with that hash")
        return {"hash": digest, "source": source}

    # -- code tags -------------------------------------------------------------
    @r.get("/code/tags")
    def code_tags(ctx: Ctx = Depends(get_ctx)) -> list[dict[str, Any]]:
        """Every tag, newest first, with how many files it holds and how many
        of them differ from the code now."""
        return ctx.ws.code_tags()

    @r.post("/code/tags")
    def create_tag(body: TagCreate, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """Name the whole project's code as it is now, or as of ``revision``."""
        try:
            return ctx.ws.create_tag(body.name, body.message, body.revision)
        except ValueError as e:
            raise HTTPException(409 if "already" in str(e) else 400, str(e)) from e
        except KeyError as e:
            raise HTTPException(404, str(e.args[0])) from e

    @r.get("/code/tags/{name}")
    def code_tag(name: str, path: str | None = None, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """A tag and every file it holds beside the file now (``status``:
        same, changed, deleted or added since); with ``path``, that file's
        text as the tag holds it."""
        try:
            if path is not None:
                return {"name": name, "path": path, "source": ctx.ws.tag_source(name, path)}
            return ctx.ws.code_tag(name)
        except KeyError as e:
            raise HTTPException(404, str(e.args[0])) from e

    @r.delete("/code/tags/{name}")
    def delete_tag(name: str, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """Remove a tag; the code it named stays in the history."""
        try:
            ctx.ws.delete_tag(name)
        except KeyError as e:
            raise HTTPException(404, str(e.args[0])) from e
        return {"ok": True, "deleted": name}

    @r.get("/code/archive", response_model=None)
    def code_zip(node: str | None = None, view: str | None = None, ctx: Ctx = Depends(get_ctx)) -> Any:
        """The project's code as a .zip: every node, ``lib/`` helper and view,
        with ``exuvia.json``, ``pyproject.toml``, ``uv.lock`` and the like.
        ``node`` narrows it to that node and the helpers it imports, ``view``
        to that view's files. Never ``.env``, run history or outputs. The
        whole project's is a code export (transfer.py): another hub makes a
        project from it."""
        if node and view:
            raise HTTPException(400, "give node or view, not both")
        info = None
        if node is None and view is None:
            from . import transfer

            with ctx.ws.editing():
                revision = transfer.latest_revision(ctx.ws)
                info = transfer.manifest(ctx.ws, "code", project_id=ctx.ws.project.root.name, hub_url=None, revision=revision)
        try:
            body, filename = code_archive(ctx.ws.project, ctx.ws.graph, node=node, view=view, manifest=info)
        except KeyError as e:
            raise HTTPException(404, f"not found: {e.args[0]}") from e
        return zip_response(body, filename)

    @r.post("/nodes/{name}/restore")
    def restore_node(name: str, body: NodeRestore, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """Make a saved version of ``name`` its current code (a deleted node
        comes back). Recorded as a new revision."""
        try:
            ctx.ws.restore_node(name, body.hash)
        except KeyError as e:
            raise HTTPException(404, str(e.args[0])) from e
        return ctx.ws.snapshot()

    @r.get("/runs")
    def recent_runs(batch: str | None = None, ctx: Ctx = Depends(get_ctx)) -> list[dict[str, Any]]:
        rows = ctx.ws.store.runs_by_batch(batch) if batch is not None else ctx.ws.store.recent_runs()
        return [ctx.ws.progress.enrich_run(r) for r in rows]

    @r.get("/runs/{run_id}")
    def run_detail(run_id: str, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        row = ctx.ws.store.run(run_id)
        if row is None:
            raise HTTPException(404, "no such run")
        return ctx.ws.progress.enrich_run(row)

    @r.post("/runs/{run_id}/cancel")
    def cancel(run_id: str, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        return {"ok": ctx.ws.cancel(run_id)}
