-- Unified document search benchmark comparison across brute-force scan, Parquet-native layouts, HTTP range reads, binary splits, and embedded peer engines.
with combined as (
    select suite, engine, workload, n_docs, row_groups, build_s, disk_mb, cold_ms, p50_ms, p95_ms, recall10_pct, http_mb, http_gets from bench_brute_force
    union all
    select suite, engine, workload, n_docs, row_groups, build_s, disk_mb, cold_ms, p50_ms, p95_ms, recall10_pct, http_mb, http_gets from bench_parquet_local
    union all
    select suite, engine, workload, n_docs, row_groups, build_s, disk_mb, cold_ms, p50_ms, p95_ms, recall10_pct, http_mb, http_gets from bench_httpfs
    union all
    select suite, engine, workload, n_docs, row_groups, build_s, disk_mb, cold_ms, p50_ms, p95_ms, recall10_pct, http_mb, http_gets from bench_peers
)
select
    suite,
    engine,
    workload,
    n_docs,
    row_groups,
    build_s,
    disk_mb,
    cold_ms,
    p50_ms,
    p95_ms,
    recall10_pct,
    http_mb,
    http_gets
from combined
order by workload, suite, p50_ms asc
