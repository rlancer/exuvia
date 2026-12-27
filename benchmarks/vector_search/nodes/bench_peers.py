"""Optional peer vector DB benchmarks (DuckDB VSS, FAISS, USearch, LanceDB, ChromaDB) when installed."""

from __future__ import annotations

import shutil
import tempfile
import time
from pathlib import Path

import duckdb
import exuvia
import numpy as np
import pandas as pd
import pyarrow as pa


def _dir_mb(p: Path) -> float:
    if p.is_file():
        return p.stat().st_size / (1024 * 1024)
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file()) / (1024 * 1024)


@exuvia.node(params=["dim", "probes"])
def bench_peers(corpus_f32: pa.Table, queries: pd.DataFrame) -> pd.DataFrame:
    from lib.bench import pct, recall_at_k

    dim = int(exuvia.param("dim"))
    probes = int(exuvia.param("probes"))
    n = len(corpus_f32)
    corpus = corpus_f32["embedding"].combine_chunks().values.to_numpy().reshape(n, dim).astype(np.float32)
    q_f32 = np.stack([np.asarray(row, dtype=np.float32) for row in queries["vector_f32"]])
    gt = [row.tolist() for row in queries["gt_top10"]]

    rows = []
    with tempfile.TemporaryDirectory(prefix="exuvia_vec_peers_") as tmp:
        tmp_dir = Path(tmp)

        # 1. DuckDB VSS HNSW (native DuckDB extension, if already installed locally)
        ddb_path = tmp_dir / "vss.duckdb"
        con = duckdb.connect(str(ddb_path))
        try:
            con.execute("LOAD vss; SET hnsw_enable_experimental_persistence = true;")
            tbl = pa.table({
                "id": pa.array(np.arange(n, dtype=np.int32)),
                "vec": pa.FixedSizeListArray.from_arrays(pa.array(corpus.ravel(), type=pa.float32()), dim),
            })
            con.register("src", tbl)
            con.execute(f"create table items as select id, vec::FLOAT[{dim}] as vec from src")
            con.execute("create index hnsw_idx on items using hnsw (vec) with (metric = 'cosine', M = 16, ef_construction = 128, ef_search = 64)")
            con.execute("checkpoint;")
            times, preds = [], []
            for i in range(len(q_f32)):
                pt = f"[{','.join(f'{x:.6f}' for x in q_f32[i].tolist())}]::FLOAT[{dim}]"
                t0 = time.perf_counter()
                res = con.execute(f"select id from items order by array_cosine_distance(vec, {pt}) limit 10").fetchall()
                times.append((time.perf_counter() - t0) * 1000.0)
                preds.append([r[0] for r in res])
            warm = times[1:] if len(times) > 1 else times
            rows.append({
                "suite": "peers",
                "engine": "duckdb_vss_hnsw_f32",
                "row_groups": None,
                "disk_mb": round(_dir_mb(ddb_path), 2),
                "cold_ms": round(times[0], 2),
                "p50_ms": round(pct(warm, 50), 2),
                "p95_ms": round(pct(warm, 95), 2),
                "recall10_pct": round(recall_at_k(gt, preds), 2),
                "http_mb": None,
                "http_gets": None,
            })
        except duckdb.Error:
            pass
        finally:
            con.close()

        # 2. FAISS (if installed)
        try:
            import faiss

            nlist = max(1, round(n ** 0.5))
            quantizer = faiss.IndexFlatIP(dim)
            f_ivf = faiss.IndexIVFFlat(quantizer, dim, nlist, faiss.METRIC_INNER_PRODUCT)
            f_ivf.train(corpus[: min(100_000, n)])
            f_ivf.add(corpus)
            f_ivf.nprobe = min(probes, nlist)
            f_path = tmp_dir / "faiss_ivf.index"
            faiss.write_index(f_ivf, str(f_path))
            times, preds = [], []
            for i in range(len(q_f32)):
                t0 = time.perf_counter()
                _, ids = f_ivf.search(q_f32[i : i + 1], 10)
                times.append((time.perf_counter() - t0) * 1000.0)
                preds.append(ids[0].tolist())
            warm = times[1:] if len(times) > 1 else times
            rows.append({
                "suite": "peers",
                "engine": f"faiss_ivfflat_p{probes}",
                "row_groups": None,
                "disk_mb": round(_dir_mb(f_path), 2),
                "cold_ms": round(times[0], 2),
                "p50_ms": round(pct(warm, 50), 2),
                "p95_ms": round(pct(warm, 95), 2),
                "recall10_pct": round(recall_at_k(gt, preds), 2),
                "http_mb": None,
                "http_gets": None,
            })
        except ImportError:
            pass

        # 3. USearch mmap HNSW (if installed)
        try:
            from usearch.index import Index as USearchIndex

            u_idx = USearchIndex(ndim=dim, metric="cos", dtype="f16", connectivity=16, expansion_add=128, expansion_search=64)
            u_idx.add(np.arange(n, dtype=np.uint64), corpus)
            u_path = tmp_dir / "usearch_f16.usearch"
            u_idx.save(str(u_path))
            del u_idx
            u_view = USearchIndex.restore(str(u_path), view=True)
            times, preds = [], []
            for i in range(len(q_f32)):
                t0 = time.perf_counter()
                m = u_view.search(q_f32[i], 10, threads=1)
                times.append((time.perf_counter() - t0) * 1000.0)
                preds.append(m.keys.tolist())
            warm = times[1:] if len(times) > 1 else times
            rows.append({
                "suite": "peers",
                "engine": "usearch_hnsw_f16_mmap",
                "row_groups": None,
                "disk_mb": round(_dir_mb(u_path), 2),
                "cold_ms": round(times[0], 2),
                "p50_ms": round(pct(warm, 50), 2),
                "p95_ms": round(pct(warm, 95), 2),
                "recall10_pct": round(recall_at_k(gt, preds), 2),
                "http_mb": None,
                "http_gets": None,
            })
        except ImportError:
            pass

        # 4. LanceDB IVF_PQ (if installed)
        try:
            import lancedb

            l_dir = tmp_dir / "lancedb"
            db = lancedb.connect(str(l_dir))
            tbl = db.create_table(
                "items",
                data=pa.table({
                    "id": pa.array(np.arange(n, dtype=np.int32)),
                    "vector": pa.FixedSizeListArray.from_arrays(pa.array(corpus.ravel(), type=pa.float32()), dim),
                }),
                mode="overwrite",
            )
            num_parts = max(16, round(n ** 0.5))
            if n >= 256:
                tbl.create_index(metric="cosine", num_partitions=num_parts, num_sub_vectors=min(64, dim // 8), index_type="IVF_PQ", replace=True)
            times, preds = [], []
            for i in range(len(q_f32)):
                t0 = time.perf_counter()
                res = tbl.search(q_f32[i]).metric("cosine").nprobes(probes).refine_factor(4).limit(10).to_arrow()
                times.append((time.perf_counter() - t0) * 1000.0)
                preds.append(res["id"].to_pylist())
            warm = times[1:] if len(times) > 1 else times
            rows.append({
                "suite": "peers",
                "engine": f"lancedb_ivfpq_p{probes}",
                "row_groups": None,
                "disk_mb": round(_dir_mb(l_dir), 2),
                "cold_ms": round(times[0], 2),
                "p50_ms": round(pct(warm, 50), 2),
                "p95_ms": round(pct(warm, 95), 2),
                "recall10_pct": round(recall_at_k(gt, preds), 2),
                "http_mb": None,
                "http_gets": None,
            })
            shutil.rmtree(l_dir, ignore_errors=True)
        except ImportError:
            pass

    if not rows:
        return pd.DataFrame(
            columns=["suite", "engine", "row_groups", "disk_mb", "cold_ms", "p50_ms", "p95_ms", "recall10_pct", "http_mb", "http_gets"]
        )
    return pd.DataFrame(rows)
