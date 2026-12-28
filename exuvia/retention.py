"""Superseded output retention and expiration (#742).

By default exuvia keeps every run's output permanently. An authorized project
owner or hub administrator can configure a retention policy (project default
and/or per-node rules in ``exuvia.json``), preview its exact effects before
applying, and expire superseded outputs while keeping the project, code,
current outputs, and run audit metadata intact.

Invariants:
- The current output (latest successful run per ``(node, params_key)``) is
  never expired.
- Runs pinned by timeline posts (``posts.view`` or ``posts.run_id``) are
  identified and protected.
- Shared content-addressed artifacts, multi-output parts, source files, and
  shared partitioned chunk files still needed by any kept/current run are
  never deleted.
- After expiration, historical reads and downloads raise
  :class:`OutputExpiredError` (HTTP 410 Gone) rather than 404 or 500.
- All relevant caches (DuckDB connection pools, shared DuckDB preview readers,
  in-memory small-object cache, Parquet footer cache, view response cache) are
  invalidated.
- Every application records an audit entry in ``retention_audits`` without
  retaining any expired payload data.
"""

from __future__ import annotations

import json
import shutil
import time
from contextlib import suppress
from typing import TYPE_CHECKING, Any

from . import auth, outputs
from .artifacts import ArtifactStoreError, artifact_key, artifact_store, memory_cache
from .runner import is_manifest, manifest_part_rels, read_manifest

if TYPE_CHECKING:
    from .workspace import Workspace


class OutputExpiredError(LookupError):
    """A historical run's output payload was expired by a retention policy (#742)."""


BACKUP_LIMITS_NOTE = (
    "Live expiration reclaims unreferenced local files, object-store artifacts, and server caches. "
    "It cannot retroactively erase copies already written to offline project/hub exports, external "
    "published destinations, static published views, object-store versioning/backups, or client HTTP caches."
)


def normalize_rule(raw: Any) -> dict[str, Any] | None:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError("a retention rule must be an object with optional keep_versions and/or max_age_days")
    unknown = set(raw) - {"keep_versions", "max_age_days"}
    if unknown:
        raise ValueError(f"unknown retention rule field(s): {', '.join(sorted(unknown))}")
    out: dict[str, Any] = {}
    if raw.get("keep_versions") is not None:
        kv = raw["keep_versions"]
        if isinstance(kv, bool) or not isinstance(kv, int) or kv < 1:
            raise ValueError("keep_versions must be an integer >= 1 (current output is always kept)")
        out["keep_versions"] = kv
    if raw.get("max_age_days") is not None:
        ma = raw["max_age_days"]
        if isinstance(ma, bool) or not isinstance(ma, (int, float)) or ma < 0:
            raise ValueError("max_age_days must be a number >= 0")
        out["max_age_days"] = float(ma)
    return out or None


def normalize_policy(raw: Any) -> dict[str, Any]:
    """Validate and normalize a retention policy object.

    Shape: ``{"default": {keep_versions?, max_age_days?} | None, "nodes": {name: rule}}``.
    Also accepts shorthand ``{"keep_versions": ..., "max_age_days": ...}`` as ``default``.
    """
    if raw is None:
        return {"default": None, "nodes": {}}
    if not isinstance(raw, dict):
        raise ValueError("retention policy must be a JSON object")
    if "keep_versions" in raw or "max_age_days" in raw:
        if "default" in raw or "nodes" in raw:
            raise ValueError("pass either {default, nodes} or shorthand {keep_versions, max_age_days}, not both")
        return {"default": normalize_rule(raw), "nodes": {}}
    unknown = set(raw) - {"default", "nodes"}
    if unknown:
        raise ValueError(f"unknown retention policy field(s): {', '.join(sorted(unknown))}")
    default_rule = normalize_rule(raw.get("default"))
    raw_nodes = raw.get("nodes") or {}
    if not isinstance(raw_nodes, dict):
        raise ValueError("retention.nodes must be an object mapping node names to rules")
    nodes: dict[str, dict[str, Any]] = {}
    for name, rule in raw_nodes.items():
        if not isinstance(name, str) or not name.strip():
            raise ValueError(f"invalid node name in retention.nodes: {name!r}")
        norm = normalize_rule(rule)
        if norm is not None:
            nodes[name.strip()] = norm
    return {"default": default_rule, "nodes": nodes}


def policy_of(config: dict[str, Any] | None) -> dict[str, Any]:
    raw = (config or {}).get("retention")
    if not raw:
        return {"default": None, "nodes": {}}
    try:
        return normalize_policy(raw)
    except ValueError:
        return {"default": None, "nodes": {}}


def _rule_for(policy: dict[str, Any], node: str) -> dict[str, Any] | None:
    if node in (policy.get("nodes") or {}):
        return policy["nodes"][node]
    return policy.get("default")


def _run_artifact_paths(
    ws: "Workspace",
    run: dict[str, Any],
    stored_recs: dict[str, dict[str, Any]],
    chunk_rows: list[dict[str, Any]],
    sf_by_run: dict[str, list[dict[str, Any]]],
) -> tuple[set[str], set[str]]:
    """Return ``(artifact_and_part_paths, partition_chunk_paths)`` referenced by ``run``."""
    non_part: set[str] = set()
    part_chunks: set[str] = set()

    rel = run.get("artifact_path")
    if rel:
        non_part.add(rel)
        rec = stored_recs.get(rel)
        if rec and rec.get("manifest"):
            non_part.update(manifest_part_rels(rel, rec["manifest"]))
        elif is_manifest(rel):
            local = ws.project.root / rel
            if local.is_file():
                with suppress(OSError, ValueError):
                    non_part.update(manifest_part_rels(rel, read_manifest(local)))

    ver = run.get("version")
    if ver is not None and ver > 0 and run.get("partition_by"):
        node = run["node"]
        pkey = run.get("params_key") or ""
        for ch in chunk_rows:
            if ch["node"] == node and (ch.get("params_key") or "") == pkey:
                since = int(ch["since"])
                until = ch.get("until")
                if since <= ver and (until is None or int(until) > ver):
                    part_chunks.add(ch["file"])

    for sf in sf_by_run.get(run["id"], ()):
        if sf.get("rel_path"):
            non_part.add(sf["rel_path"])

    si = run.get("search_index")
    if isinstance(si, str) and si:
        with suppress(ValueError):
            si = json.loads(si)
    if isinstance(si, dict) and si.get("rel_path"):
        non_part.add(si["rel_path"])

    return non_part, part_chunks


def _pinned_run_ids(ws: "Workspace") -> dict[str, list[str]]:
    """Map ``run_id -> [post_id, ...]`` for runs pinned by timeline posts."""
    pinned: dict[str, list[str]] = {}
    rows = ws.store._q("select id, run_id, view from posts where project=?", (ws.store.scope,))
    for r in rows:
        pid = r["id"]
        if r.get("run_id"):
            pinned.setdefault(r["run_id"], []).append(pid)
        if r.get("view"):
            with suppress(ValueError, TypeError):
                view_snap = json.loads(r["view"])
                for out in (view_snap.get("outputs") or {}).values():
                    rid = out.get("run_id") if isinstance(out, dict) else None
                    if rid:
                        pinned.setdefault(rid, []).append(pid)
    return {rid: sorted(set(pids)) for rid, pids in pinned.items()}


def _published_targets(ws: "Workspace", scope_node: str | None = None) -> list[dict[str, Any]]:
    where = "project=?"
    args: list[Any] = [ws.store.scope]
    if scope_node:
        where += " and node=?"
        args.append(scope_node)
    rows = ws.store._q(
        f"select distinct node, target from published where {where} order by node, target",
        tuple(args),
    )
    return [{"node": r["node"], "target": r["target"]} for r in rows]


def _analyze(
    ws: "Workspace",
    policy: dict[str, Any],
    *,
    scope_node: str | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    now = time.time() if now is None else now
    all_runs = ws.store._q(
        "select id, node, params_key, status, finished_at, artifact_id, artifact_path, "
        "kind, rows, version, partition_by, expired_at, expired_by, search_index "
        "from runs where project=? order by finished_at desc, id desc",
        (ws.store.scope,),
    )
    stored_recs = ws.store.stored_records()
    chunk_rows = ws.store.chunk_records()
    sf_rows = ws.store._q(
        "select id, run_id, node, rel_path, size, expired_at from source_files where project=?",
        (ws.store.scope,),
    )
    sf_by_run: dict[str, list[dict[str, Any]]] = {}
    for sf in sf_rows:
        if sf.get("expired_at") is None:
            sf_by_run.setdefault(sf["run_id"], []).append(sf)

    pinned_map = _pinned_run_ids(ws)
    in_flight_nodes = sorted({
        r["node"] for r in all_runs
        if r.get("status") in ("queued", "running") and (scope_node is None or r["node"] == scope_node)
    })

    # Group all non-expired successful runs by (node, params_key), newest first.
    active_success = [r for r in all_runs if r.get("status") == "success" and r.get("expired_at") is None]
    by_group: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for r in active_success:
        by_group.setdefault((r["node"], r.get("params_key") or ""), []).append(r)

    current_ids: set[str] = set()
    current_outputs: list[dict[str, Any]] = []
    for (node, pkey), grp in by_group.items():
        cur = grp[0]
        current_ids.add(cur["id"])
        if scope_node is None or node == scope_node:
            current_outputs.append({
                "run_id": cur["id"],
                "node": node,
                "params_key": pkey,
                "artifact_id": cur.get("artifact_id"),
                "reason": "current output (always protected)",
            })

    expiring_runs: list[dict[str, Any]] = []
    expiring_ids: set[str] = set()
    pinned_retained: list[dict[str, Any]] = []

    for (node, pkey), grp in sorted(by_group.items()):
        if scope_node is not None and node != scope_node:
            continue
        rule = _rule_for(policy, node)
        if not rule:
            continue
        keep_versions = rule.get("keep_versions")
        max_age_days = rule.get("max_age_days")
        for rank, r in enumerate(grp, start=1):
            if rank == 1:
                continue  # Current output is ALWAYS protected.
            by_ver = keep_versions is not None and rank > keep_versions
            finished = float(r.get("finished_at") or 0.0)
            by_age = max_age_days is not None and finished > 0 and (now - finished) > (max_age_days * 86400.0)
            if not (by_ver or by_age):
                continue
            if r["id"] in pinned_map:
                pinned_retained.append({
                    "run_id": r["id"],
                    "node": node,
                    "params_key": pkey,
                    "post_ids": pinned_map[r["id"]],
                    "reason": "pinned by timeline post",
                })
                continue
            reasons = []
            if by_ver:
                reasons.append(f"rank {rank} exceeds keep_versions={keep_versions}")
            if by_age:
                reasons.append(f"older than max_age_days={max_age_days:g}")
            expiring_ids.add(r["id"])
            expiring_runs.append({
                "run_id": r["id"],
                "node": node,
                "params_key": pkey,
                "artifact_id": r.get("artifact_id"),
                "finished_at": r.get("finished_at"),
                "kind": r.get("kind"),
                "rows": r.get("rows"),
                "reasons": reasons,
            })

    # Compute kept vs expiring artifact references across the ENTIRE project
    # so cross-run deduplication and shared partitions are never violated.
    kept_non_part: set[str] = set()
    kept_part_chunks: set[str] = set()
    kept_artifact_ids: set[tuple[str, str]] = set()
    kept_versions_by_group: dict[tuple[str, str], set[int]] = {}
    for r in active_success:
        if r["id"] in expiring_ids:
            continue
        np_paths, pc_paths = _run_artifact_paths(ws, r, stored_recs, chunk_rows, sf_by_run)
        kept_non_part.update(np_paths)
        kept_part_chunks.update(pc_paths)
        if r.get("artifact_id"):
            kept_artifact_ids.add((r["node"], r["artifact_id"]))
        if r.get("version") is not None and r["version"] > 0:
            kept_versions_by_group.setdefault((r["node"], r.get("params_key") or ""), set()).add(int(r["version"]))

    # Files are shared by what they contain (folders.py), so an upload waiting to
    # be added, or in a run that failed, may be all that needs the bytes.
    kept_non_part.update(
        sf["rel_path"] for sf in sf_rows if sf.get("expired_at") is None and sf["run_id"] not in expiring_ids
    )
    still_used = kept_non_part | kept_part_chunks

    cand_non_part: set[str] = set()
    cand_part_chunks: set[str] = set()
    expiring_artifact_ids: set[tuple[str, str]] = set()
    for r in active_success:
        if r["id"] not in expiring_ids:
            continue
        np_paths, pc_paths = _run_artifact_paths(ws, r, stored_recs, chunk_rows, sf_by_run)
        cand_non_part.update(np_paths)
        cand_part_chunks.update(pc_paths)
        if r.get("artifact_id"):
            expiring_artifact_ids.add((r["node"], r["artifact_id"]))

    shared_artifacts = sorted(cand_non_part & still_used)
    shared_partitions = sorted(cand_part_chunks & still_used)
    reclaimable = sorted((cand_non_part | cand_part_chunks) - still_used)

    # Measure local & remote bytes to be reclaimed.
    local_reclaimable: list[str] = []
    remote_reclaimable: list[str] = []
    reclaimable_bytes = 0
    for rel in reclaimable:
        p = ws.project.root / rel
        if p.is_file():
            local_reclaimable.append(rel)
            with suppress(OSError):
                reclaimable_bytes += p.stat().st_size
        rec = stored_recs.get(rel)
        if rec is not None:
            remote_reclaimable.append(rel)
            if not p.is_file() and rec.get("bytes"):
                reclaimable_bytes += int(rec["bytes"])
        else:
            # Also check if rel is a part file whose owning manifest is in stored_recs
            if "/parts/" in rel and artifact_store() is not None:
                remote_reclaimable.append(rel)

    # Cache artifacts (extracted legacy parts & staged download zips) for expiring-only artifact_ids.
    stale_artifact_ids = sorted(expiring_artifact_ids - kept_artifact_ids)
    published = _published_targets(ws, scope_node)

    return {
        "now": now,
        "scope_node": scope_node,
        "policy": policy,
        "expiring_runs": expiring_runs,
        "expiring_ids": expiring_ids,
        "kept_versions_by_group": kept_versions_by_group,
        "reclaimable_paths": reclaimable,
        "local_reclaimable": local_reclaimable,
        "remote_reclaimable": remote_reclaimable,
        "reclaimable_bytes": reclaimable_bytes,
        "stale_artifact_ids": stale_artifact_ids,
        "retained_references": {
            "current_outputs": current_outputs,
            "pinned_posts": pinned_retained,
            "shared_artifacts": [
                {"path": p, "reason": "shared content-addressed artifact still used by a retained or current run"}
                for p in shared_artifacts
            ],
            "shared_partitions": [
                {"path": p, "reason": "shared partition chunk still referenced by a retained or current version"}
                for p in shared_partitions
            ],
            "in_flight_nodes": in_flight_nodes,
            "derived_copies": {
                "published_destinations": published,
                "note": BACKUP_LIMITS_NOTE,
            },
        },
    }


def preview_retention(
    ws: "Workspace",
    *,
    policy: dict[str, Any] | None = None,
    node: str | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """Dry-run a retention policy on the whole project or a single ``node``."""
    ws.graph = ws.project.load()
    if node is not None and node not in ws.graph.nodes:
        # Still allow previewing deleted nodes that have historical runs
        has_runs = bool(ws.store._q("select 1 from runs where project=? and node=? limit 1", (ws.store.scope, node)))
        if not has_runs:
            raise KeyError(f"no node named {node}")
    eff_policy = normalize_policy(policy) if policy is not None else policy_of(ws.project.config)
    analysis = _analyze(ws, eff_policy, scope_node=node, now=now)
    return {
        "scope_node": node,
        "policy": eff_policy,
        "can_apply": not analysis["retained_references"]["in_flight_nodes"],
        "expiring_runs": analysis["expiring_runs"],
        "summary": {
            "expiring_runs": len(analysis["expiring_runs"]),
            "reclaimable_files": len(analysis["reclaimable_paths"]),
            "reclaimable_local_files": len(analysis["local_reclaimable"]),
            "reclaimable_remote_files": len(analysis["remote_reclaimable"]),
            "reclaimable_bytes": analysis["reclaimable_bytes"],
            "protected_current": len(analysis["retained_references"]["current_outputs"]),
            "protected_pinned_posts": len(analysis["retained_references"]["pinned_posts"]),
            "protected_shared_artifacts": len(analysis["retained_references"]["shared_artifacts"]),
            "protected_shared_partitions": len(analysis["retained_references"]["shared_partitions"]),
        },
        "retained_references": analysis["retained_references"],
        "limits": BACKUP_LIMITS_NOTE,
    }


def apply_retention(
    ws: "Workspace",
    *,
    policy: dict[str, Any] | None = None,
    node: str | None = None,
    view_cache: Any = None,
    now: float | None = None,
) -> dict[str, Any]:
    """Apply a retention policy, expire superseded outputs, reclaim unreferenced
    local and S3 artifacts, invalidate caches, and record a retention audit entry."""
    ws.graph = ws.project.load()
    if node is not None and node not in ws.graph.nodes:
        has_runs = bool(ws.store._q("select 1 from runs where project=? and node=? limit 1", (ws.store.scope, node)))
        if not has_runs:
            raise KeyError(f"no node named {node}")
    eff_policy = normalize_policy(policy) if policy is not None else policy_of(ws.project.config)
    analysis = _analyze(ws, eff_policy, scope_node=node, now=now)
    in_flight = analysis["retained_references"]["in_flight_nodes"]
    if in_flight:
        raise RuntimeError(
            f"cannot apply retention while runs are still in progress for: {', '.join(in_flight)}"
        )

    when = analysis["now"]
    actor = auth.current_id()
    actor_uid = auth.current_uid()
    expiring_ids: list[str] = sorted(analysis["expiring_ids"])
    reclaimable: list[str] = list(analysis["reclaimable_paths"])
    kept_versions = analysis["kept_versions_by_group"]

    reclaimed_local = 0
    reclaimed_remote = 0
    reclaimed_bytes = 0
    errors: list[str] = []
    deleted_abs: list[str] = []

    with ws.files_lock:
        # 1. Mark expired runs & source files and clean obsolete closed partition rows in ONE DB transaction.
        with ws.store.db.transaction():
            for rid in expiring_ids:
                ws.store._q(
                    "update runs set expired_at=?, expired_by=? where project=? and id=?",
                    (when, actor, ws.store.scope, rid),
                )
                ws.store._q(
                    "update source_files set expired_at=? where project=? and run_id=? and expired_at is null",
                    (when, ws.store.scope, rid),
                )
            # Remove closed output_files / output_partitions rows that no kept version references,
            # while always keeping the live/latest version rows (until is null) so version numbering stays monotonic.
            if expiring_ids:
                closed_files = ws.store._q(
                    "select node, params_key, file, since, until from output_files "
                    "where project=? and until is not null",
                    (ws.store.scope,),
                )
                for cf in closed_files:
                    grp = (cf["node"], cf.get("params_key") or "")
                    vers = kept_versions.get(grp, set())
                    since, until = int(cf["since"]), int(cf["until"])
                    if not any(since <= v < until for v in vers):
                        ws.store._q(
                            "delete from output_files where project=? and node=? and params_key=? and file=? and since=?",
                            (ws.store.scope, cf["node"], cf["params_key"], cf["file"], since),
                        )
                closed_parts = ws.store._q(
                    "select node, params_key, value, since, until from output_partitions "
                    "where project=? and until is not null",
                    (ws.store.scope,),
                )
                for cp in closed_parts:
                    grp = (cp["node"], cp.get("params_key") or "")
                    vers = kept_versions.get(grp, set())
                    since, until = int(cp["since"]), int(cp["until"])
                    if not any(since <= v < until for v in vers):
                        ws.store._q(
                            "delete from output_partitions where project=? and node=? and params_key=? and value=? and since=?",
                            (ws.store.scope, cp["node"], cp["params_key"], cp["value"], since),
                        )
            # Re-check against live source_files so a concurrent folders.stage() of the same
            # content-addressed bytes that arrived after _analyze() is never deleted.
            reclaimable = [rel for rel in reclaimable if not ws.store.bytes_in_use(rel)]
            for rel in reclaimable:
                ws.store._q("delete from stored_artifacts where project=? and path=?", (ws.store.scope, rel))
                ws.store._q("delete from artifact_upload_failures where project=? and path=?", (ws.store.scope, rel))

        # 2. Reclaim local files, extracted parts, staged zips, and object-store objects
        # while holding ws.files_lock so concurrent uploads cannot observe stale local/stored state.
        for rel in reclaimable:
            p = ws.project.root / rel
            if p.is_file():
                try:
                    sz = p.stat().st_size
                    p.unlink()
                    reclaimed_local += 1
                    reclaimed_bytes += sz
                    deleted_abs.append(str(p))
                except OSError as e:
                    errors.append(f"local unlink {rel}: {e}")

        for n_name, aid in analysis["stale_artifact_ids"]:
            parts_dir = ws.project.state_dir / "parts" / n_name / aid
            if parts_dir.is_dir():
                with suppress(OSError):
                    shutil.rmtree(parts_dir)
            staged_zip = ws.project.state_dir / "staging" / "zips" / f"{n_name}-{aid}.zip"
            if staged_zip.is_file():
                with suppress(OSError):
                    staged_zip.unlink()

        remote_store = artifact_store()
        if remote_store is not None and reclaimable:
            pid = ws.project_id or ws.project.root.name
            for rel in reclaimable:
                key = artifact_key(pid, rel)
                if key is None:
                    continue
                keys_to_delete = [key]
                if key.endswith(".zip"):
                    keys_to_delete.append(key[:-4] + ".manifest.json")
                for k in keys_to_delete:
                    try:
                        remote_store.delete(k)
                        reclaimed_remote += 1
                    except ArtifactStoreError as e:
                        errors.append(f"remote delete {k}: {e}")

    # 3. Invalidate all caches (DuckDB pools, shared preview readers, memory cache, footer cache, search cache, view cache).
    from . import search_index as search_mod
    from . import storage as storage_mod

    pid = ws.project_id or ws.project.root.name
    outputs.invalidate_project(pid)
    outputs.reset_readers()
    memory_cache().drop_project(pid)
    storage_mod.drop_footer_cache(deleted_abs)
    search_mod.evict_search_cache([*reclaimable, *deleted_abs])
    if view_cache is not None and hasattr(view_cache, "clear"):
        view_cache.clear()
    ws.bus.publish({"type": "graph"})

    # 4. Record audit entry WITHOUT retaining any expired payload data.
    retained_summary = {
        "protected_current": len(analysis["retained_references"]["current_outputs"]),
        "protected_pinned_posts": len(analysis["retained_references"]["pinned_posts"]),
        "protected_shared_artifacts": len(analysis["retained_references"]["shared_artifacts"]),
        "protected_shared_partitions": len(analysis["retained_references"]["shared_partitions"]),
        "published_destinations": len(analysis["retained_references"]["derived_copies"]["published_destinations"]),
    }
    audit = ws.store.record_retention_audit(
        applied_by=actor,
        applied_by_user=actor_uid,
        scope_node=node,
        policy=eff_policy,
        expired_runs=len(expiring_ids),
        reclaimed_local=reclaimed_local,
        reclaimed_remote=reclaimed_remote,
        reclaimed_bytes=reclaimed_bytes,
        retained_summary=retained_summary,
        errors=errors,
        applied_at=when,
    )
    return {
        "ok": True,
        "audit": audit,
        "expired_runs": len(expiring_ids),
        "reclaimed_local": reclaimed_local,
        "reclaimed_remote": reclaimed_remote,
        "reclaimed_bytes": reclaimed_bytes,
        "retained_references": analysis["retained_references"],
        "errors": errors,
        "limits": BACKUP_LIMITS_NOTE,
    }
