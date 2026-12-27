"""Deterministic Zipfian document corpus, query workloads, Parquet & binary-split indexes, and HTTP range server."""

from __future__ import annotations

import bisect
import http.server
import re
import socketserver
import struct
import threading
import time
from collections import defaultdict
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

K1 = 1.2
B = 0.75
TITLE_BOOST = 2.5

STOPWORDS = frozenset(
    "a about all also an and any are as at be been but by can could do does for from had has have how if in into is it "
    "its may might more most not of on or our other should such than that the their them these they this those to "
    "was we were what when where which who why will with would you your".split()
)

TOKEN_RE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")

TICKERS = np.array([f"T{i:02d}" for i in range(24)])
SECTORS = np.array(["Tech", "Health", "Finance", "Energy", "Retail", "Industrials"])
YEARS = np.array([2021, 2022, 2023, 2024, 2025, 2026], dtype=np.int32)

COMMON_TERMS = [
    "risk", "revenue", "market", "company", "quarter", "report", "financial", "growth",
    "operating", "customer", "product", "service", "policy", "system", "period", "global",
    "capital", "asset", "value", "cost", "margin", "demand", "supply", "credit",
    "rate", "tax", "cash", "debt", "share", "business",
]

DOMAIN_SEEDS = [
    "semiconductor", "wafer", "foundry", "lithography", "tariff", "inflation", "cybersecurity",
    "encryption", "antitrust", "freight", "shipping", "climate", "drilling", "offshore",
    "liquidity", "datacenter", "cooling", "turbine", "battery", "patent", "litigation",
    "privacy", "sovereign", "currency", "inventory", "capacity", "compliance", "sanctions",
    "geopolitical", "workforce", "pension", "merger", "acquisition", "divestiture", "goodwill",
    "impairment", "derivative", "hedging", "dividend", "repurchase", "leverage", "covenant",
    "default", "subcontractor", "firmware", "telemetry", "ransomware", "outage", "redundancy",
    "export", "customs", "procurement", "backlog", "amortization", "depreciation", "audit",
    "remediation", "warranty", "recall", "clinical", "biologics", "reimbursement", "spectrum",
    "bandwidth", "latency", "egress", "storage", "parquet", "vector", "sharding", "replica",
    "pipeline", "refinery", "smelter", "cobalt", "lithium", "copper", "uranium", "hydrogen",
    "solar", "geothermal", "grid", "substation", "transformer", "insurance", "reinsurance",
    "underwriting", "actuarial", "mortgage", "securitization", "clearinghouse", "custodian",
    "brokerage", "fiduciary", "settlement", "treasury", "bondholder", "convertible", "preferred",
    "royalty",
]

PLANTED_PHRASES: list[tuple[str, ...]] = [
    ("supply", "chain", "disruption"),
    ("zero", "day", "vulnerability"),
    ("covenant", "breach", "waiver"),
    ("export", "control", "restriction"),
    ("antitrust", "consent", "decree"),
    ("interest", "rate", "swap"),
    ("cloud", "egress", "pricing"),
    ("semiconductor", "wafer", "shortage"),
    ("sovereign", "debt", "restructuring"),
    ("clinical", "trial", "enrollment"),
    ("grid", "interconnection", "backlog"),
    ("firmware", "rollback", "procedure"),
    ("goodwill", "impairment", "charge"),
    ("customs", "tariff", "escalation"),
    ("data", "residency", "mandate"),
    ("pension", "funding", "deficit"),
    ("subcontractor", "audit", "finding"),
    ("ransomware", "incident", "response"),
    ("battery", "thermal", "runaway"),
    ("refinery", "turnaround", "schedule"),
]

# Build a realistic ~16,000-term vocabulary: common + domain + synthetic Zipfian words + exact entity codes.
def build_vocab() -> tuple[list[str], list[str], list[str], list[str]]:
    """Return (common, medium, rare_words, exact_codes)."""
    phrase_words = {w for phrase in PLANTED_PHRASES for w in phrase}
    medium = list(dict.fromkeys([*DOMAIN_SEEDS, *sorted(phrase_words)]))
    # Expand medium domain vocabulary to ~1,200 realistic compound/suffixed terms.
    suffixes = ["ing", "ed", "al", "ion", "ment", "ity", "able", "ive", "er", "ory", "ics", "ized"]
    for base in DOMAIN_SEEDS:
        for suf in suffixes:
            w = f"{base}{suf}"
            if w not in medium and w not in COMMON_TERMS:
                medium.append(w)
    medium = medium[:1200]

    # 10,000 rarer English-like domain tokens + 4,000 exact identifier codes (ERR-xxxx, CIK-xxxx, SKU-xxxx, CL-xxxx).
    rare_words = [f"term{i:05d}" for i in range(10_000)]
    exact_codes = (
        [f"err-{1000 + i}" for i in range(1000)]
        + [f"cik-{10000 + i}" for i in range(1000)]
        + [f"sku-{20000 + i}" for i in range(1000)]
        + [f"cl-{30000 + i}" for i in range(1000)]
    )
    return list(COMMON_TERMS), medium, rare_words, exact_codes


def tokenize(text: str) -> list[str]:
    """Lowercase alphanumeric/hyphen tokens without common stopwords."""
    return [w for w in TOKEN_RE.findall(text.lower()) if w not in STOPWORDS]


def make_corpus(n_docs: int, words_per_doc: int = 100, seed: int = 42) -> pd.DataFrame:
    """Generate a deterministic Zipfian document corpus with titles, bodies, planted phrases, and exact codes."""
    rng = np.random.default_rng(seed)
    common, medium, rare_words, exact_codes = build_vocab()

    # Zipfian pools for fast vectorized sampling.
    med_arr = np.array(medium, dtype=object)
    med_ranks = np.arange(1, len(med_arr) + 1, dtype=np.float64)
    med_probs = 1.0 / (med_ranks ** 1.05)
    med_probs /= med_probs.sum()

    rare_arr = np.array(rare_words, dtype=object)
    rare_ranks = np.arange(1, len(rare_arr) + 1, dtype=np.float64)
    rare_probs = 1.0 / (rare_ranks ** 0.9)
    rare_probs /= rare_probs.sum()

    com_arr = np.array(common, dtype=object)
    code_arr = np.array(exact_codes, dtype=object)

    ticker_idx = rng.integers(0, len(TICKERS), size=n_docs)
    sector_idx = ticker_idx % len(SECTORS)
    year_idx = rng.integers(0, len(YEARS), size=n_docs)

    # Pre-sample token matrices in bulk (fast even at 100k-500k docs).
    w_common = max(4, int(words_per_doc * 0.22))
    w_medium = max(8, int(words_per_doc * 0.53))
    w_rare = max(4, words_per_doc - w_common - w_medium)

    com_idx = rng.integers(0, len(com_arr), size=(n_docs, w_common))
    med_idx = rng.choice(len(med_arr), size=(n_docs, w_medium), p=med_probs)
    rare_idx = rng.choice(len(rare_arr), size=(n_docs, w_rare), p=rare_probs)
    title_med = rng.choice(len(med_arr), size=(n_docs, 4), p=med_probs)
    title_com = rng.integers(0, len(com_arr), size=(n_docs, 2))
    # Plant an exact identifier in ~35% of docs (each code appears in ~0.01% of docs at 100k).
    has_code = rng.random(size=n_docs) < 0.35
    doc_code_idx = rng.integers(0, len(code_arr), size=n_docs)
    # Plant one exact phrase in ~15% of docs (~0.75% per phrase), and scatter phrase words separately in another ~10%.
    has_phrase = rng.random(size=n_docs) < 0.15
    phrase_idx = rng.integers(0, len(PLANTED_PHRASES), size=n_docs)
    scatter_phrase = (~has_phrase) & (rng.random(size=n_docs) < 0.12)

    titles: list[str] = []
    bodies: list[str] = []
    com_list = common
    med_list = medium
    rare_list = rare_words
    code_list = exact_codes
    phrase_strs = [" ".join(p) for p in PLANTED_PHRASES]

    for i in range(n_docs):
        t_words = [
            med_list[title_med[i, 0]],
            med_list[title_med[i, 1]],
            com_list[title_com[i, 0]],
            med_list[title_med[i, 2]],
            com_list[title_com[i, 1]],
            med_list[title_med[i, 3]],
        ]
        if has_code[i]:
            t_words.append(code_list[doc_code_idx[i]])
        titles.append(" ".join(t_words))

        b_words = (
            [com_list[k] for k in com_idx[i]]
            + [med_list[k] for k in med_idx[i]]
            + [rare_list[k] for k in rare_idx[i]]
        )
        if has_phrase[i]:
            # Insert exact phrase near the middle of the body.
            mid = len(b_words) // 2
            b_words[mid:mid] = list(PLANTED_PHRASES[phrase_idx[i]])
        elif scatter_phrase[i]:
            # Insert same phrase words separated by noise so bag-of-words matches but exact phrase does NOT.
            p = PLANTED_PHRASES[phrase_idx[i]]
            b_words.insert(2, p[0])
            b_words.insert(len(b_words) // 2, p[1])
            b_words.append(p[2])
        if has_code[i]:
            b_words.append(code_list[doc_code_idx[i]])
        bodies.append(" ".join(b_words))

    _ = phrase_strs
    return pd.DataFrame({
        "doc_id": np.arange(n_docs, dtype=np.int32),
        "ticker": TICKERS[ticker_idx],
        "sector": SECTORS[sector_idx],
        "year": YEARS[year_idx],
        "title": titles,
        "body": bodies,
    })


def row_groups(table: pa.Table, starts: np.ndarray) -> pa.RecordBatchReader:
    """Return a RecordBatchReader yielding one Parquet row group per slice in ``starts``."""

    def batches() -> Iterator[pa.RecordBatch]:
        if len(table) == 0:
            yield table.to_batches()[0] if table.to_batches() else pa.RecordBatch.from_pydict(
                {f.name: pa.array([], type=f.type) for f in table.schema}, schema=table.schema
            )
            return
        for start, stop in zip(starts, [*starts[1:], len(table)], strict=True):
            if stop > start:
                yield table.slice(int(start), int(stop - start)).combine_chunks().to_batches()[0]

    return pa.RecordBatchReader.from_batches(table.schema, batches())


def build_postings_data(
    corpus: pd.DataFrame,
    *,
    include_positions: bool = False,
    title_boost: float = 1.0,
) -> tuple[pd.DataFrame, float]:
    """Extract per-(term, doc_id) tf, weighted tf, doc_len, and optional body token positions.

    Returns ``(df, avg_doc_len)`` where ``df`` has columns:
    ``term, doc_id, tf, doc_len, ticker, sector, year`` (+ ``positions`` when requested).
    """
    doc_ids = corpus["doc_id"].to_numpy()
    tickers = corpus["ticker"].to_numpy()
    sectors = corpus["sector"].to_numpy()
    years = corpus["year"].to_numpy()
    titles = corpus["title"].tolist()
    bodies = corpus["body"].tolist()

    out_terms: list[str] = []
    out_docs: list[int] = []
    out_tfs: list[float] = []
    out_lens: list[int] = []
    out_positions: list[list[int]] = []

    total_len = 0
    doc_to_pos: dict[int, int] = {}

    for row_idx in range(len(doc_ids)):
        did = int(doc_ids[row_idx])
        doc_to_pos[did] = row_idx
        t_toks = tokenize(titles[row_idx])
        b_toks = tokenize(bodies[row_idx])
        dlen = len(t_toks) + len(b_toks)
        total_len += dlen

        tf_map: dict[str, float] = {}
        for tok in t_toks:
            tf_map[tok] = tf_map.get(tok, 0.0) + title_boost
        if include_positions:
            pos_map: dict[str, list[int]] = {}
            # Offset body positions past title + gap so a title end doesn't falsely bridge into body start.
            offset = len(t_toks) + 10
            for idx, tok in enumerate(t_toks):
                pos_map.setdefault(tok, []).append(idx)
            for idx, tok in enumerate(b_toks):
                tf_map[tok] = tf_map.get(tok, 0.0) + 1.0
                pos_map.setdefault(tok, []).append(offset + idx)
            for term, tf in tf_map.items():
                out_terms.append(term)
                out_docs.append(did)
                out_tfs.append(tf)
                out_lens.append(dlen)
                out_positions.append(pos_map[term])
        else:
            for tok in b_toks:
                tf_map[tok] = tf_map.get(tok, 0.0) + 1.0
            for term, tf in tf_map.items():
                out_terms.append(term)
                out_docs.append(did)
                out_tfs.append(tf)
                out_lens.append(dlen)

    avg_dl = total_len / max(1, len(doc_ids))
    doc_arr = np.asarray(out_docs, dtype=np.int32)
    row_lookup = np.array([doc_to_pos[d] for d in doc_arr], dtype=np.int32)

    data: dict[str, Any] = {
        "term": out_terms,
        "doc_id": doc_arr,
        "tf": np.asarray(out_tfs, dtype=np.float32),
        "doc_len": np.asarray(out_lens, dtype=np.int32),
        "ticker": tickers[row_lookup],
        "sector": sectors[row_lookup],
        "year": years[row_lookup],
    }
    if include_positions:
        data["positions"] = out_positions
    return pd.DataFrame(data), float(avg_dl)


def add_bm25_weights(df: pd.DataFrame, n_docs: int, avg_dl: float) -> pd.DataFrame:
    """Compute per-posting BM25 contribution ``weight`` (float32)."""
    df_counts = df.groupby("term")["doc_id"].transform("size").to_numpy(dtype=np.float64)
    idf = np.log1p((n_docs - df_counts + 0.5) / (df_counts + 0.5))
    tf = df["tf"].to_numpy(dtype=np.float64)
    dl_norm = df["doc_len"].to_numpy(dtype=np.float64) / max(1.0, avg_dl)
    weight = idf * tf * (K1 + 1.0) / (tf + K1 * (1.0 - B + B * dl_norm))
    return df.assign(weight=weight.astype(np.float32))


def write_parquet_exuvia_style(table: pa.Table, dest: Path, rg_rows: int) -> int:
    """Write a Parquet file with Exuvia's settings (v2.6, zstd, page indexes, explicit row groups)."""
    starts = np.arange(0, len(table), max(1, rg_rows))
    reader = row_groups(table, starts)
    with pq.ParquetWriter(
        dest,
        table.schema,
        compression="zstd",
        version="2.6",
        data_page_version="2.0",
        write_page_index=True,
        write_page_checksum=True,
    ) as writer:
        for batch in reader:
            writer.write_batch(batch)
    return pq.ParquetFile(dest).metadata.num_row_groups


def make_queries(corpus: pd.DataFrame, n_queries: int = 15, seed: int = 123) -> pd.DataFrame:
    """Build deterministic benchmark queries across 5 workloads with exact BM25 / phrase ground truth."""
    rng = np.random.default_rng(seed)
    common, medium, _, exact_codes = build_vocab()
    n_docs = len(corpus)

    # Build reference postings once to compute exact ground truth for every query.
    ref_df, avg_dl = build_postings_data(corpus, include_positions=True, title_boost=1.0)
    ref_df = add_bm25_weights(ref_df, n_docs=n_docs, avg_dl=avg_dl)

    # Index reference postings in memory by term for instant exact ground truth.
    by_term: dict[str, list[tuple[int, float, str, int, list[int]]]] = defaultdict(list)
    for row in ref_df.itertuples(index=False):
        by_term[row.term].append((int(row.doc_id), float(row.weight), str(row.ticker), int(row.year), row.positions))

    # Present exact codes that actually exist in at least one doc.
    present_codes = [c for c in exact_codes if c in by_term]
    # Medium terms with moderate document frequency (between 5 and 5% of docs).
    med_present = [w for w in medium if 2 <= len(by_term.get(w, ())) <= max(10, int(n_docs * 0.08))]
    if len(med_present) < 20:
        med_present = [w for w in medium if w in by_term]
    com_present = [w for w in common if w in by_term]

    def exact_bm25(
        q_terms: list[str],
        *,
        ticker: str | None = None,
        min_year: int | None = None,
        phrase: bool = False,
        k: int = 10,
    ) -> list[int]:
        scores: dict[int, float] = defaultdict(float)
        pos_by_doc: dict[int, list[set[int]]] | None = defaultdict(lambda: [set() for _ in q_terms]) if phrase else None
        for idx, t in enumerate(q_terms):
            for did, w, tk, yr, pos in by_term.get(t, ()):
                if ticker is not None and tk != ticker:
                    continue
                if min_year is not None and yr < min_year:
                    continue
                scores[did] += w
                if pos_by_doc is not None:
                    pos_by_doc[did][idx].update(pos)
        if phrase and pos_by_doc is not None:
            matched: dict[int, float] = {}
            for did, plist in pos_by_doc.items():
                if any(not s for s in plist):
                    continue
                # Check if there exists p in plist[0] such that p+1 in plist[1], p+2 in plist[2], ...
                if any(all((p + off) in plist[off] for off in range(1, len(q_terms))) for p in plist[0]):
                    matched[did] = scores[did]
            scores = matched
        ranked = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))
        return [did for did, _ in ranked[:k]]

    rows: list[dict[str, Any]] = []
    qid = 0

    # 1. bm25_multi: 3 medium domain terms
    for _ in range(n_queries):
        terms = [str(w) for w in rng.choice(med_present, size=min(3, len(med_present)), replace=False)]
        rows.append({
            "query_id": qid,
            "workload": "bm25_multi",
            "query_text": " ".join(terms),
            "terms": terms,
            "filter_ticker": "",
            "filter_min_year": 0,
            "is_phrase": False,
            "gt_top10": exact_bm25(terms),
        })
        qid += 1

    # 2. bm25_filtered: 2-3 medium terms + selective metadata filter (ticker & year >= 2024)
    for _ in range(n_queries):
        terms = [str(w) for w in rng.choice(med_present, size=min(3, len(med_present)), replace=False)]
        yr = 2024
        tk = str(rng.choice(TICKERS))
        gt = exact_bm25(terms, ticker=tk, min_year=yr)
        if not gt:
            for cand_tk in rng.permutation(TICKERS):
                cand_gt = exact_bm25(terms, ticker=str(cand_tk), min_year=yr)
                if cand_gt:
                    tk, gt = str(cand_tk), cand_gt
                    break
        rows.append({
            "query_id": qid,
            "workload": "bm25_filtered",
            "query_text": " ".join(terms),
            "terms": terms,
            "filter_ticker": tk,
            "filter_min_year": yr,
            "is_phrase": False,
            "gt_top10": gt,
        })
        qid += 1

    # 3. rare_exact: exact identifier lookup (ERR-xxxx / CIK-xxxx / SKU-xxxx)
    for _ in range(n_queries):
        code = str(rng.choice(present_codes)) if present_codes else str(rng.choice(med_present))
        terms = [code]
        rows.append({
            "query_id": qid,
            "workload": "rare_exact",
            "query_text": code,
            "terms": terms,
            "filter_ticker": "",
            "filter_min_year": 0,
            "is_phrase": False,
            "gt_top10": exact_bm25(terms),
        })
        qid += 1

    # 4. common_term: 2 high-DF common terms + 1 medium term (Zipfian stress test)
    for _ in range(n_queries):
        c_pick = [str(w) for w in rng.choice(com_present, size=min(2, len(com_present)), replace=False)]
        m_pick = [str(rng.choice(med_present))]
        terms = c_pick + m_pick
        rows.append({
            "query_id": qid,
            "workload": "common_term",
            "query_text": " ".join(terms),
            "terms": terms,
            "filter_ticker": "",
            "filter_min_year": 0,
            "is_phrase": False,
            "gt_top10": exact_bm25(terms),
        })
        qid += 1

    # 5. phrase: exact 3-word planted phrase (prefer phrases present in small corpora)
    present_phrases = [list(p) for p in PLANTED_PHRASES if exact_bm25(list(p), phrase=True)] or [list(p) for p in PLANTED_PHRASES]
    for i in range(n_queries):
        p = present_phrases[i % len(present_phrases)]
        rows.append({
            "query_id": qid,
            "workload": "phrase",
            "query_text": " ".join(p),
            "terms": p,
            "filter_ticker": "",
            "filter_min_year": 0,
            "is_phrase": True,
            "gt_top10": exact_bm25(p, phrase=True),
        })
        qid += 1

    return pd.DataFrame(rows)


def pct(vals: list[float], p: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    idx = min(len(s) - 1, max(0, int(round((p / 100.0) * (len(s) - 1)))))
    return float(s[idx])


def topk_match_pct(gt: list[list[int]], pred: list[list[int]], k: int = 10) -> float:
    """Recall@k against exact reference BM25/phrase ground truth (skipping empty GT queries cleanly)."""
    hits = 0
    total = 0
    for g, p in zip(gt, pred, strict=True):
        if not g:
            continue
        gk = g[:k]
        pk = p[:k]
        hits += len(set(gk).intersection(pk))
        total += len(gk)
    return 100.0 * hits / max(1, total)


# ---------------------------------------------------------------------------
# Compact Quickwit/Tantivy-style immutable binary split for object-store range GETs
# ---------------------------------------------------------------------------
# File layout (single immutable content-addressed file):
#   [postings_blocks ...]     (zstd-compressed impact-sorted columnar arrays per term)
#   [positions_blocks ...]    (zstd-compressed flattened positions + counts per term, separate section!)
#   [term_dict_blocks ...]    (zstd-compressed term dictionary blocks of 256 sorted terms each)
#   [block_index]             (zstd-compressed list of (first_term, block_offset, block_len))
#   [footer: 24 bytes]        (<magic:8s><block_idx_off:Q><block_idx_len:I><block_idx_raw:I>)
#
# A warm query performs ONLY:
#   1. 1 range GET per matching term-dict block (cached or ~2-4 KB)
#   2. 1 range GET per query term for its exact posting block (and NEVER reads positions unless phrase=True!)
#   3. For phrase queries only: 1 range GET per query term for its exact positions block.
SPLIT_MAGIC = b"XVSPLT01"
DICT_BLOCK_TERMS = 256
TICKER_TO_ID = {t: i for i, t in enumerate(TICKERS.tolist())}


def _zstd_compress(raw: bytes) -> tuple[bytes, int]:
    if not raw:
        return b"", 0
    return pa.compress(raw, codec="zstd", asbytes=True), len(raw)


def _zstd_decompress(comp: bytes, raw_len: int) -> bytes:
    if raw_len == 0:
        return b""
    return pa.decompress(comp, decompressed_size=raw_len, codec="zstd", asbytes=True)


def build_binary_split(postings_pos: pd.DataFrame, dest: Path) -> float:
    """Write a compact Quickwit/Tantivy-style immutable split file from impact-sorted postings+positions.

    Returns build time in seconds.
    """
    t0 = time.perf_counter()
    # Expect postings_pos sorted by (term, weight DESC, doc_id ASC).
    terms_col = postings_pos["term"].to_numpy()
    doc_col = postings_pos["doc_id"].to_numpy(dtype=np.uint32)
    weight_col = postings_pos["weight"].to_numpy(dtype=np.float32)
    ticker_col = np.fromiter((TICKER_TO_ID.get(t, 0) for t in postings_pos["ticker"]), dtype=np.uint8, count=len(postings_pos))
    year_col = (postings_pos["year"].to_numpy(dtype=np.int32) - 2000).clip(0, 255).astype(np.uint8)
    pos_col = postings_pos["positions"].tolist()

    # Locate contiguous term boundaries.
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

    # Section 1: postings blocks (impact-sorted per term, zstd-compressed columnar arrays).
    postings_meta: list[tuple[str, int, int, int, float]] = []  # term, off, clen, rlen, max_w
    positions_blobs: list[tuple[bytes, int]] = []

    with dest.open("wb") as f:
        for term, s, e in term_slices:
            cnt = e - s
            raw_post = (
                struct.pack("<I", cnt)
                + doc_col[s:e].tobytes()
                + weight_col[s:e].tobytes()
                + ticker_col[s:e].tobytes()
                + year_col[s:e].tobytes()
            )
            c_post, r_post = _zstd_compress(raw_post)
            off = f.tell()
            f.write(c_post)
            postings_meta.append((term, off, len(c_post), r_post, float(weight_col[s])))

            # Pack positions separately: counts (uint16[]) + flattened positions (uint16[]).
            p_lists = pos_col[s:e]
            counts = np.fromiter((len(p) for p in p_lists), dtype=np.uint16, count=cnt)
            flat = np.fromiter((x for p in p_lists for x in p), dtype=np.uint16, count=int(counts.sum()))
            raw_pos = struct.pack("<I", cnt) + counts.tobytes() + flat.tobytes()
            positions_blobs.append(_zstd_compress(raw_pos))

        # Section 2: positions blocks (kept physically separate so BM25 never fetches them).
        term_entries: list[tuple[str, int, int, int, int, int, int, float]] = []
        for (term, p_off, p_clen, p_rlen, max_w), (pos_comp, pos_rlen) in zip(postings_meta, positions_blobs, strict=True):
            pos_off = f.tell()
            f.write(pos_comp)
            term_entries.append((term, p_off, p_clen, p_rlen, pos_off, len(pos_comp), pos_rlen, max_w))

        # Section 3: chunked term dictionary blocks (256 terms each).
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

        # Section 4: block index.
        idx_parts = [struct.pack("<I", len(block_index_entries))]
        for first_term, blk_off, blk_clen, blk_rlen in block_index_entries:
            tb = first_term.encode("utf-8")
            idx_parts.append(struct.pack("<H", len(tb)) + tb + struct.pack("<QII", blk_off, blk_clen, blk_rlen))
        c_idx, r_idx = _zstd_compress(b"".join(idx_parts))
        idx_off = f.tell()
        f.write(c_idx)

        # Footer (24 bytes).
        f.write(struct.pack("<8sQII", SPLIT_MAGIC, idx_off, len(c_idx), r_idx))

    return time.perf_counter() - t0


class HttpRangeSplitReader:
    """Queries a remote immutable binary split strictly via HTTP Range GETs (Quickwit/Tantivy pattern)."""

    def __init__(self, url: str):
        from urllib.parse import urlparse
        import http.client

        self.url = url
        parsed = urlparse(url)
        self._host = parsed.hostname or "127.0.0.1"
        self._port = parsed.port or 80
        self._path = parsed.path or "/"
        self._conn = http.client.HTTPConnection(self._host, self._port, timeout=30)
        self._block_first_terms: list[str] = []
        self._block_locs: list[tuple[int, int, int]] = []
        self._dict_cache: dict[int, dict[str, tuple[int, int, int, int, int, int, float]]] = {}
        self._loaded_footer = False

    def close(self) -> None:
        self._conn.close()

    def _range_request(self, range_value: str) -> bytes:
        self._conn.request("GET", self._path, headers={"Range": range_value, "Connection": "keep-alive"})
        resp = self._conn.getresponse()
        data = resp.read()
        if resp.status not in (200, 206):
            raise RuntimeError(f"HTTP {resp.status} for Range {range_value}")
        return data

    def _get_range(self, start: int, end: int) -> bytes:
        return self._range_request(f"bytes={start}-{end}")

    def _get_suffix(self, n_bytes: int) -> bytes:
        return self._range_request(f"bytes=-{n_bytes}")

    def _ensure_footer(self) -> None:
        if self._loaded_footer:
            return
        # Read tail (64 KiB) in one GET — covers footer + block index in a single round-trip!
        tail = self._get_suffix(65536)
        magic, idx_off, idx_clen, idx_rlen = struct.unpack("<8sQII", tail[-24:])
        if magic != SPLIT_MAGIC:
            raise ValueError(f"Bad split magic: {magic!r}")
        if len(tail) >= 24 + idx_clen:
            c_idx = tail[-24 - idx_clen : -24]
        else:
            c_idx = self._get_range(idx_off, idx_off + idx_clen - 1)
        raw_idx = _zstd_decompress(c_idx, idx_rlen)
        (n_blocks,) = struct.unpack_from("<I", raw_idx, 0)
        pos = 4
        for _ in range(n_blocks):
            (tlen,) = struct.unpack_from("<H", raw_idx, pos)
            pos += 2
            ft = raw_idx[pos : pos + tlen].decode("utf-8")
            pos += tlen
            blk_off, blk_clen, blk_rlen = struct.unpack_from("<QII", raw_idx, pos)
            pos += 16
            self._block_first_terms.append(ft)
            self._block_locs.append((blk_off, blk_clen, blk_rlen))
        self._loaded_footer = True

    def _lookup_term(self, term: str) -> tuple[int, int, int, int, int, int, float] | None:
        self._ensure_footer()
        if not self._block_first_terms:
            return None
        b_idx = bisect.bisect_right(self._block_first_terms, term) - 1
        if b_idx < 0:
            return None
        block = self._dict_cache.get(b_idx)
        if block is None:
            blk_off, blk_clen, blk_rlen = self._block_locs[b_idx]
            raw = _zstd_decompress(self._get_range(blk_off, blk_off + blk_clen - 1), blk_rlen)
            (cnt,) = struct.unpack_from("<H", raw, 0)
            pos = 2
            block = {}
            for _ in range(cnt):
                (tlen,) = struct.unpack_from("<H", raw, pos)
                pos += 2
                t = raw[pos : pos + tlen].decode("utf-8")
                pos += tlen
                vals = struct.unpack_from("<QIIQIIf", raw, pos)
                pos += 36
                block[t] = vals
            self._dict_cache[b_idx] = block
        return block.get(term)

    def _fetch_postings(self, p_off: int, p_clen: int, p_rlen: int) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        raw = _zstd_decompress(self._get_range(p_off, p_off + p_clen - 1), p_rlen)
        (cnt,) = struct.unpack_from("<I", raw, 0)
        o1 = 4
        o2 = o1 + cnt * 4
        o3 = o2 + cnt * 4
        o4 = o3 + cnt
        docs = np.frombuffer(raw, dtype=np.uint32, count=cnt, offset=o1)
        weights = np.frombuffer(raw, dtype=np.float32, count=cnt, offset=o2)
        tickers = np.frombuffer(raw, dtype=np.uint8, count=cnt, offset=o3)
        years = np.frombuffer(raw, dtype=np.uint8, count=cnt, offset=o4)
        return docs, weights, tickers, years

    def _fetch_positions(self, pos_off: int, pos_clen: int, pos_rlen: int) -> list[np.ndarray]:
        raw = _zstd_decompress(self._get_range(pos_off, pos_off + pos_clen - 1), pos_rlen)
        (cnt,) = struct.unpack_from("<I", raw, 0)
        counts = np.frombuffer(raw, dtype=np.uint16, count=cnt, offset=4)
        flat = np.frombuffer(raw, dtype=np.uint16, offset=4 + cnt * 2)
        ends = np.cumsum(counts, dtype=np.int64)
        starts = np.empty_like(ends)
        if cnt > 0:
            starts[0] = 0
            starts[1:] = ends[:-1]
        return [flat[starts[i] : ends[i]] for i in range(cnt)]

    def search(
        self,
        terms: list[str],
        *,
        ticker: str = "",
        min_year: int = 0,
        phrase: bool = False,
        k: int = 10,
    ) -> list[int]:
        entries = []
        for t in terms:
            e = self._lookup_term(t)
            if e is None:
                if phrase:
                    return []
                continue
            entries.append((t, e))
        if not entries:
            return []

        want_tk = TICKER_TO_ID[ticker] if ticker else -1
        want_yr = min_year - 2000 if min_year else -1

        scores: dict[int, float] = defaultdict(float)
        if not phrase:
            for _, (p_off, p_clen, p_rlen, _, _, _, _) in entries:
                docs, weights, tickers, years = self._fetch_postings(p_off, p_clen, p_rlen)
                if want_tk >= 0 or want_yr >= 0:
                    mask = np.ones(len(docs), dtype=bool)
                    if want_tk >= 0:
                        mask &= tickers == want_tk
                    if want_yr >= 0:
                        mask &= years >= want_yr
                    docs = docs[mask]
                    weights = weights[mask]
                for d, w in zip(docs.tolist(), weights.tolist(), strict=True):
                    scores[d] += w
            ranked = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))
            return [did for did, _ in ranked[:k]]

        # Phrase query: intersect candidate doc_ids first, then fetch positions only if candidates exist.
        term_docs: list[tuple[np.ndarray, np.ndarray, tuple[int, int, int]]] = []
        cand_set: set[int] | None = None
        for _, (p_off, p_clen, p_rlen, pos_off, pos_clen, pos_rlen, _) in entries:
            docs, weights, tickers, years = self._fetch_postings(p_off, p_clen, p_rlen)
            if want_tk >= 0 or want_yr >= 0:
                mask = np.ones(len(docs), dtype=bool)
                if want_tk >= 0:
                    mask &= tickers == want_tk
                if want_yr >= 0:
                    mask &= years >= want_yr
                docs = docs[mask]
                weights = weights[mask]
            dset = set(docs.tolist())
            cand_set = dset if cand_set is None else (cand_set & dset)
            term_docs.append((docs, weights, (pos_off, pos_clen, pos_rlen)))
            if not cand_set:
                return []

        assert cand_set is not None
        pos_by_doc: dict[int, list[set[int]]] = {d: [set() for _ in entries] for d in cand_set}
        for idx, (docs, weights, (pos_off, pos_clen, pos_rlen)) in enumerate(term_docs):
            all_pos = self._fetch_positions(pos_off, pos_clen, pos_rlen)
            for i, d in enumerate(docs.tolist()):
                if d in cand_set:
                    scores[d] += float(weights[i])
                    pos_by_doc[d][idx].update(all_pos[i].tolist())

        matched: list[tuple[float, int]] = []
        n_terms = len(entries)
        for d, plist in pos_by_doc.items():
            if any(all((p + off) in plist[off] for off in range(1, n_terms)) for p in plist[0]):
                matched.append((-scores[d], d))
        matched.sort()
        return [d for _, d in matched[:k]]


class MeteredRangeServer:
    """In-process HTTP/1.1 byte-range server that counts GET requests and exact bytes transferred."""

    def __init__(self, files: dict[str, Path]):
        self.files = {name: Path(path).resolve() for name, path in files.items()}
        self.lock = threading.Lock()
        self.reset()
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            disable_nagle_algorithm = True

            def log_message(self, format: str, *args: object) -> None:
                pass

            def _resolve(self) -> tuple[str, Path] | None:
                name = self.path.split("?", 1)[0].lstrip("/")
                p = outer.files.get(name)
                if p is None or not p.is_file():
                    self.send_error(404)
                    return None
                return name, p

            def do_HEAD(self) -> None:
                found = self._resolve()
                if found is None:
                    return
                name, p = found
                size = p.stat().st_size
                with outer.lock:
                    outer.head_reqs += 1
                    outer.by_file.setdefault(name, {"gets": 0, "heads": 0, "bytes": 0})["heads"] += 1
                self.send_response(200)
                self.send_header("Content-Length", str(size))
                self.send_header("Accept-Ranges", "bytes")
                self.end_headers()

            def do_GET(self) -> None:
                found = self._resolve()
                if found is None:
                    return
                name, p = found
                size = p.stat().st_size
                rng_hdr = self.headers.get("Range")
                if rng_hdr:
                    m = re.match(r"bytes=(\d*)-(\d*)", rng_hdr)
                    if not m:
                        self.send_error(416)
                        return
                    s_str, e_str = m.groups()
                    if s_str == "" and e_str != "":
                        start = max(0, size - int(e_str))
                        end = size - 1
                    else:
                        start = int(s_str)
                        end = int(e_str) if e_str else size - 1
                    end = min(end, size - 1)
                    if start > end or start >= size:
                        self.send_error(416)
                        return
                    with p.open("rb") as f:
                        f.seek(start)
                        data = f.read(end - start + 1)
                    with outer.lock:
                        outer.get_reqs += 1
                        outer.bytes_sent += len(data)
                        entry = outer.by_file.setdefault(name, {"gets": 0, "heads": 0, "bytes": 0})
                        entry["gets"] += 1
                        entry["bytes"] += len(data)
                    self.send_response(206)
                    self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
                    self.send_header("Content-Length", str(len(data)))
                    self.send_header("Accept-Ranges", "bytes")
                    self.end_headers()
                    self.wfile.write(data)
                else:
                    data = p.read_bytes()
                    with outer.lock:
                        outer.get_reqs += 1
                        outer.bytes_sent += len(data)
                        entry = outer.by_file.setdefault(name, {"gets": 0, "heads": 0, "bytes": 0})
                        entry["gets"] += 1
                        entry["bytes"] += len(data)
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(data)))
                    self.send_header("Accept-Ranges", "bytes")
                    self.end_headers()
                    self.wfile.write(data)

        class _Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
            daemon_threads = True
            allow_reuse_address = True

        self._server = _Server(("127.0.0.1", 0), Handler)
        self.port = self._server.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    def reset(self) -> None:
        with self.lock:
            self.get_reqs = 0
            self.head_reqs = 0
            self.bytes_sent = 0
            self.by_file: dict[str, dict[str, int]] = {}

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            return {
                "get_reqs": self.get_reqs,
                "head_reqs": self.head_reqs,
                "bytes_sent": self.bytes_sent,
                "by_file": {k: dict(v) for k, v in self.by_file.items()},
            }

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()


# Shared SQL builders for Parquet BM25 & exact phrase queries in DuckDB.
def sql_bm25_single(terms: list[str], *, table: str = "postings", ticker: str = "", min_year: int = 0, limit: int = 10) -> str:
    wanted = ", ".join("'" + t.replace("'", "''") + "'" for t in terms)
    filt = ""
    if ticker:
        filt += f" and ticker = '{ticker.replace(chr(39), chr(39)*2)}'"
    if min_year:
        filt += f" and year >= {int(min_year)}"
    return (
        f"select doc_id, sum(weight) as score "
        f"from {table} where term in ({wanted}){filt} "
        f"group by doc_id order by score desc, doc_id asc limit {int(limit)}"
    )


def sql_bm25_segmented(
    terms: list[str],
    *,
    table: str = "postings_seg",
    stats_table: str = "term_stats",
    n_docs: int,
    avg_dl: float,
    ticker: str = "",
    min_year: int = 0,
    limit: int = 10,
) -> str:
    wanted = ", ".join("'" + t.replace("'", "''") + "'" for t in terms)
    filt = ""
    if ticker:
        filt += f" and p.ticker = '{ticker.replace(chr(39), chr(39)*2)}'"
    if min_year:
        filt += f" and p.year >= {int(min_year)}"
    return (
        f"with ts as (select term, df from {stats_table} where term in ({wanted})) "
        f"select p.doc_id, "
        f"sum(ln(1.0 + ({int(n_docs)} - ts.df + 0.5) / (ts.df + 0.5)) * p.tf * {K1 + 1.0} "
        f"    / (p.tf + {K1} * (1.0 - {B} + {B} * p.doc_len / {max(1.0, float(avg_dl))}))) as score "
        f"from {table} p join ts on ts.term = p.term "
        f"where p.term in ({wanted}){filt} "
        f"group by p.doc_id order by score desc, p.doc_id asc limit {int(limit)}"
    )


def sql_phrase_parquet(terms: list[str], *, table: str = "postings_pos", limit: int = 10) -> str:
    """Exact ordered phrase query using columnar ``positions: uint32[]`` in DuckDB SQL."""
    if not terms:
        return f"select doc_id, 0.0 as score from {table} where false limit {int(limit)}"
    if len(terms) == 1:
        return sql_bm25_single(terms, table=table, limit=limit)
    ctes = []
    for i, t in enumerate(terms):
        qt = t.replace("'", "''")
        ctes.append(f"t{i} as (select doc_id, weight, positions from {table} where term = '{qt}')")
    joins = " ".join(
        f"join t{i} on t{i}.doc_id = t0.doc_id" for i in range(1, len(terms))
    )
    score_expr = " + ".join(f"t{i}.weight" for i in range(len(terms)))
    # Check if there exists any p in t0.positions such that p+i is in ti.positions for every i >= 1.
    adj_checks = " and ".join(
        f"list_contains(t{i}.positions, p + {i})" for i in range(1, len(terms))
    )
    return (
        f"with {', '.join(ctes)} "
        f"select t0.doc_id, ({score_expr}) as score "
        f"from t0 {joins} "
        f"where len(list_filter(t0.positions, lambda p: {adj_checks})) > 0 "
        f"order by score desc, t0.doc_id asc limit {int(limit)}"
    )
