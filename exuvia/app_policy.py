"""Server-enforced per-reader data policies for published apps (#778).

An owner can attach a data policy to a published app ``(project, view)`` so
one app and one shared dataset can serve distinct audiences (for example:
employees seeing their own rows, managers seeing self + reports via a private
entitlement table, organization analysts seeing safe-grain aggregates only,
and app administrators seeing all details and restricted reports without hub
admin privileges).

Security invariants:
- Identity is always derived server-side from the authenticated session
  (``auth.Identity``). Anonymous share links, unauthenticated callers, missing
  identity attributes, and failed policy evaluation always fail closed (403)
  and grant no protected data.
- Policy-enforced outputs (row-filtered, column-restricted, or aggregated) are
  materialized into an in-memory DuckDB table *before* ``lock_outputs`` locks
  the connection. Neither the underlying protected Parquet files nor any
  private entitlement/role Parquet files are added to DuckDB ``allowed_paths``
  or exposed as views, so reader SQL cannot bypass the policy via
  ``read_parquet(...)``, ``duckdb_views()``, or ``EXPLAIN``.
- Private ``role_source`` and ``entitlement`` nodes cannot be approved in
  ``approved_reads`` and are never exposed in reader queries, direct reads, or
  exports.
- Policy fingerprints incorporate policy version, authenticated reader
  identity, effective roles, and the exact artifact/run stamps of every
  consulted entitlement and role source node, so HTTP caches, ``ETag``
  validators, ``ResponseCache``, ``OutputsPool``, and browser ``ViewBridge``
  caches immediately reflect updated entitlements even when the data table is
  unchanged.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any

from . import outputs
from .arrowstream import ArrowStream
from .artifacts import direct_read_enabled
from .outputs import output_parts
from .project import doc_name, doc_path

IDENTITY_FIELDS = ("uid", "email", "user")
OUTPUT_MODES = ("deny", "all", "row_filter", "aggregate")
AGG_OPS = ("count", "count_distinct", "sum", "avg", "min", "max")
ROLE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
_ALL_ROWS = 2**62


class PolicyError(ValueError):
    """Invalid app data policy configuration (HTTP 400)."""


class PolicyDeniedError(PermissionError):
    """Reader is denied access to policy-protected app data (HTTP 403)."""


class PolicyEvaluationError(PolicyDeniedError):
    """Policy failed to evaluate cleanly; always fails closed (HTTP 403)."""


def _ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _lit(value: Any) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    return "'" + str(value).replace("'", "''") + "'"


def _clean_col_list(raw: Any, label: str, *, allow_empty: bool = False) -> list[str]:
    if not isinstance(raw, list) or not all(isinstance(c, str) and c.strip() for c in raw):
        raise PolicyError(f"{label} must be a list of non-empty column names")
    out = list(dict.fromkeys(c.strip() for c in raw))
    if not allow_empty and not out:
        raise PolicyError(f"{label} must contain at least one column name")
    return out


def _clean_identity_field(raw: Any, default: str = "uid", label: str = "identity") -> str:
    val = default if raw is None else str(raw).strip().lower()
    if val not in IDENTITY_FIELDS:
        raise PolicyError(f"{label} must be one of {', '.join(IDENTITY_FIELDS)}")
    return val


def _clean_source_ref(
    raw: Any,
    label: str,
    *,
    default_identity: str,
    require_target: bool,
    require_role: bool,
    graph: Any = None,
) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise PolicyError(f"{label} must be an object")
    node = raw.get("node")
    if not isinstance(node, str) or not node.strip():
        raise PolicyError(f"{label}.node is required")
    node = node.strip()
    if graph is not None and node not in graph.nodes:
        raise PolicyError(f"{label}.node {node!r} does not exist in this project")
    part = raw.get("part")
    if part is not None:
        if not isinstance(part, str) or not part.strip():
            raise PolicyError(f"{label}.part must be a non-empty string or null")
        part = part.strip()
    reader_col = raw.get("reader_column")
    if not isinstance(reader_col, str) or not reader_col.strip():
        raise PolicyError(f"{label}.reader_column is required")
    reader_col = reader_col.strip()
    ident_field = _clean_identity_field(raw.get("identity"), default_identity, f"{label}.identity")
    ci_raw = raw.get("case_insensitive")
    case_insensitive = (ident_field == "email") if ci_raw is None else bool(ci_raw)
    out: dict[str, Any] = {
        "node": node,
        "part": part,
        "reader_column": reader_col,
        "identity": ident_field,
        "case_insensitive": case_insensitive,
    }
    if require_target:
        target_col = raw.get("target_column")
        if not isinstance(target_col, str) or not target_col.strip():
            raise PolicyError(f"{label}.target_column is required")
        out["target_column"] = target_col.strip()
    if require_role:
        role_col = raw.get("role_column")
        if not isinstance(role_col, str) or not role_col.strip():
            raise PolicyError(f"{label}.role_column is required")
        out["role_column"] = role_col.strip()
    return out


def _clean_output_rule(
    target: str,
    raw: Any,
    *,
    default_identity: str,
    graph: Any = None,
    view: Any = None,
    approved_reads: set[str] | frozenset[str] | None = None,
) -> dict[str, Any]:
    if not isinstance(target, str) or not target.strip():
        raise PolicyError("output target name must be a non-empty string")
    target = target.strip()
    base = target.split(".", 1)[0]
    if graph is not None and base not in graph.nodes:
        raise PolicyError(f"output {target!r}: node {base!r} does not exist in this project")
    if view is not None and base not in view.reads:
        raise PolicyError(f"output {target!r}: node {base!r} is not in view {view.name}'s reads")
    if approved_reads is not None and base not in approved_reads:
        raise PolicyError(
            f"output {target!r}: node {base!r} is not in approved_reads; approve the output before adding it to the policy"
        )
    if not isinstance(raw, dict):
        raise PolicyError(f"rule for output {target!r} must be an object")
    mode = str(raw.get("mode") or "").strip().lower()
    if mode not in OUTPUT_MODES:
        raise PolicyError(f"output {target!r}.mode must be one of {', '.join(OUTPUT_MODES)}")
    if mode == "deny":
        return {"mode": "deny"}

    allow_cols = raw.get("allow_columns")
    deny_cols = raw.get("deny_columns")
    if allow_cols is not None and deny_cols is not None:
        raise PolicyError(f"output {target!r}: specify at most one of allow_columns or deny_columns")
    clean_allow = _clean_col_list(allow_cols, f"output {target!r}.allow_columns") if allow_cols is not None else None
    clean_deny = _clean_col_list(deny_cols, f"output {target!r}.deny_columns") if deny_cols is not None else None

    if mode == "all":
        rule: dict[str, Any] = {"mode": "all"}
        if clean_allow is not None:
            rule["allow_columns"] = clean_allow
        if clean_deny is not None:
            rule["deny_columns"] = clean_deny
        return rule

    if mode == "row_filter":
        col = raw.get("column")
        if not isinstance(col, str) or not col.strip():
            raise PolicyError(f"output {target!r}: row_filter requires 'column'")
        col = col.strip()
        ent_raw = raw.get("entitlement")
        match_ident = bool(raw.get("match_identity", False))
        if (ent_raw is not None) == match_ident:
            raise PolicyError(
                f"output {target!r}: row_filter must set either 'entitlement' or 'match_identity: true' (not both)"
            )
        rule = {"mode": "row_filter", "column": col}
        if ent_raw is not None:
            rule["entitlement"] = _clean_source_ref(
                ent_raw,
                f"output {target!r}.entitlement",
                default_identity=default_identity,
                require_target=True,
                require_role=False,
                graph=graph,
            )
            if raw.get("require_mapping"):
                rule["require_mapping"] = True
        else:
            ident_field = _clean_identity_field(raw.get("identity"), default_identity, f"output {target!r}.identity")
            ci_raw = raw.get("case_insensitive")
            rule["match_identity"] = True
            rule["identity"] = ident_field
            rule["case_insensitive"] = (ident_field == "email") if ci_raw is None else bool(ci_raw)
        if clean_allow is not None:
            rule["allow_columns"] = clean_allow
        if clean_deny is not None:
            rule["deny_columns"] = clean_deny
        return rule

    # mode == "aggregate"
    if clean_allow is not None or clean_deny is not None:
        raise PolicyError(f"output {target!r}: aggregate mode selects columns via group_by and metrics, not allow/deny_columns")
    group_by_raw = raw.get("group_by", [])
    group_by = _clean_col_list(group_by_raw, f"output {target!r}.group_by", allow_empty=True)
    metrics_raw = raw.get("metrics")
    if not isinstance(metrics_raw, list) or not metrics_raw:
        raise PolicyError(f"output {target!r}: aggregate requires a non-empty 'metrics' list")
    seen_names = set(group_by)
    metrics: list[dict[str, Any]] = []
    for idx, m in enumerate(metrics_raw):
        if not isinstance(m, dict):
            raise PolicyError(f"output {target!r}.metrics[{idx}] must be an object")
        mname = m.get("name")
        if not isinstance(mname, str) or not mname.strip():
            raise PolicyError(f"output {target!r}.metrics[{idx}].name is required")
        mname = mname.strip()
        if mname in seen_names:
            raise PolicyError(f"output {target!r}: duplicate aggregate output column {mname!r}")
        seen_names.add(mname)
        op = str(m.get("op") or "").strip().lower()
        if op not in AGG_OPS:
            raise PolicyError(f"output {target!r}.metrics[{idx}].op must be one of {', '.join(AGG_OPS)}")
        mcol = m.get("column")
        if op == "count":
            if mcol is not None and (not isinstance(mcol, str) or not mcol.strip()):
                raise PolicyError(f"output {target!r}.metrics[{idx}].column must be a column name or null")
            mcol = mcol.strip() if isinstance(mcol, str) else None
        else:
            if not isinstance(mcol, str) or not mcol.strip():
                raise PolicyError(f"output {target!r}.metrics[{idx}].column is required for op {op!r}")
            mcol = mcol.strip()
        metrics.append({"name": mname, "op": op, "column": mcol})

    rule = {"mode": "aggregate", "group_by": group_by, "metrics": metrics}
    min_size = raw.get("min_group_size")
    if min_size is not None:
        if isinstance(min_size, bool) or not isinstance(min_size, int) or min_size < 1:
            raise PolicyError(f"output {target!r}.min_group_size must be a positive integer")
        rule["min_group_size"] = min_size
    min_dist = raw.get("min_distinct")
    if min_dist is not None:
        if not isinstance(min_dist, dict):
            raise PolicyError(f"output {target!r}.min_distinct must be an object with 'column' and 'min'")
        dcol = min_dist.get("column")
        dmin = min_dist.get("min")
        if not isinstance(dcol, str) or not dcol.strip():
            raise PolicyError(f"output {target!r}.min_distinct.column is required")
        if isinstance(dmin, bool) or not isinstance(dmin, int) or dmin < 1:
            raise PolicyError(f"output {target!r}.min_distinct.min must be a positive integer")
        rule["min_distinct"] = {"column": dcol.strip(), "min": dmin}
    # Optional row-level narrowing before aggregation.
    if raw.get("entitlement") is not None or raw.get("match_identity"):
        col = raw.get("column")
        if not isinstance(col, str) or not col.strip():
            raise PolicyError(f"output {target!r}: aggregate with entitlement/match_identity requires 'column'")
        rule["column"] = col.strip()
        if raw.get("entitlement") is not None and raw.get("match_identity"):
            raise PolicyError(f"output {target!r}: specify either 'entitlement' or 'match_identity', not both")
        if raw.get("entitlement") is not None:
            rule["entitlement"] = _clean_source_ref(
                raw["entitlement"],
                f"output {target!r}.entitlement",
                default_identity=default_identity,
                require_target=True,
                require_role=False,
                graph=graph,
            )
            if raw.get("require_mapping"):
                rule["require_mapping"] = True
        else:
            ident_field = _clean_identity_field(raw.get("identity"), default_identity, f"output {target!r}.identity")
            ci_raw = raw.get("case_insensitive")
            rule["match_identity"] = True
            rule["identity"] = ident_field
            rule["case_insensitive"] = (ident_field == "email") if ci_raw is None else bool(ci_raw)
    return rule


def policy_private_nodes(policy: dict[str, Any] | None) -> frozenset[str]:
    """Return every private node referenced by ``role_source`` or ``entitlement``
    rules in ``policy``. These nodes must never be exposed to app readers."""
    if not isinstance(policy, dict):
        return frozenset()
    nodes: set[str] = set()
    rs = policy.get("role_source")
    if isinstance(rs, dict) and isinstance(rs.get("node"), str) and rs["node"].strip():
        nodes.add(rs["node"].strip())
    roles = policy.get("roles")
    if isinstance(roles, dict):
        for rspec in roles.values():
            if not isinstance(rspec, dict):
                continue
            outs = rspec.get("outputs")
            if not isinstance(outs, dict):
                continue
            for rule in outs.values():
                if not isinstance(rule, dict):
                    continue
                ent = rule.get("entitlement")
                if isinstance(ent, dict) and isinstance(ent.get("node"), str) and ent["node"].strip():
                    nodes.add(ent["node"].strip())
    return frozenset(nodes)


def policy_protected_nodes(policy: dict[str, Any] | None) -> frozenset[str]:
    """Return every base node name referenced in ``policy`` (protected outputs
    plus private entitlement/role source nodes)."""
    if not isinstance(policy, dict):
        return frozenset()
    nodes = set(policy_private_nodes(policy))
    roles = policy.get("roles")
    if isinstance(roles, dict):
        for rspec in roles.values():
            if not isinstance(rspec, dict):
                continue
            outs = rspec.get("outputs")
            if isinstance(outs, dict):
                for target in outs:
                    if isinstance(target, str) and target.strip():
                        nodes.add(target.strip().split(".", 1)[0])
    return frozenset(nodes)


def normalize_policy(
    raw: Any,
    *,
    graph: Any = None,
    view: Any = None,
    approved_reads: set[str] | frozenset[str] | None = None,
    approved_docs: set[str] | frozenset[str] | None = None,
) -> dict[str, Any]:
    """Validate and normalize a data policy specification."""
    if not isinstance(raw, dict):
        raise PolicyError("policy must be a JSON object")
    identity = _clean_identity_field(raw.get("identity"), "uid", "identity")
    role_source = None
    if raw.get("role_source") is not None:
        role_source = _clean_source_ref(
            raw["role_source"],
            "role_source",
            default_identity=identity,
            require_target=False,
            require_role=True,
            graph=graph,
        )
    roles_raw = raw.get("roles")
    if not isinstance(roles_raw, dict) or not roles_raw:
        raise PolicyError("policy.roles must be a non-empty object mapping role names to rules")
    roles: dict[str, dict[str, Any]] = {}
    for rname, rspec in roles_raw.items():
        if not isinstance(rname, str) or not ROLE_NAME_RE.match(rname):
            raise PolicyError(f"invalid role name {rname!r}: use letters, digits, '-' or '_'")
        if not isinstance(rspec, dict):
            raise PolicyError(f"role {rname!r} must be an object")
        outs_raw = rspec.get("outputs") or {}
        if not isinstance(outs_raw, dict):
            raise PolicyError(f"role {rname!r}.outputs must be an object")
        clean_outs: dict[str, dict[str, Any]] = {}
        for target, rule in outs_raw.items():
            clean_outs[target.strip()] = _clean_output_rule(
                target,
                rule,
                default_identity=identity,
                graph=graph,
                view=view,
                approved_reads=approved_reads,
            )
        docs_raw = rspec.get("docs") or []
        if not isinstance(docs_raw, list) or not all(isinstance(d, str) and d.strip() for d in docs_raw):
            raise PolicyError(f"role {rname!r}.docs must be a list of document names")
        clean_docs: list[str] = []
        for d in docs_raw:
            ds = d.strip()
            if ds == "*":
                if "*" not in clean_docs:
                    clean_docs.append("*")
                continue
            try:
                short = doc_name(doc_path(ds))
            except ValueError as e:
                raise PolicyError(f"role {rname!r}.docs: {e}") from e
            if approved_docs is not None and short not in approved_docs:
                raise PolicyError(
                    f"role {rname!r}.docs: document {short!r} is not in approved_docs"
                )
            if short not in clean_docs:
                clean_docs.append(short)
        roles[rname] = {"outputs": clean_outs, "docs": sorted(clean_docs)}

    default_role = raw.get("default_role")
    if default_role is not None:
        if not isinstance(default_role, str) or default_role not in roles:
            raise PolicyError(f"default_role {default_role!r} must name a role in policy.roles")

    normalized: dict[str, Any] = {
        "identity": identity,
        "default_role": default_role,
        "role_source": role_source,
        "roles": roles,
    }
    priv = policy_private_nodes(normalized)
    if approved_reads is not None:
        overlap = sorted(priv & set(approved_reads))
        if overlap:
            raise PolicyError(
                f"policy entitlement/role node(s) {', '.join(overlap)} must stay private and cannot be in approved_reads"
            )
    output_bases = {
        t.split(".", 1)[0]
        for rspec in roles.values()
        for t in rspec["outputs"]
    }
    priv_overlap = sorted(priv & output_bases)
    if priv_overlap:
        raise PolicyError(
            f"policy entitlement/role node(s) {', '.join(priv_overlap)} must stay private and cannot be exposed in policy outputs"
        )
    return normalized


# ---------------------------------------------------------------------------
# Request-time policy evaluation
# ---------------------------------------------------------------------------

def _identity_value(ident: Any, field: str) -> str:
    if ident is None or not getattr(ident, "uid", None):
        raise PolicyDeniedError("an authenticated user session is required to access policy-protected app data")
    if getattr(ident, "method", None) in ("link", "publisher"):
        raise PolicyDeniedError("anonymous links and publisher tokens cannot access policy-protected app data")
    if field == "uid":
        val = getattr(ident, "uid", None)
    elif field == "email":
        raw = getattr(ident, "email", None)
        val = raw.strip().lower() if isinstance(raw, str) and raw.strip() else None
    elif field == "user":
        raw = getattr(ident, "user", None)
        val = raw.strip() if isinstance(raw, str) and raw.strip() else None
    else:
        raise PolicyEvaluationError(f"unsupported identity field {field!r}")
    if not val:
        raise PolicyDeniedError(f"authenticated session is missing required identity field {field!r}")
    return str(val)


def _table_sources_for(
    ws: Any,
    node: str,
    part: str | None,
    params: dict[str, Any],
    *,
    allow_direct_s3: bool = False,
    partitions: tuple[str | None, str | None] | None = None,
) -> tuple[list[str], bool, tuple[Any, ...]]:
    """Resolve current Parquet file path(s) and a content stamp for ``node`` (or ``node.part``)."""
    if node not in ws.graph.nodes:
        raise PolicyEvaluationError(f"policy source node {node!r} does not exist")
    ls = ws._output_run(node, params, None)
    if ls is None:
        raise PolicyEvaluationError(f"policy source node {node!r} has no current output")
    stamp = (node, part, ls.get("id"), ls.get("artifact_id"), ls.get("version"))
    if ws.is_partitioned(ls):
        if part is not None:
            raise PolicyEvaluationError(f"node {node!r} is partitioned and has no part {part!r}")
        if partitions is not None:
            from .partitioned import prune

            _, all_files = ws.store.manifest(node, ls.get("params_key") or "", ls.get("version"))
            kept = prune(all_files, partitions[0], partitions[1])
            if allow_direct_s3:
                paths = [ws.parquet_source(f["file"])[0] for f in kept]
            else:
                paths = [p for f in kept if (p := ws._local_file(f["file"])) is not None]
        else:
            paths = ws.table_sources(ls)[0] if allow_direct_s3 else ws.table_files(ls)
        return paths, True, stamp
    kind = ls.get("kind")
    if kind == "table":
        if part is not None:
            raise PolicyEvaluationError(f"node {node!r} is a single table, not multi-output")
        if allow_direct_s3:
            rel = ls.get("artifact_path")
            p = ws.parquet_source(rel)[0] if rel else None
        else:
            p = ws.artifact_path(ls)
        if not p:
            raise PolicyEvaluationError(f"node {node!r} has no readable table artifact")
        return [p], False, stamp
    if kind == "multi":
        if not part:
            raise PolicyEvaluationError(f"multi-output node {node!r} requires a 'part' name")
        if allow_direct_s3:
            found = ws.part_source(ls, part, allow_direct_s3=True)
            if found is None or found[1] != "table":
                raise PolicyEvaluationError(f"node {node!r} has no table part {part!r}")
            return [found[0]], False, stamp
        found_local = ws.part_file(ls, part)
        if found_local is None or found_local[1] != "table":
            raise PolicyEvaluationError(f"node {node!r} has no table part {part!r}")
        return [str(found_local[0])], False, stamp
    raise PolicyEvaluationError(f"node {node!r} output is {kind!r}, not a table")


def _read_parquet_expr(paths: list[str], is_partitioned: bool) -> str:
    if is_partitioned or len(paths) > 1:
        return f"read_parquet([{', '.join(_lit(p) for p in paths)}], union_by_name = true)"
    return f"read_parquet({_lit(paths[0])})"


def _schema_of_parquet(con: Any, expr: str) -> list[tuple[str, str]]:
    """Return ``[(column_name, duckdb_type), ...]`` for a ``read_parquet(...)`` expression."""
    rel = con.sql(f"select * from {expr} limit 0")
    return [(str(c), str(t)) for c, t in zip(rel.columns, rel.types, strict=True)]


def _lookup_roles_from_source(
    ws: Any,
    role_source: dict[str, Any],
    ident: Any,
    params: dict[str, Any],
) -> tuple[set[str], tuple[Any, ...]]:
    id_val = _identity_value(ident, role_source["identity"])
    s3_cfg = outputs.s3_query_config()
    paths, is_part, stamp = _table_sources_for(
        ws, role_source["node"], role_source.get("part"), params, allow_direct_s3=s3_cfg is not None
    )
    if not paths:
        return set(), stamp
    expr = _read_parquet_expr(paths, is_part)
    rcol = role_source["reader_column"]
    role_col = role_source["role_column"]
    ci = bool(role_source.get("case_insensitive", False))
    target_val = id_val.lower() if ci else id_val
    for attempt in range(2):
        con = outputs.reader(s3_cfg=s3_cfg) if s3_cfg is not None else outputs.reader()
        try:
            schema = dict(_schema_of_parquet(con, expr))
            if rcol not in schema:
                raise PolicyEvaluationError(
                    f"role_source {role_source['node']!r} is missing reader_column {rcol!r}"
                )
            if role_col not in schema:
                raise PolicyEvaluationError(
                    f"role_source {role_source['node']!r} is missing role_column {role_col!r}"
                )
            lhs = f"lower(cast({_ident(rcol)} as varchar))" if ci else f"cast({_ident(rcol)} as varchar)"
            rows = con.execute(
                f"select distinct cast({_ident(role_col)} as varchar) "
                f"from {expr} where {lhs} = ? and {_ident(role_col)} is not null",
                [target_val],
            ).fetchall()
            return {str(r[0]).strip() for r in rows if r and r[0] is not None and str(r[0]).strip()}, stamp
        except PolicyDeniedError:
            raise
        except Exception as e:
            if not attempt and outputs.refresh_s3_credentials(e, s3_cfg):
                outputs.reset_readers()
                s3_cfg = outputs.s3_query_config()
                continue
            raise PolicyEvaluationError(f"failed to evaluate role_source {role_source['node']!r}: {e}") from e
        finally:
            con.close()
    raise PolicyEvaluationError("failed to evaluate role_source")


@dataclass(frozen=True)
class EffectiveOutputRule:
    """Resolved rule for one output target (``node`` or ``node.part``) for one reader."""

    target: str
    mode: str  # "all" | "row_filter" | "aggregate"
    # List of individual role rule dicts merged for this target (usually length 1).
    rules: tuple[dict[str, Any], ...]
    # Pre-resolved identity values keyed by rule index for deterministic SQL & cache keys.
    identity_values: tuple[tuple[int, str], ...]

    @property
    def is_unrestricted_all(self) -> bool:
        return (
            self.mode == "all"
            and any(r.get("allow_columns") is None and r.get("deny_columns") is None for r in self.rules)
        )


@dataclass(frozen=True)
class ResolvedPolicy:
    """Fully evaluated effective permissions for one authenticated reader on one view."""

    project: str
    view: str
    policy_version: int
    reader_uid: str
    roles: tuple[str, ...]
    outputs: dict[str, EffectiveOutputRule]
    docs: frozenset[str]
    private_nodes: frozenset[str]
    source_stamps: tuple[tuple[Any, ...], ...]
    fingerprint: str

    def allowed_nodes(self) -> frozenset[str]:
        return frozenset(t.split(".", 1)[0] for t in self.outputs)

    def rule_for(self, node: str, part: str | None = None) -> EffectiveOutputRule | None:
        if node in self.private_nodes:
            return None
        if part is not None:
            exact = self.outputs.get(f"{node}.{part}")
            if exact is not None:
                return exact
        return self.outputs.get(node)

    def allows_doc(self, short_doc: str) -> bool:
        return short_doc in self.docs

    def allows_unrestricted_all(self, node: str, part: str | None = None) -> bool:
        rule = self.rule_for(node, part)
        return rule is not None and rule.is_unrestricted_all

    def allows_zip_multi(self, node: str, parts: list[dict[str, Any]]) -> bool:
        if not parts:
            return False
        return all(self.allows_unrestricted_all(node, p["name"]) for p in parts)

    def output_artifact_token(self, raw_artifact_id: str | None) -> str | None:
        if not raw_artifact_id:
            return None
        return f"{raw_artifact_id}:p{self.fingerprint[:16]}"


def evaluate_policy(
    ws: Any,
    project: str,
    view: str,
    policy_rec: dict[str, Any],
    approved_reads: frozenset[str],
    approved_docs: frozenset[str],
    ident: Any,
    grant_roles: frozenset[str],
    params: dict[str, Any],
) -> ResolvedPolicy:
    """Resolve ``policy_rec`` for authenticated reader ``ident`` at ``params``.

    Raises ``PolicyDeniedError`` (or ``PolicyEvaluationError``) on missing
    authentication, anonymous links, missing required identity attributes, or
    broken entitlement/role tables.
    """
    policy = policy_rec["policy"]
    version = int(policy_rec.get("version") or 1)
    # Every policy-protected read requires a real authenticated user session.
    reader_uid = _identity_value(ident, "uid")
    priv = policy_private_nodes(policy)
    roles_map: dict[str, dict[str, Any]] = policy.get("roles") or {}
    stamps: set[tuple[Any, ...]] = set()

    matched_roles: set[str] = set()
    for gr in grant_roles:
        if gr in roles_map:
            matched_roles.add(gr)

    role_source = policy.get("role_source")
    if role_source is not None:
        src_roles, rs_stamp = _lookup_roles_from_source(ws, role_source, ident, params)
        stamps.add(rs_stamp)
        for sr in src_roles:
            if sr in roles_map:
                matched_roles.add(sr)

    if not matched_roles and policy.get("default_role") in roles_map:
        matched_roles.add(policy["default_role"])

    resolved_roles = tuple(sorted(matched_roles))

    # Merge output rules across matched roles.
    by_target: dict[str, list[dict[str, Any]]] = {}
    allowed_docs: set[str] = set()
    for rname in resolved_roles:
        rspec = roles_map[rname]
        for d in rspec.get("docs") or []:
            if d == "*":
                allowed_docs.update(approved_docs)
            elif d in approved_docs:
                allowed_docs.add(d)
        for target, rule in (rspec.get("outputs") or {}).items():
            base = target.split(".", 1)[0]
            if base not in approved_reads or base in priv:
                continue
            if rule.get("mode") == "deny":
                continue
            by_target.setdefault(target, []).append(rule)

    s3_cfg = outputs.s3_query_config()
    effective_outputs: dict[str, EffectiveOutputRule] = {}
    for target, rules in sorted(by_target.items()):
        modes = {r["mode"] for r in rules}
        if "all" in modes:
            all_rules = [r for r in rules if r["mode"] == "all"]
            eff_mode = "all"
            chosen = tuple(all_rules)
            ident_vals: list[tuple[int, str]] = []
        elif "row_filter" in modes:
            rf_rules = [r for r in rules if r["mode"] == "row_filter"]
            eff_mode = "row_filter"
            chosen = tuple(rf_rules)
            ident_vals = []
            for idx, r in enumerate(chosen):
                if "entitlement" in r:
                    ent = r["entitlement"]
                    iv = _identity_value(ident, ent["identity"])
                    ident_vals.append((idx, iv.lower() if ent.get("case_insensitive") else iv))
                    _, _, est = _table_sources_for(
                        ws, ent["node"], ent.get("part"), params, allow_direct_s3=s3_cfg is not None
                    )
                    stamps.add(est)
                else:
                    iv = _identity_value(ident, r["identity"])
                    ident_vals.append((idx, iv.lower() if r.get("case_insensitive") else iv))
        else:
            agg_rules = [r for r in rules if r["mode"] == "aggregate"]
            if len(agg_rules) > 1:
                canonical = {json.dumps(r, sort_keys=True) for r in agg_rules}
                if len(canonical) > 1:
                    raise PolicyEvaluationError(
                        f"conflicting aggregate rules across roles for output {target!r}"
                    )
            eff_mode = "aggregate"
            chosen = (agg_rules[0],)
            ident_vals = []
            r0 = agg_rules[0]
            if "entitlement" in r0:
                ent = r0["entitlement"]
                iv = _identity_value(ident, ent["identity"])
                ident_vals.append((0, iv.lower() if ent.get("case_insensitive") else iv))
                _, _, est = _table_sources_for(
                    ws, ent["node"], ent.get("part"), params, allow_direct_s3=s3_cfg is not None
                )
                stamps.add(est)
            elif r0.get("match_identity"):
                iv = _identity_value(ident, r0["identity"])
                ident_vals.append((0, iv.lower() if r0.get("case_insensitive") else iv))

        effective_outputs[target] = EffectiveOutputRule(
            target=target,
            mode=eff_mode,
            rules=chosen,
            identity_values=tuple(ident_vals),
        )

    sorted_stamps = tuple(sorted(stamps, key=lambda x: tuple("" if v is None else str(v) for v in x)))
    fp_payload = {
        "project": project,
        "view": view,
        "v": version,
        "uid": reader_uid,
        "roles": resolved_roles,
        "docs": sorted(allowed_docs),
        "outputs": {
            t: {
                "mode": er.mode,
                "rules": er.rules,
                "iv": er.identity_values,
            }
            for t, er in effective_outputs.items()
        },
        "stamps": sorted_stamps,
    }
    fp = hashlib.blake2b(
        json.dumps(fp_payload, sort_keys=True, separators=(",", ":"), default=str).encode(),
        digest_size=20,
    ).hexdigest()

    return ResolvedPolicy(
        project=project,
        view=view,
        policy_version=version,
        reader_uid=reader_uid,
        roles=resolved_roles,
        outputs=effective_outputs,
        docs=frozenset(allowed_docs),
        private_nodes=priv,
        source_stamps=sorted_stamps,
        fingerprint=fp,
    )


# ---------------------------------------------------------------------------
# Policy-enforced DuckDB materialization & query execution
# ---------------------------------------------------------------------------

def _select_columns_for_rules(
    schema: list[tuple[str, str]],
    rules: tuple[dict[str, Any], ...],
    target: str,
) -> list[str]:
    """Compute the ordered list of visible columns allowed by ``rules``."""
    all_cols = [c for c, _ in schema]
    all_set = set(all_cols)
    if any(r.get("allow_columns") is None and r.get("deny_columns") is None for r in rules):
        return all_cols

    allowed: set[str] = set()
    for r in rules:
        if r.get("allow_columns") is not None:
            missing = [c for c in r["allow_columns"] if c not in all_set]
            if missing:
                raise PolicyEvaluationError(
                    f"policy allow_columns for {target!r} names missing column(s): {', '.join(missing)}"
                )
            allowed.update(r["allow_columns"])
        elif r.get("deny_columns") is not None:
            denied = set(r["deny_columns"])
            allowed.update(c for c in all_cols if c not in denied)
        else:
            allowed.update(all_cols)

    # If a single rule specified allow_columns, preserve its explicit column order;
    # otherwise preserve source table column order.
    if len(rules) == 1 and rules[0].get("allow_columns") is not None:
        return [c for c in rules[0]["allow_columns"] if c in allowed]
    return [c for c in all_cols if c in allowed]


def _predicate_for_rule(
    ws: Any,
    con: Any,
    src_schema: dict[str, str],
    rule: dict[str, Any],
    ident_val: str,
    params: dict[str, Any],
    *,
    allow_direct_s3: bool,
    target: str,
) -> str:
    col = rule["column"]
    if col not in src_schema:
        raise PolicyEvaluationError(f"policy column {col!r} does not exist in output {target!r}")
    if "entitlement" in rule:
        ent = rule["entitlement"]
        ent_paths, ent_part, _ = _table_sources_for(
            ws, ent["node"], ent.get("part"), params, allow_direct_s3=allow_direct_s3
        )
        if not ent_paths:
            if rule.get("require_mapping"):
                raise PolicyDeniedError(f"no entitlement mapping found for output {target!r}")
            return "false"
        ent_expr = _read_parquet_expr(ent_paths, ent_part)
        ent_schema = dict(_schema_of_parquet(con, ent_expr))
        rcol = ent["reader_column"]
        tcol = ent["target_column"]
        if rcol not in ent_schema:
            raise PolicyEvaluationError(
                f"entitlement node {ent['node']!r} is missing reader_column {rcol!r}"
            )
        if tcol not in ent_schema:
            raise PolicyEvaluationError(
                f"entitlement node {ent['node']!r} is missing target_column {tcol!r}"
            )
        ci = bool(ent.get("case_insensitive", False))
        reader_lhs = f"lower(cast(_ent.{_ident(rcol)} as varchar))" if ci else f"cast(_ent.{_ident(rcol)} as varchar)"
        if rule.get("require_mapping"):
            has_rows = con.execute(
                f"select 1 from {ent_expr} as _ent where {reader_lhs} = ? and _ent.{_ident(tcol)} is not null limit 1",
                [ident_val],
            ).fetchall()
            if not has_rows:
                raise PolicyDeniedError(f"no entitlement mapping found for output {target!r}")
        if src_schema[col] == ent_schema[tcol]:
            match_expr = f"_src.{_ident(col)} = _ent.{_ident(tcol)}"
        else:
            match_expr = f"cast(_src.{_ident(col)} as varchar) = cast(_ent.{_ident(tcol)} as varchar)"
        return (
            f"exists (select 1 from {ent_expr} as _ent "
            f"where {reader_lhs} = {_lit(ident_val)} "
            f"and _ent.{_ident(tcol)} is not null "
            f"and {match_expr})"
        )
    # Direct match_identity
    ci = bool(rule.get("case_insensitive", False))
    lhs = f"lower(cast(_src.{_ident(col)} as varchar))" if ci else f"cast(_src.{_ident(col)} as varchar)"
    return f"{lhs} = {_lit(ident_val)}"


def _aggregate_select_sql(
    ws: Any,
    con: Any,
    src_expr: str,
    src_schema: dict[str, str],
    rule: dict[str, Any],
    ident_val: str | None,
    params: dict[str, Any],
    *,
    allow_direct_s3: bool,
    target: str,
) -> str:
    group_by: list[str] = rule["group_by"]
    for gc in group_by:
        if gc not in src_schema:
            raise PolicyEvaluationError(f"aggregate group_by column {gc!r} does not exist in output {target!r}")
    select_parts: list[str] = [f"_src.{_ident(gc)} as {_ident(gc)}" for gc in group_by]
    for m in rule["metrics"]:
        op = m["op"]
        mcol = m.get("column")
        alias = _ident(m["name"])
        if mcol is not None and mcol not in src_schema:
            raise PolicyEvaluationError(f"aggregate metric column {mcol!r} does not exist in output {target!r}")
        if op == "count":
            expr = f"count(_src.{_ident(mcol)})" if mcol else "count(*)"
        elif op == "count_distinct":
            expr = f"count(distinct _src.{_ident(mcol)})"
        else:
            expr = f"{op}(_src.{_ident(mcol)})"
        select_parts.append(f"{expr} as {alias}")

    where_sql = ""
    if "entitlement" in rule or rule.get("match_identity"):
        assert ident_val is not None
        pred = _predicate_for_rule(
            ws, con, src_schema, rule, ident_val, params, allow_direct_s3=allow_direct_s3, target=target
        )
        where_sql = f" where {pred}"

    group_sql = f" group by {', '.join(f'_src.{_ident(gc)}' for gc in group_by)}" if group_by else ""
    having_parts: list[str] = []
    if rule.get("min_group_size") is not None:
        having_parts.append(f"count(*) >= {int(rule['min_group_size'])}")
    if rule.get("min_distinct") is not None:
        md = rule["min_distinct"]
        dcol = md["column"]
        if dcol not in src_schema:
            raise PolicyEvaluationError(f"aggregate min_distinct column {dcol!r} does not exist in output {target!r}")
        having_parts.append(f"count(distinct _src.{_ident(dcol)}) >= {int(md['min'])}")
    having_sql = f" having {' and '.join(having_parts)}" if having_parts else ""
    return f"select {', '.join(select_parts)} from {src_expr} as _src{where_sql}{group_sql}{having_sql}"


def _build_one_relation(
    ws: Any,
    con: Any,
    qualified_name: str,
    target: str,
    rule: EffectiveOutputRule,
    paths: list[str],
    is_partitioned: bool,
    params: dict[str, Any],
    *,
    allow_direct_s3: bool,
) -> list[str]:
    """Create one table or view in ``con`` for ``target``.

    Returns files that may safely be added to ``allowed_paths`` (ONLY when
    ``rule.is_unrestricted_all`` is True; empty for all filtered, projected, or
    aggregated outputs so raw Parquet files remain unreachable from SQL).
    """
    if not paths:
        # Partitioned table with zero matching chunks -> empty relation if schema is unavailable.
        raise PolicyEvaluationError(f"output {target!r} has no readable table files")
    src_expr = _read_parquet_expr(paths, is_partitioned)
    if rule.is_unrestricted_all:
        con.execute(f"create view {qualified_name} as select * from {src_expr}")
        return list(paths)

    schema_list = _schema_of_parquet(con, src_expr)
    src_schema = dict(schema_list)
    iv_map = dict(rule.identity_values)

    if rule.mode == "all":
        cols = _select_columns_for_rules(schema_list, rule.rules, target)
        if not cols:
            raise PolicyDeniedError(f"no visible columns remain for output {target!r}")
        proj = ", ".join(f"_src.{_ident(c)}" for c in cols)
        con.execute(f"create table {qualified_name} as select {proj} from {src_expr} as _src")
        return []

    if rule.mode == "row_filter":
        cols = _select_columns_for_rules(schema_list, rule.rules, target)
        if not cols:
            raise PolicyDeniedError(f"no visible columns remain for output {target!r}")
        preds = [
            _predicate_for_rule(
                ws, con, src_schema, r, iv_map[idx], params, allow_direct_s3=allow_direct_s3, target=target
            )
            for idx, r in enumerate(rule.rules)
        ]
        where_clause = " or ".join(f"({p})" for p in preds)
        proj = ", ".join(f"_src.{_ident(c)}" for c in cols)
        con.execute(
            f"create table {qualified_name} as select {proj} from {src_expr} as _src where {where_clause}"
        )
        return []

    if rule.mode == "aggregate":
        sql = _aggregate_select_sql(
            ws, con, src_expr, src_schema, rule.rules[0], iv_map.get(0), params,
            allow_direct_s3=allow_direct_s3, target=target,
        )
        con.execute(f"create table {qualified_name} as {sql}")
        return []

    raise PolicyEvaluationError(f"unsupported policy mode {rule.mode!r}")


def build_policy_db(
    ws: Any,
    resolved_policy: ResolvedPolicy,
    params: dict[str, Any],
    *,
    only: list[str] | None = None,
    s3_cfg: dict[str, Any] | None = None,
    spatial: bool = False,
    partitions_by_node: dict[str, tuple[str | None, str | None]] | None = None,
) -> Any:
    """Build a locked DuckDB sandbox containing ONLY the reader's policy-enforced
    tables and views. Never includes ``__runs`` history or private policy nodes."""
    cfg = outputs.s3_query_config() if s3_cfg is None else s3_cfg
    allow_s3 = cfg is not None
    con = outputs.outputs_connection(s3_cfg=cfg, spatial=spatial)
    try:
        unrestricted_files: list[str] = []
        allowed_nodes = sorted(resolved_policy.allowed_nodes())
        if only is not None:
            only_set = set(only)
            allowed_nodes = [n for n in allowed_nodes if n in only_set]

        schemas_created: set[str] = set()
        for node in allowed_nodes:
            if node in resolved_policy.private_nodes or node not in ws.graph.nodes:
                continue
            ls = ws._output_run(node, params, None)
            if ls is None:
                continue
            rng = (partitions_by_node or {}).get(node)
            kind = ls.get("kind")
            if ws.is_partitioned(ls) or kind == "table":
                rule = resolved_policy.rule_for(node)
                if rule is None:
                    continue
                if rng is not None and rule.mode == "aggregate":
                    pcol = ls.get("partition_by")
                    if not pcol or pcol not in rule.rules[0].get("group_by", []):
                        raise PolicyDeniedError(
                            f"partition slicing on aggregate-only output {node!r} is only allowed when partitioned by a group_by column"
                        )
                paths, is_part, _ = _table_sources_for(
                    ws, node, None, params, allow_direct_s3=allow_s3, partitions=rng
                )
                if not paths:
                    # Empty partition slice on partitioned output: inspect full manifest schema to create empty table.
                    full_paths, full_part, _ = _table_sources_for(
                        ws, node, None, params, allow_direct_s3=allow_s3, partitions=None
                    )
                    if full_paths:
                        full_expr = _read_parquet_expr(full_paths, full_part)
                        if rule.mode == "aggregate":
                            sql = _aggregate_select_sql(
                                ws, con, f"(select * from {full_expr} where false)",
                                dict(_schema_of_parquet(con, full_expr)),
                                rule.rules[0], dict(rule.identity_values).get(0), params,
                                allow_direct_s3=allow_s3, target=node,
                            )
                            con.execute(f"create table {_ident(node)} as {sql}")
                        else:
                            schema_list = _schema_of_parquet(con, full_expr)
                            cols = _select_columns_for_rules(schema_list, rule.rules, node)
                            proj = ", ".join(_ident(c) for c in cols)
                            con.execute(f"create table {_ident(node)} as select {proj} from {full_expr} where false")
                    continue
                unrestricted_files += _build_one_relation(
                    ws, con, _ident(node), node, rule, paths, is_part, params, allow_direct_s3=allow_s3
                )
            elif kind == "multi":
                for pinfo in output_parts(ls.get("schema")):
                    if pinfo["kind"] != "table":
                        continue
                    pname = pinfo["name"]
                    rule = resolved_policy.rule_for(node, pname)
                    if rule is None:
                        continue
                    if node not in schemas_created:
                        con.execute(f"create schema if not exists {_ident(node)}")
                        schemas_created.add(node)
                    paths, is_part, _ = _table_sources_for(
                        ws, node, pname, params, allow_direct_s3=allow_s3
                    )
                    qname = f"{_ident(node)}.{_ident(pname)}"
                    unrestricted_files += _build_one_relation(
                        ws, con, qname, f"{node}.{pname}", rule, paths, is_part, params, allow_direct_s3=allow_s3
                    )
                    # Quoted "<node>.<part>" alias pointing to the already-materialized relation.
                    con.execute(f"create view {_ident(f'{node}.{pname}')} as select * from {qname}")

        if allow_s3 and not unrestricted_files:
            try:
                con.execute("drop secret if exists __exuvia_s3")
            except Exception:  # noqa: BLE001
                pass
        outputs.lock_outputs(con, unrestricted_files)
        return con
    except BaseException:
        con.close()
        raise


def _pooled_policy_cursor(
    ws: Any,
    resolved_policy: ResolvedPolicy,
    params: dict[str, Any],
    *,
    only: list[str] | None = None,
    spatial: bool = False,
    partitions_by_node: dict[str, tuple[str | None, str | None]] | None = None,
) -> tuple[Any, tuple[Any, ...], dict[str, Any] | None]:
    resolved = ws.resolve_params(params)
    s3_cfg = outputs.s3_query_config()
    pid = ws.project.root.name
    only_key = tuple(sorted(only)) if only is not None else None
    params_key = json.dumps(resolved, sort_keys=True, default=str)
    parts_key = (
        tuple(sorted((k, v[0], v[1]) for k, v in partitions_by_node.items()))
        if partitions_by_node
        else None
    )
    pool_key = (
        "policy", pid, id(ws), resolved_policy.view, resolved_policy.fingerprint,
        only_key, params_key, parts_key, s3_cfg is not None, spatial,
    )
    stamp = (id(ws), ws.bus.version, direct_read_enabled(), resolved_policy.fingerprint)
    creds_fp = s3_cfg["fingerprint"] if s3_cfg is not None else None
    allowed_list = sorted(resolved_policy.allowed_nodes())

    def build() -> tuple[Any, str]:
        con = build_policy_db(
            ws, resolved_policy, resolved, only=only, s3_cfg=s3_cfg, spatial=spatial,
            partitions_by_node=partitions_by_node,
        )
        return con, resolved_policy.fingerprint

    cur, _ = outputs.outputs_pool().open(
        pool_key,
        stamp=stamp,
        creds_fp=creds_fp,
        fingerprint_fn=lambda: (
            resolved_policy.fingerprint,
            outputs.outputs_fingerprint(ws, resolved, only=allowed_list, include_history=False),
        ),
        build_fn=build,
        projects=frozenset({pid}),
    )
    return cur, pool_key, s3_cfg


def policy_query_json(
    ws: Any,
    resolved_policy: ResolvedPolicy,
    sql: str,
    *,
    limit: int = 500,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    spatial = outputs.sql_needs_spatial(sql)
    for attempt in range(2):
        cur, pool_key, s3_cfg = _pooled_policy_cursor(ws, resolved_policy, params or {}, spatial=spatial)
        try:
            cur.execute("begin transaction read only")
            outputs.check_read_only_sql(cur, sql)
            return outputs.query_json(cur, sql, limit, 0, raw=False)
        except Exception as e:
            if not attempt and outputs.refresh_s3_credentials(e, s3_cfg):
                outputs.outputs_pool().invalidate(pool_key)
                continue
            raise
        finally:
            cur.close()
    raise AssertionError("unreachable")


def policy_query_arrow(
    ws: Any,
    resolved_policy: ResolvedPolicy,
    sql: str,
    *,
    limit: int | None = None,
    params: dict[str, Any] | None = None,
) -> ArrowStream:
    spatial = outputs.sql_needs_spatial(sql)
    for attempt in range(2):
        cur, pool_key, s3_cfg = _pooled_policy_cursor(ws, resolved_policy, params or {}, spatial=spatial)
        try:
            cur.execute("begin transaction read only")
            outputs.check_read_only_sql(cur, sql)
            return outputs.query_arrow(cur, sql, limit, 0)
        except Exception as e:
            cur.close()
            if not attempt and outputs.refresh_s3_credentials(e, s3_cfg):
                outputs.outputs_pool().invalidate(pool_key)
                continue
            raise
    raise AssertionError("unreachable")


def _relation_ref(node: str, part: str | None) -> str:
    return f"{_ident(node)}.{_ident(part)}" if part else _ident(node)


def policy_preview_json(
    ws: Any,
    resolved_policy: ResolvedPolicy,
    node: str,
    *,
    limit: int = 200,
    offset: int = 0,
    params: dict[str, Any] | None = None,
    part: str | None = None,
    partitions: tuple[str | None, str | None] | None = None,
    raw: bool = False,
) -> dict[str, Any]:
    """Direct table/json/multi preview of ``node`` strictly under ``resolved_policy``."""
    resolved = ws.resolve_params(params)
    ls = ws._output_run(node, resolved, None)
    if ls is None:
        rule = resolved_policy.rule_for(node, part)
        if rule is None:
            raise PolicyDeniedError(f"output {node!r} is not accessible under this app's data policy")
        return {"kind": None, "rows": [], "columns": [], "total": 0}

    meta = {"run_id": ls["id"], "run_params": ls.get("params") or {}, "finished_at": ls.get("finished_at")}
    kind = ls.get("kind")

    if kind == "multi" and part is None:
        all_parts = output_parts(ls.get("schema"))
        visible_parts: list[dict[str, Any]] = []
        for p in all_parts:
            r = resolved_policy.rule_for(node, p["name"])
            if r is None:
                continue
            entry = dict(p)
            if not r.is_unrestricted_all:
                entry["rows"] = None  # Never leak unfiltered row counts
            visible_parts.append(entry)
        if not visible_parts:
            raise PolicyDeniedError(f"output {node!r} is not accessible under this app's data policy")
        return {"kind": "multi", "parts": visible_parts, **meta}

    rule = resolved_policy.rule_for(node, part)
    if rule is None:
        raise PolicyDeniedError(
            f"output {f'{node}.{part}' if part else node!r} is not accessible under this app's data policy"
        )

    if kind == "json" or (kind == "multi" and part is not None and any(
        p["name"] == part and p["kind"] == "json" for p in output_parts(ls.get("schema"))
    )):
        if not rule.is_unrestricted_all:
            raise PolicyDeniedError(
                f"JSON output {f'{node}.{part}' if part else node!r} cannot be row/column/aggregate filtered; access denied"
            )
        return ws.preview(node, limit=limit, offset=offset, params=resolved, part=part, raw=raw)

    if kind not in ("table", "multi") and not ws.is_partitioned(ls):
        raise PolicyDeniedError(f"unsupported output kind {kind!r} under data policy")

    if kind == "multi" and part is not None:
        parts = output_parts(ls.get("schema"))
        if not any(p["name"] == part for p in parts):
            raise KeyError(f"{node} has no output {part!r}")
        meta["part"] = part
        meta["parts"] = [
            {**p, **({} if resolved_policy.allows_unrestricted_all(node, p["name"]) else {"rows": None})}
            for p in parts
            if resolved_policy.rule_for(node, p["name"]) is not None
        ]

    parts_map = {node: partitions} if partitions is not None else None
    ref = _relation_ref(node, part)
    for attempt in range(2):
        cur, pool_key, s3_cfg = _pooled_policy_cursor(
            ws, resolved_policy, resolved, only=[node], partitions_by_node=parts_map
        )
        try:
            cur.execute("begin transaction read only")
            total_rows = cur.execute(f"select count(*) from {ref}").fetchall()
            total = int(total_rows[0][0]) if total_rows else 0
            rel = cur.sql(f"select * from {ref}")
            if limit is not None or offset:
                rel = rel.limit(int(limit), int(offset))
            table_data = outputs.json_table(rel, raw)
            return {"kind": "table", **table_data, "total": total, **meta}
        except Exception as e:
            if not attempt and outputs.refresh_s3_credentials(e, s3_cfg):
                outputs.outputs_pool().invalidate(pool_key)
                continue
            raise
        finally:
            cur.close()
    raise AssertionError("unreachable")


def policy_preview_arrow(
    ws: Any,
    resolved_policy: ResolvedPolicy,
    node: str,
    *,
    limit: int | None = None,
    offset: int = 0,
    params: dict[str, Any] | None = None,
    part: str | None = None,
    partitions: tuple[str | None, str | None] | None = None,
) -> ArrowStream | None:
    """Direct table Arrow stream of ``node`` strictly under ``resolved_policy``."""
    resolved = ws.resolve_params(params)
    ls = ws._output_run(node, resolved, None)
    if ls is None:
        rule = resolved_policy.rule_for(node, part)
        if rule is None:
            raise PolicyDeniedError(f"output {node!r} is not accessible under this app's data policy")
        return None

    kind = ls.get("kind")
    if kind == "multi" and part is None:
        return None
    rule = resolved_policy.rule_for(node, part)
    if rule is None:
        raise PolicyDeniedError(
            f"output {f'{node}.{part}' if part else node!r} is not accessible under this app's data policy"
        )
    if kind == "json":
        if not rule.is_unrestricted_all:
            raise PolicyDeniedError(
                f"JSON output {node!r} cannot be row/column/aggregate filtered; access denied"
            )
        return None
    if kind == "multi" and part is not None:
        parts = output_parts(ls.get("schema"))
        found = next((p for p in parts if p["name"] == part), None)
        if found is None or found["kind"] != "table":
            if found is not None and not rule.is_unrestricted_all:
                raise PolicyDeniedError(
                    f"non-table output {node}.{part!r} cannot be row/column/aggregate filtered; access denied"
                )
            return None
    elif kind != "table" and not ws.is_partitioned(ls):
        raise PolicyDeniedError(f"unsupported output kind {kind!r} under data policy")

    parts_map = {node: partitions} if partitions is not None else None
    ref = _relation_ref(node, part)
    for attempt in range(2):
        cur, pool_key, s3_cfg = _pooled_policy_cursor(
            ws, resolved_policy, resolved, only=[node], partitions_by_node=parts_map
        )
        try:
            cur.execute("begin transaction read only")
            total_rows = cur.execute(f"select count(*) from {ref}").fetchall()
            total = int(total_rows[0][0]) if total_rows else 0
            rel = cur.sql(f"select * from {ref}")
            if limit is not None or offset:
                rel = rel.limit(_ALL_ROWS if limit is None else int(limit), int(offset))
            meta: dict[str, Any] = {
                "kind": "table",
                "total": total,
                "run_id": ls["id"],
                "run_params": ls.get("params") or {},
                "finished_at": ls.get("finished_at"),
            }
            if part is not None:
                meta["part"] = part
            return ArrowStream(rel, meta, owner=cur)
        except Exception as e:
            cur.close()
            if not attempt and outputs.refresh_s3_credentials(e, s3_cfg):
                outputs.outputs_pool().invalidate(pool_key)
                continue
            raise
    raise AssertionError("unreachable")


def policy_output_contains_value(
    ws: Any,
    resolved_policy: ResolvedPolicy,
    node: str,
    value: str,
    *,
    column: str | None = None,
    params: dict[str, Any] | None = None,
    allow_aggregate: bool = False,
) -> bool:
    """Verify that exact string ``value`` appears in ``node``'s policy-filtered
    output (for external-link citation verification and source-file access)."""
    rule = resolved_policy.rule_for(node)
    if rule is None:
        return False
    if rule.mode == "aggregate" and not allow_aggregate:
        return False
    resolved = ws.resolve_params(params)
    ls = ws._output_run(node, resolved, None)
    if ls is None:
        return False
    kind = ls.get("kind")
    if kind == "json":
        if not rule.is_unrestricted_all:
            return False
        from .external_links import verify_output_contains_url

        return verify_output_contains_url(ws, node, value, column=column, params=resolved)
    if kind != "table" and not ws.is_partitioned(ls):
        return False
    cur, _, _ = _pooled_policy_cursor(ws, resolved_policy, resolved, only=[node])
    try:
        cur.execute("begin transaction read only")
        rel = cur.sql(f"select * from {_ident(node)} limit 0")
        cols = list(rel.columns)
        if column is not None:
            if column not in cols:
                return False
            check_cols = [column]
        else:
            check_cols = cols
        for col in check_cols:
            rows = cur.execute(
                f"select 1 from {_ident(node)} where cast({_ident(col)} as varchar) = ? limit 1",
                [value],
            ).fetchall()
            if rows:
                return True
        return False
    finally:
        cur.close()


def policy_search_scope(
    ws: Any,
    resolved_policy: ResolvedPolicy,
    node: str,
    params: dict[str, Any] | None = None,
    *,
    return_run_id: bool = False,
) -> tuple[set[int] | None, set[str] | None] | tuple[str | None, set[int] | None, set[str] | None]:
    """Compute ``(allowed_doc_ids, allowed_columns)`` (or ``(run_id, allowed_doc_ids, allowed_columns)``
    when ``return_run_id=True``) for searching ``node`` under ``resolved_policy``.

    Fail-closed invariants:
    - Private entitlement/role nodes and outputs with ``mode`` ``"deny"`` or
      ``"aggregate"`` raise :class:`PolicyDeniedError` (HTTP 403).
    - ``"row_filter"`` evaluates the exact same predicates as
      ``_build_one_relation`` against the node's raw Parquet rows (numbered
      0..N-1) with a collision-free internal row-index alias so search filters
      rows *before* top-k ranking and pins the exact evaluated ``run_id``.
    - Column projections return the exact visible column set so search neither
      filters on, matches hidden text in, nor returns restricted columns.
    """
    if node in resolved_policy.private_nodes:
        raise PolicyDeniedError(f"output {node!r} is private to this app's data policy")
    rule = resolved_policy.rule_for(node)
    if rule is None or rule.mode in ("deny", "aggregate"):
        raise PolicyDeniedError(f"search on output {node!r} is not permitted under this app's data policy")

    resolved = ws.resolve_params(params)
    cfg = outputs.s3_query_config()
    allow_s3 = cfg is not None
    paths, is_part, stamp = _table_sources_for(ws, node, None, resolved, allow_direct_s3=allow_s3)
    run_id = stamp[2] if len(stamp) > 2 else None

    if rule.is_unrestricted_all:
        return (run_id, None, None) if return_run_id else (None, None)
    if not paths:
        return (run_id, set(), set()) if return_run_id else (set(), set())

    src_expr = _read_parquet_expr(paths, is_part)
    for attempt in range(2):
        con = outputs.outputs_connection(s3_cfg=cfg)
        try:
            schema_list = _schema_of_parquet(con, src_expr)
            src_schema = dict(schema_list)
            cols = _select_columns_for_rules(schema_list, rule.rules, node)
            if not cols:
                raise PolicyDeniedError(f"no visible columns remain for output {node!r}")
            if rule.mode == "all":
                return (run_id, None, set(cols)) if return_run_id else (None, set(cols))
            if rule.mode == "row_filter":
                iv_map = dict(rule.identity_values)
                preds = [
                    _predicate_for_rule(
                        ws, con, src_schema, r, iv_map[idx], resolved, allow_direct_s3=allow_s3, target=node
                    )
                    for idx, r in enumerate(rule.rules)
                ]
                where_clause = " or ".join(f"({p})" for p in preds)
                # Pick a collision-free alias so a user column named `_doc_id` is never shadowed.
                doc_id_col = "__exuvia_doc_id"
                suffix = 1
                while doc_id_col in src_schema:
                    doc_id_col = f"__exuvia_doc_id_{suffix}"
                    suffix += 1
                did = _ident(doc_id_col)
                rows = con.execute(
                    f"select _src.{did} from ("
                    f"select (row_number() over () - 1)::integer as {did}, * from {src_expr}"
                    f") as _src where {where_clause}"
                ).fetchall()
                allowed_ids = {int(r[0]) for r in rows}
                return (run_id, allowed_ids, set(cols)) if return_run_id else (allowed_ids, set(cols))
            raise PolicyEvaluationError(f"unsupported policy mode {rule.mode!r}")
        except PolicyDeniedError:
            raise
        except Exception as e:
            if not attempt and outputs.refresh_s3_credentials(e, cfg):
                outputs.reset_readers()
                cfg = outputs.s3_query_config()
                allow_s3 = cfg is not None
                continue
            raise PolicyEvaluationError(f"failed to evaluate search policy for {node!r}: {e}") from e
        finally:
            con.close()
    raise PolicyEvaluationError(f"failed to evaluate search policy for {node!r}")

