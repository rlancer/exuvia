"""What a project keeps on disk, and how (GET /api/storage).

One report for the workbench's Storage page: the size of the project's
state folder (``.exuvia/``) by what is in it, every stored output by node
(current and kept from earlier runs, until a retention policy expires them),
the Parquet files' compression from their footers, each partitioned
output's files against its compaction limit, and the records database.

Read from the disk and the records alone: no row of an output is read.
Footers are read once per file and remembered, since an output file is
named by its content and never changes. A file that is only in the remote
artifact store (``artifacts.py``) and not cached here has no size to give:
it is counted under ``remote.missing``.

``hub_report`` is the hub's admin page's Storage section: every project's
size by kind, the hub's shared folders and the disk, from the disk alone.
"""

from __future__ import annotations

import json
import os
import shutil
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import auth, outputs, partitioned
from .artifacts import (
    CACHE_GRACE_S, ArtifactStoreError, artifact_key, artifact_store, direct_read_enabled, memory_cache,
    storage_uri_visibility,
)
from .db import SQLiteDatabase
from .project import is_link
from .runner import manifest_part_rels

if TYPE_CHECKING:
    from .workspace import Workspace

# What each entry of .exuvia/ holds, in words; anything else is "Other".
STATE_LABELS = {
    "artifacts": "Node outputs",
    "parts": "Extracted parts (cache)",
    "packages": "Python packages",
    "npm": "View modules (cache)",
    "staging": "Runs being committed",
    "kept": "Rows saved by runs that did not finish",
    "exuvia.db": "Records database",
}
# State entries that can be rebuilt automatically if removed from local disk.
REBUILDABLE_LOCAL = {"parts", "packages", "npm", "staging"}
# Folders that are not the project's own files (beside .exuvia/ and any dot folder).
NOT_CODE = {"node_modules", "__pycache__"}
# Cap historical object rows returned per node to keep GET /api/storage fast.
MAX_HISTORY_OBJECTS_PER_NODE = 50

_footers: dict[tuple[str, int], dict[str, Any]] = {}
_footers_lock = threading.Lock()
_footers_kept = 50_000


def _footer(path: Path, size: int) -> dict[str, Any] | None:
    """Rows, row groups, uncompressed bytes and bytes by codec of one
    Parquet file, from its footer; None when it can't be read."""
    key = (str(path), size)
    with _footers_lock:
        hit = _footers.get(key)
    if hit is not None:
        return hit
    try:
        import pyarrow.parquet as pq

        meta = pq.ParquetFile(path).metadata
    except Exception:  # noqa: BLE001 - a file that isn't Parquet after all, or is cut short: no footer to count
        return None
    raw = 0
    codecs: dict[str, int] = {}
    for g in range(meta.num_row_groups):
        rg = meta.row_group(g)
        for c in range(rg.num_columns):
            chunk = rg.column(c)
            raw += chunk.total_uncompressed_size
            codecs[chunk.compression] = codecs.get(chunk.compression, 0) + chunk.total_compressed_size
    out = {"rows": meta.num_rows, "row_groups": meta.num_row_groups, "uncompressed_bytes": raw, "codecs": codecs}
    with _footers_lock:
        if len(_footers) >= _footers_kept:
            _footers.clear()
        _footers[key] = out
    return out


def drop_footer_cache(paths: list[str] | set[str]) -> None:
    """Remove deleted artifact paths from the in-memory Parquet footer cache."""
    if not paths:
        return
    drop = set(paths)
    with _footers_lock:
        for k in [k for k in _footers if k[0] in drop]:
            _footers.pop(k, None)


def _walk(path: Path, skip: set[str] | None = None) -> tuple[int, int, float]:
    """(bytes, files, newest modification time) under ``path``, not
    following links; entries named in ``skip`` and dot entries are left out
    when ``skip`` is given. The time is 0 when there are no files."""
    total = files = 0
    newest = 0.0
    stack = [path]
    while stack:
        here = stack.pop()
        try:
            entries = list(os.scandir(here))
        except OSError:
            continue
        for e in entries:
            if skip is not None and (e.name.startswith(".") or e.name in skip):
                continue
            try:
                if e.is_dir(follow_symlinks=False):
                    if not is_link(e.path):  # a junction
                        stack.append(Path(e.path))
                elif e.is_file(follow_symlinks=False):
                    st = e.stat(follow_symlinks=False)
                    total += st.st_size
                    files += 1
                    newest = max(newest, st.st_mtime)
            except OSError:
                continue
    return total, files, newest


def _state(
    state_dir: Path,
    labels: dict[str, str] = STATE_LABELS,
    by_node: dict[str, list[float]] | None = None,
) -> list[dict[str, Any]]:
    """Each entry of .exuvia/ by what it holds (``labels``: the entries named;
    the rest are "other"), largest first. A database's -wal and -shm files
    count with it. With ``by_node``, the outputs are measured folder by
    folder (one per node) into it: name -> [bytes, files, newest time]."""
    sizes: dict[str, list[int]] = {}
    try:
        entries = list(os.scandir(state_dir))
    except OSError:
        entries = []
    for e in entries:
        name = e.name.rsplit("-", 1)[0] if e.name.endswith((".db-wal", ".db-shm", ".db-journal")) else e.name
        key = name if name in labels else "other"
        try:
            if by_node is not None and key == "artifacts" and e.is_dir(follow_symlinks=False):
                b = n = 0
                for d in os.scandir(e.path):
                    if d.is_dir(follow_symlinks=False):
                        nb, nn, newest = _walk(Path(d.path))
                    elif d.is_file(follow_symlinks=False):
                        st = d.stat(follow_symlinks=False)
                        nb, nn, newest = st.st_size, 1, st.st_mtime
                    else:
                        continue
                    if nn:
                        by_node[d.name] = [nb, nn, newest]
                    b += nb
                    n += nn
            elif e.is_dir(follow_symlinks=False):
                b, n, _ = _walk(Path(e.path))
            elif e.is_file(follow_symlinks=False):
                b, n = e.stat(follow_symlinks=False).st_size, 1
            else:
                continue
        except OSError:
            continue
        acc = sizes.setdefault(key, [0, 0])
        acc[0] += b
        acc[1] += n
    out = [
        {"key": k, "label": labels.get(k, "Other"), "bytes": b, "files": n}
        for k, (b, n) in sizes.items()
    ]
    return sorted((p for p in out if p["files"]), key=lambda p: (-p["bytes"], p["key"]))


def _kind(name: str) -> str:
    if name.endswith(".manifest.json"):
        return "multi"
    if name.endswith((".search.parquet", ".search.xvs")):
        return "other"
    ext = name.rpartition(".")[2]
    return {"parquet": "parquet", "json": "json", "zip": "multi"}.get(ext, "other")


def can_show_uris(ident: auth.Identity | None = None) -> bool:
    """Whether the current caller may see S3 prefixes and object URIs on the
    project Storage page, respecting deployment visibility settings and share
    links (never exposes URIs on anonymous share links)."""
    mode = storage_uri_visibility()
    if mode == "off":
        return False
    who = auth.current() if ident is None else ident
    if who is not None and who.method == "link":
        return False
    if mode == "admin":
        return who is None or who.role == "admin"
    return True


def _newest(f: dict[str, Any]) -> tuple[float, str]:
    """Sorts a node's files: by when their run finished, and a partitioned
    output's chunks (which have no one run) by their last partition."""
    return f.get("finished_at") or 0, max(map(str, f["partitions"] or []), default="")


def _sum_optional(values: list[int | None]) -> tuple[int | None, bool, int]:
    """Sum known byte sizes without treating missing sizes as zero.
    Returns ``(total_or_none, all_known, unknown_count)``."""
    known = [v for v in values if v is not None]
    unknown = len(values) - len(known)
    if not values:
        return 0, True, 0
    if not known:
        return None, False, unknown
    return sum(known), unknown == 0, unknown


def report(
    ws: "Workspace", *, show_uris: bool | None = None, can_verify: bool = True, can_manage_retention: bool = True
) -> dict[str, Any]:
    """The Storage page's figures for ``ws``'s project (see the module).
    Separates durable remote S3 storage, upload status, local output cache,
    other local files, and in-memory caches without double counting.
    Blocking: call it off the event loop."""
    root = ws.project.root
    project_id = root.name
    state_dir = ws.project.state_dir
    store = ws.store
    g = ws.graph
    s3 = artifact_store()
    s3_on = s3 is not None
    uris_ok = s3_on and (can_show_uris() if show_uris is None else show_uris)

    # -- what the records say is stored, and what is current -----------------
    recorded: dict[str, dict[str, Any]] = {}  # rel path -> {node, kind, partitions, rows, finished_at, artifact_id}
    current: set[str] = set()
    latest: dict[tuple[str, str], dict[str, Any]] = {}

    def _search_rel(raw_si: Any) -> tuple[str | None, str | None]:
        if not raw_si:
            return None, None
        si = raw_si
        if isinstance(si, str):
            try:
                si = json.loads(si)
            except ValueError:
                return None, None
        if not isinstance(si, dict):
            return None, None
        rel = si.get("rel_path")
        aid = si.get("artifact_id")
        return (rel if isinstance(rel, str) and rel else None), (str(aid) if aid else None)

    for r in store.output_records():
        if r["artifact_path"]:
            recorded[r["artifact_path"]] = {
                "node": r["node"],
                "kind": _kind(r["artifact_path"]),
                "partitions": None,
                "rows": r.get("rows"),
                "finished_at": r.get("finished_at"),
                "artifact_id": r.get("artifact_id"),
            }
        si_rel, si_aid = _search_rel(r.get("search_index"))
        if si_rel:
            recorded[si_rel] = {
                "node": r["node"],
                "kind": _kind(si_rel),
                "partitions": None,
                "rows": None,
                "finished_at": r.get("finished_at"),
                "artifact_id": si_aid or Path(si_rel).stem,
            }
        latest[(r["node"], r["params_key"] or "")] = r
    chunks = store.chunk_records()
    for c in chunks:
        recorded[c["file"]] = {
            "node": c["node"],
            "kind": _kind(c["file"]),
            "partitions": _json_list(c["partitions"]),
            "rows": None,
            "finished_at": None,
            "artifact_id": Path(c["file"]).stem,
        }
    # Source files: attached by a run, or uploaded to a folder. Stored once however many
    # records name one (folders.py), so it counts for the node of the latest.
    source_files = store.active_source_files()
    for sf in source_files:
        recorded[sf["rel_path"]] = {
            "node": sf["node"],
            "kind": "other",
            "partitions": None,
            "rows": None,
            "finished_at": sf["created_at"],
            "artifact_id": sf["sha256"][:16],
        }
    by_output: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for c in chunks:
        by_output.setdefault((c["node"], c["params_key"] or ""), []).append(c)

    # -- what is on disk under .exuvia/artifacts/ ----------------------------
    stored_recs = store.stored_records() if s3_on else {}
    stored = set(stored_recs)
    failures = store.upload_failures() if s3_on else {}

    local_files: dict[str, tuple[int, str, Path]] = {}  # rel -> (size, dir_node, full_path)
    art = state_dir / "artifacts"
    try:
        node_dirs = [d for d in os.scandir(art) if d.is_dir(follow_symlinks=False)]
    except OSError:
        node_dirs = []
    for d in node_dirs:
        scan_dirs = [d.path]
        parts_dir = os.path.join(d.path, "parts")
        files_dir = os.path.join(d.path, "files")
        scan_dirs += [p for p in (parts_dir, files_dir) if os.path.isdir(p) and not os.path.islink(p)]
        for cur in scan_dirs:
            try:
                entries = [f for f in os.scandir(cur) if f.is_file(follow_symlinks=False)]
            except OSError:
                continue
            for f in entries:
                rel = f"{ws._rel(f.path)}"
                size = f.stat(follow_symlinks=False).st_size
                local_files[rel] = (size, d.name, Path(f.path))

    # -- partitioned outputs & live chunks -----------------------------------
    outputs_partitioned: list[dict[str, Any]] = []
    newest = {r["id"] for r in latest.values()}
    current.update(sf["rel_path"] for sf in source_files if sf["run_id"] in newest)
    for (node, key), r in latest.items():
        si_rel, _ = _search_rel(r.get("search_index"))
        if si_rel:
            current.add(si_rel)
        if r["version"] is None:
            if r["artifact_path"]:
                current.add(r["artifact_path"])
            continue
        version = int(r["version"] or 0)
        mine = by_output.get((node, key), [])
        live = [c for c in mine if version and c["since"] <= version and (c["until"] is None or c["until"] > version)]
        current.update(c["file"] for c in live)
        periods = set()
        merged = 0
        parts = 0
        live_files: list[dict[str, Any]] = []
        for c in live:
            vals = _json_list(c["partitions"])
            parts += len(vals)
            merged += len(vals) > 1
            if vals:
                periods.add(partitioned.period(min(vals, key=partitioned._sortable)))
            rel = c["file"]
            on_disk = rel in local_files
            local_sz = local_files[rel][0] if on_disk else 0
            srec = stored_recs.get(rel)
            dur_sz = srec["bytes"] if (srec and srec["bytes"] is not None) else (local_sz if on_disk else None)
            if s3_on:
                st_label = (
                    "uploaded" if rel in stored
                    else "failed" if rel in failures
                    else "pending" if on_disk
                    else "unaccounted"
                )
            else:
                st_label = "local_only" if on_disk else "unaccounted"
            ckey = artifact_key(project_id, rel) if uris_ok and s3 is not None else None
            live_files.append({
                "file": Path(rel).name,
                "path": rel,
                "artifact_id": Path(rel).stem,
                "partitions": vals,
                "bytes": dur_sz,
                "cached": on_disk,
                "status": st_label,
                "uri": s3.s3_uri(ckey) if (uris_ok and s3 is not None and ckey is not None) else None,
            })
        live_files.sort(key=_newest, reverse=True)
        superseded = {c["file"] for c in mine} - {c["file"] for c in live}
        outputs_partitioned.append({
            "node": node,
            "params_key": key,
            "version": version,
            "partitions": parts,
            "files": len(live),
            "merged_files": merged,
            "periods": len(periods),
            "limit": len(periods) + partitioned.COMPACT_AFTER,
            "superseded_files": len(superseded),
            "chunk_files": live_files,
        })
    outputs_partitioned.sort(key=lambda p: (p["node"], p["params_key"]))

    # -- per-node aggregation (local cache + durable + upload status) --------
    nodes: dict[str, dict[str, Any]] = {}
    node_dur_all: dict[str, list[int | None]] = {}
    node_dur_cur: dict[str, list[int | None]] = {}
    node_dur_old: dict[str, list[int | None]] = {}
    node_objects: dict[str, list[dict[str, Any]]] = {}
    node_errors: dict[str, list[dict[str, Any]]] = {}

    def row(name: str) -> dict[str, Any]:
        n = nodes.get(name)
        if n is None:
            node = g.nodes.get(name)
            n = nodes[name] = {
                "name": name,
                "exists": node is not None,
                "partitioned": bool(node and node.partition_by),
                "runs": 0,
                # Local disk cache counts (kept as `files`/`bytes` for backwards compat)
                "files": 0,
                "bytes": 0,
                "current_files": 0,
                "current_bytes": 0,
                "local_files": 0,
                "local_bytes": 0,
                # Durable (recorded) totals — survive local cache eviction
                "durable_files": 0,
                "durable_bytes": 0,
                "durable_bytes_complete": True,
                "unknown_size_files": 0,
                "durable_current_files": 0,
                "durable_current_bytes": 0,
                "durable_current_complete": True,
                "durable_earlier_files": 0,
                "durable_earlier_bytes": 0,
                "durable_earlier_complete": True,
                # Upload & cache state
                "uploaded_files": 0,
                "pending_files": 0,
                "failed_files": 0,
                "local_only_files": 0,
                "unaccounted_files": 0,
                "evictable_files": 0,
                "evictable_bytes": 0,
                "prefix_uri": s3.s3_uri(f"{project_id}/{name}/") if (uris_ok and s3 is not None) else None,
                "parquet_bytes": 0,
                "uncompressed_bytes": 0,
                "compressed_bytes": 0,
                "rows": 0,
                "kinds": {},
                "objects": [],
                "objects_total": 0,
            }
        return n

    totals = {k: {"files": 0, "bytes": 0} for k in ("parquet", "json", "multi", "other")}
    parquet = {
        "files": 0, "bytes": 0, "uncompressed_bytes": 0, "compressed_bytes": 0, "rows": 0, "row_groups": 0, "codecs": {},
    }

    # Map content-addressed local part files (.exuvia/artifacts/<node>/parts/<file>)
    # back to their owning manifest output so they are tracked, evictable when uploaded,
    # and included in local durable sizes.
    manifest_parts_local: dict[str, list[str]] = {}
    part_owners: dict[str, list[str]] = {}
    for rel in recorded:
        if not rel.endswith(".manifest.json"):
            continue
        srec = stored_recs.get(rel)
        manifest = srec.get("manifest") if srec else None
        if manifest is None and rel in local_files:
            try:
                manifest = json.loads(local_files[rel][2].read_text(encoding="utf-8"))
            except (OSError, ValueError):
                manifest = None
        part_rels = manifest_part_rels(rel, manifest)
        if not part_rels:
            continue
        for prel in part_rels:
            part_owners.setdefault(prel, []).append(rel)
        manifest_parts_local[rel] = part_rels

    # Measure files present locally on disk.
    evictable_files = evictable_bytes = 0
    pinned_files = pinned_bytes = 0
    untracked_local = 0
    for rel, (size, dir_name, full_path) in local_files.items():
        rec = recorded.get(rel)
        owners = part_owners.get(rel) or []
        name = rec["node"] if rec is not None else (recorded[owners[0]]["node"] if owners else dir_name)
        n = row(name)
        kind = rec["kind"] if rec is not None else _kind(full_path.name)
        n["files"] += 1
        n["bytes"] += size
        n["local_files"] += 1
        n["local_bytes"] += size
        n["kinds"][kind] = n["kinds"].get(kind, 0) + 1
        totals[kind]["files"] += 1
        totals[kind]["bytes"] += size
        is_current = rel in current or any(o in current for o in owners)
        if is_current:
            n["current_files"] += 1
            n["current_bytes"] += size
        is_stored_local = rel in stored or (bool(owners) and all(o in stored for o in owners))
        if s3_on and is_stored_local:
            evictable_files += 1
            evictable_bytes += size
            n["evictable_files"] += 1
            n["evictable_bytes"] += size
        else:
            pinned_files += 1
            pinned_bytes += size
        if rec is None and not owners:
            untracked_local += 1
        if kind != "parquet":
            continue
        ft = _footer(full_path, size)
        n["parquet_bytes"] += size
        parquet["files"] += 1
        parquet["bytes"] += size
        if ft is None:
            continue
        packed = sum(ft["codecs"].values())
        n["uncompressed_bytes"] += ft["uncompressed_bytes"]
        n["compressed_bytes"] += packed
        if is_current:
            n["rows"] += ft["rows"]
        parquet["uncompressed_bytes"] += ft["uncompressed_bytes"]
        parquet["compressed_bytes"] += packed
        parquet["rows"] += ft["rows"]
        parquet["row_groups"] += ft["row_groups"]
        for codec, b in ft["codecs"].items():
            parquet["codecs"][codec] = parquet["codecs"].get(codec, 0) + b

    # Measure every recorded output (durable state + upload status + exact object URIs).
    up_uploaded = up_pending = up_failed = up_local_only = up_unaccounted = 0
    dur_uploaded_all: list[int | None] = []
    dur_uploaded_cur: list[int | None] = []
    dur_uploaded_old: list[int | None] = []

    for rel, rec in recorded.items():
        name = rec["node"]
        n = row(name)
        on_disk = rel in local_files
        local_sz = local_files[rel][0] if on_disk else 0
        if on_disk and rel in manifest_parts_local:
            seen_p: set[str] = set()
            for prel in manifest_parts_local[rel]:
                if prel not in seen_p and prel in local_files:
                    seen_p.add(prel)
                    local_sz += local_files[prel][0]
        is_current = rel in current
        srec = stored_recs.get(rel)
        is_uploaded = s3_on and rel in stored
        fail = failures.get(rel) if s3_on else None

        # Durable size: recorded S3 size if uploaded with size, else local size if present, else unknown (None).
        dur_sz = srec["bytes"] if (srec is not None and srec["bytes"] is not None) else (local_sz if on_disk else None)
        if not on_disk and rec["kind"] not in n["kinds"]:
            n["kinds"][rec["kind"]] = 0

        if s3_on:
            if is_uploaded:
                status = "uploaded"
                up_uploaded += 1
                n["uploaded_files"] += 1
                dur_uploaded_all.append(dur_sz)
                (dur_uploaded_cur if is_current else dur_uploaded_old).append(dur_sz)
            elif fail is not None:
                status = "failed"
                up_failed += 1
                n["failed_files"] += 1
                if on_disk:
                    up_local_only += 1
                    n["local_only_files"] += 1
                else:
                    up_unaccounted += 1
                    n["unaccounted_files"] += 1
                node_errors.setdefault(name, []).append({
                    "path": rel,
                    "file": Path(rel).name,
                    "error": fail["error"],
                    "attempted_at": fail["attempted_at"],
                    "cached": on_disk,
                })
            elif on_disk:
                status = "pending"
                up_pending += 1
                up_local_only += 1
                n["pending_files"] += 1
                n["local_only_files"] += 1
            else:
                status = "unaccounted"
                up_unaccounted += 1
                n["unaccounted_files"] += 1
        else:
            if on_disk:
                status = "local_only"
                up_local_only += 1
                n["local_only_files"] += 1
            else:
                status = "unaccounted"
                up_unaccounted += 1
                n["unaccounted_files"] += 1

        # Durable is what S3 has, as in the project's totals (#846); with no S3, every recorded output.
        durable = is_uploaded or not s3_on
        if durable:
            n["durable_files"] += 1
            node_dur_all.setdefault(name, []).append(dur_sz)
        if is_current:
            if durable:
                n["durable_current_files"] += 1
                node_dur_cur.setdefault(name, []).append(dur_sz)
            if not on_disk and rec.get("rows") and n["rows"] == 0:
                n["rows"] += int(rec["rows"])
        elif durable:
            n["durable_earlier_files"] += 1
            node_dur_old.setdefault(name, []).append(dur_sz)

        # Build exact object URI(s) when permitted.
        uri: str | None = None
        part_uris: list[dict[str, Any]] | None = None
        if uris_ok and s3 is not None and is_uploaded:
            manifest = srec.get("manifest") if srec else None
            key = artifact_key(project_id, rel)
            if manifest and isinstance(manifest.get("parts"), list):
                if key:
                    uri = s3.s3_uri(key[:-4] + ".manifest.json" if key.endswith(".zip") else key)
                part_uris = [
                    {
                        "name": p["name"],
                        "kind": p["kind"],
                        "bytes": p.get("bytes"),
                        "uri": s3.s3_uri(p.get("key") or f"{project_id}/{name}/parts/{p['file']}"),
                    }
                    for p in manifest["parts"]
                    if isinstance(p, dict) and (p.get("key") or p.get("file"))
                ]
            elif key:
                uri = s3.s3_uri(key)

        node_objects.setdefault(name, []).append({
            "path": rel,
            "file": Path(rel).name,
            "kind": rec["kind"],
            "current": is_current,
            "status": status,
            "bytes": dur_sz,
            "cached": on_disk,
            "cached_bytes": local_sz if on_disk else 0,
            "evictable": on_disk and is_uploaded,
            "uri": uri,
            "parts": part_uris,
            "partitions": rec.get("partitions"),
            "finished_at": rec.get("finished_at"),
            "error": fail["error"] if fail else None,
            "attempted_at": fail["attempted_at"] if fail else None,
        })

    runs = store.run_counts()
    for name, count in runs.items():
        if name in g.nodes or name in nodes:
            row(name)["runs"] = count
    for name in g.nodes:
        row(name)

    attention: list[dict[str, Any]] = []
    for name, n in nodes.items():
        d_bytes, d_ok, d_unk = _sum_optional(node_dur_all.get(name, []))
        c_bytes, c_ok, _ = _sum_optional(node_dur_cur.get(name, []))
        o_bytes, o_ok, _ = _sum_optional(node_dur_old.get(name, []))
        n["durable_bytes"] = d_bytes
        n["durable_bytes_complete"] = d_ok
        n["unknown_size_files"] = d_unk
        n["durable_current_bytes"] = c_bytes
        n["durable_current_complete"] = c_ok
        n["durable_earlier_bytes"] = o_bytes
        n["durable_earlier_complete"] = o_ok
        objs = sorted(node_objects.get(name, []), key=_newest, reverse=True)
        n["objects_total"] = len(objs)
        # Keep every current + non-uploaded object, plus the latest MAX_HISTORY_OBJECTS_PER_NODE historical ones.
        important = [o for o in objs if o["current"]] + [o for o in objs if not o["current"] and o["status"] != "uploaded"]
        earlier = [o for o in objs if not o["current"] and o["status"] == "uploaded"]
        n["objects"] = important + earlier[:MAX_HISTORY_OBJECTS_PER_NODE]
        if s3_on and (n["failed_files"] or n["pending_files"] or n["unaccounted_files"]):
            attention.append({
                "node": name,
                "exists": n["exists"],
                "failed": n["failed_files"],
                "pending": n["pending_files"],
                "unaccounted": n["unaccounted_files"],
                "local_only": n["local_only_files"],
                "errors": node_errors.get(name, []),
            })
        elif not s3_on and n["unaccounted_files"]:
            attention.append({
                "node": name,
                "exists": n["exists"],
                "failed": 0,
                "pending": 0,
                "unaccounted": n["unaccounted_files"],
                "local_only": n["local_only_files"],
                "errors": [],
            })
    attention.sort(key=lambda a: (-a["failed"], -a["unaccounted"], -a["pending"], a["node"]))

    missing = [p for p in recorded if p not in local_files]
    state = _state(state_dir)
    code_bytes, code_files, _ = _walk(root, NOT_CODE)

    other_local: list[dict[str, Any]] = [
        {**p, "rebuildable": p["key"] in REBUILDABLE_LOCAL}
        for p in state
        if p["key"] != "artifacts"
    ]
    other_local.append({
        "key": "code",
        "label": "Project files",
        "bytes": code_bytes,
        "files": code_files,
        "rebuildable": False,
    })
    other_local.sort(key=lambda p: (-p["bytes"], p["key"]))

    db = store.db
    db_kind = "sqlite" if isinstance(db, SQLiteDatabase) else getattr(db, "dialect", "database")
    db_file = getattr(db, "file", None)
    in_project = bool(db_file) and Path(db_file).resolve().parent == state_dir.resolve()

    s3_all_bytes, s3_all_ok, s3_unk = _sum_optional(dur_uploaded_all)
    s3_cur_bytes, s3_cur_ok, _ = _sum_optional(dur_uploaded_cur)
    s3_old_bytes, s3_old_ok, _ = _sum_optional(dur_uploaded_old)

    s3_prefix = s3.project_uri(project_id) if s3 is not None else None
    read_prefix = s3.project_read_prefix(project_id) if s3 is not None else None
    duckdb_cache = outputs.project_cache_stats(project_id, project_root=str(root), s3_prefix=read_prefix)
    obj_cache = memory_cache().project_stats(project_id)

    sort_key = (
        (lambda n: (-(n["durable_bytes"] or 0), -n["local_bytes"], n["name"]))
        if s3_on
        else (lambda n: (-n["bytes"], n["name"]))
    )

    return {
        "generated_at": time.time(),
        "primary_store": "s3" if s3_on else "local",
        "total_bytes": sum(p["bytes"] for p in state) + code_bytes,
        "code": {"bytes": code_bytes, "files": code_files},
        "state": state,
        "other_local": other_local,
        "local_cache": {
            "files": sum(t["files"] for t in totals.values()),
            "bytes": sum(t["bytes"] for t in totals.values()),
            "evictable_files": evictable_files,
            "evictable_bytes": evictable_bytes,
            "pinned_files": pinned_files,
            "pinned_bytes": pinned_bytes,
            "grace_seconds": CACHE_GRACE_S if s3_on else None,
        },
        "uploads": {
            "uploaded": up_uploaded,
            "pending": up_pending,
            "failed": up_failed,
            "local_only": up_local_only,
            "unaccounted": up_unaccounted,
            "untracked_local": untracked_local,
            "attention": attention,
        },
        "memory_cache": {
            "direct_s3": direct_read_enabled(),
            "duckdb": duckdb_cache,
            "objects": obj_cache,
        },
        "outputs": {
            "files": sum(t["files"] for t in totals.values()),
            "bytes": sum(t["bytes"] for t in totals.values()),
            "current_files": sum(n["current_files"] for n in nodes.values()),
            "current_bytes": sum(n["current_bytes"] for n in nodes.values()),
            "by_kind": totals,
        },
        "parquet": {
            **parquet,
            "codecs": [{"codec": c, "bytes": b} for c, b in sorted(parquet["codecs"].items(), key=lambda x: -x[1])],
        },
        "nodes": sorted(nodes.values(), key=sort_key),
        "partitioned": outputs_partitioned,
        "compact_after": partitioned.COMPACT_AFTER,
        "remote": {
            "configured": s3_on,
            "uploaded": len(stored),
            "missing": len(missing),
            "show_uris": uris_ok,
            "can_verify": bool(s3_on and can_verify),
            "prefix_uri": s3_prefix if uris_ok else None,
            "direct_read": direct_read_enabled(),
            "durable": {
                "files": len(dur_uploaded_all),
                "bytes": s3_all_bytes,
                "bytes_complete": s3_all_ok,
                "unknown_files": s3_unk,
                "current_files": len(dur_uploaded_cur),
                "current_bytes": s3_cur_bytes,
                "current_bytes_complete": s3_cur_ok,
                "earlier_files": len(dur_uploaded_old),
                "earlier_bytes": s3_old_bytes,
                "earlier_bytes_complete": s3_old_ok,
            },
        },
        "database": {
            "kind": db_kind,
            "in_project": in_project,
            "bytes": next((p["bytes"] for p in state if p["key"] == "exuvia.db"), None) if in_project else None,
            "rows": store.counts(),
        },
        "retention": _retention_summary(ws, can_manage_retention),
    }


def _retention_summary(ws: "Workspace", can_manage: bool) -> dict[str, Any]:
    from .retention import BACKUP_LIMITS_NOTE, policy_of

    (exp_row,) = ws.store._q(
        "select count(*) as n from runs where project=? and expired_at is not null",
        (ws.store.scope,),
    )
    return {
        "can_manage": can_manage,
        "policy": policy_of(ws.project.config),
        "expired_runs": int(exp_row["n"] or 0),
        "audits": ws.store.retention_audits(limit=20),
        "limits": BACKUP_LIMITS_NOTE,
    }


def verify_s3(ws: "Workspace", *, show_uris: bool | None = None) -> dict[str, Any]:
    """Explicit S3 metadata verification (POST /api/storage/verify).

    Compares every recorded uploaded output for this project against S3
    HeadObject metadata (existence and byte size). Never runs automatically
    on page load, never scans the bucket, and never claims content checksums
    were verified (HEAD checks metadata only). Distinguishes absent objects
    (404) from permission errors (401/403) and unavailable storage."""
    checked_at = time.time()
    description = (
        "Checked object existence and byte size via S3 HEAD metadata for every output recorded as uploaded "
        "in this project. Content checksums (SHA-256) were not downloaded or recomputed."
    )
    s3 = artifact_store()
    if s3 is None:
        return {
            "checked_at": checked_at,
            "scope": "metadata",
            "description": description,
            "status": "not_configured",
            "checked": 0,
            "present": 0,
            "missing": 0,
            "permission_errors": 0,
            "unavailable_errors": 0,
            "size_mismatches": 0,
            "bytes": 0,
            "error": "No S3 artifact store is configured.",
            "items": [],
        }

    project_id = ws.project.root.name
    uris_ok = can_show_uris() if show_uris is None else show_uris
    stored_recs = ws.store.stored_records()

    # Build the exact list of unique expected remote objects for this project only.
    expected: list[tuple[str, str, str, int | None, bool]] = []  # (rel, node, s3_key, expected_bytes, is_manifest_part)
    seen_keys: set[str] = set()

    def _add_expected(rel: str, node: str, s3_key: str, exp_bytes: int | None, is_part: bool) -> None:
        if s3_key not in seen_keys:
            seen_keys.add(s3_key)
            expected.append((rel, node, s3_key, exp_bytes, is_part))

    for rel, rec in sorted(stored_recs.items()):
        key = artifact_key(project_id, rel)
        if key is None:
            continue
        node = rel.removeprefix(".exuvia/artifacts/").split("/", 1)[0]
        manifest = rec.get("manifest")
        if manifest and isinstance(manifest.get("parts"), list) and (key.endswith(".manifest.json") or key.endswith(".zip")):
            mkey = key[:-4] + ".manifest.json" if key.endswith(".zip") else key
            _add_expected(rel, node, mkey, None, True)
            for part in manifest["parts"]:
                if not isinstance(part, dict):
                    continue
                pkey = part.get("key") or (f"{project_id}/{node}/parts/{part['file']}" if part.get("file") else None)
                if isinstance(pkey, str) and pkey.startswith(f"{project_id}/"):
                    _add_expected(rel, node, pkey, part.get("bytes"), True)
        else:
            _add_expected(rel, node, key, rec.get("bytes"), False)

    present = missing = perm_err = unavail_err = mismatches = 0
    verified_bytes = 0
    items: list[dict[str, Any]] = []
    top_error: str | None = None
    backfill_sizes: dict[str, int] = {}

    for rel, node, s3_key, exp_bytes, is_part in expected:
        uri = s3.s3_uri(s3_key) if uris_ok else None
        try:
            meta = s3.head(s3_key)
        except ArtifactStoreError as e:
            if e.kind == "permission":
                perm_err += 1
                status = "permission_denied"
            elif e.kind == "unavailable":
                unavail_err += 1
                status = "unavailable"
            else:
                unavail_err += 1
                status = "error"
            top_error = top_error or str(e)
            items.append({
                "node": node,
                "path": rel,
                "file": s3_key.rsplit("/", 1)[-1],
                "uri": uri,
                "status": status,
                "expected_bytes": exp_bytes,
                "remote_bytes": None,
                "error": str(e),
            })
            if status in ("unavailable", "permission_denied"):
                break  # fail fast when the service is unreachable or access is denied
            continue
        if meta is None:
            missing += 1
            items.append({
                "node": node,
                "path": rel,
                "file": s3_key.rsplit("/", 1)[-1],
                "uri": uri,
                "status": "missing",
                "expected_bytes": exp_bytes,
                "remote_bytes": None,
                "error": "Object not found in S3 (404).",
            })
            continue
        remote_sz = meta.get("bytes")
        present += 1
        if remote_sz is not None:
            verified_bytes += remote_sz
            if not is_part and exp_bytes is None:
                backfill_sizes[rel] = remote_sz
        if exp_bytes is not None and remote_sz is not None and remote_sz != exp_bytes:
            mismatches += 1
            items.append({
                "node": node,
                "path": rel,
                "file": s3_key.rsplit("/", 1)[-1],
                "uri": uri,
                "status": "size_mismatch",
                "expected_bytes": exp_bytes,
                "remote_bytes": remote_sz,
                "error": f"Expected {exp_bytes} bytes, S3 reported {remote_sz} bytes.",
            })

    # Backfill missing byte counts on older pre-migration stored_artifacts rows.
    for rel, sz in backfill_sizes.items():
        ws.store.set_stored_bytes(rel, sz)

    if unavail_err:
        overall = "unavailable"
    elif perm_err:
        overall = "permission_denied"
    elif missing or mismatches:
        overall = "missing" if missing else "mismatch"
    else:
        overall = "ok"

    return {
        "checked_at": checked_at,
        "scope": "metadata",
        "description": description,
        "status": overall,
        "checked": present + missing + perm_err + unavail_err,
        "total_expected": len(expected),
        "present": present,
        "missing": missing,
        "permission_errors": perm_err,
        "unavailable_errors": unavail_err,
        "size_mismatches": mismatches,
        "bytes": verified_bytes,
        "error": top_error,
        "items": items,
    }


# What each entry of a hub's own .exuvia/ (beside its projects) holds.
HUB_LABELS = {
    "packages": "Python packages (shared)",
    "npm": "View modules (shared cache)",
    "hub.db": "Hub database",
}
# A project's .exuvia/ entries, folded into the hub page's few kinds of space.
KIND_OF = {"artifacts": "outputs", "exuvia.db": "database", "parts": "caches", "packages": "caches", "npm": "caches", "staging": "caches", "kept": "outputs"}
# How many of the hub's largest outputs (one node's, in one project) the page lists.
LARGEST_KEPT = 10


def hub_report(hub_root: Path, projects: list[dict[str, Any]]) -> dict[str, Any]:
    """The admin page's Storage figures for a hub (GET /api/admin/storage):
    each project's size by kind (outputs, its own files, its records
    database, caches, other), the hub's shared folders, the largest outputs
    on the hub, and the disk they are on. ``projects``: the hub's listing
    (``Hub.list()``), whose ids are folders under ``hub_root``.

    Sizes come from the disk alone, so no project is loaded and no record
    read. Blocking: call it off the event loop."""
    from .admin import shown_url
    from .db import database_url

    rows: list[dict[str, Any]] = []
    largest: list[dict[str, Any]] = []
    kinds = {k: {"bytes": 0, "files": 0} for k in ("outputs", "code", "database", "caches", "other")}
    for p in projects:
        root = hub_root / p["id"]
        by_node: dict[str, list[float]] = {}
        state = _state(root / ".exuvia", by_node=by_node)
        code_bytes, code_files, code_newest = _walk(root, NOT_CODE)
        mine = {k: {"bytes": 0, "files": 0} for k in kinds}
        mine["code"] = {"bytes": code_bytes, "files": code_files}
        for part in state:
            kind = KIND_OF.get(part["key"], "other")
            mine[kind]["bytes"] += part["bytes"]
            mine[kind]["files"] += part["files"]
        for k, v in mine.items():
            kinds[k]["bytes"] += v["bytes"]
            kinds[k]["files"] += v["files"]
        for node, (b, n, _) in by_node.items():
            largest.append({"project": p["id"], "node": node, "bytes": int(b), "files": int(n)})
        rows.append({
            "id": p["id"],
            "name": p.get("name") or p["id"],
            "nodes": p.get("nodes", 0),
            "bytes": sum(v["bytes"] for v in mine.values()),
            "files": sum(v["files"] for v in mine.values()),
            "kinds": mine,
            "outputs_nodes": len(by_node),
            "written_at": max((t for _, _, t in by_node.values()), default=0) or None,
            "code_changed_at": code_newest or None,
        })
    rows.sort(key=lambda r: (-r["bytes"], r["id"]))
    largest.sort(key=lambda r: (-r["bytes"], r["project"], r["node"]))

    # The hub's own folder beside the projects: shared installs and the hub's database.
    shared = _state(hub_root / ".exuvia", HUB_LABELS)
    projects_bytes = sum(r["bytes"] for r in rows)
    shared_bytes = sum(s["bytes"] for s in shared)
    try:
        du = shutil.disk_usage(hub_root)
        disk: dict[str, int] | None = {"total": du.total, "used": du.used, "free": du.free}
    except OSError:
        disk = None

    db = database_url()
    if not db:
        db_where = "a SQLite file in each project"
    elif db.startswith("sqlite"):
        db_where = f"SQLite at {db.split(':///', 1)[-1]}"
    else:
        db_where = shown_url(db)
    store = os.environ.get("EXUVIA_ARTIFACT_STORE", "").strip()
    return {
        "generated_at": time.time(),
        "total_bytes": projects_bytes + shared_bytes,
        "projects_bytes": projects_bytes,
        "shared_bytes": shared_bytes,
        "disk": disk,
        "kinds": kinds,
        "shared": shared,
        "projects": rows,
        "largest": largest[:LARGEST_KEPT],
        "database": {"shared": bool(db), "where": db_where},
        "artifact_store": {"configured": artifact_store() is not None, "where": shown_url(store) if store else None},
    }


def _json_list(text: str | None) -> list[str]:
    try:
        out = json.loads(text or "[]")
    except ValueError:
        return []
    return [str(v) for v in out] if isinstance(out, list) else []
