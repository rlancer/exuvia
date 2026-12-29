-- One row per answer and writer: the call alone, the whole function, and the request a person waits for.
select e.payload, e.encoder, e.answer_kb, e.alone_ms, e.function_ms, e.fetch_and_function_ms,
    r.p50_ms as request_p50_ms, r.p95_ms as request_p95_ms,
    round(r.p50_ms - o.p50_ms, 2) as request_vs_today_ms,
    (select count(*) from check_values c where c.encoder = e.encoder and c.form = 'exact' and c.verdict in ('DIFFERENT', 'raises')) as differences
from bench_encoder e
left join bench_requests r on r.payload = e.payload and r.encoder = e.encoder and r.clients = 1
left join bench_requests o on o.payload = e.payload and o.encoder = 'pydantic_core' and o.clients = 1
order by e.answer_kb, e.payload, coalesce(e.fetch_and_function_ms, e.function_ms)
