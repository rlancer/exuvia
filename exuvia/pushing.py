"""Push nodes: output uploaded from another machine instead of computed.

Some data can only be read from one person's machine: a licensed data
terminal's API answers on that machine's ``localhost``, logged in as that
person, or another analysis process writes its results to local disk, so no
hub or executor can pull from it. A node marked
``@exuvia.node(push=True)`` stands for that data in the graph, and a script
on the machine that has it uploads each new version:

    exuvia push model_scores scores.parquet --url https://hub.example.com/p/research

or, from Python there, ``exuvia.push(url, "model_scores", df)``. The hub
records each push as a run of the node (trigger ``push``), so freshness, the
cascade downstream, run history and views work as for any other node.

Related push nodes (a fact table and its lookups, read by one join) go
together: ``exuvia push a a.parquet b b.parquet --url ...`` or
``exuvia.push_many(url, {"a": a, "b": b})`` pushes each with
``cascade=false`` and then cascades once from all of them
(``POST /api/cascade``), so nothing downstream is built from new lookups
and old facts. A push that fails stops the batch before the cascade.

The client half (``push``) needs only pandas, pyarrow and httpx, which come
with exuvia. ``save_pushed`` is the server half: it reads what arrived and
stores it the way a node's return value is stored, so a push of the same
data makes the same output and stops the cascade.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any
from urllib.parse import quote

FORMATS = {"parquet": "application/vnd.apache.parquet", "json": "application/json"}
# Content types a client might send for each format, besides the ones above.
_TYPES = {
    "application/vnd.apache.parquet": "parquet",
    "application/x-parquet": "parquet",
    "application/parquet": "parquet",
    "application/json": "json",
}
# Biggest upload the server takes, in MB (EXUVIA_PUSH_MAX_MB).
DEFAULT_MAX_MB = 1024


class PushError(RuntimeError):
    """The push did not happen, or the data it sent could not be read."""


class UnreadablePush(ValueError):
    """The server could not read what was pushed. Its message is the
    reader's error, its type name first, as a run's error reads."""


def max_bytes() -> int:
    try:
        mb = float(os.environ.get("EXUVIA_PUSH_MAX_MB", "") or DEFAULT_MAX_MB)
    except ValueError:
        mb = DEFAULT_MAX_MB
    return int(mb * 1024 * 1024)


def format_of(fmt: str | None, content_type: str | None) -> str:
    """The format of an upload: ``fmt`` when given, else from its content
    type. ValueError when neither names parquet or JSON."""
    if fmt:
        if fmt not in FORMATS:
            raise ValueError(f"format must be parquet or json, not {fmt!r}")
        return fmt
    ct = (content_type or "").split(";")[0].strip().lower()
    if ct in _TYPES:
        return _TYPES[ct]
    raise ValueError(
        "send the data as parquet (Content-Type: application/vnd.apache.parquet) or JSON "
        "(application/json), or say which with ?format=parquet|json"
    )


# -- the hub's side ---------------------------------------------------------------------
def save_pushed(path: Path, fmt: str, out_dir: Path) -> dict[str, Any]:
    """Read an uploaded file and store it as a node output, content-addressed
    exactly as a node's return value is (runner.save_artifact). Blocking."""
    from .runner import save_artifact

    if fmt not in FORMATS:
        raise ValueError(f"format must be parquet or json, not {fmt!r}")
    try:
        if fmt == "parquet":
            # Stream row batches through ParquetWriter so large uploads never
            # materialize whole in hub memory; a file pandas wrote with a real
            # index still goes through pandas so its index becomes a column.
            # Open the file handle in Python so it closes deterministically
            # even when ParquetFile raises ArrowInvalid (on Windows an open
            # handle blocks unlinking the temporary upload; #540).
            import pyarrow as pa
            import pyarrow.parquet as pq

            with open(path, "rb") as fh, pq.ParquetFile(fh) as pf:
                schema = pf.schema_arrow
                index = (schema.pandas_metadata or {}).get("index_columns") or []
                if any(isinstance(c, str) for c in index):
                    return save_artifact(pf.read(), out_dir)
                reader = pa.RecordBatchReader.from_batches(schema, pf.iter_batches())
                try:
                    return save_artifact(reader, out_dir)
                finally:
                    reader.close()
        value: Any = json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception as e:
        if isinstance(e, ValueError) and "Duplicate column names" in str(e):
            raise
        # The upload sits in a temporary file on the server: its path means
        # nothing to whoever pushed, and says where the server keeps projects.
        # On Windows Arrow writes it with forward slashes and an OSError doubles the backslashes.
        error = str(e)
        for written in (str(path), path.as_posix(), str(path).replace("\\", "\\\\")):
            error = error.replace(written, "the pushed file")
        if "the pushed file" not in error:
            error = f"the pushed file: {error}"
        raise UnreadablePush(f"{type(e).__name__}: {error}") from None
    if value is None:
        raise ValueError("the JSON is null: nothing to store")
    return save_artifact(value, out_dir)


# -- the pushing machine's side ---------------------------------------------------------
def encode(value: Any) -> tuple[bytes, str]:
    """``value`` as the bytes to upload and their format. A path is read by
    its suffix (.parquet as it is, .csv into parquet, .json as JSON); a
    DataFrame (pandas, polars, pyarrow) becomes parquet; anything else JSON."""
    from .runner import _as_frame, _frame_for_parquet, _parquet_bytes, _parts_of, _to_json

    if isinstance(value, (str, os.PathLike)):
        path = Path(value).expanduser()
        suffix = path.suffix.lower()
        if suffix not in (".parquet", ".pq", ".csv", ".json"):
            raise PushError(f"{path}: push a .parquet, .csv or .json file, or a DataFrame from Python")
        if not path.is_file():
            raise PushError(f"no file {path}")
        if suffix == ".csv":
            import pandas as pd

            return _parquet_bytes(_frame_for_parquet(pd.read_csv(path))), "parquet"
        data = path.read_bytes()
        if suffix == ".json":
            try:
                json.loads(data)
            except ValueError as e:
                raise PushError(f"{path} is not JSON: {e}") from e
            return data, "json"
        return data, "parquet"
    frame = _as_frame(value)
    if frame is not None:
        return _parquet_bytes(_frame_for_parquet(frame)), "parquet"
    if _parts_of(value) is not None:
        raise PushError("a push is one table or one JSON value: push each table to its own push node")
    if value is None:
        raise PushError("nothing to push: the value is None")
    return _to_json(value).encode("utf-8"), "json"


def _parquet_file(value: Any) -> Path | None:
    """When ``value`` is a path to an existing Parquet file, return it so
    ``push`` can stream it from disk without buffering it in memory."""
    if not isinstance(value, (str, os.PathLike)):
        return None
    path = Path(value).expanduser()
    if path.suffix.lower() in (".parquet", ".pq") and path.is_file():
        return path
    return None


def push(
    url: str,
    node: str,
    value: Any,
    *,
    params: dict[str, Any] | None = None,
    note: str | None = None,
    token: str | None = None,
    allow_http: bool = False,
    timeout: float = 600.0,
    cascade: bool = True,
) -> dict[str, Any]:
    """Upload ``value`` as push node ``node``'s output to the exuvia at
    ``url``: a hub project (``<hub>/p/<project>``) or an ``exuvia serve``
    address. Returns the run the hub recorded, with ``cascade``: the nodes
    downstream its new output started, ``up_to_date``: those downstream
    already fresh, and ``already_running``: those a run already going
    brings up to date, ``{node: that run's id}`` (both empty from a server
    before they were told apart, which counted the second as up to date).

    ``cascade=False`` starts nothing downstream: for one of several related
    pushes, followed by ``cascade_from`` (or use ``push_many``, which does both).

    ``params``: the run parameters this output is for, when the node
    declares any (``{"as_of": "2026-11-20"}``). ``note``: a line for the
    run's log (where it came from, say). ``token``: the bearer token,
    by default ``EXUVIA_API_TOKEN`` (or the file ``EXUVIA_API_TOKEN_FILE``
    names): your own agent token from the workbench's account menu, or the
    server's. Plain http is refused unless the server is on this machine or
    ``allow_http``. Raises PushError when the push did not happen."""
    from .remote import Unreachable, auth_error

    pq_path = _parquet_file(value)
    if pq_path is not None:
        data: bytes | None = None
        fmt = "parquet"
    else:
        data, fmt = encode(value)
    query: dict[str, str] = {"format": fmt}
    if params:
        query["params"] = json.dumps(params, default=str)
    if note:
        query["note"] = note[:500]
    if not cascade:
        query["cascade"] = "false"
    try:
        with _connect(url, allow_http, "push", token, timeout) as http:
            base = http.where
            if pq_path is not None:
                with open(pq_path, "rb") as f:
                    size = os.fstat(f.fileno()).st_size
                    r = http.post(
                        f"/api/nodes/{quote(node, safe='')}/push",
                        params=query,
                        content=f,
                        headers={"Content-Type": FORMATS[fmt], "Content-Length": str(size)},
                    )
            else:
                r = http.post(
                    f"/api/nodes/{quote(node, safe='')}/push",
                    params=query,
                    content=data,
                    headers={"Content-Type": FORMATS[fmt]},
                )
    except Unreachable as e:
        raise PushError(str(e)) from e
    if r.status_code == 401:
        raise PushError(auth_error(base, r))
    if r.status_code >= 400:
        try:
            detail = str(r.json().get("detail", r.text))
        except ValueError:
            detail = r.text
        # 405: the address has a page there but not the push route (a --url without its /p/<project>).
        if r.status_code in (404, 405) and not detail.startswith("no node"):
            asked = str(r.request.url).split("?", 1)[0]
            detail = (
                f"no exuvia project at {base}, or one too old to take pushes: POST {asked} answered {r.status_code} ({detail}). "
                "--url is the project's address; a proxy in front of it must pass on "
                "POST /api/nodes/<node>/push and /api/cascade"
            )
        raise PushError(f"{base}: {detail}")
    try:
        body = r.json()
    except ValueError:  # a proxy's sign-in page, say
        kind = r.headers.get("content-type", "").split(";")[0] or "no content type"
        raise PushError(f"{base}: POST {str(r.request.url).split('?', 1)[0]} answered {r.status_code} with {kind}, "
                        "not exuvia's JSON: is --url the project's address?") from None
    if not cascade and "cascade" not in body:
        raise PushError(
            f"{base} recorded the push of {node} but is too old to hold its cascade (exuvia before "
            "`cascade=false`): what is downstream is being rebuilt from it now. Upgrade the server."
        )
    return {
        **body["run"], "cascade": body.get("cascade", []), "up_to_date": body.get("up_to_date", []),
        "already_running": body.get("already_running", {}),
    }


def cascade_from(
    url: str, nodes: list[str], *, params: dict[str, Any] | None = None, token: str | None = None,
    allow_http: bool = False, wait: float | None = None,
) -> dict[str, Any]:
    """Run what is downstream of all of ``nodes`` on the exuvia at ``url``,
    in one cascade (``POST /api/cascade``): after pushing them with
    ``cascade=False``. ``wait``: seconds to wait for it, to have its report.
    Returns the server's answer (``cascade``: the nodes it runs;
    ``up_to_date``: those downstream already fresh, and ``already_running``:
    those a run already going brings up to date, ``{node: run id}``; both
    left alone)."""
    from .remote import Unreachable, auth_error

    body: dict[str, Any] = {"nodes": list(nodes)}
    if params:
        body["params"] = json.loads(json.dumps(params, default=str))
    if wait is not None:
        body["wait"] = wait
    try:
        with _connect(url, allow_http, "push", token, (wait or 0) + 60.0) as http:
            base = http.where
            r = http.post("/api/cascade", json=body)
    except Unreachable as e:
        raise PushError(str(e)) from e
    if r.status_code == 401:
        raise PushError(auth_error(base, r))
    if r.status_code == 404 and "no node" not in r.text:
        raise PushError(f"{base} is too old to cascade from several nodes at once (POST /api/cascade): upgrade it")
    if r.status_code >= 400:
        try:
            detail = str(r.json().get("detail", r.text))
        except ValueError:
            detail = r.text
        raise PushError(f"{base}: {detail}")
    return r.json()


def push_many(
    url: str,
    values: dict[str, Any],
    *,
    params: dict[str, Any] | None = None,
    note: str | None = None,
    token: str | None = None,
    allow_http: bool = False,
    timeout: float = 600.0,
) -> dict[str, Any]:
    """Push several related push nodes' outputs (``{node: value}``, each
    value as for ``push``), then cascade once from all of them, so nothing
    downstream runs on half-updated inputs. Returns ``{"runs": {node: run},
    "cascade": [the nodes downstream it started], "up_to_date": [those
    downstream that were already fresh], "already_running": {node: the id of
    the run already going that brings it up to date}}``. A push that fails
    raises PushError before the cascade, naming the ones already recorded:
    push again (unchanged data makes the same output and costs nothing)."""
    if not values:
        raise PushError("nothing to push: give at least one node and its data")
    runs: dict[str, Any] = {}
    for node, value in values.items():
        try:
            runs[node] = push(url, node, value, params=params, note=note, token=token, allow_http=allow_http,
                              timeout=timeout, cascade=False)
        except PushError as e:
            done = f" ({', '.join(runs)} already pushed, nothing cascaded)" if runs else ""
            raise PushError(f"{node}: {e}{done}") from None
    answer = cascade_from(url, list(runs), params=params, token=token, allow_http=allow_http)
    return {
        "runs": runs, "cascade": answer.get("cascade", []), "up_to_date": answer.get("up_to_date", []),
        "already_running": answer.get("already_running", {}),
    }


def cancel_run(url: str, run_id: str, *, token: str | None = None, allow_http: bool = False) -> None:
    """Stop run ``run_id`` of the exuvia project at ``url`` (as for
    :func:`push`). Raises PushError when it could not be stopped."""
    from .remote import Unreachable, auth_error

    try:
        with _connect(url, allow_http, "cli", token, 30.0) as http:
            base = http.where
            r = http.post(f"/api/runs/{quote(run_id, safe='')}/cancel")
    except Unreachable as e:
        raise PushError(str(e)) from e
    if r.status_code == 401:
        raise PushError(auth_error(base, r))
    if r.status_code >= 400:
        raise PushError(f"{base}: HTTP {r.status_code}: {r.text[:300]}")
    if not r.json().get("ok"):
        raise PushError(f"run {run_id} is not queued or running at {base}, so there is nothing to stop")


def _connect(url: str, allow_http: bool, origin: str, token: str | None, timeout: float) -> Any:
    """remote.connect, its ValueError (a refused address, an unreadable
    token file) as a PushError."""
    from .remote import FROM_ENV, connect

    try:
        return connect(url, allow_http, origin=origin, token=token or FROM_ENV, timeout=timeout)
    except ValueError as e:
        raise PushError(str(e)) from None
