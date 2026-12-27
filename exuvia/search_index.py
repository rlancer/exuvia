"""Declarative document search indexing and retrieval on top of Exuvia outputs and object storage.

A node declares ``search=...`` (via ``@exuvia.node(search=...)`` or SQL ``-- search: ...``)
with a few simple knobs — text columns (optionally weighted for BM25F), pre-filterable
metadata columns, whether to keep token positions for exact phrase search, and an optional
backend mode (``"auto"``, ``"scan"``, ``"parquet"``, or ``"split"``).

Under ``"auto"`` (default), Exuvia picks the backend from measured corpus-scale crossovers:
- ``< 5,000`` rows: ``"scan"`` — zero index build time and zero extra bytes.
- ``5,000 .. 99,999`` rows: ``"parquet"`` — content-addressed sorted Parquet postings with
  20k-row groups (SQL-native, DuckDB ``httpfs`` and DuckDB-Wasm compatible).
- ``>= 100,000`` rows (or ``>= 20,000`` rows with ``phrases=True`` on a remote object store):
  ``"split"`` — a compact Quickwit/Tantivy-style immutable binary split (``XVSPLT02``) read
  strictly via HTTP/S3 byte-range GETs (40x-156x less transfer than Parquet ``httpfs``).

Security invariants:
- Filter keys are strictly validated against declared ``filters`` columns (and any caller
  ``allowed_columns`` policy restriction); all DuckDB queries use bound parameters.
- When ``allowed_doc_ids`` is supplied (server-enforced per-reader ``app_policy`` row filter),
  filtering is applied *before* top-k ranking on every backend so restricted rows never enter
  candidate counts, top-k slots, or snippets.
"""

from __future__ import annotations

import bisect
import datetime as dt
import hashlib
import math
import os
import re
import struct
import threading
import unicodedata
from collections import OrderedDict, defaultdict
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from . import outputs

K1 = 1.2
B = 0.75
DEFAULT_RG_ROWS = 20_000
SCAN_MAX_ROWS = 5_000
SPLIT_MIN_ROWS = 100_000
SPLIT_REMOTE_PHRASE_MIN_ROWS = 20_000

SEARCH_MODES = ("auto", "scan", "parquet", "split")
FILTER_OPS = frozenset({"eq", "ne", "gt", "gte", "lt", "lte", "in"})
MAX_QUERY_LEN = 2000
MAX_QUERY_TERMS = 32
MAX_PHRASES = 8
MAX_PHRASE_TERMS = 12
MAX_TOKEN_BYTES = 256
MAX_LIMIT = 200
MAX_FILTERS = 32
MAX_IN_VALUES = 256
SNIPPET_CHARS = 240
MAX_SPLIT_BLOCK_BYTES = 128 * 1024 * 1024

SPLIT_MAGIC = b"XVSPLT02"
SPLIT_FOOTER_FMT = "<8sQIIQII"  # magic, block_idx(off,clen,rlen), fast_fields(off,clen,rlen)
SPLIT_FOOTER_SIZE = struct.calcsize(SPLIT_FOOTER_FMT)
DICT_BLOCK_TERMS = 256

STOPWORDS = frozenset(
    "a about all also an and any are as at be been but by can could do does for from had has have how if in into is it "
    "its may might more most not of on or our other should such than that the their them these they this those to "
    "was we were what when where which who why will with would you your".split()
)
TOKEN_RE = re.compile(r"[^\W_]+(?:[-'][^\W_]+)*", re.UNICODE)
PHRASE_RE = re.compile(r'"([^"]+)"')
COL_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_ .-]{0,127}$")


class SearchConfigError(ValueError):
    """Invalid ``search`` node declaration or search query/filter parameter."""


def _check_col(name: Any, label: str) -> str:
    if not isinstance(name, str) or not name.strip() or not COL_NAME_RE.match(name.strip()):
        raise SearchConfigError(f"invalid column name in search {label}: {name!r}")
    return name.strip()


def normalize_search_config(raw: Any) -> dict[str, Any] | None:
    """Validate and normalize a node's ``search`` declaration into canonical form.

    Accepted shorthands:
    - ``"body"`` -> ``{"text": {"body": 1.0}, "filters": [], "phrases": False, "mode": "auto", "rg_rows": 20000}``
    - ``["title", "body"]`` -> equal weight 1.0 per column
    - ``{"text": ["title", "body"] | {"title": 2.5, "body": 1.0}, "filters": [...], "phrases": bool, "mode": ..., "rg_rows": int}``
    """
    if raw is None or raw is False:
        return None
    if isinstance(raw, str):
        raw = {"text": [raw]}
    elif isinstance(raw, (list, tuple)):
        raw = {"text": list(raw)}
    elif not isinstance(raw, dict):
        raise SearchConfigError("search must be a column name, list of columns, or config dict")

    allowed_keys = {"text", "filters", "phrases", "mode", "rg_rows"}
    unknown = set(raw) - allowed_keys
    if unknown:
        raise SearchConfigError(f"unknown search option(s): {', '.join(sorted(unknown))}")

    raw_text = raw.get("text")
    text_weights: dict[str, float] = {}
    if isinstance(raw_text, str):
        text_weights[_check_col(raw_text, "text")] = 1.0
    elif isinstance(raw_text, (list, tuple)):
        for c in raw_text:
            col = _check_col(c, "text")
            if col not in text_weights:
                text_weights[col] = 1.0
    elif isinstance(raw_text, dict):
        for c, w in raw_text.items():
            col = _check_col(c, "text")
            if isinstance(w, bool) or not isinstance(w, (int, float)) or not math.isfinite(w) or w <= 0:
                raise SearchConfigError(f"search text weight for {col!r} must be a positive finite number")
            text_weights[col] = float(w)
    else:
        raise SearchConfigError("search.text must be a column name, list of columns, or {column: weight} dict")
    if not text_weights:
        raise SearchConfigError("search.text must name at least one column")

    raw_filters = raw.get("filters") or []
    if isinstance(raw_filters, str):
        raw_filters = [raw_filters]
    if not isinstance(raw_filters, (list, tuple)):
        raise SearchConfigError("search.filters must be a list of column names")
    filters: list[str] = []
    for c in raw_filters:
        col = _check_col(c, "filters")
        if col not in filters:
            filters.append(col)

    phrases = raw.get("phrases", False)
    if not isinstance(phrases, bool):
        raise SearchConfigError("search.phrases must be a boolean")

    mode = raw.get("mode", "auto")
    if not isinstance(mode, str) or mode not in SEARCH_MODES:
        raise SearchConfigError(f"search.mode must be one of {', '.join(SEARCH_MODES)}")

    rg_rows = raw.get("rg_rows", DEFAULT_RG_ROWS)
    if isinstance(rg_rows, bool) or not isinstance(rg_rows, int) or rg_rows < 512 or rg_rows > 1_000_000:
        raise SearchConfigError("search.rg_rows must be an integer between 512 and 1,000,000")

    return {
        "text": text_weights,
        "filters": filters,
        "phrases": phrases,
        "mode": mode,
        "rg_rows": rg_rows,
    }


def choose_backend(cfg: dict[str, Any], row_count: int, *, remote_store: bool = False) -> str:
    """Pick the search backend from config mode, corpus size, and storage location."""
    mode = cfg.get("mode", "auto")
    if mode != "auto":
        return mode
    if row_count < SCAN_MAX_ROWS:
        return "scan"
    if row_count >= SPLIT_MIN_ROWS:
        return "split"
    if remote_store and cfg.get("phrases") and row_count >= SPLIT_REMOTE_PHRASE_MIN_ROWS:
        return "split"
    return "parquet"


def tokenize(text: str, *, keep_stopwords: bool = False) -> list[str]:
    """Lowercase Unicode word/hyphen/apostrophe tokens capped at ``MAX_TOKEN_BYTES``."""
    norm = unicodedata.normalize("NFC", text).lower().replace("\u2019", "'")
    out: list[str] = []
    for raw in TOKEN_RE.findall(norm):
        w = raw.removesuffix("'s")
        if not w:
            continue
        if not keep_stopwords and w in STOPWORDS:
            continue
        if len(w.encode("utf-8")) > MAX_TOKEN_BYTES:
            continue
        out.append(w)
    return out


def parse_query(q: str, *, force_phrase: bool = False) -> tuple[list[str], list[list[str]]]:
    """Parse a user query into ``(all_terms, exact_phrases)``.

    Quoted segments (``"supply chain disruption"``) become exact ordered phrases;
    single-token quoted segments (``"wafer"``) stay as required terms;
    when ``force_phrase=True`` the whole query is treated as one exact phrase.
    """
    q = (q or "").strip()
    if not q:
        return [], []
    if len(q) > MAX_QUERY_LEN:
        raise SearchConfigError(f"search query exceeds {MAX_QUERY_LEN} characters")
    if force_phrase:
        toks = tokenize(q)
        if not toks:
            return [], []
        if len(toks) > MAX_PHRASE_TERMS:
            raise SearchConfigError(f"phrase query exceeds {MAX_PHRASE_TERMS} terms")
        return list(dict.fromkeys(toks)), [toks] if len(toks) >= 2 else []

    phrases: list[list[str]] = []
    quoted_singles: list[str] = []
    for m in PHRASE_RE.finditer(q):
        ptoks = tokenize(m.group(1))
        if not ptoks:
            continue
        if len(ptoks) > MAX_PHRASE_TERMS:
            raise SearchConfigError(f"quoted phrase exceeds {MAX_PHRASE_TERMS} terms")
        if len(ptoks) >= 2:
            phrases.append(ptoks)
            if len(phrases) > MAX_PHRASES:
                raise SearchConfigError(f"at most {MAX_PHRASES} quoted phrases may be passed")
        else:
            quoted_singles.extend(ptoks)
    rest = PHRASE_RE.sub(" ", q)
    terms: list[str] = []
    for p in phrases:
        for t in p:
            if t not in terms:
                terms.append(t)
    for t in quoted_singles:
        if t not in terms:
            terms.append(t)
    for t in tokenize(rest):
        if t not in terms:
            terms.append(t)
    if len(terms) > MAX_QUERY_TERMS:
        raise SearchConfigError(f"search query exceeds {MAX_QUERY_TERMS} unique terms")
    return terms, phrases


def _sql_ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _sql_lit(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _read_parquet_sql(sources: Sequence[str], *, union_by_name: bool = True) -> str:
    if len(sources) == 1:
        return f"read_parquet({_sql_lit(sources[0])})"
    items = ", ".join(_sql_lit(s) for s in sources)
    return f"read_parquet([{items}], union_by_name = {'true' if union_by_name else 'false'})"


def _internal_doc_id_col(existing: Sequence[str]) -> str:
    taken = set(existing)
    cand = "__exuvia_doc_id"
    i = 1
    while cand in taken:
        cand = f"__exuvia_doc_id_{i}"
        i += 1
    return cand


def _parquet_filter_map(filter_cols: Sequence[str]) -> dict[str, str]:
    """Map declared user filter column names to collision-free Parquet index column names."""
    return {fc: f"__exuvia_flt_{idx}" for idx, fc in enumerate(filter_cols)}


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()[:16]


def _zstd_compress(raw: bytes) -> tuple[bytes, int]:
    if not raw:
        return b"", 0
    return pa.compress(raw, codec="zstd", asbytes=True), len(raw)


def _zstd_decompress(comp: bytes, raw_len: int) -> bytes:
    if raw_len == 0:
        return b""
    if raw_len < 0 or raw_len > MAX_SPLIT_BLOCK_BYTES:
        raise ValueError(f"search split block decompressed size {raw_len} exceeds limit ({MAX_SPLIT_BLOCK_BYTES})")
    return pa.decompress(comp, decompressed_size=raw_len, codec="zstd", asbytes=True)


def _row_groups(table: pa.Table, starts: np.ndarray) -> pa.RecordBatchReader:
    def batches() -> Iterator[pa.RecordBatch]:
        if len(table) == 0:
            yield pa.RecordBatch.from_pydict(
                {f.name: pa.array([], type=f.type) for f in table.schema}, schema=table.schema
            )
            return
        for start, stop in zip(starts, [*starts[1:], len(table)], strict=True):
            if stop > start:
                yield table.slice(int(start), int(stop - start)).combine_chunks().to_batches()[0]

    return pa.RecordBatchReader.from_batches(table.schema, batches())


def _extract_postings(
    table: pa.Table,
    text_weights: dict[str, float],
    filter_cols: list[str],
    *,
    include_positions: bool,
    filter_col_map: dict[str, str] | None = None,
) -> tuple[pd.DataFrame, int]:
    """Tokenize ``table`` into impact-sorted BM25F postings DataFrame + total row count."""
    n_docs = len(table)
    col_map = filter_col_map or {fc: fc for fc in filter_cols}
    if n_docs == 0:
        cols: dict[str, Any] = {
            "term": pd.Series([], dtype="object"),
            "doc_id": np.array([], dtype=np.int32),
            "weight": np.array([], dtype=np.float32),
        }
        for fc in filter_cols:
            cols[col_map[fc]] = pd.Series([], dtype="object")
        if include_positions:
            cols["positions"] = pd.Series([], dtype="object")
        return pd.DataFrame(cols), 0

    text_arrays = {col: table[col].to_pylist() for col in text_weights}
    text_items = list(text_weights.items())

    out_terms: list[str] = []
    out_docs: list[int] = []
    out_tfs: list[float] = []
    out_lens: list[int] = []
    out_positions: list[list[int]] = []
    total_len = 0

    for doc_id in range(n_docs):
        tf_map: dict[str, float] = {}
        pos_map: dict[str, list[int]] | None = {} if include_positions else None
        dlen = 0
        pos_offset = 0
        for col, weight in text_items:
            val = text_arrays[col][doc_id]
            if val is None:
                continue
            toks = tokenize(str(val))
            dlen += len(toks)
            if pos_map is not None:
                for idx, tok in enumerate(toks):
                    tf_map[tok] = tf_map.get(tok, 0.0) + weight
                    pos_map.setdefault(tok, []).append(pos_offset + idx)
                # Leave a gap between fields so a phrase never bridges across column boundaries.
                pos_offset += len(toks) + 10
            else:
                for tok in toks:
                    tf_map[tok] = tf_map.get(tok, 0.0) + weight
        total_len += dlen
        for term, tf in tf_map.items():
            out_terms.append(term)
            out_docs.append(doc_id)
            out_tfs.append(tf)
            out_lens.append(dlen)
            if pos_map is not None:
                out_positions.append(pos_map[term])

    if not out_terms:
        cols = {
            "term": pd.Series([], dtype="object"),
            "doc_id": np.array([], dtype=np.int32),
            "weight": np.array([], dtype=np.float32),
        }
        for fc in filter_cols:
            cols[col_map[fc]] = pd.Series([], dtype="object")
        if include_positions:
            cols["positions"] = pd.Series([], dtype="object")
        return pd.DataFrame(cols), n_docs

    avg_dl = total_len / max(1, n_docs)
    doc_arr = np.asarray(out_docs, dtype=np.int32)
    tf_arr = np.asarray(out_tfs, dtype=np.float64)
    dl_arr = np.asarray(out_lens, dtype=np.float64) / max(1.0, avg_dl)

    df_frame = pd.DataFrame({"term": out_terms, "doc_id": doc_arr})
    df_counts = df_frame.groupby("term")["doc_id"].transform("size").to_numpy(dtype=np.float64)
    idf = np.log1p((n_docs - df_counts + 0.5) / (df_counts + 0.5))
    weight = (idf * tf_arr * (K1 + 1.0) / (tf_arr + K1 * (1.0 - B + B * dl_arr))).astype(np.float32)

    data: dict[str, Any] = {"term": out_terms, "doc_id": doc_arr, "weight": weight}
    if filter_cols:
        for fc in filter_cols:
            col_vals = table[fc].to_pylist()
            data[col_map[fc]] = [col_vals[i] for i in out_docs]
    if include_positions:
        data["positions"] = out_positions

    out = pd.DataFrame(data)
    out = out.sort_values(["term", "weight", "doc_id"], ascending=[True, False, True], ignore_index=True)
    return out, n_docs


def _serialize_fast_fields(table: pa.Table, filter_cols: list[str]) -> bytes:
    """Serialize filter columns once per document as Arrow IPC stream bytes (zstd-compressed outside)."""
    if not filter_cols or len(table) == 0:
        return b""
    sub = table.select(filter_cols)
    sink = pa.BufferOutputStream()
    with pa.ipc.new_stream(sink, sub.schema) as writer:
        writer.write_table(sub)
    return sink.getvalue().to_pybytes()


def _deserialize_fast_fields(raw: bytes) -> dict[str, list[Any]]:
    if not raw:
        return {}
    reader = pa.ipc.open_stream(pa.py_buffer(raw))
    tbl = reader.read_all()
    return {name: tbl[name].to_pylist() for name in tbl.column_names}


def _write_binary_split(
    postings: pd.DataFrame,
    table: pa.Table,
    filter_cols: list[str],
    *,
    include_positions: bool,
    dest: Path,
) -> None:
    """Write an immutable Quickwit/Tantivy-style ``XVSPLT02`` split file."""
    terms_col = postings["term"].to_numpy() if len(postings) else np.array([], dtype=object)
    doc_col = postings["doc_id"].to_numpy(dtype=np.uint32) if len(postings) else np.array([], dtype=np.uint32)
    weight_col = postings["weight"].to_numpy(dtype=np.float32) if len(postings) else np.array([], dtype=np.float32)
    pos_col = postings["positions"].tolist() if (include_positions and len(postings)) else []

    n = len(terms_col)
    term_slices: list[tuple[str, int, int]] = []
    if n > 0:
        start = 0
        cur = terms_col[0]
        for i in range(1, n):
            if terms_col[i] != cur:
                term_slices.append((str(cur), start, i))
                cur = terms_col[i]
                start = i
        term_slices.append((str(cur), start, n))

    postings_meta: list[tuple[str, int, int, int, float]] = []
    positions_blobs: list[tuple[bytes, int]] = []

    with dest.open("wb") as f:
        # Section 1: per-term impact-sorted postings (doc_id: uint32[], weight: float32[]).
        for term, s, e in term_slices:
            cnt = e - s
            raw_post = struct.pack("<I", cnt) + doc_col[s:e].tobytes() + weight_col[s:e].tobytes()
            c_post, r_post = _zstd_compress(raw_post)
            off = f.tell()
            f.write(c_post)
            postings_meta.append((term, off, len(c_post), r_post, float(weight_col[s])))

            if include_positions:
                p_lists = pos_col[s:e]
                counts = np.fromiter((len(p) for p in p_lists), dtype=np.uint32, count=cnt)
                flat = np.fromiter((x for p in p_lists for x in p), dtype=np.uint32, count=int(counts.sum()))
                raw_pos = struct.pack("<I", cnt) + counts.tobytes() + flat.tobytes()
                positions_blobs.append(_zstd_compress(raw_pos))
            else:
                positions_blobs.append((b"", 0))

        # Section 2: per-term positions (physically separate so plain BM25 never fetches them).
        term_entries: list[tuple[str, int, int, int, int, int, int, float]] = []
        for (term, p_off, p_clen, p_rlen, max_w), (pos_comp, pos_rlen) in zip(postings_meta, positions_blobs, strict=True):
            pos_off = f.tell()
            if pos_comp:
                f.write(pos_comp)
            term_entries.append((term, p_off, p_clen, p_rlen, pos_off, len(pos_comp), pos_rlen, max_w))

        # Section 3: columnar fast-fields (stored once per doc, never duplicated across postings).
        fast_raw = _serialize_fast_fields(table, filter_cols)
        c_fast, r_fast = _zstd_compress(fast_raw)
        fast_off = f.tell()
        if c_fast:
            f.write(c_fast)

        # Section 4: chunked term dictionary blocks (256 sorted terms each).
        block_index_entries: list[tuple[str, int, int, int]] = []
        for b_start in range(0, len(term_entries), DICT_BLOCK_TERMS):
            chunk = term_entries[b_start : b_start + DICT_BLOCK_TERMS]
            parts = [struct.pack("<H", len(chunk))]
            for term, p_off, p_clen, p_rlen, pos_off, pos_clen, pos_rlen, max_w in chunk:
                tb = term.encode("utf-8")
                parts.append(struct.pack("<H", len(tb)) + tb)
                parts.append(struct.pack("<QIIQIIf", p_off, p_clen, p_rlen, pos_off, pos_clen, pos_rlen, max_w))
            c_blk, r_blk = _zstd_compress(b"".join(parts))
            blk_off = f.tell()
            f.write(c_blk)
            block_index_entries.append((chunk[0][0], blk_off, len(c_blk), r_blk))

        # Section 5: block index.
        idx_parts = [struct.pack("<I", len(block_index_entries))]
        for first_term, blk_off, blk_clen, blk_rlen in block_index_entries:
            tb = first_term.encode("utf-8")
            idx_parts.append(struct.pack("<H", len(tb)) + tb + struct.pack("<QII", blk_off, blk_clen, blk_rlen))
        c_idx, r_idx = _zstd_compress(b"".join(idx_parts))
        idx_off = f.tell()
        f.write(c_idx)

        # Fixed footer (40 bytes).
        f.write(
            struct.pack(
                SPLIT_FOOTER_FMT,
                SPLIT_MAGIC,
                idx_off,
                len(c_idx),
                r_idx,
                fast_off,
                len(c_fast),
                r_fast,
            )
        )


def _read_input_table(parquet_paths: Sequence[Path], needed_cols: list[str]) -> tuple[pa.Table, int]:
    """Load only the needed columns from one or more Parquet files in deterministic order."""
    if not parquet_paths:
        return pa.table({}), 0
    tables = []
    for p in parquet_paths:
        schema = pq.read_schema(p)
        missing = [c for c in needed_cols if c not in schema.names]
        if missing:
            raise SearchConfigError(
                f"search column(s) not found in node output: {', '.join(missing)} (have: {', '.join(schema.names)})"
            )
        tables.append(pq.read_table(p, columns=needed_cols))
    combined = tables[0] if len(tables) == 1 else pa.concat_tables(tables, promote_options="permissive")
    return combined, len(combined)


def build_search_index(
    parquet_paths: Sequence[Path],
    raw_cfg: Any,
    out_dir: Path,
    *,
    project_root: Path,
    remote_store: bool = False,
) -> dict[str, Any] | None:
    """Build the appropriate search sidecar for ``parquet_paths`` and return its run metadata dict.

    Returns ``None`` if ``raw_cfg`` is disabled. For ``backend == "scan"``, no sidecar file is
    written and ``rel_path`` is ``None``.
    """
    cfg = normalize_search_config(raw_cfg)
    if cfg is None:
        return None

    needed_cols = list(dict.fromkeys([*cfg["text"].keys(), *cfg["filters"]]))
    if not parquet_paths:
        return {
            "backend": "scan",
            "rows": 0,
            "postings": 0,
            "artifact_id": None,
            "rel_path": None,
            "bytes": 0,
            "config": cfg,
        }

    # Check schema and row count from footers first so "scan" avoids reading row payloads altogether!
    total_rows = 0
    for p in parquet_paths:
        pf = pq.ParquetFile(p)
        names = set(pf.schema_arrow.names)
        missing = [c for c in needed_cols if c not in names]
        if missing:
            raise SearchConfigError(
                f"search column(s) not found in node output: {', '.join(missing)} (have: {', '.join(sorted(names))})"
            )
        total_rows += int(pf.metadata.num_rows)

    backend = choose_backend(cfg, total_rows, remote_store=remote_store)
    if backend == "scan" or total_rows == 0:
        return {
            "backend": "scan",
            "rows": total_rows,
            "postings": 0,
            "artifact_id": None,
            "rel_path": None,
            "bytes": 0,
            "config": cfg,
        }

    table, n_docs = _read_input_table(parquet_paths, needed_cols)
    include_positions = bool(cfg["phrases"])
    out_dir.mkdir(parents=True, exist_ok=True)
    tmp_path = out_dir / f".tmp_search_{os.getpid()}_{threading.get_ident()}"

    if backend == "parquet":
        postings, _ = _extract_postings(
            table,
            cfg["text"],
            cfg["filters"],
            include_positions=include_positions,
            filter_col_map=_parquet_filter_map(cfg["filters"]),
        )
        arrow_tbl = pa.Table.from_pandas(postings, preserve_index=False).replace_schema_metadata(None)
        if include_positions and "positions" in arrow_tbl.column_names:
            idx = arrow_tbl.column_names.index("positions")
            pos_arr = pa.array(postings["positions"].tolist(), type=pa.list_(pa.uint32()))
            arrow_tbl = arrow_tbl.set_column(idx, "positions", pos_arr)
        try:
            rg_rows = int(cfg["rg_rows"])
            reader = _row_groups(arrow_tbl, np.arange(0, len(arrow_tbl), rg_rows))
            with pq.ParquetWriter(
                tmp_path,
                arrow_tbl.schema,
                compression="zstd",
                version="2.6",
                data_page_version="2.0",
                write_page_index=True,
                write_page_checksum=True,
            ) as writer:
                for batch in reader:
                    writer.write_batch(batch)
            digest = _sha256_file(tmp_path)
            size_bytes = tmp_path.stat().st_size
            final = out_dir / f"{digest}.search.parquet"
            tmp_path.replace(final)
        except BaseException:
            tmp_path.unlink(missing_ok=True)
            raise
        rel = final.relative_to(project_root).as_posix()
        return {
            "backend": "parquet",
            "rows": n_docs,
            "postings": len(postings),
            "artifact_id": digest,
            "rel_path": rel,
            "bytes": size_bytes,
            "config": cfg,
        }

    if backend == "split":
        postings, _ = _extract_postings(
            table, cfg["text"], [], include_positions=include_positions
        )
        try:
            _write_binary_split(
                postings,
                table,
                cfg["filters"],
                include_positions=include_positions,
                dest=tmp_path,
            )
            digest = _sha256_file(tmp_path)
            size_bytes = tmp_path.stat().st_size
            final = out_dir / f"{digest}.search.xvs"
            tmp_path.replace(final)
        except BaseException:
            tmp_path.unlink(missing_ok=True)
            raise
        rel = final.relative_to(project_root).as_posix()
        return {
            "backend": "split",
            "rows": n_docs,
            "postings": len(postings),
            "artifact_id": digest,
            "rel_path": rel,
            "bytes": size_bytes,
            "config": cfg,
        }

    raise SearchConfigError(f"unsupported search backend: {backend!r}")


# ---------------------------------------------------------------------------
# Byte-range readers + bounded LRU cache for immutable binary splits
# ---------------------------------------------------------------------------
class RangeSource:
    """Abstract byte-range reader for local files or remote S3/R2/GCS objects."""

    cache_id: str

    def get_range(self, first: int, last: int) -> bytes:
        raise NotImplementedError

    def get_suffix(self, n_bytes: int) -> bytes:
        raise NotImplementedError


class LocalRangeSource(RangeSource):
    def __init__(self, path: Path):
        self.path = path
        st = path.stat()
        self.size = st.st_size
        self.cache_id = f"local:{path.resolve()}:{st.st_size}:{st.st_mtime_ns}:{st.st_ino}"

    def get_range(self, first: int, last: int) -> bytes:
        if first < 0 or last < first or last >= self.size:
            raise ValueError(f"range {first}-{last} out of bounds (size={self.size})")
        want = last - first + 1
        if want > MAX_SPLIT_BLOCK_BYTES:
            raise ValueError(f"range length {want} exceeds limit ({MAX_SPLIT_BLOCK_BYTES})")
        with self.path.open("rb") as f:
            f.seek(first)
            return f.read(want)

    def get_suffix(self, n_bytes: int) -> bytes:
        take = min(self.size, max(0, n_bytes))
        with self.path.open("rb") as f:
            f.seek(self.size - take)
            return f.read(take)


class ArtifactStoreRangeSource(RangeSource):
    def __init__(self, store: Any, key: str):
        self.store = store
        self.key = key
        self.cache_id = f"remote:{key}"

    def get_range(self, first: int, last: int) -> bytes:
        return self.store.get_range(self.key, first, last, max_bytes=MAX_SPLIT_BLOCK_BYTES)

    def get_suffix(self, n_bytes: int) -> bytes:
        return self.store.get_suffix(self.key, n_bytes)


@dataclass
class _SplitMeta:
    block_first_terms: list[str]
    block_locs: list[tuple[int, int, int]]
    fast_loc: tuple[int, int, int]  # off, clen, rlen


_CACHE_LOCK = threading.Lock()
_META_CACHE: OrderedDict[str, _SplitMeta] = OrderedDict()
_DICT_CACHE: OrderedDict[tuple[str, int], dict[str, tuple[int, int, int, int, int, int, float]]] = OrderedDict()
_FAST_CACHE: OrderedDict[str, dict[str, list[Any]]] = OrderedDict()
_META_MAX = 256
_DICT_MAX = 2048
_FAST_MAX = 64


def _lru_get(cache: OrderedDict[Any, Any], key: Any) -> Any:
    with _CACHE_LOCK:
        val = cache.get(key)
        if val is not None:
            cache.move_to_end(key)
        return val


def _lru_put(cache: OrderedDict[Any, Any], key: Any, val: Any, limit: int) -> None:
    with _CACHE_LOCK:
        cache[key] = val
        cache.move_to_end(key)
        while len(cache) > limit:
            cache.popitem(last=False)


def evict_search_cache(keys: Sequence[str] | None = None) -> None:
    """Drop cached split headers, term blocks, and fast-fields (e.g. after retention expiration)."""
    with _CACHE_LOCK:
        if keys is None:
            _META_CACHE.clear()
            _DICT_CACHE.clear()
            _FAST_CACHE.clear()
            return
        patterns = tuple(str(k) for k in keys if k)
        if not patterns:
            return
        for k in [k for k in _META_CACHE if any(p in k for p in patterns)]:
            _META_CACHE.pop(k, None)
        for k in [k for k in _FAST_CACHE if any(p in k for p in patterns)]:
            _FAST_CACHE.pop(k, None)
        for k in [k for k in _DICT_CACHE if any(p in k[0] for p in patterns)]:
            _DICT_CACHE.pop(k, None)


def _load_split_meta(src: RangeSource) -> _SplitMeta:
    hit = _lru_get(_META_CACHE, src.cache_id)
    if hit is not None:
        return hit
    tail = src.get_suffix(65_536)
    if len(tail) < SPLIT_FOOTER_SIZE:
        raise ValueError("corrupt search split: shorter than footer")
    magic, idx_off, idx_clen, idx_rlen, fast_off, fast_clen, fast_rlen = struct.unpack(
        SPLIT_FOOTER_FMT, tail[-SPLIT_FOOTER_SIZE:]
    )
    if magic != SPLIT_MAGIC:
        raise ValueError(f"unsupported search split magic: {magic!r}")
    if idx_clen == 0 or idx_clen > MAX_SPLIT_BLOCK_BYTES or idx_rlen < 4:
        raise ValueError("corrupt search split: invalid block index lengths")
    if len(tail) >= SPLIT_FOOTER_SIZE + idx_clen:
        c_idx = tail[-SPLIT_FOOTER_SIZE - idx_clen : -SPLIT_FOOTER_SIZE]
    else:
        c_idx = src.get_range(idx_off, idx_off + idx_clen - 1)
    raw_idx = _zstd_decompress(c_idx, idx_rlen)
    if len(raw_idx) < 4:
        raise ValueError("corrupt search split: truncated block index")
    (n_blocks,) = struct.unpack_from("<I", raw_idx, 0)
    pos = 4
    first_terms: list[str] = []
    locs: list[tuple[int, int, int]] = []
    for _ in range(n_blocks):
        if pos + 2 > len(raw_idx):
            raise ValueError("corrupt search split: truncated block index entry")
        (tlen,) = struct.unpack_from("<H", raw_idx, pos)
        pos += 2
        if pos + tlen + 16 > len(raw_idx):
            raise ValueError("corrupt search split: truncated block index term/location")
        ft = raw_idx[pos : pos + tlen].decode("utf-8")
        pos += tlen
        blk_off, blk_clen, blk_rlen = struct.unpack_from("<QII", raw_idx, pos)
        pos += 16
        first_terms.append(ft)
        locs.append((blk_off, blk_clen, blk_rlen))
    meta = _SplitMeta(first_terms, locs, (fast_off, fast_clen, fast_rlen))
    _lru_put(_META_CACHE, src.cache_id, meta, _META_MAX)
    return meta


def _lookup_split_term(
    src: RangeSource, meta: _SplitMeta, term: str
) -> tuple[int, int, int, int, int, int, float] | None:
    if not meta.block_first_terms:
        return None
    b_idx = bisect.bisect_right(meta.block_first_terms, term) - 1
    if b_idx < 0:
        return None
    ckey = (src.cache_id, b_idx)
    block = _lru_get(_DICT_CACHE, ckey)
    if block is None:
        blk_off, blk_clen, blk_rlen = meta.block_locs[b_idx]
        if blk_clen == 0 or blk_clen > MAX_SPLIT_BLOCK_BYTES or blk_rlen < 2:
            raise ValueError("corrupt search split: invalid dictionary block lengths")
        raw = _zstd_decompress(src.get_range(blk_off, blk_off + blk_clen - 1), blk_rlen)
        if len(raw) < 2:
            raise ValueError("corrupt search split: truncated dictionary block")
        (cnt,) = struct.unpack_from("<H", raw, 0)
        pos = 2
        block = {}
        for _ in range(cnt):
            if pos + 2 > len(raw):
                raise ValueError("corrupt search split: truncated dictionary entry")
            (tlen,) = struct.unpack_from("<H", raw, pos)
            pos += 2
            if pos + tlen + 36 > len(raw):
                raise ValueError("corrupt search split: truncated dictionary term/meta")
            t = raw[pos : pos + tlen].decode("utf-8")
            pos += tlen
            vals = struct.unpack_from("<QIIQIIf", raw, pos)
            pos += 36
            block[t] = vals
        _lru_put(_DICT_CACHE, ckey, block, _DICT_MAX)
    return block.get(term)


def _load_split_fast_fields(src: RangeSource, meta: _SplitMeta) -> dict[str, list[Any]]:
    fast_off, fast_clen, fast_rlen = meta.fast_loc
    if fast_clen == 0 or fast_rlen == 0:
        return {}
    if fast_clen > MAX_SPLIT_BLOCK_BYTES:
        raise ValueError(f"corrupt search split: fast-fields length {fast_clen} exceeds limit")
    hit = _lru_get(_FAST_CACHE, src.cache_id)
    if hit is not None:
        return hit
    raw = _zstd_decompress(src.get_range(fast_off, fast_off + fast_clen - 1), fast_rlen)
    cols = _deserialize_fast_fields(raw)
    _lru_put(_FAST_CACHE, src.cache_id, cols, _FAST_MAX)
    return cols


# ---------------------------------------------------------------------------
# Filter normalization & evaluation (shared across scan, parquet, and split)
# ---------------------------------------------------------------------------
def _check_scalar_filter_val(col: str, op: str, val: Any) -> Any:
    if isinstance(val, (dict, list, tuple)):
        raise SearchConfigError(f"filter {col}.{op} requires a scalar value, got {type(val).__name__}")
    return val


def normalize_filters(
    raw_filters: dict[str, Any] | None,
    allowed_filter_cols: Sequence[str],
    *,
    allowed_columns: set[str] | None = None,
) -> list[tuple[str, str, Any]]:
    """Validate structured filters into ``[(col, op, value), ...]``.

    Supports:
    - ``{"ticker": "AAPL"}`` -> ``("ticker", "eq", "AAPL")``
    - ``{"ticker": ["AAPL", "MSFT"]}`` -> ``("ticker", "in", ["AAPL", "MSFT"])``
    - ``{"year": {"gte": 2024, "lte": 2026}}`` -> ``("year", "gte", 2024), ("year", "lte", 2026)``
    """
    if not raw_filters:
        return []
    if not isinstance(raw_filters, dict):
        raise SearchConfigError("filters must be an object mapping column names to values or operator dicts")
    if len(raw_filters) > MAX_FILTERS:
        raise SearchConfigError(f"at most {MAX_FILTERS} filter columns may be passed")

    allowed = set(allowed_filter_cols)
    out: list[tuple[str, str, Any]] = []
    for col, spec in raw_filters.items():
        if col not in allowed:
            raise SearchConfigError(
                f"column {col!r} is not declared in search.filters"
                + (f" (allowed: {', '.join(sorted(allowed))})" if allowed else "")
            )
        if allowed_columns is not None and col not in allowed_columns:
            raise PermissionError(f"filtering on column {col!r} is not permitted under this app's data policy")
        if isinstance(spec, dict):
            if not spec:
                continue
            bad = set(spec) - FILTER_OPS
            if bad:
                raise SearchConfigError(f"unsupported filter operator(s) on {col!r}: {', '.join(sorted(bad))}")
            for op, val in spec.items():
                if op == "in":
                    if not isinstance(val, (list, tuple)) or len(val) > MAX_IN_VALUES:
                        raise SearchConfigError(f"filter {col}.in must be a list of at most {MAX_IN_VALUES} values")
                    out.append((col, "in", [_check_scalar_filter_val(col, "in", v) for v in val]))
                else:
                    out.append((col, op, _check_scalar_filter_val(col, op, val)))
        elif isinstance(spec, (list, tuple)):
            if len(spec) > MAX_IN_VALUES:
                raise SearchConfigError(f"filter {col} list has more than {MAX_IN_VALUES} values")
            out.append((col, "in", [_check_scalar_filter_val(col, "in", v) for v in spec]))
        else:
            out.append((col, "eq", _check_scalar_filter_val(col, "eq", spec)))
    return out


def _coerce_filter_target(val: Any, target: Any) -> Any:
    """Coerce a JSON filter ``target`` to match ``val``'s Python/Arrow type, or raise SearchConfigError."""
    if target is None:
        return None
    if isinstance(val, bool):
        if isinstance(target, bool):
            return target
        raise SearchConfigError(f"filter value {target!r} is not compatible with boolean column")
    if isinstance(target, bool):
        raise SearchConfigError(f"boolean filter value {target!r} is not compatible with {type(val).__name__} column")
    if isinstance(val, dt.datetime):
        if isinstance(target, dt.datetime):
            t = target
        elif isinstance(target, dt.date):
            t = dt.datetime(target.year, target.month, target.day, tzinfo=val.tzinfo)
        elif isinstance(target, str):
            try:
                t = dt.datetime.fromisoformat(target.replace("Z", "+00:00"))
            except ValueError as e:
                raise SearchConfigError(f"invalid ISO timestamp filter value {target!r}") from e
        else:
            raise SearchConfigError(f"filter value {target!r} is not compatible with timestamp column")
        if (val.tzinfo is None) != (t.tzinfo is None):
            t = t.replace(tzinfo=val.tzinfo) if val.tzinfo is not None else t.replace(tzinfo=None)
        return t
    if isinstance(val, dt.date):
        if isinstance(target, dt.datetime):
            return target.date()
        if isinstance(target, dt.date):
            return target
        if isinstance(target, str):
            try:
                return dt.date.fromisoformat(target)
            except ValueError as e:
                raise SearchConfigError(f"invalid ISO date filter value {target!r}") from e
        raise SearchConfigError(f"filter value {target!r} is not compatible with date column")
    if isinstance(val, (int, float, Decimal)):
        if isinstance(target, (int, float, Decimal)):
            return float(target) if isinstance(val, float) else target
        raise SearchConfigError(f"filter value {target!r} is not compatible with numeric column")
    if isinstance(val, str):
        if isinstance(target, str):
            return target
        raise SearchConfigError(f"filter value {target!r} is not compatible with string column")
    return target


def _matches_filter_val(val: Any, op: str, target: Any) -> bool:
    if val is None:
        return False
    if op == "in":
        if not target:
            return False
        for item in target:
            if item is None:
                continue
            coerced = _coerce_filter_target(val, item)
            if val == coerced:
                return True
        return False
    if target is None:
        return False
    coerced = _coerce_filter_target(val, target)
    try:
        if op == "eq":
            return bool(val == coerced)
        if op == "ne":
            return bool(val != coerced)
        if op == "gt":
            return bool(val > coerced)
        if op == "gte":
            return bool(val >= coerced)
        if op == "lt":
            return bool(val < coerced)
        if op == "lte":
            return bool(val <= coerced)
    except TypeError as e:
        raise SearchConfigError(f"filter comparison {op!r} with {target!r} is not compatible with column") from e
    return False


def _sql_filter_clause(
    filters: list[tuple[str, str, Any]],
    *,
    alias: str = "",
    col_map: dict[str, str] | None = None,
) -> tuple[str, list[Any]]:
    """Build a strictly parameterized SQL predicate for ``filters``."""
    if not filters:
        return "", []
    parts: list[str] = []
    params: list[Any] = []
    prefix = f"{alias}." if alias else ""
    op_map = {"eq": "=", "ne": "!=", "gt": ">", "gte": ">=", "lt": "<", "lte": "<="}
    for col, op, val in filters:
        mapped = col_map[col] if col_map is not None else col
        ident = f"{prefix}{_sql_ident(mapped)}"
        if op == "in":
            if not val:
                parts.append("false")
            else:
                placeholders = ", ".join("?" for _ in val)
                parts.append(f"{ident} in ({placeholders})")
                params.extend(val)
        else:
            parts.append(f"{ident} {op_map[op]} ?")
            params.append(val)
    return " and ".join(parts), params


def _validate_sql_filter_types(
    filters: list[tuple[str, str, Any]],
    col_types: dict[str, str],
    *,
    col_map: dict[str, str] | None = None,
) -> None:
    """Reject bool<->numeric/string mismatches before DuckDB executes implicit SQL casts."""
    if not filters:
        return
    for col, op, val in filters:
        mapped = col_map[col] if col_map is not None else col
        dtype = col_types.get(mapped, "").upper()
        if not dtype:
            continue
        vals = val if op == "in" else [val]
        is_bool_col = dtype == "BOOLEAN"
        is_num_col = any(tok in dtype for tok in ("INT", "DOUBLE", "FLOAT", "DECIMAL", "NUMERIC", "REAL"))
        for v in vals:
            if v is None:
                continue
            if is_bool_col and not isinstance(v, bool):
                raise SearchConfigError(f"filter column {col!r} expects a boolean value")
            if is_num_col and isinstance(v, bool):
                raise SearchConfigError(f"filter column {col!r} expects a numeric value, not boolean")


def _make_snippet(row: dict[str, Any], text_cols: Sequence[str], terms: Sequence[str]) -> str:
    """Build a concise plain-text snippet centered on the first matching term across ``text_cols``."""
    joined = " · ".join(str(row[c]) for c in text_cols if row.get(c) not in (None, ""))
    if not joined:
        return ""
    low = unicodedata.normalize("NFC", joined).lower()
    best_pos = -1
    for t in terms:
        pos = low.find(t.lower())
        if pos >= 0 and (best_pos < 0 or pos < best_pos):
            best_pos = pos
    if best_pos < 0 or len(joined) <= SNIPPET_CHARS:
        return joined[:SNIPPET_CHARS] + ("…" if len(joined) > SNIPPET_CHARS else "")
    start = max(0, best_pos - SNIPPET_CHARS // 3)
    end = min(len(joined), start + SNIPPET_CHARS)
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(joined) else ""
    return f"{prefix}{joined[start:end].strip()}{suffix}"


# ---------------------------------------------------------------------------
# Backend search runners
# ---------------------------------------------------------------------------
def _search_split(
    src: RangeSource,
    terms: list[str],
    phrases: list[list[str]],
    filters: list[tuple[str, str, Any]],
    allowed_doc_ids: set[int] | None,
    limit: int,
    *,
    has_positions: bool,
) -> tuple[list[tuple[int, float]], int]:
    if phrases and not has_positions:
        raise SearchConfigError("exact phrase search requires `phrases=True` on this node's search config")
    if allowed_doc_ids is not None and not allowed_doc_ids:
        return [], 0

    meta = _load_split_meta(src)
    term_entries: dict[str, tuple[int, int, int, int, int, int, float]] = {}
    for t in terms:
        e = _lookup_split_term(src, meta, t)
        if e is not None:
            term_entries[t] = e
    # If any phrase term is missing from the split, no doc can match that phrase.
    for p in phrases:
        if any(t not in term_entries for t in p):
            return [], 0
    if not term_entries:
        return [], 0

    fast_cols = _load_split_fast_fields(src, meta) if filters else {}

    def doc_allowed(did: int) -> bool:
        if allowed_doc_ids is not None and did not in allowed_doc_ids:
            return False
        for col, op, target in filters:
            arr = fast_cols.get(col)
            if arr is None or did >= len(arr) or not _matches_filter_val(arr[did], op, target):
                return False
        return True

    def fetch_postings(entry: tuple[int, int, int, int, int, int, float]) -> tuple[np.ndarray, np.ndarray]:
        p_off, p_clen, p_rlen = entry[0], entry[1], entry[2]
        if p_clen == 0 or p_clen > MAX_SPLIT_BLOCK_BYTES or p_rlen < 4:
            raise ValueError("corrupt search split: invalid postings block lengths")
        raw = _zstd_decompress(src.get_range(p_off, p_off + p_clen - 1), p_rlen)
        if len(raw) < 4:
            raise ValueError("corrupt search split: truncated postings header")
        (cnt,) = struct.unpack_from("<I", raw, 0)
        if 4 + cnt * 8 != len(raw):
            raise ValueError(f"corrupt search split: postings size mismatch (cnt={cnt}, bytes={len(raw)})")
        docs = np.frombuffer(raw, dtype=np.uint32, count=cnt, offset=4)
        weights = np.frombuffer(raw, dtype=np.float32, count=cnt, offset=4 + cnt * 4)
        return docs, weights

    def fetch_positions(entry: tuple[int, int, int, int, int, int, float]) -> list[np.ndarray]:
        pos_off, pos_clen, pos_rlen = entry[3], entry[4], entry[5]
        if pos_clen == 0 or pos_rlen == 0:
            return []
        if pos_clen > MAX_SPLIT_BLOCK_BYTES or pos_rlen < 4:
            raise ValueError("corrupt search split: invalid positions block lengths")
        raw = _zstd_decompress(src.get_range(pos_off, pos_off + pos_clen - 1), pos_rlen)
        if len(raw) < 4:
            raise ValueError("corrupt search split: truncated positions header")
        (cnt,) = struct.unpack_from("<I", raw, 0)
        header_end = 4 + cnt * 4
        if header_end > len(raw) or (len(raw) - header_end) % 4 != 0:
            raise ValueError(f"corrupt search split: positions size mismatch (cnt={cnt}, bytes={len(raw)})")
        counts = np.frombuffer(raw, dtype=np.uint32, count=cnt, offset=4)
        flat = np.frombuffer(raw, dtype=np.uint32, offset=header_end)
        ends = np.cumsum(counts, dtype=np.int64)
        if cnt > 0 and int(ends[-1]) != len(flat):
            raise ValueError("corrupt search split: positions counts do not match payload length")
        starts = np.empty_like(ends)
        if cnt > 0:
            starts[0] = 0
            starts[1:] = ends[:-1]
        return [flat[starts[i] : ends[i]] for i in range(cnt)]

    scores: dict[int, float] = defaultdict(float)
    loaded_docs: dict[str, np.ndarray] = {}
    for t, entry in term_entries.items():
        docs, weights = fetch_postings(entry)
        loaded_docs[t] = docs
        for d, w in zip(docs.tolist(), weights.tolist(), strict=True):
            if doc_allowed(d):
                scores[d] += w

    if phrases:
        # Intersect candidates for each phrase first, then fetch positions only for phrase terms.
        cand: set[int] = set(scores.keys())
        for p in phrases:
            for t in p:
                cand &= set(loaded_docs[t].tolist())
            if not cand:
                return [], 0
        pos_cache: dict[str, dict[int, set[int]]] = {}
        for p in phrases:
            for t in p:
                if t not in pos_cache:
                    all_pos = fetch_positions(term_entries[t])
                    docs_list = loaded_docs[t].tolist()
                    if len(all_pos) != len(docs_list):
                        raise ValueError("corrupt search split: positions count differs from postings count")
                    pos_cache[t] = {
                        d: set(all_pos[i].tolist()) for i, d in enumerate(docs_list) if d in cand
                    }
        kept: dict[int, float] = {}
        for d in cand:
            ok = True
            for p in phrases:
                p0 = pos_cache[p[0]].get(d)
                if not p0:
                    ok = False
                    break
                if not any(all((pos + off) in pos_cache[p[off]].get(d, ()) for off in range(1, len(p))) for pos in p0):
                    ok = False
                    break
            if ok:
                kept[d] = scores[d]
        scores = kept

    ranked = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))
    return ranked[:limit], len(ranked)


def _search_parquet_index(
    index_src: str,
    terms: list[str],
    phrases: list[list[str]],
    filters: list[tuple[str, str, Any]],
    allowed_doc_ids: set[int] | None,
    limit: int,
    *,
    has_positions: bool,
    is_remote: bool,
    filter_col_map: dict[str, str] | None = None,
) -> tuple[list[tuple[int, float]], int]:
    if phrases and not has_positions:
        raise SearchConfigError("exact phrase search requires `phrases=True` on this node's search config")
    if allowed_doc_ids is not None and not allowed_doc_ids:
        return [], 0
    if not terms:
        return [], 0

    idx_sql = _read_parquet_sql([index_src], union_by_name=False)

    for attempt in range(2):
        s3_cfg = outputs.s3_query_config() if is_remote else None
        con = outputs.reader(s3_cfg=s3_cfg) if s3_cfg is not None else outputs.reader()
        try:
            # Never create views in the shared outputs.reader() catalog; keep everything in query CTEs.
            if allowed_doc_ids is not None:
                con.register("_allowed_docs", pa.table({"doc_id": pa.array(sorted(allowed_doc_ids), type=pa.int32())}))
                allow_join = " join _allowed_docs _a on _a.doc_id = p.doc_id "
            else:
                allow_join = ""

            # Support both namespaced filter columns (__exuvia_flt_*) and legacy unprefixed sidecars.
            col_map = filter_col_map
            if filters:
                idx_rel = con.read_parquet(index_src)
                idx_cols = set(idx_rel.columns)
                if col_map and not all(col_map[c] in idx_cols for c, _, _ in filters):
                    col_map = None
                idx_types = {c: str(t) for c, t in zip(idx_rel.columns, idx_rel.types, strict=True)}
                _validate_sql_filter_types(filters, idx_types, col_map=col_map)

            filt_sql, filt_params = _sql_filter_clause(filters, alias="p", col_map=col_map)
            filt_and = f" and ({filt_sql})" if filt_sql else ""
            placeholders = ", ".join("?" for _ in terms)

            if not phrases:
                sql = (
                    f"with _idx as (select * from {idx_sql}), "
                    f"scored as ("
                    f"  select p.doc_id, sum(p.weight) as score "
                    f"  from _idx p{allow_join} "
                    f"  where p.term in ({placeholders}){filt_and} "
                    f"  group by p.doc_id"
                    f"), tot as (select count(*) as total_hits from scored) "
                    f"select s.doc_id, s.score, t.total_hits "
                    f"from scored s cross join tot t "
                    f"order by s.score desc, s.doc_id asc limit ?"
                )
                rows = con.execute(sql, [*terms, *filt_params, limit]).fetchall()
                total_hits = int(rows[0][2]) if rows else 0
                return [(int(r[0]), float(r[1])) for r in rows], total_hits

            # Phrase query: project positions only for phrase terms, verify adjacency in DuckDB, score over all terms.
            ctes = [f"_idx as (select * from {idx_sql})"]
            params: list[Any] = []
            p_cand_names: list[str] = []
            for pi, phrase_terms in enumerate(phrases):
                p_sub_ctes = []
                for ti, t in enumerate(phrase_terms):
                    cname = f"_p{pi}_t{ti}"
                    p_sub_ctes.append(
                        f"{cname} as (select p.doc_id, p.positions from _idx p{allow_join} "
                        f"where p.term = ?{filt_and})"
                    )
                    params.append(t)
                    params.extend(filt_params)
                joins = " ".join(
                    f"join _p{pi}_t{ti} on _p{pi}_t{ti}.doc_id = _p{pi}_t0.doc_id"
                    for ti in range(1, len(phrase_terms))
                )
                adj = " and ".join(
                    f"list_contains(_p{pi}_t{ti}.positions, pos + {ti})"
                    for ti in range(1, len(phrase_terms))
                )
                cand_name = f"_pcand_{pi}"
                p_cand_names.append(cand_name)
                ctes.extend(p_sub_ctes)
                ctes.append(
                    f"{cand_name} as (select _p{pi}_t0.doc_id from _p{pi}_t0 {joins} "
                    f"where len(list_filter(_p{pi}_t0.positions, lambda pos: {adj})) > 0)"
                )

            cand_intersect = " intersect ".join(f"select doc_id from {c}" for c in p_cand_names)
            ctes.append(f"_all_cand as ({cand_intersect})")
            ctes.append(
                f"_scored as ("
                f"  select p.doc_id, sum(p.weight) as score "
                f"  from _idx p join _all_cand c on c.doc_id = p.doc_id "
                f"  where p.term in ({placeholders}) "
                f"  group by p.doc_id"
                f")"
            )
            params.extend(terms)
            ctes.append("_tot as (select count(*) as total_hits from _scored)")
            sql = (
                f"with {', '.join(ctes)} "
                f"select s.doc_id, s.score, t.total_hits "
                f"from _scored s cross join _tot t "
                f"order by s.score desc, s.doc_id asc limit ?"
            )
            params.append(limit)
            rows = con.execute(sql, params).fetchall()
            total_hits = int(rows[0][2]) if rows else 0
            return [(int(r[0]), float(r[1])) for r in rows], total_hits
        except (duckdb.ConversionException, duckdb.BinderException, duckdb.InvalidInputException) as e:
            raise SearchConfigError(f"invalid search filter value: {e}") from e
        except Exception as e:
            if not attempt and outputs.refresh_s3_credentials(e, s3_cfg):
                outputs.reset_readers()
                continue
            raise
        finally:
            con.close()
    return [], 0


def _search_scan(
    data_sources: list[str],
    text_weights: dict[str, float],
    terms: list[str],
    phrases: list[list[str]],
    filters: list[tuple[str, str, Any]],
    allowed_doc_ids: set[int] | None,
    limit: int,
    *,
    is_remote: bool,
) -> tuple[list[tuple[int, float]], int]:
    """Zero-index BM25F + exact-phrase scan over small tables or policy-scoped subsets.

    Uses the exact same Unicode tokenizer, stopword rules, position adjacency, and BM25F
    formula as ``parquet`` and ``split``, computed strictly over the visible candidate rows
    so restricted rows never influence IDF, document length, or timing.
    """
    if allowed_doc_ids is not None and not allowed_doc_ids:
        return [], 0
    if not terms or not data_sources:
        return [], 0

    src_arg: Any = data_sources[0] if len(data_sources) == 1 else data_sources
    src_sql = _read_parquet_sql(data_sources, union_by_name=True)
    text_items = list(text_weights.items())
    term_set = set(terms)
    need_pos = bool(phrases)

    cand_rows: list[tuple[Any, ...]] = []
    for attempt in range(2):
        s3_cfg = outputs.s3_query_config() if is_remote else None
        con = outputs.reader(s3_cfg=s3_cfg) if s3_cfg is not None else outputs.reader()
        try:
            src_rel = con.read_parquet(src_arg, union_by_name=True)
            all_cols = list(src_rel.columns)
            if filters:
                col_types = {c: str(t) for c, t in zip(src_rel.columns, src_rel.types, strict=True)}
                _validate_sql_filter_types(filters, col_types)
            doc_id_col = _internal_doc_id_col(all_cols)
            doc_id_ident = _sql_ident(doc_id_col)

            if allowed_doc_ids is not None:
                con.register("_allowed_docs", pa.table({"doc_id": pa.array(sorted(allowed_doc_ids), type=pa.int32())}))
                allow_join = f" join _allowed_docs _a on _a.doc_id = d.{doc_id_ident} "
            else:
                allow_join = ""

            filt_sql, filt_params = _sql_filter_clause(filters, alias="d")
            where_sql = f" where {filt_sql}" if filt_sql else ""
            text_proj = ", ".join(f"d.{_sql_ident(c)}" for c, _ in text_items)
            sql = (
                f"with _docs as ("
                f"  select (row_number() over () - 1)::integer as {doc_id_ident}, * from {src_sql}"
                f") "
                f"select d.{doc_id_ident}, {text_proj} "
                f"from _docs d{allow_join}{where_sql}"
            )
            cand_rows = con.execute(sql, filt_params).fetchall()
            break
        except (duckdb.ConversionException, duckdb.BinderException, duckdb.InvalidInputException) as e:
            raise SearchConfigError(f"invalid search filter value: {e}") from e
        except Exception as e:
            if not attempt and outputs.refresh_s3_credentials(e, s3_cfg):
                outputs.reset_readers()
                continue
            raise
        finally:
            con.close()

    n_docs = len(cand_rows)
    if n_docs == 0:
        return [], 0

    df_counts: dict[str, int] = defaultdict(int)
    doc_tfs: list[tuple[int, int, dict[str, float]]] = []
    total_len = 0

    for row in cand_rows:
        did = int(row[0])
        tf_map: dict[str, float] = {}
        pos_map: dict[str, set[int]] | None = defaultdict(set) if need_pos else None
        dlen = 0
        pos_offset = 0
        for col_idx, (_, w) in enumerate(text_items, start=1):
            val = row[col_idx]
            if val is None:
                continue
            toks = tokenize(str(val))
            dlen += len(toks)
            if pos_map is not None:
                for idx, tok in enumerate(toks):
                    if tok in term_set:
                        tf_map[tok] = tf_map.get(tok, 0.0) + w
                        pos_map[tok].add(pos_offset + idx)
                pos_offset += len(toks) + 10
            else:
                for tok in toks:
                    if tok in term_set:
                        tf_map[tok] = tf_map.get(tok, 0.0) + w
        total_len += dlen
        if not tf_map:
            continue
        for t in tf_map:
            df_counts[t] += 1
        if phrases and pos_map is not None:
            ok = True
            for p in phrases:
                p0 = pos_map.get(p[0])
                if not p0:
                    ok = False
                    break
                if not any(all((pos + off) in pos_map.get(p[off], ()) for off in range(1, len(p))) for pos in p0):
                    ok = False
                    break
            if not ok:
                continue
        doc_tfs.append((did, dlen, tf_map))

    if not doc_tfs:
        return [], 0

    avg_dl = total_len / max(1, n_docs)
    idfs = {
        t: math.log1p((n_docs - df + 0.5) / (df + 0.5))
        for t, df in df_counts.items()
    }
    scored: list[tuple[int, float]] = []
    for did, dlen, tf_map in doc_tfs:
        dl_norm = dlen / max(1.0, avg_dl)
        s = 0.0
        for t, tf in tf_map.items():
            s += idfs[t] * tf * (K1 + 1.0) / (tf + K1 * (1.0 - B + B * dl_norm))
        scored.append((did, s))

    scored.sort(key=lambda kv: (-kv[1], kv[0]))
    return scored[:limit], len(scored)


def _fetch_rows_by_doc_id(
    data_sources: list[str],
    doc_ids: list[int],
    *,
    is_remote: bool,
    allowed_columns: set[str] | None = None,
) -> dict[int, dict[str, Any]]:
    """Fetch only the winning top-k rows by 0-based ``doc_id`` from ``data_sources``."""
    if not doc_ids or not data_sources:
        return {}
    src_arg: Any = data_sources[0] if len(data_sources) == 1 else data_sources
    src_sql = _read_parquet_sql(data_sources, union_by_name=True)
    for attempt in range(2):
        s3_cfg = outputs.s3_query_config() if is_remote else None
        con = outputs.reader(s3_cfg=s3_cfg) if s3_cfg is not None else outputs.reader()
        try:
            # Read schema directly from relation without mutating the shared catalog.
            all_cols = list(con.read_parquet(src_arg, union_by_name=True).columns)
            doc_id_col = _internal_doc_id_col(all_cols)
            doc_id_ident = _sql_ident(doc_id_col)
            if allowed_columns is not None:
                keep_cols = [c for c in all_cols if c in allowed_columns]
            else:
                keep_cols = all_cols
            con.register("_want_ids", pa.table({"doc_id": pa.array(doc_ids, type=pa.int32())}))
            proj = ", ".join(f"d.{_sql_ident(c)}" for c in keep_cols)
            sel = f"d.{doc_id_ident}, {proj}" if proj else f"d.{doc_id_ident}"
            rel = con.sql(
                f"with _docs as ("
                f"  select (row_number() over () - 1)::integer as {doc_id_ident}, * from {src_sql}"
                f") "
                f"select {sel} from _docs d join _want_ids w on w.doc_id = d.{doc_id_ident}"
            )
            tbl = outputs.json_table(rel, raw=False)
            col_names = [c["name"] for c in tbl["columns"]]
            out: dict[int, dict[str, Any]] = {}
            for r in tbl["rows"]:
                did = int(r[0])
                out[did] = {col_names[i]: r[i] for i in range(1, len(col_names))}
            return out
        except Exception as e:
            if not attempt and outputs.refresh_s3_credentials(e, s3_cfg):
                outputs.reset_readers()
                continue
            raise
        finally:
            con.close()
    return {}


def execute_search(
    *,
    node: str,
    run_id: str,
    search_meta: dict[str, Any],
    data_sources: list[str],
    data_remote: bool,
    q: str,
    filters: dict[str, Any] | None = None,
    phrase: bool = False,
    limit: int = 20,
    snippets: bool = True,
    index_parquet_src: str | None = None,
    index_parquet_remote: bool = False,
    split_source: RangeSource | None = None,
    allowed_doc_ids: set[int] | None = None,
    allowed_columns: set[str] | None = None,
) -> dict[str, Any]:
    """Execute a document search query against the run's recorded index backend."""
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1 or limit > MAX_LIMIT:
        raise SearchConfigError(f"limit must be an integer between 1 and {MAX_LIMIT}")

    cfg = search_meta.get("config") or {}
    text_weights: dict[str, float] = dict(cfg.get("text") or {})
    declared_filters: list[str] = list(cfg.get("filters") or [])
    has_positions = bool(cfg.get("phrases"))
    backend = str(search_meta.get("backend") or "scan")

    # Enforce column-level policy on text columns as well as filters:
    # if a policy hides every indexed text column, refuse search cleanly.
    if allowed_columns is not None:
        visible_text = {c: w for c, w in text_weights.items() if c in allowed_columns}
        if not visible_text:
            raise PermissionError(f"no searchable text columns of {node} are permitted under this app's data policy")
        # If the policy hides some (not all) text columns, fall back to scan over ONLY visible text columns
        # so postings built from hidden text columns can never leak matches!
        if len(visible_text) < len(text_weights):
            text_weights = visible_text
            backend = "scan"

    # When a server-enforced row_filter policy restricts visible rows, score strictly over the
    # reader's visible subset so global corpus IDF/avg_dl and split range-fetch timing can never
    # leak information about restricted rows.
    if allowed_doc_ids is not None:
        backend = "scan"

    norm_filters = normalize_filters(filters, declared_filters, allowed_columns=allowed_columns)
    terms, phrases = parse_query(q, force_phrase=phrase)
    if phrases and not has_positions:
        raise SearchConfigError("exact phrase search requires `phrases=True` on this node's search config")
    if not terms:
        return {
            "node": node,
            "run_id": run_id,
            "backend": backend,
            "query": q,
            "total_hits": 0,
            "hits": [],
        }

    if backend == "split" and split_source is not None:
        ranked, total_hits = _search_split(
            split_source,
            terms,
            phrases,
            norm_filters,
            allowed_doc_ids,
            limit,
            has_positions=has_positions,
        )
    elif backend == "parquet" and index_parquet_src is not None:
        ranked, total_hits = _search_parquet_index(
            index_parquet_src,
            terms,
            phrases,
            norm_filters,
            allowed_doc_ids,
            limit,
            has_positions=has_positions,
            is_remote=index_parquet_remote,
            filter_col_map=_parquet_filter_map(declared_filters),
        )
    else:
        backend = "scan"
        ranked, total_hits = _search_scan(
            data_sources,
            text_weights,
            terms,
            phrases,
            norm_filters,
            allowed_doc_ids,
            limit,
            is_remote=data_remote,
        )

    doc_ids = [did for did, _ in ranked]
    fetched = _fetch_rows_by_doc_id(
        data_sources, doc_ids, is_remote=data_remote, allowed_columns=allowed_columns
    )
    snippet_cols = list(text_weights.keys())
    hits: list[dict[str, Any]] = []
    for did, score in ranked:
        row = fetched.get(did)
        if row is None:
            continue
        item: dict[str, Any] = {"score": round(float(score), 4), "row": row}
        if snippets:
            item["snippet"] = _make_snippet(row, snippet_cols, terms)
        hits.append(item)

    return {
        "node": node,
        "run_id": run_id,
        "backend": backend,
        "query": q,
        "total_hits": total_hits,
        "hits": hits,
    }
