"""Answers shaped like the ones that go through ``encode_json``, as DuckDB SQL."""

from __future__ import annotations

from typing import Any

import duckdb

from exuvia.outputs import query_json

MIXED = """select i::bigint as order_id, (hash(i) % 10000)::integer as account,
    ['na','emea','apac','latam'][1 + (hash(i, 1) % 4)::int] as region,
    'Account ' || (hash(i, 2) % 10000) as name, round((hash(i, 3) % 1000000) / 97.0, 2) as amount,
    timestamp '2025-01-01' + to_seconds((hash(i, 4) % 31536000)::bigint) as created,
    date '2025-01-01' + (hash(i, 5) % 365)::int as day, ((hash(i, 6) % 10000000) / 100)::decimal(18, 2) as price,
    hash(i, 7) % 3 = 0 as active, case when hash(i, 8) % 5 > 0 then (hash(i, 8) % 100)::int end as score
    from range({n}) r(i)"""

WIDE = "select " + ", ".join(
    [f"((hash(i, {k}) % 2000000000) / 7919.0 - 100000)::double as x{k}" for k in range(30)]
    + [f"(hash(i, {k}) % 1000000)::bigint as n{k}" for k in range(30, 40)]
) + " from range({n}) r(i)"

TEXT = """select i::bigint as id, repeat('Zürich – naïve café, 東京 «ok» ', 1 + (hash(i) % 8)::int) as body,
    'line one\nline "two"\t' || i || repeat(' plain ascii words', (hash(i, 1) % 12)::int) as note,
    '🚀 запуск ' || (hash(i, 2) % 1000) as title, 'https://example.com/a/b?id=' || i as url,
    (hash(i, 3) % 100)::int as score from range({n}) r(i)"""

TYPED = """select timestamp '2024-01-01' + to_microseconds((hash(i) % 90000000000000)::bigint) as at,
    case when i % 3 > 0 then timestamp '2024-01-01' + to_seconds(i) end as maybe_at,
    case i % 10 when 0 then 'nan'::double when 1 then 'inf'::double else i / 7.0 end as ratio,
    (i / 7)::decimal(18, 6) as amount, (i / 3)::decimal(38, 10) as fine,
    case when i % 2 = 0 then i end as maybe, [i, null, i + 1] as list, {{'k': i::varchar, 'x': i / 9.0}} as struct
    from range({n}) r(i)"""

ZONED = """select i::bigint as id, timestamptz '2024-01-01 00:00:00+00' + to_minutes(i) as at,
    timestamptz '2024-01-01 00:00:00+00' + to_seconds(i) as seen, 'event ' || i as name,
    i / 7.0 as value from range({n}) r(i)"""

JSON_MAX = 5000  # exuvia.outputs.JSON_MAX: the most rows a JSON answer of a table holds

PAYLOADS: dict[str, tuple[str, int]] = {
    "page_200": (MIXED, 200),  # what a table read returns unless asked for more
    "mixed_5k": (MIXED, JSON_MAX),
    "wide_numeric_5k": (WIDE, JSON_MAX),
    "text_5k": (TEXT, JSON_MAX),
    "typed_nan_5k": (TYPED, JSON_MAX),
    "time_zone_5k": (ZONED, JSON_MAX),
}


def sql(name: str) -> str:
    template, n = PAYLOADS[name]
    return template.format(n=n)


def connect() -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    con.execute("set timezone = 'America/New_York'")
    return con


def answer(con: Any, name: str) -> dict[str, Any]:
    return query_json(con, sql(name), PAYLOADS[name][1], raw=True)


def big(con: Any, rows: int) -> dict[str, Any]:
    return query_json(con, MIXED.format(n=rows), rows, raw=True)


def json_output(rows: int = 20_000) -> dict[str, Any]:
    """A node's JSON output: records, with no column types and no row limit."""
    return {
        "kind": "json",
        "value": [
            {"id": i, "name": f"item {i}", "score": i / 7, "tags": ["a", "b"], "geo": {"lat": i / 1000, "lon": -i / 999}}
            for i in range(rows)
        ],
    }
