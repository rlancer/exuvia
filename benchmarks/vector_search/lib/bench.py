"""Shared deterministic corpus generator, IVF/BM25 helpers, and metered HTTP range server."""

from __future__ import annotations

import http.server
import importlib.util
import math
import os
import re
import socketserver
import threading
from pathlib import Path

import numpy as np

# Reuse the live examples/sec_research/lib/index.py implementation when running inside the repo.
_SEC_INDEX_PATH = Path(
    os.environ.get("EXUVIA_SEC_INDEX_PATH")
    or Path(__file__).resolve().parents[3] / "examples" / "sec_research" / "lib" / "index.py"
)
if _SEC_INDEX_PATH.is_file():
    _spec = importlib.util.spec_from_file_location("_sec_research_index", _SEC_INDEX_PATH)
    assert _spec is not None and _spec.loader is not None
    sec_index = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(sec_index)
else:
    raise RuntimeError(f"Expected examples/sec_research/lib/index.py at {_SEC_INDEX_PATH}")

VOCAB = [
    "supply", "chain", "wafer", "foundry", "tariff", "inflation", "cybersecurity",
    "artificial", "intelligence", "regulation", "antitrust", "margin", "freight",
    "climate", "drilling", "offshore", "credit", "liquidity", "interest", "rate",
    "semiconductor", "cloud", "datacenters", "energy", "transition", "patent",
    "litigation", "privacy", "sovereign", "currency", "inventory", "demand",
    "capacity", "compliance", "sanctions", "geopolitical", "workforce", "pension",
    "merger", "acquisition", "divestiture", "goodwill", "impairment", "derivative",
    "hedging", "dividend", "repurchase", "leverage", "covenant", "default",
]

TICKERS = np.array([f"T{i:02d}" for i in range(24)])
SECTORS = np.array(["Tech", "Health", "Finance", "Energy", "Retail", "Industrials"])
YEARS = np.array([2021, 2022, 2023, 2024, 2025, 2026], dtype=np.int32)

SAMPLE_WORD_QUERIES = [
    ["supply", "chain", "wafer"],
    ["artificial", "intelligence", "regulation"],
    ["drilling", "offshore", "climate"],
    ["credit", "liquidity", "interest"],
    ["cybersecurity", "privacy", "compliance"],
]


def make_vectors(n: int, dim: int, n_topics: int = 300, n_queries: int = 25, seed: int = 42) -> tuple[np.ndarray, np.ndarray]:
    """Generate unit-normalized float32 embeddings with realistic 2-topic overlap."""
    rng = np.random.default_rng(seed)
    n_topics = max(2, min(n_topics, n))
    ranks = np.arange(1, n_topics + 1, dtype=np.float64)
    probs = 1.0 / (ranks ** 0.5)
    probs /= probs.sum()

    topics = rng.normal(size=(n_topics, dim)).astype(np.float32)
    topics /= np.linalg.norm(topics, axis=1, keepdims=True)

    corpus = np.empty((n, dim), dtype=np.float32)
    chunk = 100_000
    for start in range(0, n, chunk):
        end = min(start + chunk, n)
        m = end - start
        t1 = rng.choice(n_topics, size=m, p=probs)
        t2 = rng.choice(n_topics, size=m, p=probs)
        noise = rng.normal(scale=1.2 / math.sqrt(dim), size=(m, dim)).astype(np.float32)
        vecs = 0.75 * topics[t1] + 0.35 * topics[t2] + noise
        vecs /= np.linalg.norm(vecs, axis=1, keepdims=True)
        corpus[start:end] = vecs

    q_count = min(n_queries, n)
    q_idx = rng.choice(n, size=q_count, replace=False)
    q_noise = rng.normal(scale=0.85 / math.sqrt(dim), size=(q_count, dim)).astype(np.float32)
    queries = corpus[q_idx] + q_noise
    queries /= np.linalg.norm(queries, axis=1, keepdims=True)
    return corpus, queries


def quantize_int8(vecs: np.ndarray) -> np.ndarray:
    """Exact per-vector max-scaled int8 quantization from examples/sec_research/lib/models.py."""
    out = np.empty(vecs.shape, dtype=np.int8)
    chunk = 100_000
    for start in range(0, len(vecs), chunk):
        end = min(start + chunk, len(vecs))
        part = vecs[start:end]
        mx = np.abs(part).max(axis=1, keepdims=True)
        mx = np.where(mx == 0, 1.0, mx)
        out[start:end] = np.round(part / mx * 127.0).astype(np.int8)
    return out


def make_metadata(n: int, seed: int = 42) -> dict[str, np.ndarray | list[str]]:
    """Deterministic passage metadata matching examples/sec_research's schema."""
    rng = np.random.default_rng(seed + 1)
    ticker_idx = rng.integers(0, len(TICKERS), size=n)
    sector_idx = ticker_idx % len(SECTORS)
    year_idx = rng.integers(0, len(YEARS), size=n)
    vlen = len(VOCAB)
    # Topic-correlated synthetic text (~180 chars) for BM25 benchmarking.
    extra = rng.integers(0, vlen, size=(n, 10))
    texts = [
        f"{VOCAB[i % vlen]} {VOCAB[(i + 1) % vlen]} {VOCAB[(i + 2) % vlen]} "
        + " ".join(VOCAB[k] for k in extra[i])
        + " risk factor disclosure annual report financial condition."
        for i in range(n)
    ]
    return {
        "ticker": TICKERS[ticker_idx],
        "company": TICKERS[ticker_idx],
        "sector": SECTORS[sector_idx],
        "year": YEARS[year_idx],
        "text": texts,
    }


def pct(vals: list[float], p: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    idx = min(len(s) - 1, max(0, int(round((p / 100.0) * (len(s) - 1)))))
    return float(s[idx])


def recall_at_k(gt: list[list[int]], pred: list[list[int]], k: int = 10) -> float:
    hits = sum(len(set(g[:k]).intersection(p[:k])) for g, p in zip(gt, pred, strict=True))
    return 100.0 * hits / max(1, len(gt) * k)


class MeteredRangeServer:
    """In-process HTTP/1.1 byte-range server that counts GET requests and exact bytes transferred."""

    def __init__(self, files: dict[str, Path]):
        self.files = {name: Path(path).resolve() for name, path in files.items()}
        self.lock = threading.Lock()
        self.reset()
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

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

    def snapshot(self) -> dict:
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
