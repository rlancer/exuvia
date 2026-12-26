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
One push on its own cascades only when its output is new.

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


class SchemaViolation(ValueError):
    """The pushed output does not match the push node's declared schema (#740)."""


def _type_matches(declared: str, actual: str) -> bool:
    want = declared.strip().lower()
    got = (actual or "").strip().lower()
    if want in ("any", "*"):
        return True
    if want == got:
        return True
    # Strip parameters like DECIMAL(10,2) or TIMESTAMP WITH TIME ZONE
    base = got.split("(")[0].strip()
    if want == base:
        return True
    int_types = {"tinyint", "smallint", "integer", "int", "int8", "int16", "int32", "int64", "bigint", "hugeint",
                 "utinyint", "usmallint", "uinteger", "ubigint", "uint8", "uint16", "uint32", "uint64"}
    float_types = {"float", "float32", "float64", "double", "real", "decimal", "numeric", "halffloat"}
    str_types = {"varchar", "string", "text", "utf8", "large_string", "large_utf8", "char"}
    bool_types = {"bool", "boolean"}
    date_types = {"date", "date32", "date64"}
    ts_types = {"timestamp", "timestamp_ns", "timestamp_us", "timestamp_ms", "timestamp_s",
                "timestamp with time zone", "timestamptz", "datetime"}
    if want in ("int", "integer", "bigint", "int64", "int32"):
        return base in int_types
    if want in ("float", "double", "real", "decimal"):
        return base in float_types
    if want in ("number", "numeric"):
        return base in int_types or base in float_types
    if want in ("str", "string", "varchar", "text"):
        return base in str_types
    if want in ("bool", "boolean"):
        return base in bool_types
    if want == "date":
        return base in date_types
    if want in ("timestamp", "datetime", "timestamptz"):
        return base in ts_types or base.startswith("timestamp")
    return False


def validate_push_schema(
    node_name: str,
    declared: dict[str, str] | None,
    kind: str | None,
    actual_schema: list[dict[str, Any]] | None,
) -> None:
    """Validate a pushed table against ``node.schema`` (``{col: type}``)."""
    if not declared:
        return
    if kind != "table":
        raise SchemaViolation(
            f"{node_name} declares a table schema ({', '.join(declared)}), but pushed data is {kind}"
        )
    actual = {c["name"]: str(c.get("type") or "") for c in (actual_schema or []) if isinstance(c, dict) and "name" in c}
    missing = [col for col in declared if col not in actual]
    if missing:
        raise SchemaViolation(
            f"{node_name} schema requires column(s) {', '.join(missing)} "
            f"(pushed columns: {', '.join(actual) or 'none'})"
        )
    mismatched: list[str] = []
    for col, want in declared.items():
        got = actual[col]
        if not _type_matches(want, got):
            mismatched.append(f"`{col}` expected {want}, got {got}")
    if mismatched:
        raise SchemaViolation(f"{node_name} schema mismatch: {'; '.join(mismatched)}")


def encode_retract_keys(keys_value: Any) -> list[dict[str, Any]]:
    """Convert retraction keys (list of dicts, DataFrame, or .json/.csv/.parquet
    path) into a JSON-serializable list of key mappings."""
    from .runner import _as_frame

    if isinstance(keys_value, (str, os.PathLike)):
        path = Path(keys_value).expanduser()
        if not path.is_file():
            raise PushError(f"no file {path}")
        suffix = path.suffix.lower()
        if suffix == ".json":
            try:
                loaded = json.loads(path.read_text(encoding="utf-8"))
            except ValueError as e:
                raise PushError(f"{path} is not JSON: {e}") from e
            if not isinstance(loaded, list):
                raise PushError(f"{path}: retract keys JSON must be a list of objects")
            return encode_retract_keys(loaded)
        if suffix == ".csv":
            import pandas as pd

            return encode_retract_keys(pd.read_csv(path))
        if suffix in (".parquet", ".pq"):
            import pyarrow.parquet as pq

            return encode_retract_keys(pq.read_table(path))
        raise PushError(f"{path}: retract keys must be a .json, .csv, or .parquet file")
    frame = _as_frame(keys_value)
    if frame is not None:
        if hasattr(frame, "to_pylist"):
            rows = frame.to_pylist()
        elif hasattr(frame, "to_dict"):
            rows = frame.to_dict(orient="records")
        else:
            rows = list(frame)
        return encode_retract_keys(rows)
    if isinstance(keys_value, list):
        out: list[dict[str, Any]] = []
        for idx, item in enumerate(keys_value):
            if not isinstance(item, dict):
                raise PushError(f"retract entry {idx} must be a dict of partition/key columns")
            out.append({str(k): (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in item.items()})
        return out
    raise PushError("retract keys must be a list of dicts, a DataFrame, or a .json/.csv/.parquet path")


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


def encode_drop_partitions(values: Any) -> list[str]:
    """Convert partition values to drop into a deduplicated JSON-serializable
    list of canonical partition strings."""
    from .partitioned import PartitionError, normalize_drop_partitions

    try:
        return normalize_drop_partitions(values)
    except PartitionError as e:
        raise PushError(str(e)) from e


def push(
    url: str,
    node: str,
    value: Any = None,
    *,
    params: dict[str, Any] | None = None,
    note: str | None = None,
    token: str | None = None,
    allow_http: bool = False,
    timeout: float = 600.0,
    cascade: bool = True,
    retract: Any = None,
    drop_partitions: Any = None,
) -> dict[str, Any]:
    """Upload ``value`` as push node ``node``'s output to the exuvia at
    ``url``: a hub project (``<hub>/p/<project>``) or an ``exuvia serve``
    address. Returns the run the hub recorded, with ``receipt`` and, as
    ``cascade_from`` answers, ``cascade``, ``up_to_date`` and
    ``already_running``. Those three are empty when the data is what was there
    already (``receipt["changed"]`` is false): the hub then starts nothing
    downstream, not even what is stale.

    Pass ``retract`` (list of ``{partition_col, key_col}`` dicts, DataFrame,
    or JSON/CSV/Parquet path) on a keyed ``merge=True`` push node to withdraw
    specific keys—either alone (``value=None``) or combined with an upsert
    in ``value`` (#741).

    Pass ``drop_partitions`` (sequence of partition values) on a partitioned
    push node to drop whole stored partitions—either alone (``value=None``)
    or combined with new rows in ``value`` (#851)."""
    import base64

    from .remote import Unreachable, auth_error

    retract_keys = encode_retract_keys(retract) if retract is not None else None
    drop_parts = encode_drop_partitions(drop_partitions) if drop_partitions is not None else None
    if value is None:
        if retract_keys is None and drop_parts is None:
            raise PushError("nothing to push: give a value, retract keys, or drop_partitions")
        if retract_keys is not None:
            payload: dict[str, Any] = {"keys": retract_keys, "cascade": cascade}
            if drop_parts is not None:
                payload["drop_partitions"] = drop_parts
            if params:
                payload["params"] = json.loads(json.dumps(params, default=str))
            if note:
                payload["note"] = note[:500]
            return _post_retract(url, node, payload, token=token, allow_http=allow_http, timeout=timeout)
        query: dict[str, str] = {"drop_partitions": json.dumps(drop_parts, separators=(",", ":"))}
        if params:
            query["params"] = json.dumps(params, default=str)
        if note:
            query["note"] = note[:500]
        if not cascade:
            query["cascade"] = "false"
        pq_path = None
        data: bytes | None = b""
        fmt = "json"
    else:
        pq_path = _parquet_file(value)
        if pq_path is not None:
            data = None
            fmt = "parquet"
        else:
            data, fmt = encode(value)

        retract_json = json.dumps(retract_keys, separators=(",", ":")) if retract_keys is not None else None
        if retract_json is not None and len(retract_json) > 2000:
            if fmt != "parquet":
                raise PushError("retract is only supported on keyed merge table push nodes (parquet)")
            raw_pq = pq_path.read_bytes() if pq_path is not None else (data or b"")
            payload = {
                "keys": retract_keys,
                "upsert_parquet_b64": base64.b64encode(raw_pq).decode("ascii"),
                "cascade": cascade,
            }
            if drop_parts is not None:
                payload["drop_partitions"] = drop_parts
            if params:
                payload["params"] = json.loads(json.dumps(params, default=str))
            if note:
                payload["note"] = note[:500]
            return _post_retract(url, node, payload, token=token, allow_http=allow_http, timeout=timeout)

        query = {"format": fmt}
        if params:
            query["params"] = json.dumps(params, default=str)
        if note:
            query["note"] = note[:500]
        if not cascade:
            query["cascade"] = "false"
        if retract_json is not None:
            query["retract"] = retract_json
        if drop_parts is not None:
            query["drop_partitions"] = json.dumps(drop_parts, separators=(",", ":"))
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
    out = {
        **body["run"], "cascade": body.get("cascade", []), "up_to_date": body.get("up_to_date", []),
        "already_running": body.get("already_running", {}),
    }
    if "receipt" in body:
        out["receipt"] = body["receipt"]
    return out


def _post_retract(
    url: str,
    node: str,
    payload: dict[str, Any],
    *,
    token: str | None = None,
    allow_http: bool = False,
    timeout: float = 600.0,
) -> dict[str, Any]:
    from .remote import Unreachable, auth_error

    try:
        with _connect(url, allow_http, "push", token, timeout) as http:
            base = http.where
            r = http.post(f"/api/nodes/{quote(node, safe='')}/retract", json=payload)
    except Unreachable as e:
        raise PushError(str(e)) from e
    if r.status_code == 401:
        raise PushError(auth_error(base, r))
    if r.status_code >= 400:
        try:
            detail = str(r.json().get("detail", r.text))
        except ValueError:
            detail = r.text
        raise PushError(f"{base}: {detail}")
    body = r.json()
    out = {
        **body["run"], "cascade": body.get("cascade", []), "up_to_date": body.get("up_to_date", []),
        "already_running": body.get("already_running", {}),
    }
    if "receipt" in body:
        out["receipt"] = body["receipt"]
    return out


def retract_push(
    url: str,
    node: str,
    keys: Any,
    *,
    params: dict[str, Any] | None = None,
    note: str | None = None,
    token: str | None = None,
    allow_http: bool = False,
    timeout: float = 600.0,
    cascade: bool = True,
) -> dict[str, Any]:
    """Explicitly retract keyed rows from a keyed merge push node (#741)."""
    retract_keys = encode_retract_keys(keys)
    payload: dict[str, Any] = {"keys": retract_keys, "cascade": cascade}
    if params:
        payload["params"] = json.loads(json.dumps(params, default=str))
    if note:
        payload["note"] = note[:500]
    return _post_retract(url, node, payload, token=token, allow_http=allow_http, timeout=timeout)


retract = retract_push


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


def _push_many_atomic(
    url: str,
    values: dict[str, Any],
    *,
    params: dict[str, Any] | None = None,
    note: str | None = None,
    token: str | None = None,
    allow_http: bool = False,
    timeout: float = 600.0,
    cascade: bool = True,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    from .remote import Unreachable, auth_error

    prepared: dict[str, tuple[Path | None, bytes | None, str]] = {}
    for node, value in values.items():
        pq_path = _parquet_file(value)
        if pq_path is not None:
            prepared[node] = (pq_path, None, "parquet")
        else:
            data, fmt = encode(value)
            prepared[node] = (None, data, fmt)

    start_body: dict[str, Any] = {"nodes": list(values)}
    if params:
        start_body["params"] = json.loads(json.dumps(params, default=str))
    if note:
        start_body["note"] = note[:500]
    if idempotency_key:
        start_body["idempotency_key"] = idempotency_key

    def _err(base: str, r: Any) -> PushError:
        if r.status_code == 401:
            return PushError(auth_error(base, r))
        try:
            detail = str(r.json().get("detail", r.text))
        except ValueError:
            detail = r.text
        return PushError(f"{base}: {detail}")

    try:
        with _connect(url, allow_http, "push", token, timeout) as http:
            base = http.where
            r = http.post("/api/push-batches", json=start_body)
            if r.status_code >= 400:
                raise _err(base, r)
            batch = r.json()
            if batch.get("status") == "committed" and batch.get("result"):
                return batch["result"]
            batch_id = batch["batch_id"]
            try:
                for node, (pq_path, data, fmt) in prepared.items():
                    if pq_path is not None:
                        with open(pq_path, "rb") as f:
                            size = os.fstat(f.fileno()).st_size
                            ur = http.post(
                                f"/api/push-batches/{quote(batch_id, safe='')}/nodes/{quote(node, safe='')}",
                                params={"format": fmt},
                                content=f,
                                headers={"Content-Type": FORMATS[fmt], "Content-Length": str(size)},
                            )
                    else:
                        ur = http.post(
                            f"/api/push-batches/{quote(batch_id, safe='')}/nodes/{quote(node, safe='')}",
                            params={"format": fmt},
                            content=data,
                            headers={"Content-Type": FORMATS[fmt]},
                        )
                    if ur.status_code >= 400:
                        raise _err(base, ur)
                cr = http.post(
                    f"/api/push-batches/{quote(batch_id, safe='')}/commit",
                    json={"cascade": cascade},
                )
                if cr.status_code >= 400:
                    raise _err(base, cr)
                return cr.json()
            except Exception:
                try:
                    http.delete(f"/api/push-batches/{quote(batch_id, safe='')}")
                except Exception:  # noqa: BLE001 - best-effort cleanup of staged batch on failure
                    pass
                raise
    except Unreachable as e:
        raise PushError(str(e)) from e


def push_many(
    url: str,
    values: dict[str, Any],
    *,
    params: dict[str, Any] | None = None,
    note: str | None = None,
    token: str | None = None,
    allow_http: bool = False,
    timeout: float = 600.0,
    cascade: bool = True,
    atomic: bool = False,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    """Push several related push nodes' outputs (``{node: value}``, each
    value as for ``push``), then cascade once from all of them, so nothing
    downstream runs on half-updated inputs. That cascade is asked for also
    when none of the data changed. Returns ``{"runs": {node: run}}`` with
    what ``cascade_from`` answers.

    With ``atomic=True`` (#743), all targets are validated and staged first,
    then flipped into the visible snapshot together in one commit: if any
    target fails, none of the inputs change. The cascade is then from the nodes
    whose output is new, so there is none when nothing changed. Pass
    ``idempotency_key`` to make retries safe after a lost response."""
    if not values:
        raise PushError("nothing to push: give at least one node and its data")
    if atomic:
        return _push_many_atomic(
            url, values, params=params, note=note, token=token, allow_http=allow_http,
            timeout=timeout, cascade=cascade, idempotency_key=idempotency_key,
        )
    runs: dict[str, Any] = {}
    for node, value in values.items():
        try:
            runs[node] = push(url, node, value, params=params, note=note, token=token, allow_http=allow_http,
                              timeout=timeout, cascade=False)
        except PushError as e:
            done = f" ({', '.join(runs)} already pushed, nothing cascaded)" if runs else ""
            raise PushError(f"{node}: {e}{done}") from None
    if not cascade:
        return {"runs": runs, "cascade": [], "up_to_date": [], "already_running": {}}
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


def push_file(
    node: str,
    content: bytes | bytearray | memoryview | str | Path,
    *,
    filename: str | None = None,
    media_type: str | None = None,
    source_key: str | None = None,
    url: str | None = None,
    project: str | None = None,
    params: dict[str, Any] | None = None,
    note: str | None = None,
    cascade: bool = True,
    stage: bool = False,
    run_id: str | None = None,
    token: str | None = None,
    allow_http: bool = False,
    timeout: float = 300.0,
) -> dict[str, Any]:
    """Upload raw versioned source file bytes of any type to push node ``node`` (#737)."""
    from .remote import Unreachable, auth_error

    if isinstance(content, Path):
        raw = content.read_bytes()
        fname = filename or content.name
    elif isinstance(content, (bytes, bytearray, memoryview)):
        raw = bytes(content)
        fname = filename or "file.bin"
    elif isinstance(content, str):
        raw = content.encode("utf-8")
        fname = filename or "file.txt"
    else:
        raise PushError(f"push_file takes bytes, str, or Path, not {type(content).__name__}")

    target_url = (url or os.environ.get("EXUVIA_URL") or "").rstrip("/")
    if not target_url:
        raise PushError("pass url= or set EXUVIA_URL")
    if project:
        target_url = f"{target_url}/p/{quote(project, safe='')}"

    query: dict[str, Any] = {"filename": fname, "cascade": "true" if cascade else "false"}
    if media_type:
        query["media_type"] = media_type
    if source_key:
        query["source_key"] = source_key
    if params is not None:
        query["params"] = json.dumps(params)
    if note:
        query["note"] = note
    if stage:
        query["stage"] = "true"
    if run_id:
        query["run_id"] = run_id

    headers = {"Content-Type": media_type or "application/octet-stream"}
    try:
        with _connect(target_url, allow_http, "push", token, timeout) as http:
            base = http.where
            r = http.post(f"/api/nodes/{quote(node, safe='')}/files", params=query, content=raw, headers=headers)
    except Unreachable as e:
        raise PushError(str(e)) from e
    if r.status_code == 401:
        raise PushError(auth_error(base, r))
    if r.status_code >= 400:
        raise PushError(f"{base}: HTTP {r.status_code}: {r.text[:400]}")
    return r.json()


def _connect(url: str, allow_http: bool, origin: str, token: str | None, timeout: float) -> Any:
    """remote.connect, its ValueError (a refused address, an unreadable
    token file) as a PushError."""
    from .remote import FROM_ENV, connect

    try:
        return connect(url, allow_http, origin=origin, token=token or FROM_ENV, timeout=timeout)
    except ValueError as e:
        raise PushError(str(e)) from None
