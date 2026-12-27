-- Unified vector benchmark comparison across brute-force, IVF-Parquet, HTTP range reads, and peer engines.
with combined as (
    select suite, engine, row_groups, disk_mb, cold_ms, p50_ms, p95_ms, recall10_pct, http_mb, http_gets from bench_brute_force
    union all
    select suite, engine, row_groups, disk_mb, cold_ms, p50_ms, p95_ms, recall10_pct, http_mb, http_gets from bench_ivf
    union all
    select suite, engine, row_groups, disk_mb, cold_ms, p50_ms, p95_ms, recall10_pct, http_mb, http_gets from bench_httpfs
    union all
    select suite, engine, row_groups, disk_mb, cold_ms, p50_ms, p95_ms, recall10_pct, http_mb, http_gets from bench_peers
)
select
    suite,
    engine,
    row_groups,
    disk_mb,
    cold_ms,
    p50_ms,
    p95_ms,
    recall10_pct,
    http_mb,
    http_gets
from combined
order by suite, p50_ms asc
